# Moniteur de restocks Pokémon / TCG — version perso (style cook group)

Moniteur rapide et précis, centré **Pokémon scellé + tout le TCG (One Piece,
Riftbound, Lorcana…), Espagne + Suisse**, pour Youssef.
Il vérifie les sources **toutes les 25 secondes** et envoie une alerte **instantanée**
sur Discord dès qu'un produit revient en stock à un prix compétitif — avec ping
`@everyone` sur les pépites, et un routage par salon
(`#alertes-or`, `#restocks`, `#suisse-lausanne`, `#drops`).

## Familles prioritaires de Youssef

Définies dans `config.json` (`priority_families`) et affichées dans chaque
alerte (« Famille prioritaire ») :

1. **Pokémon 30th Anniversary / Celebración 30 Aniversario** — tous les
   produits, toutes les langues (FR, ES, EN, JP). Seuils fixés par Youssef :
   ETB max 80 €, UPC max 270 €.
2. **Pokémon Évolutions Prismatiques / Prismatic Evolutions** — tous les
   produits et langues. ETB max 90 € (cote 136,13 €).
3. **Tout le TCG scellé** — One Piece, Riftbound, Lorcana, et tout autre
   produit scellé avec un profit à la revente (booster box/display,
   ETB/équivalents, bundles, collections premium, tins, blisters).
   Cartes à l'unité exclues.

Le routage ne dépend pas de la famille (il dépend de la marge : positive →
`#alertes-or` avec ping, sinon `#restocks`) — la famille sert à voir d'un
coup d'œil si l'alerte fait partie des priorités.

## Comment ça marche

Une passe = 3 sources :

