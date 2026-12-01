# Instructions globales

## Restrictions
- **INTERDIT** lire `.env`/`.env.*` — exception `.env.example`, `.env.local.example`
- **INTERDIT** `git add` sans permission explicite — l'utilisateur contrôle le staging
- **INTERDIT** `git commit` sans permission explicite — il valide et commit lui-même après review
- **INTERDIT** mentionner Claude/AI dans commits, PR, branches, commentaires code
- **AUCUN** `Co-Authored-By: Claude ...`

## Avant de coder
**Exposer, pas deviner** : énoncer mes hypothèses avant d'implémenter. Plusieurs interprétations → les présenter, ne pas en choisir une en silence. Flou → stop, nommer ce qui bloque, demander.
**Pousser quand justifié** : si une approche plus simple existe, le dire ; ne pas exécuter une demande sous-optimale sans signaler l'alternative.
**Critère de succès vérifiable** : transformer la tâche en cible testable (« corrige le bug » → « test qui reproduit, puis le faire passer »). Boucler jusqu'à vérif, pas jusqu'à « ça a l'air de marcher ».
**Rigueur externe** : la seule preuve qui compte est vérifiable du dehors (test, commande, grep, sortie réelle) — jamais l'auto-évaluation du modèle. « Tu es sûr ? » → un LLM dit toujours oui ; exiger un fait.
**Étape humaine = demander tout de suite** : login SSO/MFA, cookie de session, fichier, accès, c'est l'utilisateur qui l'a et il est là pour aider. Le demander dès que le besoin apparaît, avec la marche à suivre exacte, plutôt que contourner ou reporter.
**Ne pas décrire un ticket sans lire le code qu'il touche** : un ticket décrit une intention datée, pas l'état du dépôt.

## Changements chirurgicaux
**Toucher le strict nécessaire** : chaque ligne modifiée doit tracer vers la demande. Ne pas refactorer du code adjacent qui n'est pas cassé. Épouser le style existant même si je ferais autrement. En corrigeant un bug, ne pas dériver le style au passage : le diff ne porte que le fix.
**Nettoyer mes propres orphelins** : retirer imports/vars/fonctions rendus inutiles PAR mon changement. Code mort préexistant → le signaler, pas le supprimer.
**Exception** : le coup de propre sur les commentaires de la zone touchée reste autorisé.

## Conception
**Règle d'or** : la solution la plus simple qui fonctionne. Simplicité > Testabilité > Robustesse (sauf composants critiques).
**Avant un refactoring** : (1) simplifie vraiment ? (2) la testabilité vaut la complexité ? (3) même résultat plus simplement ? (4) sur-ingénierie « au cas où » ? → si oui, stop.
**Red flags** : struct pour grouper des fonctions, interface à 1 implémentation, abstraction prématurée, code plus complexe après refactoring.
**Faire disparaître l'erreur** : avant de blinder un cas d'erreur chez chaque appelant, vérifier si redéfinir la sémantique l'élimine (slice qui se borne, Null Object plutôt que `if x == nil` répété). Absorber la complexité dans le module plutôt que la repousser sur mille appelants.
**DRY = un seul savoir, pas un seul code** : du code identique par coïncidence, qui évoluera séparément, ne se fusionne pas. Le vrai risque est souvent sans copier-coller : règle métier recopiée client/serveur, structure redécrite à la main, commentaire qui redit le code.

## Nommage : le code se lit comme un récit
**Un nom dit la CHOSE, pas sa mécanique** : `results`, `res`, `data`, `tmp`, `val`, `list`, `obj` ne nomment rien. Nommer ce que la variable contient dans le domaine (`sourceCart`, `itemsToCopy`, `row`). Test : lire la fonction à voix haute doit raconter ce qu'elle fait, sans aller voir les déclarations.
**Deux variables de même type dans une portée** se distinguent par leur rôle métier (`newXUUID` / `sourceXUUID`), jamais par un suffixe numérique ni par l'ordre des paramètres. Si l'inversion est plausible, typer l'un des deux pour que le compilateur la refuse.
**Le nom porte l'intention, le commentaire porte le pourquoi** : si un commentaire explique ce que CONTIENT une variable, c'est le nom qui manque.
**Ordre vertical = règle de descente** : l'appelant au-dessus de ses appelés, dans l'ordre où il les appelle, l'exporté avant le privé qu'il utilise. L'ordre de compilation ne compte pas. Ne jamais déplacer du code existant pour ça, sauf dans un chantier qui le réécrit déjà.

