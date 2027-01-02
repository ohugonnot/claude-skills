---
name: ticket
description: >-
  Use when the user hands over a ticket (issue, bug, feature request, review finding) or an open MR
  to fix the same way, to take from description to a reviewed, tested MR/PR, in phrasings such as
  "fais le ticket", "take this ticket", "plan fable execution sonnet /senior-review opus", "crée le
  ticket et fais un plan", "en TDD avec test e2e au plus proche du réel", "maquette dans le ticket
  pour validation", "/senior-review en boucle et commit push si tout est ok", "comme d'hab", or just
  a ticket number, link or !MR plus "vas-y" / "go". Use it whenever a ticket has to be delivered end
  to end, even if the word "ticket" is never used as a skill name. NOT for the heavy autonomous loop
  (use feature-loop), nor for only creating the issue/branch/MR shell (use issue-mr), nor for closing
  already-written work (use branch-wrap-up), nor for a review alone (use senior-review).
argument-hint: "<numéro ou lien du ticket | !MR | description> [--trivial]"
---

# Ticket : de la description à la MR prouvée

**skill_version : 1.9.0** (historique : `CHANGELOG.md`).

Un ticket est fini quand sa preuve se vérifie **du dehors** : un test vu rouge puis vert, une capture lue, un tour de revue qui ne corrige plus ni bloquant ni important. Jamais quand « ça a l'air de marcher ». Ce skill est léger exprès : il enchaîne des outils qui existent (`/issue-mr`, `/senior-review --loop`, `/branch-wrap-up`, `/relu`, chacun si disponible) et ne fait lui-même que l'orchestration et les vérifications.

**Garde-fous, à tenir même après compaction du contexte** (les poser aussi en tâches dans la liste de tâches de la session, s'il y en a une, chemin absolu du skill substitué, en attente jusqu'à la livraison et reportées à chaque réécriture de la liste : un skill ancien peut sortir du contexte compacté) :
- Avant tout commit : `python3 <dossier de ce skill>/scripts/verdict.py` sur les faits définis dans `reference/verdict.md` (§ 4). Commit, push et sortie du draft suivent sa sortie, jamais au-delà de ce que la phrase de lancement accorde (§ 1).
- `pas prêt` : rien n'est commité ni proposé au commit. Jamais de merge, jamais de push chaîné au commit, jamais une MR remise en draft sans le demander.
- La gate du § 3.8 se relance après le dernier correctif, boucle de revue comprise : celle de `senior-review` n'en tient pas lieu.
- Le rapport final recopie les « Décisions non spécifiées » et « À savoir » de la revue (§ 4) : l'utilisateur ne lit que lui.
- Lisible : c'est `readable.py check` de `senior-review` qui dit si le diff se lit, pas une relecture (§ 3.8). Un `BLOQUE` se corrige par la conception ou se déroge avec sa raison ; le rapport recopie chaque dérogation.

Le ticket : $ARGUMENTS

## 1. Lire la phrase de lancement

La phrase de lancement fixe les rôles. La lire mot à mot avant d'agir.