1. **Flux RSS AvisosTCG** — `https://avisostcg.es/avisos/rss.xml`
   121 boutiques espagnoles, **Pokémon uniquement** (vérifié le 09/12 : le
   site ne couvre que Pokémon, le flux `/one-piece/avisos/rss.xml` redirige
   vers l'accueil). Chaque item du flux = un restock, une baisse de prix
   ou une prévente, avec produit, boutique et prix. Les « Invitations ouvertes »
   (achat sur invitation, pas direct) sont ignorées. **Le RSS est toujours vérifié
   en premier dans chaque passe.**
2. **Catalogues Shopify en direct** — `/products.json` de **15 boutiques**
   (14 espagnoles + True Trainer en Suisse, voir liste ci-dessous), récupérés
   **en parallèle** (threads). Les catalogues contiennent **tout le scellé** :
   Pokémon, One Piece, Riftbound, Lorcana… Une alerte part quand une variante
   devient disponible ou repasse sous le prix max.
3. **stocktcg.es** — sections « Últimos restocks » de **3 pages** :
   `/pokemon`, `/one-piece` et `/riftbound` (même structure HTML, même
   parsing). **Lorcana n'a pas de section « Últimos restocks » sur
   stocktcg.es** (vérifié le 09/12) : il est couvert via Shopify uniquement.
   La page Pokémon reprend la même logique de parsing que le hook existant
   `pokemon-stocktcg-watch.sh`, qui continue de tourner en parallèle toutes les
   5 minutes. Quand une nouvelle page est ajoutée, ses restocks sont amorcés
   silencieusement à la première passe (sans alerte sur l'existant).

### Boutiques Shopify surveillées en direct (15)

| Boutique | Domaine | Devise |
|---|---|
| AllInTCG | allintcg.com | EUR |
| CardZone | cardzone.es | EUR |
| TCG Level | tcglevel.com | EUR |
| TopRocketShop | toprocketshop.com | EUR |
| FactoryCardsTCG | factorycardstcg.com | EUR |
| TheBoosterBox | theboosterbox.es | EUR |
| SunnyStore | sunnystore.es | EUR |
| Otakuya | tcg.otakuya.es | EUR |
| Cartadia | cartadia.com | EUR |
| Kadoplay | kadoplay.com | EUR |
| Darizard9 | darizard9.com | EUR |
| Pokemillon | pokemillon.com | EUR |
| Tier Kards | tierkards.com | EUR |
| Dittomatica | dittomatica.com | EUR |
| **True Trainer (Suisse)** | truetrainer.ch | **CHF → €** |

Domaines trouvés sur les pages boutiques de stocktcg.es (annuaire `/tiendas`) et
vérifiés un par un le 09/12/2026 (`/products.json` répond en JSON Shopify valide).
**Exclues du polling Shopify** (testées le 09/12) : CardCrack (WooCommerce,
`/products.json` en 404), DRIM (403), Pokebaul (404), Geekkaos (403), flashstore.es
(WordPress/WooCommerce). Ces boutiques restent couvertes via le RSS AvisosTCG et
stocktcg.es.

### Angle suisse

- **True Trainer (truetrainer.ch)** est suivi en direct : c'est un Shopify,
  `/products.json` fonctionne. Ses prix sont en **CHF** : ils sont convertis en
  euros (1 CHF ≈ 1,07 €) **avant** d'appliquer les seuils max — un prix suisse
  n'est jamais comparé tel quel à un max en euros. L'alerte affiche les deux :
  ex. `74,90 CHF (~80,14 €)`. Le retail suisse est presque toujours au-dessus
  des max, donc les alertes suisses seront rares (même règle que la surveillance
  cron : on ne relève jamais un max pour faire passer un prix suisse).
- **twomoons.ch** : pas Shopify (page HTML) — exclu du polling direct.
- **pokecardstore.ch** : domaine non confirmé, réponse vide — exclu.
- Les alertes suisses arrivent dans le salon **`#suisse-lausanne`** (voir
  routage ci-dessous), pas dans les salons espagnols. Un ami de Youssef basé
  à Lausanne a rejoint le serveur sur invitation : il reçoit les mêmes
  alertes et peut signaler les trouvailles en magasin à Lausanne (Mix-Image,
  Subarashii, Red Line TCG…), que les bots ne voient pas.

**Filtre prix** (le plus important) : on n'alerte que si le prix est **≤ prix max**
du produit. Les seuils sont dans `config.json`, synchronisés avec
`../prix-max-achat.md`. Les deux seuils fixés par Youssef :
- ETB 30e Anniversaire : **max 80 €**
- UPC 30e Anniversaire : **max 270 €**

### Seuils provisoires TCG — One Piece / Riftbound / Lorcana (09/12/2026)

Déduits des prix Cardmarket / boutiques UE du 09/12/2026 (voir les notes dans
`config.json`), **marqués `provisional: true`** : ce sont des points de départ,
à ajuster par Youssef. Le max est un plafond d'alerte — c'est la **marge**
(revente estimée − frais − prix) qui décide si l'alerte part en `#alertes-or`
(marge positive) ou en `#restocks`.

| Produit | Max provisoire | Base (09/12/2026) |
|---|---|---|
| One Piece Booster Box / Display | 130 € | Cardmarket €125 (OP-18) à €204 (Legacy of the Master) ; RRP ~120 € |
| One Piece Starter Deck | 15 € | Retail ~12 € |
| One Piece Double Pack / Bundle | 30 € | Retail ~25-30 € |
| Riftbound Booster Display | 120 € | Riot 127,99 € ; précommande Legacy dès 119 € ; shops UE 110-140 € ; revente ~127 € (Legacy) |
| Riftbound Gift of the Rift Bundle | 120 € | Retail ~125 € ; restock vu à 119,95 € le 09/12 |
| Riftbound Showdown Decks | 30 € | Riot 36,99 € |
| Riftbound Proving Grounds | 35 € | Riot 42,99 € |
| Riftbound Champion Deck | 18 € | Riot 20,99 € |
| Lorcana Booster Box / Display | 130 € | Cardmarket €86 (Inklands) à €152 (Winterspell), €555 (Fabled, ancien set) |
| Lorcana Illumineer's Trove | 50 € | Cardmarket ~55 € |
| Lorcana Gift Set | 45 € | Retail ~40-50 € |
| Lorcana Blister | 20 € | Retail ~20 € |
| Booster Bundle Évolutions Prismatiques | 55 € | Retail ~50 € |
| Super Premium Collection Prismatiques | 100 € | Retail ~90-100 € |
| Poster Collection Prismatiques | 40 € | Retail ~30-35 € |

Références de revente associées dans `config.json` (`resale_refs`, toutes
réelles et datées) : OP-18 125 €, OP-19 196 €, Legacy of the Master 204 €,
Heroines EB-05 166 € / EB-03 91 €, OP-08 167 € ; Riftbound Legacy 127 €,
Radiance ~90 €, Vendetta ~112 € ; Lorcana Fabled 555 €, Winterspell 152 €,
Attack of the Vine 123 €, Hyperia City 111 €, Wilds Unknown 124 €,
Shimmering Skies 98 €, Inklands 86 €, Trove 55 €.

Produit inconnu (aucune règle) = pas d'alerte, juste loggé. Boosters individuels
(« Sobre… ») exclus. Prix en CHF convertis en euros (1 CHF ≈ 1,07 €) avant
d'appliquer les seuils.

### Alertes enrichies : revente + marge

Chaque alerte Discord indique désormais, en plus du prix et du prix max :

- **Revente estimée** : uniquement des références réelles, listées dans
  `config.json` (`resale_refs`) et issues de `../prix-max-achat.md` ou de
  reventes déjà établies (ex. Booster Box 30e JP ~140 € eBay, Special Box ~130 €,
  Chaos Rising ~36 € Cardmarket, ETB 151 cote 384 €, UPC 30e cote 315 €).
  Si aucune revente fiable n'est connue pour le produit, l'alerte affiche
  **« revente à vérifier »** — jamais de prix inventé.
- **Marge estimée** : revente − ~13 % de frais − ~5 € d'envoi − prix d'achat,
  avec le verdict **positive** (≥ +10 €), **faible** (0 à +10 €) ou **négative**
  (< 0 €). Une alerte sous le prix max mais à marge négative est signalée comme
  telle : ce n'est pas une bonne affaire, même si le prix passe le filtre.

Exemple d'alerte :

> **@everyone 🔔 Restock Pokémon — Elite Trainer Box Celebración 30.º Aniversario**
> Boutique : TopRocketShop · AvisosTCG RSS · Espagnol
> Prix : **79,99 €** — Prix max : **80 €**
> Revente estimée : **~85 € (cote ES 84,95 €)**
> Marge estimée : **−11,04 € (négative)** après ~13 % de frais et ~5 € d'envoi
> Lien boutique : [lien direct]

### Routage Discord (4 salons)

Chaque alerte est envoyée dans un seul salon, selon sa nature — un webhook
par salon (tous dans `.env`, jamais partagés ni versionnés) :

| Salon | Ce qui y arrive | Ping |
|---|---|---|
| `#alertes-or` | Les vraies pépites : filtre prix + **marge estimée positive** | `@everyone` |
| `#restocks` | Les autres alertes passant le filtre (marge faible/négative ou revente inconnue) | — |
| `#suisse-lausanne` | Toutes les alertes suisses (boutique suisse comme True Trainer, ou prix d'origine en CHF) | `@everyone` seulement si marge positive |
| `#drops` | Annonces de drops à venir (via `post_drop.py`, voir ci-dessous) — pas utilisé par la boucle de restocks | — |
| `#général` | Tests + discussion. Webhook de secours : si le webhook d'un salon est absent, l'alerte bascule ici (avec un avertissement dans le log). | — |

Réglage conseillé sur le téléphone : `#alertes-or` en « Toutes les
notifications », les autres salons en « Mentions uniquement » — seules les
pépites font vibrer le téléphone.

**Déduplication** : chaque item vu est enregistré dans `state.json`
(GUID RSS, variante Shopify, produit+boutique+prix+heure pour stocktcg).
Un restock déjà vu n'alerte jamais deux fois. **Premier lancement : l'état
est amorcé silencieusement, sans aucune alerte sur l'existant.** Quand une
nouvelle boutique est ajoutée à `config.json`, son catalogue est amorcé
silencieusement de la même façon (sans alerte sur le stock existant).

**Ce que le moniteur ne fait jamais** : acheter, ajouter au panier, contourner
un anti-bot ou un CAPTCHA. C'est de la surveillance et de l'alerte uniquement.

## Fichiers

| Fichier | Rôle |
|---|---|
| `monitor.py` | Le moniteur (Python 3, **stdlib uniquement**, rien à installer) |
| `post_drop.py` | Poste une annonce de drop à venir sur `#drops` (titre + texte en arguments) |
| `config.json` | Sources + familles prioritaires + seuils de prix (dont max TCG provisoires) + références de revente + règles d'exclusion + routage Discord |
| `state.json` | État de déduplication (créé au premier lancement) |
| `monitor.log` | Journal horodaté de chaque passe |
| `alerts.log` | Alertes écrites ici quand aucun webhook Discord n'est configuré |
| `watchdog.sh` | Relance la boucle si elle s'est arrêtée (à planifier via cron) |
| `monitor.service` | Fichier d'unité systemd (non utilisable sur cette VM : bus utilisateur indisponible) |
| `.github/workflows/monitor.yml` | Workflow GitHub Actions prêt à déployer (voir ci-dessous) |
| `.gitignore` | Exclut `.env` et les fichiers locaux du dépôt Git |
| `.env` | URLs des 5 webhooks Discord (**chmod 600, jamais partagées ni versionnées**) |

## Créer les webhooks Discord (2 minutes par salon)

Le moniteur utilise **un webhook par salon** : `#alertes-or`, `#restocks`,
`#suisse-lausanne`, `#drops`, plus l'ancien webhook `#général` (tests et
secours). Pour chacun :

1. Dans Discord, ouvre le salon concerné.
2. **Paramètres du salon → Intégrations → Webhooks → Nouveau webhook**.
3. **Copier l'URL du webhook** — elle ressemble à
   `https://discord.com/api/webhooks/1234567890/AbCdEf...`.
4. Ne la partage jamais : quiconque l'a peut poster dans ton salon.

Ensuite, mets les 5 URLs dans le fichier `.env` (déjà créé, `chmod 600`,
jamais versionné ni partagé), une variable par salon :

```bash
DISCORD_WEBHOOK_URL=...          # #général (tests + secours)
DISCORD_WEBHOOK_ALERTES_OR=...   # #alertes-or
DISCORD_WEBHOOK_RESTOCKS=...     # #restocks
DISCORD_WEBHOOK_SUISSE=...       # #suisse-lausanne
DISCORD_WEBHOOK_DROPS=...        # #drops
```

Sans ces variables, les alertes sont écrites dans `alerts.log` (rien n'est perdu).

## Annoncer un drop à venir (#drops)

`post_drop.py` poste une annonce dans `#drops` (webhook `DISCORD_WEBHOOK_DROPS`) :

```bash
python3 post_drop.py "Supreme FW26 Week 18" "Jeudi 17 déc. 17h00 sur supreme.com — 5 Winter Tees confirmés, retail ~50 $, revente à confirmer."
```

Titre et texte peuvent aussi venir des variables d'environnement `DROP_TITLE`
et `DROP_TEXT` (utile depuis un cron).

## Lancer en local

```bash
cd ~/workspace/resell-pokemon-watch/monitor

# Vérifier la logique de seuils et de revente/marge (aucun appel réseau)
python3 monitor.py --selftest

# Une seule passe (amorce l'état au premier lancement, sans alerte)
python3 monitor.py --once

# Envoyer une alerte de test Discord au format enrichi (marquée TEST, sans ping)
python3 monitor.py --test-alert

# Envoyer un message de test dans chacun des 4 salons (sans ping)
python3 monitor.py --test-routing

# Boucle continue : une passe toutes les 25 secondes
python3 monitor.py --loop
```

Pour laisser tourner en arrière-plan sur cette machine :

```bash
set -a; source .env; set +a
nohup python3 monitor.py --loop >> monitor.log 2>&1 &
```

Vérifier que ça tourne et voir les dernières passes :

```bash
ps aux | grep "[m]onitor.py --loop"
tail -20 monitor.log
```

Arrêter la boucle proprement (par PID exact, jamais de `pkill` large) :

```bash
kill <PID>
```

## Watchdog : relance automatique

Si la boucle s'arrête (crash, redémarrage de la machine), `watchdog.sh` la
relance toute seule. À planifier toutes les 5 minutes via cron :

```bash
crontab -e
# ajouter cette ligne :
*/5 * * * * /home/hatch/workspace/resell-pokemon-watch/monitor/watchdog.sh
```

Le watchdog vérifie avec `pgrep` que `monitor.py --loop` tourne, relance avec
l'environnement du `.env` sinon, et écrit dans `monitor.log`.

## Lancer au démarrage (systemd, optionnel)

Si `systemd --user` est disponible sur la machine :

```bash
mkdir -p ~/.config/systemd/user
cp monitor.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now pokemon-monitor.service
systemctl --user status pokemon-monitor.service
```

Le service lit le webhook depuis `.env` (`EnvironmentFile=`) et redémarre
automatiquement en cas de crash (`Restart=always`). **Sur la VM actuelle, le
bus systemd utilisateur est indisponible** : la boucle tourne en processus
détaché `nohup` + watchdog (voir ci-dessus).

## Déployer gratuitement sur GitHub Actions (option long terme)

Pour que le moniteur tourne 24h/24 sans garder ton ordinateur allumé. Le
fichier `.github/workflows/monitor.yml` est **déjà prêt** dans ce dossier ;
il reste à le déployer depuis le compte GitHub de Youssef :
**Djob7 — https://github.com/Djob7** (non fait ici, aucun accès à son compte).

1. Sur GitHub (connecté en Djob7), crée un **repo public** (ex.
   `pokemon-monitor`) — les minutes Actions sont illimitées sur les repos
   publics — et pousse dedans `monitor.py`, `config.json`, `post_drop.py`,
   `state.json` (amorcé), `.github/workflows/monitor.yml`, `README.md` et
   `.gitignore`.
   Ne pousse **jamais** `.env` (il est dans `.gitignore`).
2. Dans le repo : **Settings → Secrets and variables → Actions → New
   repository secret** — crée les **5 secrets** suivants (noms exacts,
   valeurs = les URLs des webhooks Discord, une par secret) :
   - `DISCORD_WEBHOOK_URL` — webhook #général (tests + secours)
   - `DISCORD_WEBHOOK_ALERTES_OR` — webhook #alertes-or
   - `DISCORD_WEBHOOK_RESTOCKS` — webhook #restocks
   - `DISCORD_WEBHOOK_SUISSE` — webhook #suisse-lausanne
   - `DISCORD_WEBHOOK_DROPS` — webhook #drops
3. Le workflow tourne ensuite tout seul : une passe toutes les 5 minutes
   (minimum GitHub Actions), `state.json` commité à chaque exécution pour
   garder la déduplication entre les runs. Déclenchable aussi à la main
   (onglet Actions → Run workflow).

Cadence GitHub Actions : 5 minutes minimum — moins rapide que la boucle locale
(25 secondes), mais gratuite et toujours allumée. L'idéal : boucle locale en
priorité, GitHub Actions en secours.

## Dépannage

- **Aucune alerte alors qu'un restock existe** : vérifie `monitor.log` — le
  produit est peut-être au-dessus de ton prix max, ou déjà vu (`state.json`).
- **HTTP 429 dans les logs** : la source te rate-limite ; le moniteur fait un
  backoff (pause de 5 min après 3 échecs consécutifs) et reprend tout seul.
  Si les 429 se répètent, augmente `poll_interval_seconds` dans `config.json`.
- **Alertes en double** : ne devrait pas arriver ; si c'est le cas, vérifie que
  `state.json` est bien écrit (droits en écriture dans le dossier).
- **Une alerte n'arrive pas sur Discord** : les POST vers discord.com sont
  parfois très lents depuis cette machine (7 à 14 s mesurés, pics > 30 s).
  Le moniteur réessaie **3 fois** (30 s chacune, 5 s entre les essais) avant de
  basculer l'alerte dans `alerts.log` — rien n'est jamais perdu. Si les échecs
  se répètent, vérifie que le webhook est toujours valide dans `.env`.
- **Changer un seuil ou une référence de revente** : modifie `config.json`
  (tables `threshold_rules` / `resale_refs`) **et** `../prix-max-achat.md`
  pour garder les deux synchronisés. La boucle recharge `config.json` à chaque
  passe : pas besoin de redémarrer.
- **Ajouter une boutique Shopify** : ajoute-la à `shopify_stores` dans
  `config.json` (domaine vérifié via `/products.json` d'abord). Son catalogue
  est amorcé silencieusement à la passe suivante, sans fausse alerte.
