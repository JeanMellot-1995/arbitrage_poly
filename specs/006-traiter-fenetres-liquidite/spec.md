# Spécification de fonctionnalité : Traiter davantage de fenêtres selon la liquidité

**Feature Branch**: `006-traiter-fenetres-liquidite`
**Created**: 2026-10-01
**Status**: Proposition
**Input**: Observation d'une journée en production : de nombreuses fenêtres de 5 minutes ne sont pas traitées lorsque les offres disparaissent sur des marchés très déterminés, où les prix s'éloignent fortement de la cible. Pour ces mêmes fenêtres, les ordres à cours limité sont rarement atteints. Priorité confirmée : traiter davantage de fenêtres avec des ordres adaptés à la liquidité.

## Scénarios utilisateur et tests

### User Story 1 - Traiter davantage de fenêtres avec un ordre adapté à la liquidité (Priorité : P1)

En tant qu'opérateur, je veux que chaque fenêtre de 5 minutes soit évaluée en
tenant compte de la liquidité réellement disponible, afin que davantage de
fenêtres puissent donner lieu à un ordre valide au lieu d'être écartées parce
que les offres ont disparu ou que leurs prix sont loin de la cible.

**Pourquoi cette priorité** : l'observation en production montre que le
comportement actuel laisse de nombreuses fenêtres sans ordre et que les ordres
à cours limité associés sont rarement atteints. L'objectif prioritaire est
d'augmenter la couverture par des ordres adaptés à la liquidité, sans
présumer qu'un ordre sera exécuté.

**Test indépendant** : comparer, sur les mêmes fenêtres de 5 minutes, le
nombre et la proportion de fenêtres donnant lieu à un ordre valide avec le
comportement de référence. Inclure des cas où les offres sont absentes ou
éloignées de la cible et où de la liquidité pertinente reste observable.

**Scénarios d'acceptation** :

1. **Étant donné** une fenêtre où les offres sont absentes ou éloignées de la
   cible mais où de la liquidité exploitable est observable, **quand** la
   fenêtre est évaluée, **alors** le système détermine si un ordre valide
   adapté à cette liquidité peut être passé, au lieu de rejeter
   automatiquement la fenêtre pour ce seul motif.
2. **Étant donné** une fenêtre où un ordre adapté à la liquidité peut être
   passé dans les limites existantes, **quand** l'évaluation de la fenêtre
   s'achève, **alors** un ordre valide est soumis et la fenêtre est comptée
   comme traitée, que cet ordre soit exécuté ou non.
3. **Étant donné** une fenêtre sans liquidité exploitable ou pour laquelle
   aucun ordre ne respecte les limites existantes, **quand** la fenêtre est
   évaluée, **alors** aucun ordre non valide n'est soumis et le motif de
   l'absence d'ordre est identifiable.

### User Story 2 - Comprendre la couverture et les résultats des ordres (Priorité : P2)

En tant qu'opérateur, je veux distinguer les fenêtres évaluées, les ordres
soumis et les ordres exécutés, afin de mesurer si l'adaptation à la liquidité
améliore le traitement des fenêtres sans confondre soumission et exécution.

**Pourquoi cette priorité** : les ordres à cours limité étant rarement
atteints dans les fenêtres observées, le nombre d'exécutions ne suffit pas à
mesurer si davantage de fenêtres sont correctement traitées.

**Test indépendant** : fournir un ensemble de fenêtres comportant des ordres
soumis, exécutés et non exécutés, ainsi que des fenêtres sans ordre, puis
vérifier que chaque catégorie et chaque motif d'absence d'ordre sont
comptabilisés séparément.

**Scénarios d'acceptation** :

1. **Étant donné** un ensemble de fenêtres contenant des ordres exécutés et
   non exécutés, **quand** le bilan est consulté, **alors** le nombre de
   fenêtres évaluées, d'ordres soumis et d'ordres exécutés est rapporté
   séparément.
2. **Étant donné** une fenêtre évaluée sans ordre soumis, **quand** le bilan
   est consulté, **alors** cette fenêtre et son motif d'absence d'ordre
   figurent dans le décompte.
3. **Étant donné** un ensemble de fenêtres identique évalué avec le
   comportement de référence et le comportement proposé, **quand** leur
   couverture est comparée, **alors** les mêmes fenêtres et la même définition
   d'une fenêtre traitée sont utilisées.

