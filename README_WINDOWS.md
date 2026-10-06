# Arbitrage Poly sur Windows

Par défaut, le paquet fonctionne en mode paper/read-only : aucune clé privée
n'est requise et aucun ordre Polymarket n'est envoyé. L'exécution réelle
d'ordres est optionnelle et doit être activée explicitement (voir
« Exécution d'ordres réels »).

## Pré-requis

- Windows 10 ou 11 ;
- Python 3.11 ou supérieur, avec `py` disponible dans PowerShell ;
- accès HTTPS à `data-stream.binance.vision`, `gamma-api.polymarket.com` et
  `clob.polymarket.com`.

## Installation

Depuis PowerShell, dans le dossier du projet :

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip setuptools
.\.venv\Scripts\python.exe -m pip install -e .
```

## Lancement

```powershell
.\.venv\Scripts\arbitrage-poly-live.exe `
  --min-net-edge 0.01 `
  --slippage-buffer 0.01 `
  --fixed-stake-usd 10 `
  --refresh-interval-s 1
```

Arrêter avec `Ctrl+C`. Les décisions sont écrites dans la sortie standard en
JSON. Un accès Polymarket filtré ou réécrit par le réseau doit être corrigé au
niveau DNS, proxy ou pare-feu de cette machine ; ne désactivez pas TLS dans le
projet.

La boucle live prend au plus une décision par fenêtre de 5 minutes, à
`T-120s` (`--prediction-offset-s 120` par défaut, même convention que
`arbitrage-poly-live-decisions` et le backtest). `--prediction-offset-s 0`
rétablit l'évaluation continue à chaque tick.

## Exécution d'ordres réels (optionnel, argent réel)

Installer le SDK Polymarket :

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[live-trading]"
```

Les identifiants sont lus dans `creds.json` (ignoré par git, ne jamais le
committer) ou dans les variables d'environnement `POLYMARKET_API_KEY`,
`POLYMARKET_API_SECRET`, `POLYMARKET_PASSPHRASE`, `POLYMARKET_PRIVATE_KEY` et
`POLYMARKET_ADDRESS` (prioritaires sur le fichier).

Commandes (toutes en simulation sans `--yes`) :

```powershell
# Ordre BUY marketable sur la fenêtre BTC 5 min en cours (mise en USDC)
.\.venv\Scripts\arbitrage-poly-market-order.exe --side UP --quantity 5
.\.venv\Scripts\arbitrage-poly-market-order.exe --side UP --quantity 5 --yes

# Ordre manuel sur un token CLOB précis
.\.venv\Scripts\arbitrage-poly-execute-order.exe `
  --token-id <TOKEN_ID> --price 0.55 --quantity 5 --side BUY

# Boucle live qui passe un ordre BUY réel pour chaque opportunité acceptée à T-120s
.\.venv\Scripts\arbitrage-poly-live.exe --min-net-edge 0.01 --fixed-stake-usd 10 `
  --enable-live-trading --creds-file creds.json
```

Les ordres sont des limites GTC qui croisent le spread (au minimum 5 parts).

### Trader Oracle à T-120s (`make oracle-trade`)

L'Oracle lit Binance en direct et fige sa décision à `T-120s` (`LIVE_OFFSET_S`).
Pour le côté choisi (UP si `prob_up >= 0.5`, sinon DOWN) :

- si la fair value est **inférieure** au meilleur ask Polymarket, un ordre
  LIMIT BUY est posé au prix de la fair value (arrondi au tick inférieur).
  Après 40 secondes (`LIMIT_WAIT_S`), le reliquat est annulé puis racheté
  par une limite GTC agressive si l'annulation et la quantité déjà exécutée
  peuvent être confirmées, s'il reste au moins 5 parts et si un nouvel ask
  est disponible à 0,99 maximum. Si l'état final est incertain, **aucun
  second ordre n'est envoyé** afin d'éviter un achat en double ;
- sinon, un ordre MARKET BUY est exécuté (best ask + 0,01, limite GTC qui croise
  le spread).

```powershell
make oracle-trade                          # simulation : rien n'est envoyé
make oracle-trade CONFIRM=1 STAKE_USD=10   # ordres RÉELS (argent réel)
```

