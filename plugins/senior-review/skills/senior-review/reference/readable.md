# Lisible : ce que le script tranche, ce qui reste au lecteur

La question est toujours « un humain comprend-il sans se concentrer ? », jamais « le script est-il content ? ». Le script attrape les fautes connues, à l'identique d'un passage à l'autre. Le sens reste au lecteur.

## Sommaire

1. La commande
2. Les règles et leurs seuils
3. Corriger : changer la conception, pas la mise en page
4. Déroger
5. Le projet a déjà ses seuils
6. Fichiers de test
7. Ce qui reste au relecteur
8. Ce que la mesure a donné

## 1. La commande

```
python3 <skill>/scripts/readable.py check                    # travail non commité, fichiers neufs compris
python3 <skill>/scripts/readable.py check --base <ref>       # depuis la base commune avec <ref>, non commité compris
python3 <skill>/scripts/readable.py check --base <ref> --head <ref>   # ces commits seulement
python3 <skill>/scripts/readable.py check --staged
python3 <skill>/scripts/readable.py check --bilan            # changement de simplification : ce qu'il donne, ce qu'il coûte
```

Une à deux secondes, Python standard, rien à installer. Code de sortie 1 tant qu'une ligne `BLOQUE` n'a pas de dérogation, 0 sinon. La dernière ligne, `lisible: …`, est le statut : elle se recopie telle quelle, elle ne se reformule pas. Elle dit combien de fichiers ont été lus. `rien à mesurer` et `non mesuré` ne valent pas `ok` : sur une branche déjà commitée, donner `--base` ; pour un langage non lu (`NON LU`), juger à la lecture.

Le script compare chaque fichier changé avant et après, et ne garde que ce que le changement ajoute ou aggrave. Du vieux code ne bloque jamais. Une fonction déplacée ou renommée n'est pas neuve, une copie l'est. Une fonction déjà trop longue ou trop complexe peut grossir d'un quart, une ligne déjà trop longue d'un dixième, avant d'être signalée de nouveau. Une fonction imbriquée que le changement réécrit, même pour la ranger autrement, est à corriger. Code généré, vendorisé, minifié, dossiers de construction (`build/`, `dist/`, `coverage/`) et migrations sont ignorés, et comptés sur une ligne `IGNORE` et dans le statut.

`ok` veut dire « rien d'aggravé », pas « bien simplifié ». Une fonction retouchée qui reste au-dessus d'un seuil bloquant sort en `RESTE`, avec sa valeur d'avant. C'est de l'ancien code : rien ne bloque et rien ne se déroge, mais la ligne se recopie dans le rapport.

`--bilan` compare les fonctions retouchées, toutes ensemble : nombre, lignes, complexité, plus longue. Le demander seulement quand le but du changement est de simplifier. Il informe et n'a pas de seuil : ne jamais retoucher du code pour faire baisser un de ses chiffres. `découpé, pas simplifié` dit que le code a été rangé dans plus de fonctions sans rien perdre de sa complexité.

Langages : Go, PHP, JavaScript et TypeScript (et le `<script>` d'un `.vue`), Python.

## 2. Les règles et leurs seuils

| Règle | Niveau | Seuil | Ce qu'elle refuse |
|---|---|---|---|
| `nested-lambda` | bloque | aucun | une fonction anonyme qui appelle, dans une fonction anonyme d'une seule expression (un corps fait d'un seul `return` en est une) |
| `deep-nesting` | bloque | 3 niveaux | un quatrième niveau de `if`, de boucle ou de fonction anonyme à corps |
| `complexity` | bloque | 20 | une fonction dont la complexité cognitive dépasse 20 |
| `long-line` | bloque | 120 | une ligne de plus de 120 caractères, textes entre guillemets et commentaires retirés |
| `nested-ternary` | bloque | 1 | un `? :` dans un autre ; la suite « sinon si » passe si elle est mise une condition par ligne |
| `hidden-increment` | signale | aucun | `++` ou `--` au milieu d'une expression |
| `logic-as-flow` | signale | aucun | `a && b();` employé comme un `if` |
| `many-names` | signale | 12 | plus de 12 noms sur une ligne qui n'est pas une simple liste |
| `long-function` | signale | 60 lignes | une fonction plus longue, fonctions nommées du dedans retirées |
| `many-params` | signale | 4 | plus de 4 paramètres, hors constructeur |
| `short-name` | signale | 5 lignes | un nom d'une ou deux lettres lu sur plus de 5 lignes |