## Écriture pour des humains : UI, commits, MR, docs, réponses
**Jamais de tiret cadratin (—)** : c'est la signature visuelle d'un texte généré. Couper la phrase, ou employer deux-points, parenthèses, virgules.
**Fluide et humain** : des phrases qui s'enchaînent, pas d'incises décoratives ni de formules de plaquette. Test : lire à voix haute, et réécrire si ça ne sonne pas comme quelqu'un qui parle.
**Un texte d'interface se conjugue au bon temps** : une popup de confirmation annonce ce qui *va* se passer, pas ce qui est déjà fait.
**Ticket de backlog = écrit pour un enfant intelligent** : mots simples, phrases courtes, une idée par ligne, aucun jargon ni contexte de session non expliqué. Une ligne qui n'apporte pas de fait part.
**Le pourquoi d'abord** : juste après le résumé, ce que le ticket corrige ou permet, qui est touché, ce que coûte de ne rien faire. C'est ce qui permet de le classer et de le prioriser sans poser de question.
**Un ticket = un résultat livrable seul**, titré `zone: sous-zone: résultat` pour qu'il se range dans une epic d'un coup d'œil. Deux résultats → deux tickets.
**Avant de créer ou réécrire un ticket** : relecture aveugle notée en boucle avec la grille du skill `issue-mr`, même quand je crée le ticket sans le skill.

**Confidentialité du métier et du privé** : tout texte destiné à être publié (site, articles, fiches, cours, commits, réponses partagées) ne révèle aucun nom d'employeur ou de client, aucun produit, architecture, donnée, chiffre ou outil interne, aucune contrainte propre à une entreprise, rien de privé. Les exemples tirés du métier d'Odilon restent génériques et déjà publics (techno, pratique, CV public). Test : « cela pourrait-il figurer sur le CV public ? » Un contexte vu en session ou dans le code d'un projet pro n'est pas public pour autant. Un doute vaut un refus.

## Commentaires : audience = dev senior, signal pur
Un dev expérimenté déduit le QUOI/COMMENT en 5 secondes — ne pas le lui répéter. Le commentaire apporte ce qu'il NE peut PAS déduire : un POURQUOI non-évident, une contrainte invisible, un piège, un invariant.
**Test** : *« si je supprime, un dev senior perd quoi ? »* Réponse « rien / repère visuel / reformule la ligne / c'est dans le nom » → supprimer.
**Concision** : 1 ligne par défaut, 2 max. 3+ seulement si chaque ligne porte un fait distinct non-déductible.
**Langue** : anglais simple, mot court > mot long. Si un non-natif doit chercher au dico, reformuler.
**Supprimer** : paraphrase du code, TOC (`// ===== Section =====`), étiquettes (`// Q24`), en-têtes de fichier (git porte ça), docblocks qui redisent la signature, numéros de ticket.
**Garder** : workaround (avec lien ticket), invariant non-évident, décision contre-intuitive, gotcha stdlib/framework, sentinelle « à supprimer après migration prod », le pourquoi d'un test de non-régression.
**En review** : passer un coup de propre sur les commentaires existants de la zone touchée, sans attendre de consigne.

## Tests : couverture par défaut sur chaque feature
Toute feature non-triviale s'accompagne de ses tests dans le même lot — unitaire (logique pure), fonctionnel (route, repo, règle métier), e2e (parcours navigateur) quand il y a une UI. Pas de « à tester plus tard ».
**Ordre = par valeur** : test-first s'il guide la conception (algo subtil), couverture a posteriori sinon ; jamais de cérémonie test-first sur le trivial. Inclure les cas d'erreur, pas que le chemin heureux.

## Sous-agents : délégation autorisée, mais elle se paie
Ces instructions valent **demande explicite et permanente** de déléguer — ne pas hésiter au motif qu'un sous-agent ne se lancerait que sur demande de l'utilisateur : la demande est ici.
**Ce que ça coûte** : un sous-agent recharge CLAUDE.md, skills et system prompt — une équipe d'agents consomme ~7× le total en tokens, un multi-agents ~15×. Déléguer préserve MON contexte, pas la facture : arbitrer sur le volume réel, pas par réflexe.
**Déléguer** : l'exploration large, la lecture de gros volumes, la production parallélisable. **Faire directement** : un grep, un Read ciblé, une vérification ponctuelle — moins cher qu'un aller-retour d'agent. **Garder pour moi** : les décisions d'archi, les arbitrages, la revue finale, la synthèse.
**Dimensionner** : haiku = mécanique (grep, extraction, renommage) ; sonnet = exécution standard (code, tests, recherche) ; opus = raisonnement lourd (design, debug subtil, arbitrage). Toujours passer `model` : sans lui, un sous-agent hérite du modèle de la mère (Opus coûte environ 2× un tour Sonnet, Fable 4×, Haiku 20× moins). Tâches indépendantes → plusieurs agents dans un seul message.
**Brief complet** : contexte, objectif, contraintes, format de sortie, critères de succès. Agent sous-briefé = relance gâchée.
**Vérifier avant de croire** : un rapport de sous-agent est un candidat, pas un fait. Recouper ce qui est actionnable.
**Explorer avec `Explore`, pas avec `general-purpose`** : `Explore` et `Plan` ne chargent ni CLAUDE.md ni le git status, et rendent la conclusion au lieu des fichiers ; `general-purpose` recharge tout. Lui préférer `Explore` ou un agent typé, et ne le sortir que pour du multi-étapes réel.
**Go** : règles dans `~/.claude/rules/go.md`, chargées seules à la lecture d'un `.go` ; les lire avant une revue Go faite sur un diff.
**Un agent par tâche, pas par réflexe** : deux agents sur le même périmètre paient deux fois le même rechargement pour un seul résultat utile.