Chaque décision est écrite dans `data/tmp/oracle-trades.csv` (`TRADE_OUTPUT`)
avec `status` = `dry_run`, `sent`, `error` ou `skipped`. Si le programme
démarre après le cutoff T-120s d'une fenêtre, cette fenêtre est ignorée
(`--max-late-s`, 5 s par défaut) : aucune décision tardive. Les ordres LIMIT
ont une seconde ligne dans le journal après vérification (`sent` pour le
remplacement, `limit_filled`, `limit_no_replace` ou `replacement_error`).
En simulation, aucun ordre n'est soumis, suivi ou annulé. `sent` signifie
que l'ordre est accepté, pas qu'il est entièrement exécuté. La surveillance
des 40 secondes dépend du processus : l'arrêter pendant cette attente ne
constitue pas une annulation garantie de l'ordre LIMIT encore ouvert.

### Audit des ordres et des fenêtres BTC 5 minutes (lecture seule)

Avec le SDK installé et les identifiants L2 configurés comme ci-dessus :

```powershell
make order-audit
# Ou : .\.venv\Scripts\python.exe -m arbitrage_poly.apps.order_audit `
#   --trade-log data/tmp/oracle-trades.csv --prediction-offset-s 120
```

Le CSV `data/tmp/order-audit.csv` contient un ordre par ligne : taille initiale,
taille exécutée, reste non exécuté, état jamais/partiellement/entièrement
exécuté, prédiction de l'Oracle à T-120s et issue officielle du marché
Polymarket lorsqu'elle est disponible. `oracle_price` est la valeur théorique
à T-120s de la part du côté `oracle_side` (`oracle_prob_up` pour UP,
`1 - oracle_prob_up` pour DOWN), même si `token_side` diffère. Elle ne
représente pas le prix `price` de l'ordre ni un ask exécutable.
Le JSON `data/tmp/order-audit.json`
résume les exécutions et la justesse de l'Oracle par catégorie d'exécution.
Seuls les ordres rattachés à un marché `btc-updown-5m-*` vérifié figurent dans
le CSV et les statistiques ; le JSON indique combien ont été exclus faute de
rattachement. Pour les ordres retrouvés seulement via les transactions, la
taille initiale peut être inconnue (`filled_size_unknown`) : ils ne sont pas
considérés entièrement exécutés par défaut. Un statut `unknown` indique que
l'API ne retourne plus le détail historique de l'ordre; le volume exécuté est
alors reconstitué à partir des transactions de ce compte.
Seuls les marchés BTC 5 minutes clôturés avec issue UP/DOWN non ambiguë sont
notés. Les prédictions historiques sont recalculées avec les bougies Binance
1 seconde : elles peuvent différer des décisions live basées sur les ticks.
L'audit ne soumet ni n'annule d'ordre.

L'API CLOB fournit les ordres ouverts et les transactions, mais pas la liste
complète des anciens ordres annulés ou expirés sans exécution. Le journal local
`--trade-log` permet de retrouver leurs identifiants ; sans journal complet,
« jamais exécuté » ne couvre que les ordres effectivement retrouvés. Les
marchés introuvables et les issues non résolues ne sont pas comptés comme des
prédictions correctes ou incorrectes. Les fichiers de sortie, ignorés par Git,
contiennent des identifiants d'ordres privés : ne les partagez pas.

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

## Utilisation avec `make`

Le `Makefile` détecte Windows (`OS=Windows_NT`) : il utilise `cmd.exe`, les
exécutables de `.venv\Scripts\*.exe`, `py -3.12` pour `make venv`, et écrit les
sorties dans `data/tmp` au lieu de `/tmp`. GNU Make (par exemple GnuWin32 ou
`winget install GnuWin32.Make`) doit être dans le `PATH`.

```powershell
make venv
make install
make test
make live-decisions        # data/tmp/live-decisions.csv, décision à T-120s
make oracle-results DAYS=3
make help                  # liste des cibles
```

Le dossier de sortie se change avec `OUT_DIR`, par exemple
`make backtest OUT_DIR=data/backtests`.

Les données historiques sont lues dans `src/arbitrage_poly/data` (`DATA_DIR`) :
`polymarket-btc-5m-last-10d.json` (`MARKETS`) et
`BTCUSDT-aggTrades-concat.csv` (`BINANCE_AGGTRADES`). Si ce CSV Binance est
absent, `make backtest` / `make oracle-results` le téléchargent d'abord depuis
`data.binance.vision` pour la période couverte par le fichier des marchés
(`make aggtrades` pour le faire seul ; supprimer le CSV pour le régénérer
après une mise à jour du JSON).

Pour tester une période récente plutôt que les derniers jours de l'ancien
fichier historique, récupérer d'abord les issues officielles Gamma de la
série BTC 5 minutes et les aggTrades Binance correspondants. Par exemple,
pour les 20 journées UTC complètes du 12 septembre au 1er octobre 2026 :

```powershell
.\.venv\Scripts\python.exe scripts\fetch_polymarket_btc_markets.py --start-date 2026-09-12 --end-date 2026-10-01 --output data\tmp\polymarket-btc-5m-2026-09-12-to-10-01.json
.\.venv\Scripts\python.exe scripts\fetch_binance_aggtrades.py --start-date 2026-09-11 --end-date 2026-10-01 --output data\tmp\BTCUSDT-aggTrades-2026-09-11-to-10-01.csv
make oracle-results DAYS=20 MARKETS=data/tmp/polymarket-btc-5m-2026-09-12-to-10-01.json BINANCE_AGGTRADES=data/tmp/BTCUSDT-aggTrades-2026-09-11-to-10-01.csv ORACLE_PREFIX=data/tmp/oracle-2026-09-12-to-10-01-t120
```

Pour conserver séparément un scénario avec **5 USD par pari**, réutiliser
les mêmes entrées et définir `BACKTEST_STAKE_USD=5` et un préfixe dédié :

```powershell
make oracle-results DAYS=20 MARKETS=data/tmp/polymarket-btc-5m-2026-09-12-to-10-01.json BINANCE_AGGTRADES=data/tmp/BTCUSDT-aggTrades-2026-09-11-to-10-01.csv BACKTEST_STAKE_USD=5 ORACLE_PREFIX=data/backtests/oracle-20d-stake-5usd/oracle-t120
```

Sans cette option, la mise théorique reste à 1 USD. Les fenêtres dont le
prix Oracle est compris entre 0,45 et 0,55 restent **sans pari**, même avec
une mise de 5 USD ; la calibration des probabilités couvre toutes les fenêtres.

Pour acheter **5 parts** (et non dépenser 5 USD) par pari théorique,
utiliser `BACKTEST_SHARES=5` et un autre préfixe :

```powershell
make oracle-results DAYS=20 MARKETS=data/tmp/polymarket-btc-5m-2026-09-12-to-10-01.json BINANCE_AGGTRADES=data/tmp/BTCUSDT-aggTrades-2026-09-11-to-10-01.csv BACKTEST_SHARES=5 ORACLE_PREFIX=data/backtests/oracle-20d-shares-5/oracle-t120
```

`BACKTEST_SHARES` remplace `BACKTEST_STAKE_USD` pour le backtest et
`oracle-results`. La dépense par pari vaut 5 × prix d'entrée théorique ;
le remboursement est 5 USD si le pari gagne, zéro sinon. Le rapport JSON
indique `pnl_shares_per_market=5`, `pnl_stake_per_market_usd=null` et la
somme des mises variables réellement simulées.

Pour exclure aussi les paris dont la probabilité du **côté acheté** dépasse
strictement 0,90, ajouter `BACKTEST_MAX_ENTRY_PROBABILITY=0.9`. La valeur
exacte de 0,90 reste incluse. La bande sans pari [0,45 ; 0,55] reste active.
Avec `CALIBRATION_BETS_ONLY=1`, les tableaux quotidiens et la calibration
portent uniquement sur les paris retenus (le CSV de backtest conserve toutes
les fenêtres et les motifs d'exclusion) :

```powershell
make oracle-results DAYS=20 MARKETS=data/tmp/polymarket-btc-5m-2026-09-12-to-10-01.json BINANCE_AGGTRADES=data/tmp/BTCUSDT-aggTrades-2026-09-11-to-10-01.csv BACKTEST_SHARES=5 BACKTEST_MAX_ENTRY_PROBABILITY=0.9 CALIBRATION_BETS_ONLY=1 ORACLE_PREFIX=data/backtests/oracle-20d-shares-5-max90/oracle-t120
```

Le jour de Binance précédant la première fenêtre amorce l'estimateur de
volatilité. Vérifier que le nombre de marchés résolus et le nombre de
fenêtres notées correspondent aux fenêtres attendues (288 par jour) : un
marché manquant ou non résolu ne peut être évalué. Les archives quotidiennes
Binance du jour en cours ne sont pas disponibles immédiatement. Le P&L
théorique du backtest ne simule ni le carnet historique ni le remplacement
des LIMIT après 40 secondes ; ne pas le confondre avec un gain exécutable.
L'Oracle utilise les transactions Binance, tandis que le règlement officiel
de ces marchés dépend du flux BTC/USD TWAP Chainlink : une issue calculée
uniquement à partir du premier et du dernier trade Binance peut différer.

Les cibles `help`, `clean` et
l'affichage d'`oracle-results` passent par `scripts/make_tools.py` (Python
standard, lancé avec `py -3`) plutôt que par `awk`/`find`/`rm`.