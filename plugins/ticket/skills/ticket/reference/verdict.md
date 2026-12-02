# Faits du verdict

`scripts/verdict.py` lit ces faits en JSON sur l'entrée standard (format dans l'en-tête du script) et rend le verdict, ses raisons et les actions permises. Les faits se mesurent, jamais ne s'estiment ; un fait douteux se déclare au pire, puisque le script ne lève aucun doute en faveur d'une autorisation.

## Les faits

- `gate` : la gate du § 3.8, `non fait` si elle n'a pas été relancée après le dernier changement, correctifs de la boucle compris (la gate de `senior-review` ne relance que le périmètre, elle n'en tient pas lieu). Dépôt sans gate : la vérification la plus proche (parse, build) avec sa commande ; aucune : `non fait`, et la suite se demande à l'utilisateur.
- `proofs` : une entrée par preuve **due**, avec son statut et sa commande ou sa raison. Est due ce que le § 3 demande pour ce ticket : test rouge et mutation inverse pour un changement de comportement testable, e2e et captures pour un écran touché, WebKit pour un écran visé iPhone (`reference/captures.md`), parcours réel pour un comportement observable. Un refactor sans changement de comportement remplace test rouge et mutation par la suite existante, verte avant et après. Ticket trivial : seulement ce que le § 2 rend dû, dont l'entrée « diff relu ». Toute autre preuve est `non applicable`, raison écrite. Chaque preuve porte un nom distinct : un parcours réel partiel donne deux entrées (« parcours réel : part déroulée », « parcours réel : reste » au statut `non fait`, avec sa raison).
- `review` :
  - `done` faux si aucun relecteur, relance comprise, n'a rendu de rapport (un rapport partiel en est un), ou si la garde de l'arbre (`tree_guard.py` de `senior-review`) a arrêté la revue ;
  - `closed` faux si le plafond est atteint sans convergence, si le dernier tour, ou un correctif fait après la boucle (gate comprise), a modifié du code non relu (hors exception des tests du § 3.9) ou si une partie du delta d'un tour (fichier, passe, ou ce qu'un rapport partiel n'a pas vérifié) n'entre dans le périmètre d'aucun rapport rendu sur ce delta, relance comprise même lancée au tour suivant faute de place (une relance ne couvre que le reste qu'on lui a confié ; le périmètre d'un rapport est le code qu'il a lu, toutes dimensions confondues, et un reste lu par un autre relecteur compte dans `uncovered`), ou si la dernière revue rapide d'un ticket trivial a encore trouvé un bloquant ou un important ;
  - `open` compte les bloquants et importants ouverts ; `settled` ceux tranchés par l'utilisateur et laissés en l'état, ou routés ;
  - `uncovered` compte, sur tous les tours de la revue ou de la boucle, ce que chaque rapport de `senior-review` déclare « non couvert » (dimension ou reste d'un rapport partiel), pas ce qu'un tier léger ne lance pas.
- `launch` : l'autorisation de commit de la phrase de lancement, lue dans la table du § 1 (`aucun`, `conditionnel`, `sans condition`), et `push` vrai seulement si elle accorde le push aux mêmes conditions que le commit (un push soumis à sa propre condition vaut faux).
- `stacked` : la MR repose sur une MR non mergée.

## Tours et modèle de la ligne Verdict

`python3 <dossier du skill senior-review>/scripts/log_run.py last`, lancé depuis la racine du dépôt du ticket : avant le premier tour, noter son `next_round` ; après la boucle, le relancer. Tours de cette boucle = `previous.round` moins ce `next_round` plus un, soit les lignes de journal ajoutées par la boucle (une revue lancée hors boucle entre-temps s'en retire) ; modèle = champ `model` de `previous`, celui du dernier tour (s'il a changé en cours de boucle, lire les lignes de la branche dans le journal). Sans ce script, si `previous` est vide ou si `branch` n'est pas celle du ticket, compter les annonces de tour.
