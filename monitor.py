#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Moniteur de restocks Pokémon / TCG — style "cook group", pour Youssef.

Surveille en continu (une passe toutes les 25 s) :
  1. le flux RSS AvisosTCG (121 boutiques espagnoles, Pokémon uniquement),
  2. les catalogues Shopify /products.json de 15 boutiques (Pokémon + One
     Piece + Riftbound + Lorcana, tout le scellé),
  3. les sections "Últimos restocks" de stocktcg.es (Pokémon, One Piece,
     Riftbound — Lorcana n'a pas de section restocks sur stocktcg.es).

Priorités de Youssef : Pokémon 30th Anniversary (tous produits, FR/ES/EN/JP),
Prismatic Evolutions (idem), et tout le TCG scellé (One Piece, Riftbound,
Lorcana…) avec un profit à la revente.

Règles : alerte UNIQUEMENT sur un produit NOUVEAU dont le prix est
<= prix max (config.json, synchronisé avec prix-max-achat.md).
Produit inconnu ou prix au-dessus du max = pas d'alerte, juste loggé.
Boosters individuels exclus. Aucun achat, aucun ajout au panier,
aucun contournement d'anti-bot ou de CAPTCHA.

Alertes : webhooks Discord (variables d'environnement dans .env).
Routage par salon : pépites (filtre prix + marge positive) -> #alertes-or
avec ping @everyone ; autres alertes passant le filtre -> #restocks sans
ping ; alertes suisses -> #suisse-lausanne (ping seulement si marge
positive) ; annonces de drops à venir -> #drops (via post_drop.py).
#général reste le salon des tests et le webhook de secours.
Sans webhook : les alertes sont écrites dans alerts.log.

STDLIB UNIQUEMENT (urllib, json, re, xml, hashlib, time, os, sys).
Aucune dépendance à installer.

Usage :
  python3 monitor.py --once       une passe unique (amorce l'état si premier lancement)
  python3 monitor.py --loop       boucle infinie, une passe toutes les 25 s
  python3 monitor.py --selftest   vérifie la logique de seuils sur des cas connus
  python3 monitor.py --test-alert    une alerte de test sur #général (sans ping)
  python3 monitor.py --test-routing un message de test dans chacun des 4 salons
"""

import hashlib
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
STATE_PATH = os.path.join(BASE_DIR, "state.json")
LOG_PATH = os.path.join(BASE_DIR, "monitor.log")
ALERTS_PATH = os.path.join(BASE_DIR, "alerts.log")


def load_dotenv():
    """Charge .env (webhooks Discord) dans l'environnement, sans écraser
    les variables déjà définies. Les valeurs ne sont jamais loggées."""
    env_path = os.path.join(BASE_DIR, ".env")
    try:
        with open(env_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip())
    except OSError:
        pass


load_dotenv()

# Webhooks Discord par salon (noms des variables d'environnement dans .env).
WEBHOOK_ENVS = {
    "alertes-or": "DISCORD_WEBHOOK_ALERTES_OR",
    "restocks": "DISCORD_WEBHOOK_RESTOCKS",
    "suisse": "DISCORD_WEBHOOK_SUISSE",
    "drops": "DISCORD_WEBHOOK_DROPS",
    "general": "DISCORD_WEBHOOK_URL",
}

# ---------------------------------------------------------------- utils ---

def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def log(msg, level="INFO"):
    line = "%s [%s] %s" % (now_iso(), level, msg)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    # N'affiche à l'écran qu'en interactif : en daemon, la sortie standard est
    # déjà redirigée vers monitor.log, un print doublerait chaque ligne.
    try:
        if sys.stdout.isatty():
            print(line, flush=True)
    except Exception:
        pass


def norm(s):
    """Normalise un nom de produit : minuscules, sans accents, espaces simples."""
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = s.lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def load_config():
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def load_state():
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, encoding="utf-8") as f:
                st = json.load(f)
            st.setdefault("seen_rss", {})
            st.setdefault("shopify_seen", {})
            st.setdefault("shopify_seeded_stores", [])
            st.setdefault("stocktcg_seen", [])
            st.setdefault("stocktcg_seeded_pages", [])
            return st
        except (OSError, ValueError):
            log("state.json illisible, réinitialisation", "WARN")
    return {"seeded": False, "seen_rss": {}, "shopify_seen": {},
            "shopify_seeded_stores": [], "stocktcg_seen": [],
            "stocktcg_seeded_pages": []}


def save_state(state):
    # Borne la taille de l'état pour éviter une croissance infinie.
    if len(state["seen_rss"]) > 400:
        keys = sorted(state["seen_rss"], key=lambda k: state["seen_rss"][k].get("ts", ""))[-400:]
        state["seen_rss"] = {k: state["seen_rss"][k] for k in keys}
    if len(state["stocktcg_seen"]) > 100:
        state["stocktcg_seen"] = state["stocktcg_seen"][:100]
    # Fusion avec l'état sur disque : la boucle et un --once manuel peuvent
    # écrire en même temps. L'union évite de perdre des entrées de
    # déduplication (une entrée perdue = une alerte en double plus tard).
    try:
        if os.path.exists(STATE_PATH):
            with open(STATE_PATH, encoding="utf-8") as f:
                disk = json.load(f)
            merged_rss = dict(disk.get("seen_rss", {}))
            merged_rss.update(state.get("seen_rss", {}))
            state["seen_rss"] = merged_rss
            merged_shop = dict(disk.get("shopify_seen", {}))
            merged_shop.update(state.get("shopify_seen", {}))
            state["shopify_seen"] = merged_shop
            merged_st = list(dict.fromkeys(
                list(state.get("stocktcg_seen", [])) + list(disk.get("stocktcg_seen", []))))
            state["stocktcg_seen"] = merged_st[:100]
            state["shopify_seeded_stores"] = sorted(set(
                state.get("shopify_seeded_stores", [])) | set(
                disk.get("shopify_seeded_stores", [])))
            state["stocktcg_seeded_pages"] = sorted(set(
                state.get("stocktcg_seeded_pages", [])) | set(
                disk.get("stocktcg_seeded_pages", [])))
            state["seeded"] = bool(state.get("seeded") or disk.get("seeded"))
    except (OSError, ValueError):
        pass
    # Fichier temporaire unique par processus : deux écritures simultanées
    # ne se marchent plus dessus (sinon FileNotFoundError sur os.replace).
    tmp = "%s.tmp.%d" % (STATE_PATH, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_PATH)


# ------------------------------------------------------------- seuils ---

def max_for(title, config):
    """Retourne (prix_max_eur, label) ou (None, None) si pas d'alerte possible."""
    n = " " + norm(title) + " "
    for pat in config.get("exclude_patterns", []):
        if pat in n:
            return None, None
    if n.startswith(" sobre ") or " sobre individual " in n:
        return None, None
    for rule in config.get("threshold_rules", []):
        if all(k in n for k in rule.get("all", [])):
            any_kw = rule.get("any")
            if any_kw and not any(k in n for k in any_kw):
                continue
            return rule["max"], rule.get("label", "")
    return None, None


def to_eur(price, currency, chf_rate):
    """Convertit un prix boutique en euros. CHF -> € au taux config ;
    EUR (ou autre devise non gérée) -> inchangé."""
    if (currency or "EUR").upper() == "CHF":
        return round(float(price) * chf_rate, 2)
    return float(price)


def resale_for(title, config, language=""):
    """Retourne (revente_estimée_eur, note_source) ou (None, None).
    Uniquement des références réelles (config resale_refs, issues de
    prix-max-achat.md et des reventes établies). Jamais inventé."""
    n = " " + norm(title) + " "
    for ref in config.get("resale_refs", []):
        if ref.get("lang") and language and ref["lang"] != language:
            continue
        if all(k in n for k in ref.get("all", [])):
            any_kw = ref.get("any")
            if any_kw and not any(k in n for k in any_kw):
                continue
            return ref["resale_eur"], ref.get("note", "")
    return None, None


def margin_for(price_eur, resale_eur):
    """Marge nette estimée : revente - 13 % de frais - 5 € d'envoi - prix d'achat.
    Retourne (marge_eur, verdict) avec verdict in ('positive', 'faible', 'négative')."""
    net = resale_eur * 0.87 - 5.0 - price_eur
    net = round(net, 2)
    if net >= 10:
        verdict = "positive"
    elif net >= 0:
        verdict = "faible"
    else:
        verdict = "négative"
    return net, verdict


def family_for(title, config):
    """Famille prioritaire du produit (config 'priority_families'), ou None.
    Le routage ne dépend pas de la famille (il dépend de la marge), mais
    elle est affichée dans l'alerte pour que Youssef voie d'un coup d'œil
    si c'est une de ses priorités."""
    n = " " + norm(title) + " "
    for fam in config.get("priority_families", []):
        kws = fam.get("keywords_any", [])
        if kws and any(k in n for k in kws):
            return fam["name"]
    return None


def is_swiss(item, config):
    """Vrai si l'alerte vient d'une boutique suisse (devise CHF ou boutique
    listée dans config 'swiss_stores')."""
    if (item.get("currency") or "EUR").upper() == "CHF":
        return True
    return item.get("store", "") in config.get("swiss_stores", [])


def route_alert(item, config):
    """Routage d'une alerte : retourne (canal, ping).
    - 'suisse' : toute alerte suisse, ping @everyone seulement si marge positive.
    - 'alertes-or' : pépite (filtre prix + marge estimée positive), avec ping.
    - 'restocks' : autres alertes passant le filtre (marge faible/négative
      ou revente inconnue), sans ping."""
    resale, _note = resale_for(item["product"], config, item.get("language", ""))
    verdict = None
    if resale is not None:
        _net, verdict = margin_for(item["price_eur"], resale)
    if is_swiss(item, config):
        return "suisse", (verdict == "positive")
    if verdict == "positive":
        return "alertes-or", True
    return "restocks", False


def parse_price(text, chf_rate):
    """Extrait un prix d'un texte. Retourne des euros (float) ou None.
    Gère '149,00 €', '1.149,00 €' et '74.90 CHF' (converti en €)."""
    if not text:
        return None
    m = re.search(r"(\d{1,3}(?:[.\s]\d{3})*,\d{2}|\d+[.,]\d{2})\s*€", text)
    if m:
        return float(m.group(1).replace(".", "").replace(" ", "").replace(",", "."))
    m = re.search(r"(\d+[.,]\d{2})\s*CHF", text, re.I)
    if m:
        return round(float(m.group(1).replace(",", ".")) * chf_rate, 2)
    return None


LANG_PATTERNS = [
    ("espanol", "Espagnol"), ("ingles", "Anglais"), ("frances", "Français"),
    ("japones", "Japonais"), ("coreano", "Coréen"), ("chino", "Chinois"),
    ("aleman", "Allemand"), ("italien", "Italien"), ("portugais", "Portugais"),
]


def detect_language(title):
    n = " " + norm(title) + " "
    for kw, label in LANG_PATTERNS:
        if kw in n:
            return label
    if " jp " in n or n.rstrip().endswith(" jp") or "[jp]" in n:
        return "Japonais"
    if " en " in n or n.rstrip().endswith(" en"):
        return "Anglais"
    if " es " in n or n.rstrip().endswith(" es"):
        return "Espagnol"
    if " kr " in n or n.rstrip().endswith(" kr"):
        return "Coréen"
    return ""


# -------------------------------------------------------------- fetch ---

def fetch(url, config, timeout=None):
    """GET poli avec User-Agent navigateur. curl en priorité : contourne
    les IncompleteRead d'urllib vers les hôtes Cloudflare depuis cette
    machine (RSS AvisosTCG et stocktcg.es répondent 200 via curl alors
    qu'urllib échoue). urllib en repli. Lève HTTPError/URLError en cas
    d'échec sur les deux chemins."""
    import subprocess
    to = timeout or config.get("request_timeout_seconds", 15)
    try:
        proc = subprocess.run(
            ["curl", "-s", "-L", "-m", str(to), "-w", "\n%{http_code}",
             "-A", config["user_agent"], url],
            capture_output=True, timeout=to + 10)
        body, sep, code = proc.stdout.rpartition(b"\n")
        code = code.decode("ascii", "ignore").strip() if sep else ""
        if code.isdigit():
            status = int(code)
            if 200 <= status < 300:
                return status, body
            if status in (429, 403, 404, 500, 502, 503):
                raise urllib.error.HTTPError(url, status, "HTTP %s" % status, {}, None)
    except urllib.error.HTTPError:
        raise
    except Exception as e:
        log("fetch curl : échec (%s), repli urllib" % e, "WARN")
    req = urllib.request.Request(url, headers={"User-Agent": config["user_agent"]})
    with urllib.request.urlopen(req, timeout=to) as resp:
        return resp.status, resp.read()


def fetch_text(url, config):
    status, body = fetch(url, config)
    return body.decode("utf-8", errors="ignore")


# ----------------------------------------------------------- sources ---

RSS_ACCEPT_TYPES = ("ya disponible", "bajada de precio", "preventa")


def parse_rss(config):
    """Flux RSS AvisosTCG. Retourne une liste d'items normalisés."""
    src = config["sources"]["avisostcg_rss"]
    if not src.get("enabled", True):
        return []
    try:
        body = fetch_text(src["url"], config)
    except urllib.error.HTTPError as e:
        if e.code == 429:
            log("RSS AvisosTCG : 429 (rate limit), source ignorée cette passe", "WARN")
        else:
            log("RSS AvisosTCG : HTTP %s" % e.code, "WARN")
        return []
    except Exception as e:
        log("RSS AvisosTCG : erreur (%s)" % e, "WARN")
        return []

    items = []
    try:
        root = ET.fromstring(body)
    except ET.ParseError as e:
        log("RSS AvisosTCG : XML invalide (%s)" % e, "WARN")
        return []
    for it in root.findall(".//item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        guid = (it.findtext("guid") or link).strip()
        desc = (it.findtext("description") or "").strip()
        if not title or not guid:
            continue
        m = re.match(r"^([^:]+):\s*(.+)$", title)
        if not m:
            continue
        type_raw = norm(m.group(1))
        if not any(t in type_raw for t in RSS_ACCEPT_TYPES):
            continue  # ex. "Invitaciones abiertas" : pas d'achat direct
        rest = m.group(2).strip()
        # Le nom de la boutique suit le dernier " en ".
        parts = re.split(r"\s+en\s+", rest)
        if len(parts) < 2:
            continue
        store = parts[-1].strip()
        product = " en ".join(parts[:-1]).strip()
        price = parse_price(desc, config.get("chf_to_eur_rate", 1.07))
        items.append({
            "source": "AvisosTCG RSS",
            "guid": guid,
            "type": m.group(1).strip(),
            "product": product,
            "store": store,
            "price_eur": price,
            "url": link,
            "language": detect_language(product),
        })
    return items


def parse_shopify_store(store_cfg, config):
    """Catalogue Shopify /products.json (paginé). Retourne les variantes vues."""
    base = "https://%s" % store_cfg["domain"]
    variants = []
    for page in range(1, store_cfg.get("max_pages", 4) + 1):
        url = "%s/products.json?limit=250&page=%d" % (base, page)
        try:
            body = fetch_text(url, config)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                log("Shopify %s : 429, arrêt de la pagination" % store_cfg["name"], "WARN")
            else:
                log("Shopify %s p%d : HTTP %s" % (store_cfg["name"], page, e.code), "WARN")
            break
        except Exception as e:
            log("Shopify %s p%d : erreur (%s)" % (store_cfg["name"], page, e), "WARN")
            break
        try:
            data = json.loads(body)
        except ValueError:
            log("Shopify %s p%d : JSON invalide" % (store_cfg["name"], page), "WARN")
            break
        products = data.get("products", [])
        if not products:
            break
        for p in products:
            title = p.get("title", "")
            handle = p.get("handle", "")
            for v in p.get("variants", []):
                try:
                    price_raw = float(v.get("price"))
                except (TypeError, ValueError):
                    continue
                currency = (store_cfg.get("currency") or "EUR").upper()
                price_eur = to_eur(price_raw, currency,
                                   config.get("chf_to_eur_rate", 1.07))
                variants.append({
                    "source": "Shopify %s" % store_cfg["name"],
                    "store": store_cfg["name"],
                    "product": title,
                    "variant": v.get("title", ""),
                    "variant_id": str(v.get("id", "")),
                    "handle": handle,
                    "price_eur": price_eur,
                    "price_original": price_raw,
                    "currency": currency,
                    "available": bool(v.get("available")),
                    "url": "%s/products/%s" % (base, handle),
                    "language": detect_language(title),
                })
    return variants


def parse_stocktcg_page(game, url, config):
    """Une page stocktcg.es ('Últimos restocks', même logique que le hook).
    Retourne les items de la page, tagués avec le jeu (Pokémon / One Piece /
    Riftbound)."""
    try:
        page = fetch_text(url, config)
    except urllib.error.HTTPError as e:
        log("stocktcg.es [%s] : HTTP %s" % (game, e.code if hasattr(e, "code") else "?"), "WARN")
        return []
    except Exception as e:
        log("stocktcg.es [%s] : erreur (%s)" % (game, e), "WARN")
        return []
    idx = page.find("Últimos restocks")
    if idx < 0:
        log("stocktcg.es [%s] : section 'Últimos restocks' introuvable" % game, "WARN")
        return []
    seg = page[idx:idx + 12000]
    items = []
    for li in re.finditer(r"<li.*?</li>", seg, re.S):
        block = li.group(0)
        if "Restock" not in block:
            continue
        a = re.search(r"<a[^>]*>(.*?)</a>", block, re.S)
        meta = re.search(r'<span class="hub-meta"[^>]*>(.*?)</span>', block, re.S)
        if not a or not meta:
            continue
        product = re.sub(r"<[^>]+>", " ", a.group(1))
        product = re.sub(r"\s+", " ", product).strip().replace(" | ", " - ").strip(" -").strip()
        product = html.unescape(product)
        meta_text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", meta.group(1))).strip()
        m = re.match(
            r"Restock\s*·\s*(.+?)\s*·\s*([0-9]+[.,][0-9]{2}\s*€)\s*·\s*(\d+\s*(?:ene|feb|mar|abr|may|jun|jul|ago|sep|oct|nov|dic),\s*\d{2}:\d{2})",
            meta_text)
        if not m or not product:
            continue
        price = float(m.group(2).replace("€", "").replace(",", ".").strip())
        href = re.search(r'href="([^"]+)"', a.group(0))
        items.append({
            "source": "stocktcg.es",
            "game": game,
            "product": product,
            "store": m.group(1).strip(),
            "price_eur": price,
            "restock_time": m.group(3).strip(),
            "url": href.group(1) if href else url,
            "language": detect_language(product),
        })
    return items


def parse_stocktcg(config):
    """Toutes les pages stocktcg.es configurées (Pokémon, One Piece,
    Riftbound). Lorcana n'a pas de section 'Últimos restocks' sur
    stocktcg.es : il est couvert via Shopify uniquement."""
    src = config["sources"]["stocktcg"]
    if not src.get("enabled", True):
        return []
    pages = src.get("pages") or [{"game": "Pokémon", "url": src.get("url", "")}]
    items = []
    for pg in pages:
        if pg.get("url"):
            items.extend(parse_stocktcg_page(pg.get("game", ""), pg["url"], config))
    return items


# ----------------------------------------------------------- alertes ---

def resale_lines(item, config):
    """Lignes 'revente / marge' pour une alerte. (None, None) si inconnue."""
    resale, note = resale_for(item["product"], config, item.get("language", ""))
    if resale is None:
        return None, None
    net, verdict = margin_for(item["price_eur"], resale)
    resale_txt = "~%.2f € (%s)" % (resale, note) if note else "~%.2f €" % resale
    margin_txt = "%+.2f € (%s) après ~13 %% de frais et ~5 € d'envoi" % (net, verdict)
    return resale_txt, margin_txt


def price_display(item):
    """'79,99 €' ou '74,90 CHF (~80,14 €)' pour les boutiques en CHF."""
    if (item.get("currency") or "EUR").upper() == "CHF":
        return "%.2f CHF (~%.2f €)" % (item.get("price_original", item["price_eur"]),
                                       item["price_eur"])
    return "%.2f €" % item["price_eur"]


def format_alert(item, max_price, label, config):
    lang = (" · %s" % item["language"]) if item.get("language") else ""
    fam = family_for(item["product"], config)
    lines = [
        "🔔 RESTOCK TCG — %s%s" % (item["product"], lang),
        "Boutique : %s" % item["store"],
        "Prix : %s  (max : %d €)" % (price_display(item), max_price),
    ]
    if fam:
        lines.append("Famille prioritaire : %s" % fam)
    resale_txt, margin_txt = resale_lines(item, config)
    if resale_txt is None:
        lines.append("Revente estimée : à vérifier")
        lines.append("Marge estimée : à vérifier")
    else:
        lines.append("Revente estimée : %s" % resale_txt)
        lines.append("Marge estimée : %s" % margin_txt)
    lines.append("Lien : %s" % item["url"])
    if item.get("restock_time"):
        lines.append("Restock vu à : %s" % item["restock_time"])
    lines.append("Source : %s" % item["source"])
    return "\n".join(lines)


def _post_discord_curl(webhook_url, payload, timeout=45):
    """POST via curl (sous-processus) : contourne les problèmes d'urllib
    vers les hôtes Cloudflare depuis cette machine (IncompleteRead,
    timeouts). Retourne (ok, info)."""
    import subprocess
    try:
        proc = subprocess.run(
            ["curl", "-s", "-m", str(timeout), "-w", "\n%{http_code}",
             "-X", "POST", "-H", "Content-Type: application/json",
             "-d", json.dumps(payload), webhook_url],
            capture_output=True, timeout=timeout + 10)
    except Exception as e:
        return False, "curl: %s" % e
    out = proc.stdout.decode("utf-8", "replace").strip().rsplit("\n", 1)
    code = out[-1] if out else ""
    if code.startswith("2"):
        return True, "HTTP %s" % code
    return False, "HTTP %s" % code if code else "pas de code HTTP"


def post_discord(webhook_url, payload, config, label):
    """Envoie un payload JSON sur un webhook Discord.
    Les POST vers discord.com sont très lents / instables depuis cette
    machine via urllib (hôte Cloudflare, IncompleteRead, pics > 30 s) :
    on passe par curl en priorité, urllib en repli. 5 tentatives au total,
    sinon l'alerte bascule dans alerts.log. Retourne True si accepté (2xx)."""
    for attempt in (1, 2, 3):
        ok, info = _post_discord_curl(webhook_url, payload)
        if ok:
            return True
        log("Discord %s : échec curl tentative %d/3 (%s)" % (label, attempt, info), "WARN")
        time.sleep(5)
    for attempt in (4, 5):
        try:
            req = urllib.request.Request(
                webhook_url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json",
                         "User-Agent": config["user_agent"]},
                method="POST")
            with urllib.request.urlopen(req, timeout=30) as resp:
                if 200 <= resp.status < 300:
                    return True
                log("Discord %s : HTTP %s (tentative %d/5)"
                    % (label, resp.status, attempt), "WARN")
        except Exception as e:
            log("Discord %s : échec urllib tentative %d/5 (%s)" % (label, attempt, e), "WARN")
        if attempt < 5:
            time.sleep(5)
    return False


def send_alert(item, max_price, label, config, ping=None, test=False, channel=None):
    """Envoie l'alerte sur Discord, ou l'écrit dans alerts.log si pas de webhook.
    Le salon est choisi par route_alert() (pépites -> #alertes-or avec ping,
    autres -> #restocks sans ping, suisses -> #suisse-lausanne) sauf si
    'channel' est précisé. ping=None : automatique selon le routage.
    test=True : message marqué TEST, sans ping."""
    text = format_alert(item, max_price, label, config)
    resale_txt, margin_txt = resale_lines(item, config)
    if channel is None:
        channel, auto_ping = route_alert(item, config)
        if ping is None:
            ping = auto_ping
    if ping is None:
        ping = False
    env_name = WEBHOOK_ENVS.get(channel, "DISCORD_WEBHOOK_URL")
    webhook = os.environ.get(env_name, "").strip()
    if not webhook and channel != "general":
        log("Discord : webhook %s absent, bascule vers #général" % env_name, "WARN")
        webhook = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if webhook:
        title = "🔔 Restock TCG — %s" % item["product"]
        content = "@everyone %s" % title if ping else None
        if test:
            title = "TEST — " + title
            content = "TEST — Format d'alerte enrichi (ceci n'est pas un vrai restock)"
        fields = [
            {"name": "Prix", "value": price_display(item), "inline": True},
            {"name": "Prix max", "value": "%d €" % max_price, "inline": True},
        ]
        fam = family_for(item["product"], config)
        if fam:
            fields.append({"name": "Famille prioritaire", "value": fam, "inline": True})
        if resale_txt is None:
            fields.append({"name": "Revente estimée", "value": "à vérifier", "inline": True})
            fields.append({"name": "Marge estimée", "value": "à vérifier", "inline": True})
        else:
            fields.append({"name": "Revente estimée", "value": resale_txt, "inline": True})
            fields.append({"name": "Marge estimée", "value": margin_txt, "inline": True})
        fields.append({"name": "Lien boutique", "value": item["url"], "inline": False})
        payload = {
            "embeds": [{
                "title": title,
                "description": "%s · %s%s" % (
                    item["store"], item["source"],
                    (" · %s" % item["language"]) if item.get("language") else ""),
                "color": 0x2ECC71,
                "fields": fields,
                "footer": {"text": "Moniteur perso TCG • %s" % now_iso()},
            }]
        }
        if content:
            payload["content"] = content
        if ping and not test:
            payload["allowed_mentions"] = {"parse": ["everyone"]}
        label_log = "ALERTE TEST" if test else "ALERTE"
        if post_discord(webhook, payload, config, "#%s" % channel):
            log("%s Discord envoyée [#%s] : %s @ %s %s"
                % (label_log, channel, item["product"], item["store"],
                   price_display(item)))
            return True
        log("Discord : 3 tentatives échouées [#%s], alerte basculée dans alerts.log"
            % channel, "WARN")
    # Fallback : fichier d'alertes horodaté.
    with open(ALERTS_PATH, "a", encoding="utf-8") as f:
        f.write("[%s] %s\n" % (now_iso(), text.replace("\n", " | ")))
    log("%s (fichier) [#%s] : %s @ %s %s (max %d €)"
        % ("ALERTE TEST" if test else "ALERTE", channel,
           item["product"], item["store"], price_display(item), max_price))
    return True


# -------------------------------------------------------------- passe ---

def run_pass(config, state, seeded_before):
    """Une passe complète. Retourne (nb_alertes, résumé par source)."""
    alerts = 0
    summary = {}

    # --- 1. RSS AvisosTCG ---
    rss_items = parse_rss(config)
    new_rss = 0
    for it in rss_items:
        guid = it["guid"]
        if guid in state["seen_rss"]:
            continue
        state["seen_rss"][guid] = {"ts": now_iso(), "product": it["product"],
                                   "store": it["store"], "price": it["price_eur"]}
        new_rss += 1
        if not seeded_before:
            continue
        if it["price_eur"] is None:
            log("RSS : pas de prix, ignoré — %s @ %s" % (it["product"], it["store"]))
            continue
        max_price, label = max_for(it["product"], config)
        if max_price is None:
            log("RSS : produit hors seuils, ignoré — %s @ %s %.2f €"
                % (it["product"], it["store"], it["price_eur"]))
            continue
        if it["price_eur"] > max_price:
            log("RSS : au-dessus du max (%d €), ignoré — %s @ %s %.2f €"
                % (max_price, it["product"], it["store"], it["price_eur"]))
            continue
        send_alert(it, max_price, label, config)
        alerts += 1
    summary["rss"] = {"vus": len(rss_items), "nouveaux": new_rss}

    # --- 2 + 3. Shopify et stocktcg.es, en parallèle (threads) ---
    # Le RSS est déjà fait (il passe toujours en premier). Les autres sources
    # sont récupérées simultanément pour gagner du temps ; le traitement
    # (déduplication + alertes) reste séquentiel dans ce thread.
    stores = config["sources"].get("shopify_stores", [])
    fetched = {}

    def _fetch_shopify(store_cfg):
        try:
            return ("shopify:" + store_cfg["name"],
                    parse_shopify_store(store_cfg, config))
        except Exception as e:
            log("Shopify %s : erreur inattendue (%s)" % (store_cfg["name"], e), "WARN")
            return ("shopify:" + store_cfg["name"], [])

    def _fetch_stocktcg():
        try:
            return ("stocktcg", parse_stocktcg(config))
        except Exception as e:
            log("stocktcg.es : erreur inattendue (%s)" % e, "WARN")
            return ("stocktcg", [])

    jobs = [_fetch_stocktcg] + [
        (lambda sc=store_cfg: _fetch_shopify(sc)) for store_cfg in stores]
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        for key, items in pool.map(lambda fn: fn(), jobs):
            fetched[key] = items

    # --- 2. Shopify (avec amorçage silencieux par boutique) ---
    shop_total, shop_new = 0, 0
    seeded_stores = set(state.get("shopify_seeded_stores", []))
    for store_cfg in stores:
        variants = fetched.get("shopify:" + store_cfg["name"], [])
        shop_total += len(variants)
        store_seeded = store_cfg["name"] in seeded_stores
        if not store_seeded:
            # Nouvelle boutique : on enregistre son catalogue sans alerter.
            for v in variants:
                key = "%s|%s|%s" % (v["store"], v["handle"], v["variant_id"])
                state["shopify_seen"][key] = {
                    "available": v["available"], "price": v["price_eur"],
                    "title": v["product"], "ts": now_iso()}
            seeded_stores.add(store_cfg["name"])
            log("Amorçage boutique %s : %d variantes enregistrées (sans alerte)."
                % (store_cfg["name"], len(variants)))
            continue
        for v in variants:
            key = "%s|%s|%s" % (v["store"], v["handle"], v["variant_id"])
            prev = state["shopify_seen"].get(key)
            max_price, label = max_for(v["product"], config)
            is_alertable = (max_price is not None and v["available"]
                            and v["price_eur"] <= max_price)
            should_alert = False
            if prev is None:
                # Nouvelle variante : alerte seulement si déjà amorcé et alertable.
                if seeded_before and is_alertable:
                    should_alert = True
            else:
                was_available = prev.get("available", False)
                was_price = prev.get("price")
                if (not was_available and v["available"] and is_alertable):
                    should_alert = True  # restock
                elif (was_available and v["available"] and is_alertable
                        and was_price is not None and was_price > max_price):
                    should_alert = True  # baisse de prix qui passe sous le max
            state["shopify_seen"][key] = {
                "available": v["available"], "price": v["price_eur"],
                "title": v["product"], "ts": now_iso()}
            if should_alert:
                send_alert(v, max_price, label, config)
                alerts += 1
                shop_new += 1
    state["shopify_seeded_stores"] = sorted(seeded_stores)
    summary["shopify"] = {"variantes_vues": shop_total, "alertes": shop_new,
                          "boutiques": len(stores)}

    # --- 3. stocktcg.es (Pokémon + One Piece + Riftbound) ---
    st_items = fetched.get("stocktcg", [])
    new_st = 0
    # Amorçage silencieux par page (comme pour les boutiques Shopify) :
    # une nouvelle page (ex. One Piece) est enregistrée sans alerter à la
    # première passe. La page Pokémon est considérée comme déjà amorcée si
    # l'état contient déjà des restocks vus (migration de l'ancien format).
    seeded_pages = set(state.get("stocktcg_seeded_pages") or (
        ["Pokémon"] if state.get("stocktcg_seen") else []))
    for it in st_items:
        key = "%s|%s|%.2f|%s" % (it["product"], it["store"], it["price_eur"],
                                it.get("restock_time", ""))
        if key in state["stocktcg_seen"]:
            continue
        state["stocktcg_seen"].append(key)
        new_st += 1
        game = it.get("game", "Pokémon")
        if game not in seeded_pages:
            continue
        if not seeded_before:
            continue
        max_price, label = max_for(it["product"], config)
        if max_price is None:
            continue
        if it["price_eur"] > max_price:
            log("stocktcg : au-dessus du max (%d €), ignoré — %s @ %s %.2f €"
                % (max_price, it["product"], it["store"], it["price_eur"]))
            continue
        send_alert(it, max_price, label, config)
        alerts += 1
    state["stocktcg_seeded_pages"] = sorted(
        seeded_pages | {it.get("game", "Pokémon") for it in st_items})
    summary["stocktcg"] = {"vus": len(st_items), "nouveaux": new_st}

    state["last_run"] = now_iso()
    save_state(state)
    return alerts, summary


# -------------------------------------------------------------- modes ---

def cmd_once(config):
    state = load_state()
    seeded_before = bool(state.get("seeded"))
    if not seeded_before:
        log("Premier lancement : amorçage silencieux de l'état (aucune alerte envoyée).")
    alerts, summary = run_pass(config, state, seeded_before)
    if not seeded_before:
        state["seeded"] = True
        save_state(state)
        log("Amorçage terminé : %s" % summary)
    else:
        log("Passe terminée : %d alerte(s) — %s" % (alerts, summary))
    return alerts, summary


def cmd_loop(config):
    interval = config.get("poll_interval_seconds", 25)
    log("Boucle démarrée : une passe toutes les %d s (Ctrl+C pour arrêter)." % interval)
    consecutive_errors = 0
    while True:
        try:
            # Recharge la config à chaque passe : un seuil ou une boutique
            # modifiés dans config.json sont pris en compte sans redémarrage.
            try:
                config = load_config()
                interval = config.get("poll_interval_seconds", 25)
            except Exception as e:
                log("config.json illisible, on garde l'ancienne (%s)" % e, "WARN")
            alerts, summary = cmd_once(config)
            consecutive_errors = 0
        except Exception as e:
            consecutive_errors += 1
            log("Passe en erreur (%s) — échec consécutif n°%d" % (e, consecutive_errors), "ERROR")
            if consecutive_errors >= 3:
                log("Trop d'échecs consécutifs : pause de 5 min (backoff).", "WARN")
                time.sleep(300)
                consecutive_errors = 0
                continue
        time.sleep(interval)


def cmd_selftest(config):
    """Vérifie la logique de seuils sur des cas connus (aucun appel réseau)."""
    # Chaque cas : (titre, prix, max_attendu, alerte_attendue)
    cases = [
        ("Elite Trainer Box Celebración 30.º Aniversario", 84.95, 80, False),
        ("Elite Trainer Box Celebración 30.º Aniversario", 79.99, 80, True),
        ("Elite Trainer Box Celebración 30.º Aniversario", 149.00, 80, False),
        ("ETB 30e Anniversaire", 84.95, 80, False),
        ("Caja Ultra Premium 30.º Aniversario Umbreon", 399.99, 270, False),
        ("Caja Ultra Premium 30.º Aniversario Umbreon", 269.99, 270, True),
        ("Booster Box - Storm Emeralda [JP]", 69.95, 50, False),
        ("Booster Bundle Chaos Rising - Inglés", 54.95, 40, False),
        ("Booster Bundle Chaos Rising - Inglés", 39.90, 40, True),
        ("First Partner Pokémon 2nd Generation 30th Celebration - Japonés", 23.90, 30, True),
        ("Sobre Super Electric Breaker (SV8)", 3.50, None, False),
        ("Pokemon Center Special Box Hiroshima", 129.90, 115, False),
        ("Pokemon Center Special Box Hiroshima", 110.00, 115, True),
        ("Booster Box - 30th Anniversary [JP]", 119.00, 120, True),
        ("Booster Box - 30th Anniversary [JP]", 134.95, 120, False),
        ("Grafaiai ex Box", 39.90, 44, True),
        ("ETB 151", 149.00, 150, True),
        ("Elite Trainer Box Evolutions Prismatiques", 89.00, 90, True),
        ("Elite Trainer Box Règne Delta", 59.00, 60, True),
        ("One Piece OP-18 Booster Box", 129.00, 130, True),
        ("One Piece OP-18 Booster Box", 139.00, 130, False),
        ("Riftbound Legacy Booster Display", 119.00, 120, True),
        ("Riftbound Radiance Booster Display", 125.00, 120, False),
        ("Riftbound Gift of the Rift Bundle", 119.95, 120, True),
        ("Disney Lorcana Winterspell Booster Box", 129.00, 130, True),
        ("Disney Lorcana Illumineer's Trove", 49.00, 50, True),
        ("One Piece Starter Deck - Monkey D. Luffy", 12.00, 15, True),
        ("One Piece Sleeved Booster", 6.00, None, False),
        ("Lorcana Booster Pack", 6.00, None, False),
    ]
    ok = 0
    for title, price, expected_max, expected_alert in cases:
        got_max, _label = max_for(title, config)
        alert = got_max is not None and price <= got_max
        good = (alert == expected_alert and got_max == expected_max)
        status = "OK  " if good else "FAIL"
        if good:
            ok += 1
        print("%s | %s à %.2f € (max : %s, attendu : %s, alerte : %s, attendue : %s)"
              % (status, title[:55], price, got_max, expected_max, alert, expected_alert))
    print("\n%d/%d cas réussis." % (ok, len(cases)))
    if ok != len(cases):
        return 1

    # Cas de revente / marge : (titre, langue, prix, revente_attendue, marge_attendue, verdict_attendu)
    resale_cases = [
        ("Elite Trainer Box Celebración 30.º Aniversario", "Espagnol", 79.99, 85, -11.04, "négative"),
        ("Elite Trainer Box Celebración 30.º Aniversario", "Anglais", 79.99, 140, 36.81, "positive"),
        ("Caja Ultra Premium 30.º Aniversario Umbreon", "", 249.99, 315, 19.06, "positive"),
        ("Caja Ultra Premium 30.º Aniversario Umbreon", "", 269.99, 315, -0.94, "négative"),
        ("Booster Box - 30th Anniversary [JP]", "Japonais", 119.00, 140, -2.20, "négative"),
        ("Booster Box - 30th Anniversary [JP]", "Japonais", 100.00, 140, 16.80, "positive"),
        ("Booster Bundle Chaos Rising - Inglés", "Anglais", 39.90, 36, -13.58, "négative"),
        ("Pokemon Center Special Box Hiroshima", "Japonais", 110.00, 130, -1.90, "négative"),
        ("First Partner Pokémon 2nd Generation 30th Celebration - Japonés", "Japonais", 23.90, None, None, None),
        ("One Piece OP-19 Booster Box", "", 160.00, 196, 5.52, "faible"),
        ("Riftbound Legacy Booster Display", "", 119.00, 127, -13.51, "négative"),
        ("Disney Lorcana Fabled Booster Box", "", 500.00, 555, -22.15, "négative"),
        ("Disney Lorcana Winterspell Booster Box", "", 120.00, 152, 7.24, "faible"),
    ]
    ok2 = 0
    for title, lang, price, exp_resale, exp_margin, exp_verdict in resale_cases:
        got_resale, _note = resale_for(title, config, lang)
        if got_resale is None:
            good = exp_resale is None
            print("%s | revente %s : inconnue (attendue : %s)"
                  % ("OK  " if good else "FAIL", title[:45],
                     "inconnue" if exp_resale is None else "%.2f €" % exp_resale))
        else:
            got_margin, got_verdict = margin_for(price, got_resale)
            good = (got_resale == exp_resale and got_margin == exp_margin
                    and got_verdict == exp_verdict)
            print("%s | revente %s : %.2f € (attendue %.2f), marge %+.2f € (%s) (attendus %+.2f, %s)"
                  % ("OK  " if good else "FAIL", title[:45], got_resale, exp_resale,
                     got_margin, got_verdict, exp_margin, exp_verdict))
        if good:
            ok2 += 1
    print("\n%d/%d cas de revente réussis." % (ok2, len(resale_cases)))
    if ok2 != len(resale_cases):
        return 1

    # Conversion CHF -> € : (prix, devise, attendu)
    conv_cases = [
        (74.90, "CHF", 80.14),
        (34.90, "CHF", 37.34),
        (569.00, "CHF", 608.83),
        (79.99, "EUR", 79.99),
        (49.90, "EUR", 49.90),
    ]
    ok3 = 0
    for price, currency, expected in conv_cases:
        got = to_eur(price, currency, config.get("chf_to_eur_rate", 1.07))
        good = got == expected
        print("%s | %.2f %s -> %.2f € (attendu %.2f €)"
              % ("OK  " if good else "FAIL", price, currency, got, expected))
        if good:
            ok3 += 1
    print("\n%d/%d cas de conversion réussis." % (ok3, len(conv_cases)))
    return 0 if ok3 == len(conv_cases) else 1


def cmd_test_alert(config):
    """Envoie UNE alerte de test Discord au format enrichi, marquée TEST,
    sans ping @everyone. Ne touche pas à l'état de déduplication."""
    item = {
        "product": "Elite Trainer Box Celebración 30.º Aniversario (EXEMPLE)",
        "store": "Boutique test",
        "price_eur": 79.99,
        "url": "https://avisostcg.es/",
        "source": "Test moniteur",
        "language": "Espagnol",
    }
    max_price, label = max_for(item["product"], config)
    send_alert(item, max_price, label, config, ping=False, test=True)
    return 0


def send_test_to(channel, title, description, config):
    """Envoie un message TEST (sans ping) sur le salon indiqué par 'channel'
    ('alertes-or', 'restocks', 'suisse', 'drops'). Retourne True si accepté."""
    webhook = os.environ.get(WEBHOOK_ENVS[channel], "").strip()
    if not webhook:
        log("TEST [#%s] : webhook %s absent" % (channel, WEBHOOK_ENVS[channel]), "WARN")
        return False
    payload = {"embeds": [{
        "title": "TEST — " + title,
        "description": description,
        "color": 0x9B59B6,
        "footer": {"text": "Moniteur perso TCG • test de routage • %s" % now_iso()},
    }]}
    ok = post_discord(webhook, payload, config, "#%s (test)" % channel)
    log("TEST Discord [#%s] : %s" % (channel, "envoyé" if ok else "ÉCHEC"))
    return ok


def cmd_test_routing(config):
    """Envoie UN message de test dans chacun des 4 salons (sans ping) pour
    valider le routage. Ne touche pas à l'état de déduplication."""
    results = {}
    results["alertes-or"] = send_test_to(
        "alertes-or",
        "Routage #alertes-or OK",
        "Ceci est un TEST du moniteur perso. Les vraies pépites "
        "(filtre prix + marge positive) arriveront ici, avec ping @everyone.",
        config)
    results["restocks"] = send_test_to(
        "restocks",
        "Routage #restocks OK",
        "Ceci est un TEST du moniteur perso. Les autres restocks passant le "
        "filtre (marge faible ou négative) arriveront ici, sans ping.",
        config)
    results["suisse"] = send_test_to(
        "suisse",
        "Routage #suisse-lausanne OK",
        "Ceci est un TEST du moniteur perso. Les alertes suisses "
        "(ex. True Trainer, prix CHF convertis) arriveront ici — avec ping "
        "@everyone seulement si la marge est positive.",
        config)
    results["drops"] = send_test_to(
        "drops",
        "Routage #drops OK",
        "Ceci est un TEST du moniteur perso. Les annonces de drops à venir "
        "arriveront ici (via post_drop.py).",
        config)
    for channel, ok in results.items():
        print("TEST [#%-11s] : %s" % (channel, "OK" if ok else "ÉCHEC"))
    return 0 if all(results.values()) else 1


def main(argv):
    config = load_config()
    if "--selftest" in argv:
        return cmd_selftest(config)
    if "--test-alert" in argv:
        return cmd_test_alert(config)
    if "--test-routing" in argv:
        return cmd_test_routing(config)
    if "--loop" in argv:
        cmd_loop(config)
        return 0
    # Par défaut : une seule passe.
    cmd_once(config)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
