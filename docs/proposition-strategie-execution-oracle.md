# Proposition — décision et exécution Oracle BTC Up/Down 5 min

## Objectif

Améliorer l'accès aux fenêtres où l'Oracle est confiant, sans acheter une
part à un prix supérieur à sa valeur attendue nette. La règle doit distinguer
la probabilité Oracle, le prix demandé par le marché et le prix réellement
payé.

Cette proposition formalise une stratégie à tester ; elle ne modifie pas le
comportement du trader live.

## Notation et paramètres

Pour chaque fenêtre, la décision Oracle est figée à **T−120 s**.

- `p_up` : probabilité Oracle que le marché résolve UP.
- `oracle_side` : UP si `p_up > 0,5`, DOWN si `p_up < 0,5`. En cas d'égalité,
  ne pas placer d'ordre.
- `p` : probabilité Oracle du côté choisi (`p_up` pour UP, `1 - p_up` pour
  DOWN).
- `q` : meilleur ask du token correspondant à `oracle_side`, lu après la
  décision. `q` est une cotation, pas la garantie que toute la quantité pourra
  être achetée à ce prix.
- `tick` : incrément de prix propre au marché, à lire dans ses métadonnées
  Polymarket ; ne pas utiliser une valeur globale codée en dur. En septembre
  2026, les marchés BTC 5 min récupérés avaient un tick de 0,001 pour 8 431
  fenêtres et de 0,01 pour 208 fenêtres.
- `c` : coût estimé par part des frais applicables, si le compte ou le marché
  en impose.
- `m` : marge de sécurité minimale visée par part, en plus des frais.
- `p_max = floor_tick(p - c - m)` : plafond absolu du prix d'achat. Aucun ordre
  ni remplacement ne doit dépasser ce plafond.

Pour les premiers essais, `m = 0,02` par part est une **valeur de départ à
évaluer**, non une constante validée. Les frais `c` doivent être déterminés
par marché et rôle maker/taker ; s'ils sont inconnus, le rapport doit séparer
le résultat brut du résultat net estimé.

Paramètres initiaux proposés :

| Paramètre | Valeur initiale | Rôle |
|---|---:|---|
| Heure de décision | T−120 s | Figer la prévision et le côté |
| Seuil de forte confiance `p_high` | 0,90 | Activer la branche prioritaire agressive |
| Confirmation du marché `q_min` | strictement > 0,50 | Ne pas acheter un favori Oracle que le marché cote comme outsider |
| Marge minimale `m` | 0,02 / part | Préserver une marge avant frais |
| Attente LIMIT `TTL` | 40 s | Durée maximale de l'ordre passif |
| Budget maximal par fenêtre | 5 USD | Plafond cumulé, frais inclus si applicables |

Les seuils sont des paramètres de stratégie et doivent être configurables,
pas dispersés comme des nombres magiques dans le code.

## Règle de décision proposée

Toutes les décisions concernent le token de `oracle_side`. Il est interdit de
basculer sur l'autre token pour « suivre le marché » : si le marché contredit
l'Oracle (`q <= 0,50`), on s'abstient plutôt que de parier dans le sens opposé.

### 1. Oracle très confiant : `p > 0,90`

Cette fenêtre est prioritaire pour l'accès, mais le seuil de confiance
n'autorise pas à payer n'importe quel prix.

1. Si le meilleur ask est indisponible, inférieur ou égal à 0,50, ou supérieur
   à `p_max`, ne pas acheter.
2. Sinon, tenter une exécution immédiate avec un ordre marketable plafonné à
   `p_max`.
3. Si la quantité n'est que partiellement exécutée, ne jamais compléter à un
   prix supérieur à `p_max`. Annuler ou laisser expirer le reliquat selon le
   type d'ordre retenu et enregistrer explicitement le résultat.
4. Ne pas remplacer automatiquement par un LIMIT au-dessus de `p_max`.

Cette branche vise les fenêtres difficiles d'accès sans transformer une
probabilité élevée en achat à espérance négative.

### 2. Oracle modérément confiant et marché moins cher : `0,50 < p <= 0,90`

Si `0,50 < q < p` et si l'achat au meilleur ask plus le tick d'exécution reste
au plus égal à `p_max`, envoyer une limite marketable plafonnée à `p_max`.
L'ordre ne peut donc pas franchir le plafond de prix, même si le carnet bouge
après la lecture de `q`. Son prix limite est
`min(round_up_tick(q + tick), p_max)` ; si ce prix ne croise pas `q`, ne pas
soumettre d'ordre agressif.

Si `q <= 0,50`, s'abstenir : le marché cote comme outsider le côté que l'Oracle
favorise. Il n'y a ni achat de l'autre token, ni inversion de la décision
Oracle.

### 3. Ask au-dessus de la valeur Oracle : `q >= p`

Ne pas acheter immédiatement. Placer un LIMIT passif au plus à `p_max`,
arrondi au tick inférieur. Ce prix conserve une marge minimale ; contrairement
à un achat à `p`, il ne consomme pas toute l'espérance avant frais.

Après `TTL = 40 s` :

1. annuler le reliquat et réconcilier les exécutions finales de l'ordre ;
2. si la fenêtre est terminée, l'ask manque, `q <= 0,50`, ou le meilleur ask
   dépasse `p_max`, ne pas remplacer ;
3. sinon, remplacer uniquement le reliquat par une limite marketable dont le
   prix maximal reste `p_max`.