| La demande dit | Ce que ça déclenche |
|---|---|
| « plan fable », « plan en opus » | agent `Plan` avec ce `model`, lecture seule. **Sauf si un plan existe déjà**, dans le ticket ou dans un fichier désigné : il se relit contre le code (§ 3.5), il ne se refait pas. |
| « exécution sonnet » / « en opus » | `model` de l'agent exécutant. |
| « /senior-review opus en boucle » | `/senior-review --loop`, relecteurs sur ce modèle aux tours 1 et 2 (dès le tour 3 : un seul Opus). |
| « met le plan dans le ticket » | le plan va dans la description du ticket. |
| « crée le ticket », « ticket MR » | `/issue-mr` d'abord (ticket + branche + MR en draft). |
| « maquette », écran neuf ou dont la disposition change (pas un libellé ni un champ ajouté) | étape § 3.4, maquette validée avant le plan et le code. |
| `!N`, « corrige la MR » | la branche de la MR est la cible (`glab mr checkout N`, `gh pr checkout N`). Ses retours non résolus se lisent en entier, commandes dans `reference/git-cas-rares.md`, et se traitent comme le ticket. Pas de nouvelle MR. |
| plusieurs tickets ou lots | un à la fois, chacun sur sa branche. Relever `git status --porcelain` avant le premier ; le suivant ne commence que sur un arbre revenu à ce relevé ; sinon, précédent commité ou non, montrer l'écart à l'utilisateur et lui demander ce qu'il en fait. Un lot qui dépend du précédent non mergé part de la branche du précédent, commitée et poussée (push non accordé : le demander d'abord), et sa MR cible cette branche (MR empilée) ; sinon de la base à jour (§ 3.1). Un plan commun se passe avec la section du ticket à appliquer. Une phrase qui nomme ou désigne plusieurs tickets ou lots accorde son autorisation à chacun ; une autorisation donnée pour un seul ne passe pas au suivant. Un rapport par ticket. |
| « commit push si tout est ok », « … quand tout est vert » | autorisation **conditionnelle** (`launch.commit`, § 4), limitée aux tickets que la phrase désigne : elle ne vaut que pour le verdict `prêt`. Toute condition exprimée (« si », « quand », « une fois », « dès que ») la rend conditionnelle. |
| « commit », « commit push », sans condition exprimée | autorisation **sans condition** : elle vaut aussi pour `prêt sous réserve`, jamais pour `pas prêt`. Le push n'est accordé que s'il est nommé. |
| condition qui ne porte que sur le push (« commit, et push si tout est ok »), ou phrase douteuse | la lecture étroite : commit **conditionnel**, push non accordé (il se demande après le commit). |
| « comme d'hab », « fais au mieux », « avance sans moi » | tout enchaîner sans attendre de validation, sauf celle de la maquette (§ 3.4) ; les gestes humains (§ 3.3), le surcoût de revue et le go de commit restent demandés. La cadence reste un écran, un test à la fois (§ 3.7). Ce n'est **pas** une autorisation de commit. |

Rien de précisé : plan sur le modèle le plus capable disponible, exécution sur le modèle standard (Sonnet), revue en boucle au tier standard sur le modèle standard, commit **proposé**, pas exécuté. Une revue plus chère que ce qui est demandé (modèle supérieur, tier deep, plus de 5 relecteurs) : annoncer le coût estimé et demander, même si la phrase dit « en boucle ». Un modèle demandé mais indisponible : le dire en une ligne et prendre le suivant.

## 2. Trivial ou pas