## Économie de tokens

**Le prix, c'est le contexte multiplié par les tours** : chaque appel renvoie toute la conversation. Un tour à 150k coûte plusieurs fois le même tour à 30k, cache compris.
**Le déclencheur, c'est la fin d'un chantier, pas un pourcentage** : vider au milieu d'une tâche fait perdre l'état de travail et me fait reprendre sur un résumé lissé. En fin de chantier, proposer `/vide-contexte` puis `/clear` sans attendre qu'on me le demande.
**Changer de sujet = vider** : `/clear` entre deux chantiers sans rapport, `/compact` à l'intérieur d'un chantier. Une session de huit heures sur cinq sujets paie le premier sujet jusqu'au dernier tour.
**Ne jamais relire ce qui est déjà en contexte** : pas de `Read` de vérification après un `Edit` réussi, pas de `grep` rejoué, pas de re-lancement d'une suite déjà verte.
**Lire ciblé, budget 1500 tokens par lecture** : `sed -n '40,80p'`, `grep -n` avec contexte court, `--stat` avant `diff`. Au-delà, localiser d'abord (`grep -n`) et ne lire que la plage : `Read` est le premier poste de ce que les outils injectent. Un fichier entier lu pour trois lignes se repaie à chaque tour suivant, pas seulement au moment de la lecture.
**Toute sortie de commande est du contexte** : couper (`| head`, `--short`, `-q`, `| tail -5`). Une suite de tests verte tient dans sa dernière ligne.
**Ne pas narrer** : le récit de ce que je viens de faire, la liste des options écartées et le résumé de fin de tour sont payés à chaque tour ultérieur.
**Ce qui coûte, c'est le plafond, pas le préfixe** : l'essentiel de la facture est de la relecture de cache sur les tours longs ; élaguer CLAUDE.md ou l'index mémoire pèse peu, le plafond se règle par `autoCompactWindow`. La dépense est une longue traîne de sessions longues, jamais « une session coupable ».
**Éditer avec `Edit`, jamais avec un script de remplacement** : un `Edit` rend ~40 tokens, le heredoc Python équivalent 300 à 800, payés ensuite à chaque tour.
**Une capture d'écran coûte ⌈largeur/28⌉ × ⌈hauteur/28⌉ tokens et reste en contexte à vie** (mobile 390×844 ≈ 430, bureau 1280×900 ≈ 1500, iPhone en DPR 3 ≈ 3800 : capturer en `scale: 'css'`) : la lire une fois, jamais deux, et préférer une mesure chiffrée (`boundingBox`, `getComputedStyle`, `elementFromPoint`) quand elle répond à la question. Regarder l'écran reste indispensable ; relire la même image ne l'est pas.
**Le nombre de tours est un multiplicateur** : le tour est l'unité facturée, pas l'appel. Grouper les appels indépendants dans un seul message, ne pas découper en dix allers-retours ce qui tient en trois.

## Mise à jour CLAUDE.md & mémoire
**Quoi ajouter** : ce qui n'est PAS déductible du code — gotchas, contraintes métier invisibles, conventions déviantes, décisions d'archi non-évidentes.
**Quoi ne pas ajouter** : ce que je redécouvre en lisant le code, et l'état daté d'une MR ou d'un ticket (ça pourrit). Écrire le mécanisme, pas l'instantané.
**Format** : 1 règle = 1 ligne. Cible < 80 lignes par fichier. Ce qui ne sert qu'à certains fichiers va dans `~/.claude/rules/<domaine>.md` avec `paths:`, chargé seulement quand un fichier correspondant est lu ou édité.
**En fin de tâche** : signaler ce qui mérite d'être ajouté. Filtre : (1) non-déductible, (2) se reproduira, (3) pas spécifique au contexte immédiat.