Le remplacement ne doit pas recalculer la direction : `oracle_side` reste celui
figé à T−120 s. Une nouvelle observation de prix peut autoriser ou interdire
l'achat, mais ne change pas la prévision d'origine.

### 4. Cas sans ordre

Ne pas placer d'ordre lorsque la prévision est exactement 0,50, que le prix ou
le token ne peut être vérifié, que la fenêtre est terminée, que le budget de la
fenêtre est épuisé, ou qu'aucun ordre ne respecte le plafond `p_max`.

## Tableau récapitulatif

| Condition, côté Oracle choisi | Action |
|---|---|
| `p = 0,50` | Abstention |
| `p > 0,90`, `q > 0,50` et `q <= p_max` | Achat marketable plafonné à `p_max` |
| `p > 0,90` mais ask manquant, `q <= 0,50` ou `q > p_max` | Abstention ; pas de fallback LIMIT |
| `0,50 < p <= 0,90` et `0,50 < q < p`, exécution compatible avec `p_max` | Achat marketable plafonné à `p_max` |
| `0,50 < p <= 0,90` et `q <= 0,50` | Abstention, ne pas acheter l'autre côté |
| `0,50 < p <= 0,90` et `q >= p` | LIMIT passif au plus à `p_max`, TTL 40 s ; remplacement seulement si les conditions restent valides |
| Toute branche sans ask exploitable ou dépassant le budget | Abstention |

`p_max` est une limite économique, pas une promesse d'exécution. Si le CLOB
ne fournit pas un ordre IOC/FOK approprié, un ordre GTC marketable doit être
annulé et réconcilié explicitement pour éviter qu'il reste actif après la
fenêtre. Le libellé « MARKET » dans les rapports doit alors être compris comme
« ordre limite marketable ».

## Taille et risque

- Le budget total de **5 USD par fenêtre** est partagé entre l'ordre initial,
  ses exécutions partielles et un éventuel remplacement. Le remplacement porte
  uniquement sur le reliquat réellement non exécuté.
- Un verrou/idempotence par fenêtre et token empêche l'envoi de deux ordres
  indépendants pour la même décision. Les événements de remplacement sont
  liés à l'ordre initial et ne créent pas un nouveau budget.
- Calculer la quantité à partir du prix limite et du budget restant, en
  respectant la taille minimale Polymarket. Si le minimum entraîne un
  dépassement du budget, ne pas soumettre l'ordre.
- Une exécution partielle, une annulation incertaine ou un statut impossible à
  réconcilier bloque tout nouvel achat sur cette fenêtre jusqu'à résolution.

## Instrumentation obligatoire

Pour pouvoir vérifier la stratégie, enregistrer au minimum :

- fenêtre, horodatage de décision, côté Oracle, `p_up` et `p` ;
- ask et profondeur observés, horodatage de lecture, `p_max`, `m` et frais
  estimés ;
- branche choisie et motif de toute abstention ;
- identifiant parent/enfant, type réel d'ordre, limite, quantité demandée,
  soumise, exécutée et restante ;
- chaque exécution CLOB avec quantité, prix, maker/taker, frais et horodatage ;
- envoi, confirmation, annulation, remplacement et statut final ;
- issue Polymarket officielle et P/L net des frais.

Le champ `price` d'un ordre représente son plafond, pas son VWAP. Le coût
réalisé doit être la somme des quantités exécutées multipliées par leurs prix
de transaction ; le VWAP est `coût exécuté / quantité exécutée`.

## Protocole d'évaluation avant généralisation

Comparer la proposition à la stratégie actuelle sur exactement les mêmes
fenêtres et issues, sans utiliser les issues futures pour choisir les seuils.
Séparer les résultats par branche, tranche de `p`, tranche de `p - q`, jour et
régime de volatilité.

Mesurer :

1. couverture : fenêtres éligibles, ordres soumis, remplis et abstentions ;
2. taux de remplissage et délai jusqu'au premier et au dernier fill ;
3. coût, VWAP, part du budget exécutée, frais et slippage ;
4. justesse Oracle parmi toutes les fenêtres, puis parmi les seules parts
   exécutées ;
5. P/L net et ROI net, avec intervalle d'incertitude et résultats quotidiens ;
6. nombre d'ordres dont le plafond, le budget ou la fenêtre ont été dépassés
   (cible : zéro).

Procéder d'abord en dry-run/rejeu avec carnet historique si disponible, puis
en observation live sans ordre, et enfin avec une mise minimale limitée. Les
seuils `0,90` et `0,02` ne sont pas considérés validés tant qu'ils n'ont pas
été évalués hors échantillon sur une période plus longue que les observations
live actuelles.

## Lecture des données live disponibles

Dans l'audit exploratoire précédent, les ordres MARKET étaient plus souvent
remplis que les LIMIT, mais leur rentabilité variait fortement avec l'écart
entre la valeur Oracle et l'ask. Les groupes sont petits et issus de quelques
jours : ils motivent un plafond et une validation hors échantillon, mais ne
permettent pas de choisir de façon fiable une marge optimale ni de garantir un
ROI futur.

En particulier, les observations historiques de fills ne fournissent pas
nécessairement la profondeur complète disponible au moment de chaque décision.
Un backtest qui suppose que tout le volume est exécutable au meilleur ask
surestime donc potentiellement la performance.