**Trivial** = correctif localisé, sans changement de contrat ni de disposition d'écran (libellé, garde d'une ligne, typo de config). Alors :
- pas d'agent `Plan`, pas d'exécutant : la session principale corrige elle-même, avec les critères « Readable from the first draft » de `../../agents/tdd-executor.md` ;
- test rouge seulement si c'est un bug reproductible ;
- pas d'e2e, sauf si un défaut que seul le navigateur voit est en jeu (champ affiché, unité, devise, rendu) : le nommer, sinon le dire superflu ;
- du § 3.8 sont dus le diff relu, `readable.py check` et la gate relancée, plus la mutation inverse pour un bug reproductible ; le live passe toujours `non applicable`, raison écrite ;
- une revue rapide (`/senior-review --quick`), qui tient lieu du § 3.9 : un bloquant ou un important s'y corrige, la gate se relance, puis une seconde revue rapide relit le correctif ; si elle en trouve encore un, le corriger, relancer la gate et remonter à l'utilisateur, qui choisit une revue rapide de plus sur ce correctif (sans bloquant ni important, et rien n'est modifié après elle, la boucle est close ; sinon même issue : corriger, relancer la gate, remonter) ou le déroulé complet ; puis § 4 et § 5.

Tout le reste suit le déroulé complet. Dans le doute, annoncer le choix en une ligne et continuer.

## 3. Déroulé complet

### 3.1 Lire le ticket ET le code qu'il touche
- Lire le ticket **avec ses commentaires** (`glab issue view N --comments`, `gh issue view N --comments`) : les décisions prises après coup y sont. Une consigne orale qui contredit le ticket : réécrire le ticket et la description de MR avant de coder. Toute réécriture du ticket suit les règles et la boucle de relecture notée de `issue-mr` (Étape 2b), pourquoi en tête.
- Lire le code sur la **base à jour** (`git fetch`, comparer à `origin/<branche par défaut>`, jamais une branche locale périmée). Pas encore de branche : la créer depuis cette base, nommée selon la convention du dépôt (`git branch -r`) ; la MR s'ouvre en draft au premier push.
- Une version concurrente poussée sur la branche du ticket pendant le travail : la comparer à la nôtre avant d'aller plus loin, partir du sommet poussé et porter nos ajouts par-dessus (un commit de plus, jamais une réécriture), garder ses fichiers intacts sauf ce qu'on améliore vraiment.
- Un ticket décrit une intention datée : chercher si une partie est déjà faite ailleurs (`grep` du symbole, `git log -S`). Une mesure qui invalide un point du ticket : ne pas le coder, écrire pourquoi dans la MR.
- Avant de créer une surface (route, table, colonne, type), prouver par une commande qu'elle n'existe pas, côté producteur et côté consommateur. Avant de changer un comportement, lire le nom des tests qui le couvrent : un comportement nommé est un comportement décidé.
- Bug ou perf : **reproduire et mesurer avant** de proposer un correctif.
- Lire la mémoire projet sur la zone touchée (gotchas, métriques d'appareil réel, harnais e2e).

**Fini quand** : le périmètre réel est écrit en 3 lignes, avec ce que le code fait déjà.

### 3.2 Hypothèses et critère de succès
Énoncer les hypothèses et transformer le ticket en **cible testable** : quel test rougit aujourd'hui, quelle capture doit montrer quoi. Une décision qui touche le produit se pose en conséquence concrète pour l'utilisateur final, avec un défaut recommandé et le coût d'y revenir.

### 3.3 Préparer le réel
Le test au plus proche du réel demande presque toujours un geste humain. Les lister **une fois, au cadrage**, chacun avec sa marche exacte, au lieu de les découvrir un par un en cours de route :
- fichier de secrets à poser : une commande `! cp <source> <destination>` que l'utilisateur tape (chemins pris dans le skill de lancement ou la mémoire du projet). La session ne tente pas la copie et ne lit jamais le fichier. Avant de la proposer, trouver la racine du dépôt qui reçoit le fichier (`git -C <dossier existant de la destination> rev-parse --show-toplevel` ; 128 « not a git repository » : hors de tout dépôt, sans risque), puis `git -C <cette racine> check-ignore -q <destination relative à cette racine>` (sortie 0 : ignorée ; 1 : non ignorée, ou déjà suivie si `git -C <racine> ls-files --error-unmatch <destination>` sort 0, et alors seule une autre destination convient) : une destination non ignorée finirait dans le `git status`, donc chez les relecteurs et dans un commit ; proposer alors une destination ignorée ou la ligne `.gitignore` ;
- connexion humaine dans un navigateur piloté en mode debug, VPN ou SSO, données de départ ;
- lancer l'application par le skill de lancement local du projet (celui dont la description parle de lancer l'application en local) s'il existe, sinon `/run`, toujours sur une base de travail locale ou copiée, jamais une base partagée ;
- un e2e qui exige un login humain rejoue un `storage-state` enregistré après la connexion humaine, gardé hors du dépôt, ou le mécanisme d'authentification du harnais ;
- ne jamais fabriquer une session en base ni signer un cookie à la place de l'humain : un refus du contrôle de permissions sur ce geste est un « non », pas un obstacle à contourner ;
- ce qui ne pourra pas être exercé s'écrit tout de suite « non exercé » avec sa raison, c'est-à-dire le statut `non fait` du § 4.

Chaque marche se donne en commandes dans la syntaxe du shell de l'utilisateur. Un geste découvert plus tard se demande aussitôt, sous la même forme. En autonomie, garder les questions pour ce qui change le livrable ; les arbitrages techniques secondaires s'annoncent, ils ne se soumettent pas. Un geste humain attendu ne bloque pas le reste : avancer sur ce qui n'en dépend pas, et reprendre le live quand il est fait.

### 3.4 Maquette (seulement si le § 1 la déclenche)
Suivre `reference/maquette.md`. Elle se fait après le § 3.3 (capturer l'écran actuel demande le réel) et avant le plan : le ticket réécrit après validation est ce qui nourrit le § 3.5. Rien n'est codé avant la validation, même en autonomie. Sans ticket ni MR où la poster, créer le ticket par `/issue-mr` d'abord.

### 3.5 Plan (agent fort)
- `Agent` type `Plan`, sur le modèle choisi au § 1, brief : ticket, périmètre de 3.1, critère de 3.2, contraintes du dépôt (CLAUDE.md). Demander : étapes, fichiers, tests rouges à écrire d'abord, cas limites, ce qui n'est **pas** dans le périmètre.
- L'agent est en lecture seule : la session principale écrit son plan dans un fichier hors du dépôt (répertoire temporaire de la session), pour qu'il n'entre ni dans le commit ni dans la cible de revue. C'est ce chemin qu'on passe à l'exécutant. Si la demande le prévoit, le recopier dans la description du ticket.
- La session principale ne refait pas le plan : elle le relit contre le code de 3.1 et corrige ce qui contredit un fait mesuré.

### 3.6 Scénario rouge, au plus près du réel
Ce paragraphe fixe le scénario et son niveau ; l'exécutant (§ 3.7) écrit le test et produit le rouge, la session principale lit sa sortie (sur un ticket trivial, elle fait les deux).
- Choisir le niveau le plus haut qui attrape le défaut : unitaire < intégration sur vraie base < e2e contre le serveur réellement démarré.
- **E2E rejouable** : un scénario qui touche un écran devient un test **dans le harnais e2e du projet** (spec ou module existant, lancé par sa commande habituelle), committé sur la branche du ticket. Une sonde jetable aide à explorer ; elle ne sert jamais de preuve et ne se commit pas.
- **Captures et sonde navigateur** : lire `reference/captures.md` avant la première capture (tailles, profil d'appareil, WebKit, rapport chiffré, ce qu'un script improvisé rate, fuseau horaire). Dans le harnais, une capture qui ne peut pas être produite fait échouer le test ; un écran que le harnais ne peut pas atteindre s'écrit « non exercé », jamais un test vert sans capture.
- Un champ lu avec repli : couvrir les deux branches par des données fabriquées, pas par celles que le dépôt contient par hasard.
- Un import de fichier rempli par un humain se prouve aussi sur un fichier sorti du vrai outil (tableur, export), demandé à l'utilisateur, et ce fichier devient une fixture : un tableur écrit ce qu'il affiche (date à la place d'un montant, `#####`), ce qu'aucune fixture écrite à la main n'invente.
- Le test **rougit pour la bonne raison** avant toute ligne de code, sortie gardée.

**Fini quand** : la sortie rouge est conservée et son message nomme le défaut visé.

### 3.7 Exécution déléguée (agent standard)
Un `Agent` `subagent_type: tdd-executor` (`ticket:tdd-executor` plugin installé), `model: sonnet` ou le modèle demandé. Il porte l'ordre TDD, les doubles fidèles, les tests de délai, la mutation, les interdits et le format du rapport. Absent des types : `general-purpose` avec `../../agents/tdd-executor.md` (relatif à ce fichier, à la racine du plugin) en tête du brief. Le brief n'hérite de rien, il contient seulement :
- le chemin du plan, le scénario de 3.6, les fichiers autorisés, les commandes de test et de gate du dépôt ;
- quand le scénario touche un écran : le chemin absolu de `reference/captures.md`, à lire avant le premier test, et celui du `storage-state` du § 3.3 ;
- le chemin absolu de `readable.py` (§ 3.8) : l'exécutant porte les critères de lisibilité, les applique dès la première écriture et lance le script avant de rendre ;
- pas d'interface ni de paramètre ajouté pour les seuls tests ;
- les pistes données sont des amorces, le rendement attendu est dans ce qui n'est pas listé.

Écran par écran : un écran, son test et sa capture avant le suivant. Les correctifs suivants repartent au **même** exécutant (`SendMessage`), il garde son contexte. Jamais deux agents qui modifient le même module en parallèle.

### 3.8 Vérifier soi-même, jamais sur parole
- `git diff --stat`, puis lecture ciblée du diff. Supprimer les sondes jetables restées dans l'arbre, puis `git diff <base> | grep -nE '^\+.*(fmt\.Print|log\.Print.*DEBUG|console\.log|t\.Skip|nolint)'` : chaque occurrence se justifie ou sort.
- Un `replace_all` sur un texte répété (commentaire, libellé) se borne au contexte voulu : relire le diff de chaque occurrence touchée, une phrase identique ailleurs n'a pas forcément la même vérité.
- **Lisible** : `python3 <dossier du skill senior-review>/scripts/readable.py check` (avec `--base <ref>` si le ticket a déjà des commits), une à deux secondes, relancé après chaque correctif. Sa dernière ligne fait foi. Un `BLOQUE` se corrige en changeant la conception : dire l'appel en une phrase, puis changer le code jusqu'à ce qu'il la dise ; recouper la ligne ne corrige rien. Si un humain lit ce code sans effort, déroger : `readable.py waive <id> --reason "…"`, la dérogation tombe dès que ce code change. `rien à mesurer` ou `non mesuré` ne valent pas `ok` : donner la cible, ou juger à la lecture un langage que le script ne lit pas. Les `SIGNALE` se regardent, sans obligation ; `RESTE` dit qu'une fonction retouchée dépasse encore un seuil ; ticket de simplification : ajouter `--bilan` ; les tests ne bloquent jamais, et un test existant ne se réécrit pas pour ça. Un linter du projet qui fixe ces seuils gagne (`readable.py limits`). Détail dans `reference/readable.md` du skill `senior-review`. Script absent : relire le diff avec les critères de `../../agents/tdd-executor.md` et déclarer `"readability": "non fait"` au § 4.
- Relancer **soi-même** la gate du dépôt une fois, en fin de lot : build, lint, tests des paquets touchés, suite large, en lisant le nombre de tests exercés (jamais de `head`). Des tests anciens peuvent encoder le bug : les inverser sur le nouveau contrat, jamais les neutraliser.
- **Mutation inverse** : rejouer celle de l'exécutant, elle rougit sur une assertion, pas à la compilation. Fichier copié hors du dépôt, restauré par `cp` et vérifié par `diff -q`, jamais `git checkout -- <fichier>` sur un fichier non commité.
- **Live** : relancer l'application sur le code à jour (un serveur qui garde l'ancien binaire valide du vieux code), aligner le schéma de la base de travail, dérouler le chemin préparé au § 3.3, lire réponse et logs.
- **Lire chaque capture une fois**, comme l'utilisateur final : chiffre incohérent, accent cassé, état intermédiaire, bouton qui déborde. Tout écart devient un test rouge avant correctif.
- Un défaut trouvé sur un écran : auditer son écran jumeau (même flux, autre variante) avec ce défaut comme piste.
- Si le plugin `frontend-design` est installé, l'utiliser pour juger le rendu quand le ticket change un écran.

**Fini quand** : `lisible: ok` (`non fait` si le script est absent), gate verte relancée par la session principale, mutation inverse rouge, e2e verts, captures lues.

### 3.9 Boucle de revue
- `/senior-review --loop`, relecteurs sur le modèle fixé au § 1 (le dire dans les arguments) pour les tours 1 et 2 ; dès le tour 3, un seul relecteur Opus, imposé par le hook de `senior-review`. Cible = le working tree non commité. Son contrat d'arrêt (fichier `loop.md` du skill `senior-review`) fait foi ; l'essentiel : arrêt au premier tour qui ne corrige ni bloquant ni important, ses nits corrigés en un lot vérifié par la gate et une relecture directe ; pas de tour suivant avec un important ouvert, c'est-à-dire ni corrigé, ni tranché par l'utilisateur, ni routé ; un bloquant qui survit à deux tours, ou deux tours qui se renvoient le même arbitrage, remonte à l'utilisateur ; au 5e tour de la branche dans la session, boucle ou pas, s'arrêter et remonter l'état, les agents lancés et ce qui ne converge pas. Sans `senior-review` : appliquer cet essentiel, avec un relecteur frais en lecture seule par tour (agent `Explore` ou équivalent), qui rend aussi ces deux listes (§ 4) ; un relecteur muet s'y relance une fois, neuf, et un tour encore muet arrête la boucle sans la clore : son delta n'a pas été relu, le verdict est `pas prêt` et l'utilisateur décide de la suite.
- Exception propre à ce skill : un tour dont le delta est fait uniquement de fichiers de test, sans assertion retirée ni affaiblie, sans fixture ni snapshot régénéré, sans test sauté ni délai allongé, et sans bloquant ouvert, clôt la boucle si une mutation rejouée par la session principale prouve que ces tests attrapent le défaut. Ce tour se journalise `request-changes` : `senior-review` refuse un `approve` de boucle avec des correctifs, et la clôture est portée par le rapport.
- Audit de sécurité : la passe sur un autre modèle (passe finale de `senior-review`) part avant le tour 1, pas en fin de boucle. Sur un audit, c'est elle qui trouve les défauts de fond ; lancée en dernier, elle rouvre une boucle que des tours sur un seul modèle croyaient close.
- Le brief des relecteurs leur interdit de modifier les sources ; après chaque tour, comparer `git diff --stat` à l'état laissé.
- Chaque tour s'annonce en une ligne : ce qu'il relit (delta, fichiers), ses relecteurs, sa sévérité la plus haute (bloquant, important, mineur, rien). Avec `senior-review`, un relecteur muet ou partiel se relance comme il le dit, et lui seul décide ce qui reste « non couvert » ; un tour se clôt une fois ses relances rendues ou déclarées non couvertes.
- Un bloquant ou un important : correctif par l'exécutant, puis tour suivant sur le delta. Un finding qui change la conception repasse par un plan court.
- Branche empilée : avant chaque tour, `git fetch` de la base et vérifier qu'elle n'a pas avancé ; si oui, l'intégrer d'abord (merge, gate relancée), sinon le tour relit un état qui ne partira pas.
- Livrable avec un mode d'emploi (runbook, script, README) : un dernier tour aveugle « je suis un autre dev, sur ma machine, je suis le mode d'emploi », sur un autre modèle que l'auteur.
- Les findings des relecteurs se vérifient dans le code avant d'être appliqués ou relayés.

**Fini quand** : le dernier tour n'a rien changé (ou relève de l'exception ci-dessus), la gate du § 3.8 est relancée après le dernier correctif, et le rapport dit le nombre de tours.

## 4. Les preuves annoncées

Le rapport commence par une ligne **Verdict** : `prêt`, `prêt sous réserve` ou `pas prêt` ; le nombre de tours de revue et le modèle des relecteurs ; le parcours réel déroulé ou non (oui, partiel, non, avec la raison) ; le coût (agents lancés, somme des `subagent_tokens` qu'ils ont rendus). Tours et modèle se mesurent par `log_run.py` de `senior-review`, recette dans `reference/verdict.md`.

Le verdict se déduit, il ne se choisit pas : `python3 <dossier de ce skill>/scripts/verdict.py`, faits en JSON sur l'entrée standard, définis dans `reference/verdict.md`. Sa sortie fait foi pour le verdict et pour ce qu'il permet au § 5 ; sans Python, appliquer à la main ses fonctions `deduce_verdict`, `commit_action`, `push_action` et `draft_action`. Joindre au rapport la ligne `reasons` de la sortie. Le verdict n'élargit jamais l'autorisation donnée par la phrase de lancement.

Puis distinguer en une ligne chacun :
- **le code est juste** : quels tests, rouges puis verts, et la mutation inverse ;
- **l'effet est visible** pour l'utilisateur final, et sous quelle condition ;
- **le décor** : ce que le parcours a réellement déroulé, ce qui était fabriqué (état de départ en base, réponse d'API simulée) et ce qui reste non exercé, avec la raison.

Chaque preuve porte un statut parmi `vérifié` / `échoué` / `non fait` / `non applicable`, suivi de la commande ou de la raison ; « non fait » est une réponse valide, jamais un blanc.

Recopier les « Décisions non spécifiées » et « À savoir » des rapports de `senior-review`, tous tours confondus, celles encore vraies du code. Recopier aussi la ligne `lisible:` du dernier `readable.py check` chaque ligne `RESTE`, la ligne `BILAN` d'un ticket de simplification, et chaque ligne `DEROGE` avec sa raison : une dérogation que l'utilisateur ne voit pas n'en est pas une.

« Testé » sans ces trois lignes est une affirmation non prouvée. Une tâche de fond s'annonce au passé, après l'appel.

## 5. Livraison

- **Commit** : selon le champ `commit` de `verdict.py` (§ 4). `faire` : commit sans second go. `s'arrêter` (tout verdict `pas prêt`) : ne rien committer ni proposer de commit, exposer les raisons et demander la suite. `demander` : `/branch-wrap-up --no-review` (si disponible) propose le bloc commit. Message dans le style du dépôt (`git log --oneline -20`), en respectant les règles de l'utilisateur sur l'attribution (CLAUDE.md). L'autorisation couvre les tickets que la phrase de lancement désigne (§ 1), pas un ticket ajouté ensuite. Vérifier la branche courante (`git rev-parse --abbrev-ref HEAD`) juste avant, et lire la MR d'une branche existante avant d'y ajouter un travail sans rapport. Commit non autorisé, donc à valider par l'utilisateur : présenter le diff hunk par hunk (changement, motif, preuve), pas par thème.
- **Demande de go** : une phrase qui se lit seule (branche, fichiers, message de commit), sans renvoi à un autre ticket ni sigle non expliqué. Une commande git refusée par le contrôle de permissions malgré l'autorisation de lancement ne se relance pas : demander, dans cette même forme, un seul go qui couvre add, commit et push. Toute autre action refusée (commande système, accès à un environnement) se remet à l'utilisateur en une commande `! …` prête à coller.
- **Push** : selon le champ `push` de `verdict.py` : `faire` ; `demander` ; `non` quand rien n'est commité, et le push se redemande avec le go de commit ; jamais chaîné au commit dans la même commande ; vérifier la branche courante avant, et que sa MR n'est pas déjà mergée (un push après un merge en squash ressuscite la branche). Après : `git ls-remote origin <branche>`.
- **MR/PR** : selon le champ `draft` de `verdict.py` : `sortir` du draft après le push, `proposer` la sortie à l'utilisateur, `garder` = ne pas changer l'état de la MR (une MR empilée garde son draft tant que sa base n'est pas mergée ; une MR déjà sortie du draft n'y retourne pas sans le demander). Jamais de merge.
- **Description de MR** : sections « Livré » et « Tests » ; captures jointes quand un écran change (sur GitHub, comme pour la maquette : fichiers hors dépôt, glissés par l'utilisateur) ; un diagramme quand un modèle ou un flux change et que le diff seul ne le montre pas : table ou relation ajoutée (diagramme entité-relation des tables touchées et de leurs voisines, plus un exemple de lignes si la sémantique d'une colonne compte, comme une période ou un statut), flux entre services ou machine à états (diagramme de séquence ou d'états). En Mermaid dans la description, que GitLab et GitHub dessinent, tiré du code et non du ticket, chaque changement marqué 🟢 ajouté, 🟠 modifié (avant → après) ou 🔴 supprimé, légende au-dessus : lire `reference/diagramme.md` avant de le dessiner ; une MR empilée qui change le même modèle porte sa propre version ; constats hors périmètre dans « Suites connues (pas dans cette MR) », impact mesuré, plutôt qu'un ticket par constat. Un ajustement adjacent né de la recette va dans la même MR.
- **Article de relecture** : si le skill `relu` est disponible et que le ticket n'est pas trivial, le lancer après le dernier push et donner son lien. Sans push, le proposer.
- **Scinder une MR** : `reference/git-cas-rares.md`.

## 6. Rétrospective (proposer, l'utilisateur valide)

En tout dernier, après la livraison.

Source : **les corrections de l'utilisateur pendant ce ticket** (« tu as testé ? », « tu es sûr ? », « pourquoi tu t'es arrêté ? ») et les pièges rencontrés. Chaque correction révèle une règle qui manquait.
- Au plus 3 lignes, chacune avec sa destination : CLAUDE.md du projet, mémoire `feedback`/`project`, un skill du projet (lancement local, harnais e2e), ou ce skill.
- Filtre : non déductible du code, se reproduira, absent de la mémoire (`grep` avant de proposer). Le mécanisme, pas l'état daté de la MR.
- Une ligne destinée à ce skill reste générique : aucun nom de client, de produit, de service ni de chiffre interne, car le skill peut vivre dans un dépôt public. Ce qui ne se généralise pas va en mémoire ou dans le skill du projet.
- Écrire seulement après son accord. Une écriture refusée sur un fichier de skill ou de config : donner la ligne à coller, ne pas contourner. Rien à retenir : le dire en une ligne.

## 7. Checklist de fin de ticket

Un item `non applicable` (§ 4) se coche avec sa raison.

- [ ] Périmètre réel mesuré dans le code, pas recopié du ticket
- [ ] Gestes humains du réel demandés au cadrage, pas en cours de route
- [ ] Maquette validée avant le code quand un écran naît ou change de forme
- [ ] Test vu rouge avant le code, vert après, mutation inverse rouge sur une assertion, fichier restauré par `cp`
- [ ] Scénario d'écran dans le harnais e2e du projet, captures aux trois tailles lues une fois
- [ ] `readable.py check` relancé après le dernier correctif : `lisible: ok`, chaque dérogation recopiée au rapport avec sa raison
- [ ] Gate du dépôt relancée par la session principale, nombre de tests exercés lu ; application relancée sur le code à jour
- [ ] Boucle de revue : dernier tour sans correctif de bloquant ni d'important, ses nits en un lot (ou delta de tests seuls prouvé par mutation)
- [ ] Rapport : ligne Verdict (tours, modèle, parcours réel, coût), code juste, effet visible, décor et non-exercé, décisions non spécifiées et « À savoir » de la revue
- [ ] Verdict, commit, push et draft tirés de la sortie de `verdict.py`, faits mesurés
- [ ] Article `relu` lancé après le dernier push (proposé sans push), si disponible et ticket non trivial
- [ ] Rétrospective proposée, rien écrit sans son accord
