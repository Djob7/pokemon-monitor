#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Poste une annonce de drop à venir sur le salon Discord #drops du moniteur
perso Pokémon / TCG de Youssef.

Le webhook #drops est lu dans .env (DISCORD_WEBHOOK_DROPS, jamais affiché).
Envoi avec 3 tentatives (les POST vers discord.com sont parfois très lents
depuis cette machine).

STDLIB UNIQUEMENT.

Usage :
  python3 post_drop.py "Titre du drop" "Texte de l'annonce..."
  python3 post_drop.py "Supreme FW26 Week 18" "Jeudi 17 déc. 17h00 sur supreme.com — 5 Winter Tees confirmés, retail ~50 $, revente à confirmer."

Le titre et le texte peuvent aussi être passés via les variables
d'environnement DROP_TITLE et DROP_TEXT (utile depuis un cron).
"""

import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(BASE_DIR, "monitor.log")


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def log(msg, level="INFO"):
    line = "%s [%s] %s" % (now_iso(), level, msg)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    print(line, flush=True)


def load_dotenv():
    """Charge .env dans l'environnement, sans écraser les variables existantes."""
    try:
        with open(os.path.join(BASE_DIR, ".env"), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip())
    except OSError:
        pass


def main(argv):
    load_dotenv()
    title = os.environ.get("DROP_TITLE", "").strip()
    text = os.environ.get("DROP_TEXT", "").strip()
    args = [a for a in argv if not a.startswith("-")]
    if len(args) >= 1 and not title:
        title = args[0]
    if len(args) >= 2 and not text:
        text = args[1]
    if not title or not text:
        print(__doc__)
        return 2
    webhook = os.environ.get("DISCORD_WEBHOOK_DROPS", "").strip()
    if not webhook:
        log("post_drop : webhook DISCORD_WEBHOOK_DROPS absent dans .env", "ERROR")
        return 1
    payload = {"embeds": [{
        "title": "📅 %s" % title,
        "description": text,
        "color": 0x9B59B6,
        "footer": {"text": "Moniteur perso Pokémon • annonce de drop • %s" % now_iso()},
    }]}
    for attempt in (1, 2, 3):
        try:
            req = urllib.request.Request(
                webhook,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json",
                         "User-Agent": "Mozilla/5.0"},
                method="POST")
            with urllib.request.urlopen(req, timeout=30) as resp:
                if 200 <= resp.status < 300:
                    log("DROP Discord [#drops] envoyé : %s" % title)
                    return 0
                log("Discord #drops : HTTP %s (tentative %d/3)" % (resp.status, attempt), "WARN")
        except Exception as e:
            log("Discord #drops : échec tentative %d/3 (%s)" % (attempt, e), "WARN")
        if attempt < 3:
            time.sleep(5)
    log("DROP Discord [#drops] : 3 tentatives échouées", "ERROR")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
