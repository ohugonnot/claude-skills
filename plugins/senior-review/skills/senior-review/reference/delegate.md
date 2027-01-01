# Étape 0 : déléguer la revue à une session neuve

**Pourquoi** : chaque tour de l'orchestrateur relit tout le contexte de la session où il tourne. Mesuré le 2 décembre 2026 : de 88k à 319k par tour dans des sessions de travail (médiane 200k), pour 15 à 60 tours au premier tour de revue, contre 68k par tour dans une session neuve (revue standard complète : 1,28 $). Un sous-agent ne peut pas servir d'orchestrateur quand la config interdit aux sous-agents d'en lancer d'autres (`CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH=1`) : une session `claude -p` est une conversation de premier niveau, elle lance ses relecteurs normalement.

**Quand** : `session_context` de `last` au-dessus de 80 000. Pas de délégation avec :
- `--loop` : les correctifs de la boucle s'écrivent dans la session qui porte le travail, et un skill appelant (`ticket`) applique ses propres règles à chaque tour ;
- `--fix` : il écrit dans l'arbre de la session qui porte le travail ;
- `--here`, ou l'utilisateur qui demande la revue « ici » ;
- une session déjà déléguée (`SENIOR_REVIEW_DELEGATED` posé ; `delegate.py` sort alors en 3).

**Avec `--comment`**, la session déléguée rend son rapport sans rien poster (`delegate.py` lui retire l'option) ; cette session le poste, après la confirmation habituelle.

**Comment** :
1. Étape 0 faite ici jusqu'à la question du sort comprise (`last`, `pending_outcome`).
2. Écrire un brief hors du dépôt (dossier temporaire de la session) : ce que la session sait et que le dépôt ne dit pas. La demande de l'utilisateur dans ses mots, le ticket et ses critères, les décisions prises avec lui, ce qu'il ne faut pas signaler. Jamais le raisonnement d'implémentation : il ancrerait la revue (reviewer ≠ auteur).
3. `python3 <skill>/scripts/tree_guard.py snap --state <fichier temporaire de cette session>` (un état à elle : celui par défaut, indexé sur le dépôt, est aussi celui de la session déléguée), puis dire en une ligne à l'utilisateur que la revue tourne et que le dépôt ne doit pas bouger d'ici son retour ; cette session n'y écrit rien jusque-là. Lancer en arrière-plan (`run_in_background`), sans sonder sa sortie :
   `python3 <skill>/scripts/delegate.py run --args "<arguments tels que tapés>" --brief <fichier> --model <modèle de la session> --repo <racine du dépôt>`
4. À la notification, `tree_guard.py check --state <même fichier>` d'abord : exit 1 = l'arbre a bougé pendant la revue (session déléguée en mode auto, ou utilisateur), le montrer à l'utilisateur avant tout. Puis rendre le rapport tel quel, avec la dernière ligne `[delegate]` (session, coût). La session déléguée a écrit sa propre ligne de journal, comptée dans le plafond de tours de cette session-ci : ne pas relancer `log_run.py log` ici.
5. Un rapport qui finit par « Questions » : les poser à l'utilisateur, puis lancer en arrière-plan la commande `resume:` de la ligne `[delegate]`, recopiée telle quelle avec sa réponse pour `--message`, et rendre la suite de la même façon, instantané compris : `snap --state` refait juste avant chaque `resume` (l'utilisateur a pu corriger entre-temps), `check` au retour.

**Sortie 4** (pas de fichier de rapport : ce qui suit `[no report file` peut n'être qu'un résumé) : jamais le rendre comme rapport ; lancer une fois la commande `resume:` avec « écris le rapport complet » (le script ajoute le chemin du fichier). Une seconde sortie 4 : rendre ce message marqué « résumé, rapport manquant », avec le chemin du JSON.

**Échec** (sortie 2 : session plantée, réponse non JSON, `is_error`) : le dire en une ligne avec la cause. Un rapport imprimé sous `[partial` a été payé et sa ligne de journal peut être écrite : le rendre comme partiel et demander à l'utilisateur s'il faut compléter, sans refaire la revue ici. Compléter passe par la commande `resume:` ; sans ligne `[delegate]` (réponse illisible), ce serait une revue ici, comptée comme un second tour : l'annoncer avant. Sans rapport, faire la revue ici. Sortie 3 : faire la revue ici.