Ce qui bloque a été choisi pour ses faux positifs peu nombreux, pas absents : d'où la dérogation. Ce qui se signale mérite un regard et ne demande rien d'autre.

Ce que le script laisse passer exprès :

- Go : `if err != nil` coûte un point de complexité et n'ajoute pas de niveau ; le receveur, `ctx` en premier paramètre et les noms courts d'usage (`i`, `ok`, `r`, `w`, `tx`…) ne sont pas signalés.
- Une ligne de signature n'est pas une ligne longue : c'est `many-params` qui parle.
- Une fonction du dedans qui ne fait que comparer ou lire un champ (`x => x.id`), une fonction qui en rend une autre (`a => b => …`), une fonction affectée à un nom, une fonction sans paramètre qui ne fait qu'envelopper (`computed(() => …)`, `new Promise(…)`), un gestionnaire dans un attribut JSX ou un champ d'objet.
- Une liste pure (déstructuration, arguments) n'est pas une ligne dense, une ligne de données sans appel n'est pas une ligne longue.
- Un appel dont les arguments sont de simples noms passe jusqu'à 160 caractères, un `catch` à plusieurs types aussi : la largeur fatigue moins que ce qui est imbriqué dedans.
- Les accolades omises et l'indentation fausse sont laissées au formateur du projet. Un `if` PHP sans accolades n'est donc pas compté comme un niveau.
- Deux formes courantes de React et de Laravel bloquent : une mise à jour d'état qui reçoit une fonction, dans un `useCallback` d'une seule expression, et un `whereHas` dans un `when`. Leur donner un corps à plusieurs instructions ou un nom, ou déroger.

## 3. Corriger : changer la conception, pas la mise en page

Le cas qui a fait naître ce contrôle, en exemple inventé :

```php
fn (Folder $folder): array => $this->keep($folder, fn (): array => $this->label($this->flow->revoke($folder))),
```

Couper cette ligne en deux laisse la fonction dans la fonction : c'est la même ligne rangée autrement, et le script la refuse pareil. La méthode :

1. Dire en une phrase ce que fait l'appel : « sur chaque dossier permis, révoquer ».
2. Changer la conception jusqu'à ce que l'appel dise cette phrase : `$this->onEachPermittedFolder($folders, 'revoke', $this->flow->revoke(...))`.

Même geste pour les autres règles : un niveau de trop se retire par une garde qui sort tôt ou par un bloc qui reçoit un nom, une ligne longue par une partie de l'expression qui reçoit un nom. Un nom en plus n'aide que s'il dit vrai.

Avant de découper, chercher ce qui peut disparaître : étape devenue inutile, cas impossible, doublon. Une étape retirée se lit mieux que la même étape rangée dans une fonction.

## 4. Déroger