### Cas limites

- Les offres peuvent être absentes au moment de l'évaluation; leur absence ne
  doit pas être confondue avec une fenêtre non évaluée.
- La liquidité peut être insuffisante ou changer pendant l'évaluation; le
  système ne doit pas présenter un ordre impossible ou hors des limites
  existantes comme un ordre valide.
- Un ordre soumis peut ne jamais être exécuté; cela ne retire pas la fenêtre
  du décompte des fenêtres traitées.
- Une même fenêtre ne doit pas être comptée plusieurs fois dans la couverture
  de la période comparée.
- Si les informations de liquidité nécessaires à la décision sont
  indisponibles ou invalides, aucun ordre adapté à la liquidité ne peut être
  supposé; l'absence d'ordre doit être attribuable à cette indisponibilité.

## Exigences

### Exigences fonctionnelles

- **FR-001** : Le système MUST évaluer les fenêtres de 5 minutes candidates
  au regard de la liquidité observable, y compris lorsque les offres sont
  absentes ou éloignées de la cible.
- **FR-002** : Le système MUST permettre de soumettre un ordre valide adapté
  à la liquidité observable lorsque les conditions et limites existantes le
  permettent, sans écarter la fenêtre uniquement parce que le prix d'une
  offre est éloigné de la cible.
- **FR-003** : Le système MUST refuser de soumettre un ordre invalide ou
  incompatible avec les limites existantes lorsqu'aucun ordre adapté ne peut
  être établi à partir des informations disponibles.
- **FR-004** : Le système MUST comptabiliser séparément les fenêtres
  évaluées, les fenêtres donnant lieu à un ordre valide, les ordres soumis,
  les ordres exécutés et les fenêtres sans ordre.
- **FR-005** : Le système MUST fournir un motif identifiable pour chaque
  fenêtre évaluée qui ne donne lieu à aucun ordre.
- **FR-006** : Toute comparaison de couverture MUST utiliser le même
  ensemble de fenêtres candidates et la même définition d'une fenêtre
  traitée pour le comportement de référence et le comportement évalué.

### Entités principales

- **Fenêtre de 5 minutes** : période candidate au traitement, avec son état
  d'évaluation et, le cas échéant, son ordre associé.
- **Liquidité observable** : information disponible sur les offres et la
  liquidité du marché au moment où une fenêtre est évaluée.
- **Ordre** : intention valide associée à une fenêtre, dont la soumission et
  l'exécution sont des états distincts.
- **Motif d'absence d'ordre** : raison attribuée à une fenêtre évaluée qui
  n'a pas donné lieu à un ordre valide.

## Critères de succès

### Résultats mesurables

- **SC-001** : Sur un même ensemble de fenêtres candidates, la proportion de
  fenêtres donnant lieu à un ordre valide est supérieure à celle du
  comportement de référence; le nombre de fenêtres candidates et les deux
  proportions sont rapportés.
- **SC-002** : Toutes les fenêtres candidates de la comparaison ont un état
  final identifiable (ordre valide soumis ou motif explicite d'absence
  d'ordre).
- **SC-003** : Le bilan distingue les ordres soumis des ordres exécutés, de
  sorte que le taux de couverture par des ordres puisse être mesuré sans
  dépendre de leur exécution.

## Hypothèses et questions ouvertes

- Les limites existantes applicables aux ordres restent en vigueur; cette
  fonctionnalité ne définit pas de nouvelle limite de risque.
- « Traiter une fenêtre » signifie l'évaluer et établir son issue de
  traitement; pour la mesure principale de couverture, une fenêtre compte
  comme traitée avec succès lorsqu'elle donne lieu à un ordre valide soumis,
  même si celui-ci n'est pas exécuté.
- Les informations de marché disponibles au moment de la décision servent à
  juger la liquidité; aucune méthode précise d'ajustement du prix ou de la
  quantité, ni aucun seuil de liquidité, n'est imposé par cette spécification.
  Ces choix restent à définir lors de la planification à partir des
  contraintes existantes.
- Le taux de référence est mesuré sur le même ensemble de fenêtres que le
  comportement évalué. Cette spécification ne fixe pas de durée d'observation
  ni de seuil d'amélioration au-delà d'une hausse vérifiable de la couverture.