Le script tranche ce qui est signalé, pas ce qui est juste. Quand un humain lit sans effort le code signalé (la forme des données impose ses quatre niveaux, un idiome connu de toute l'équipe), la dérogation est permise. Elle est explicite, motivée et visible. Redonner la cible du `check` (`--base`, `--staged`) ; la commande exacte est imprimée sous les `BLOQUE` :

```
$ python3 <skill>/scripts/readable.py waive 9c1f04ab --reason "les quatre niveaux suivent ceux du fichier importé"
DEROGE  9c1f04ab shop/total.go:3 [deep-nesting] raison : les quatre niveaux suivent ceux du fichier importé
lisible: ok · 0 bloquant(s) · 1 dérogation(s) · 0 à regarder · 0 dans les tests (jamais bloquants) · 1 fichier(s) lu(s)
```

- L'identifiant est une empreinte de la règle, du fichier et du code signalé (la ligne, ou la fonction entière). Elle couvre un seul endroit, corps de la fonction compris. Dès que ce code change, elle ne correspond plus : elle sort en `PERIMEE` et le point bloque de nouveau.
- La raison fait 15 caractères au moins. Seul un `BLOQUE` du changement en cours se déroge, jamais un identifiant inventé.
- Rien n'est écrit dans le projet : ni commentaire, ni fichier. Les dérogations vivent dans `~/.claude/skill-memory/senior-review-readable.json`, par dépôt.
- **Chaque ligne `DEROGE` se recopie dans le rapport final**, avec sa raison, pour que l'humain la voie.
- À partir de 3 dérogations, le script imprime `ATTENTION` : les faire valider par l'utilisateur avant de livrer. Beaucoup de dérogations disent que le code, ou le seuil, est à revoir.

On ne déroge que sur son propre travail. Dans la revue du code d'un autre, un `BLOQUE` est un 🔴 du rapport ; si sa raison de rester paraît bonne, le dire et laisser l'auteur ou l'utilisateur décider.

Déroger pour finir plus vite n'est pas une raison. Corriger d'abord ; déroger quand la correction rendrait le code moins clair.

## 5. Le projet a déjà ses seuils

Si le projet a un linter qui fixe ces mesures (`lll`, `gocognit`, `nestif`, `funlen` de golangci-lint ; `max-len`, `max-depth`, `complexity` d'ESLint ; PHPCS, PHPMD ; `line-length` de Ruff), le projet gagne. Le dire une fois, avec le fichier d'où viennent les valeurs :

```
python3 <skill>/scripts/readable.py limits long-line=140 complexity=30 --source ".golangci.yml"
python3 <skill>/scripts/readable.py limits nested-ternary=off --source "eslint.config.js no-nested-ternary off"
python3 <skill>/scripts/readable.py limits --reset
```

`--source` commence par un fichier qui existe dans le projet. Les seuils du projet sont gardés hors dépôt et rappelés dans la ligne de statut. Ne jamais les changer pour faire passer un changement : ils viennent d'un fichier du projet, pas d'une envie.

## 6. Fichiers de test

Un test existant ne se réécrit jamais pour la lisibilité, même dans un fichier touché. Un test neuf s'écrit avec les mêmes bonnes pratiques. Le script compte les signalements des fichiers de test à part (`N dans les tests`), ne bloque jamais dessus et n'y accepte pas de dérogation. `--tests` les affiche.

## 7. Ce qui reste au relecteur

Aucune métrique ne capture la compréhension. Le relecteur ne refait pas le travail du script et ne re-signale pas ses lignes. Il pose les questions de sens :

- Le nom dit-il vrai ? Un nom trompeur coûte plus qu'un nom court.
- La fonction principale se comprend-elle sans ouvrir celles qu'elle appelle ? S'il faut en ouvrir plus de deux, le découpage a déplacé l'effort au lieu de le retirer.
- La variable intermédiaire est-elle bien nommée ? Mal nommée, elle gêne plus qu'elle n'aide.
- Rien de surprenant : conversion cachée, effet de bord dans une condition, ordre d'appel imposé.
- Des lignes vides entre les idées, sans poussière de mini-fonctions d'une ligne.

## 8. Ce que la mesure a donné

Seuils réglés sur une centaine de changements fusionnés, dans quatre dépôts. Mesurer sur ces mêmes dépôts flatte le résultat : une première version, jugée bonne à neuf blocages sur dix chez eux, tombait à sept sur dix ailleurs. Elle a été corrigée, puis mesurée sur 66 changements de trois dépôts qui n'avaient pas servi au réglage :

- médiane de 0 ou 1 bloquant par changement selon le dépôt, plus de la moitié des changements sans rien ;
- 106 blocages, presque tous des lignes trop longues d'un seul dépôt au style très dense ; entre huit et neuf sur dix se défendent à la lecture, un seul lecteur ayant jugé ;
- restent discutables : une ligne de 121 à 130 caractères, une suite plate de `||`, une longue liste de mots dans un appel. Ils se dérogent.

Ce que la mesure a changé : la complexité bloque à 20 et non à 15 (entre 16 et 19, surtout des suites plates de `if` qui se lisent bien) ; `++` dans une expression et `&&` comme `if` signalent sans bloquer (un analyseur lexical écrit à la main en est plein) ; les signatures sortent de la règle de longueur.

Une seconde mesure, sur dix changements de simplification en PHP, notés à l'aveugle par deux modèles, avant et après mélangés. La version nouvelle est préférée dix fois sur dix (45 puis 68 sur 100 en moyenne). Lire sans sauter d'une fonction à l'autre devient plus dur dans neuf cas ; le dixième avait supprimé une étape au lieu de la ranger. Trois changements notés `ok` laissaient leur fonction principale au-dessus du seuil : d'où `RESTE`. Dix cas, des lecteurs qui ne sont pas des humains : assez pour poser une question au relecteur, pas pour changer un seuil. Cette double lecture sert à régler le skill, jamais à valider un changement.

Sources des seuils : `reference/references.md`, section « Lisibilité du code ».
