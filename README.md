# claude-skills

Skills personnels pour [Claude Code](https://claude.com/claude-code) — une famille cohérente qui couvre le cycle de vie complet d'une tâche de dev, du cadrage à la clôture. Chaque skill connaît les autres : il sait quand passer la main, ne refait jamais le travail d'un voisin, et les conventions (format de commit, détection GitLab/GitHub, branche cible, propose-only sur git) sont identiques partout.

## Le pipeline

```
 1. issue-mr          2. feature-loop       3. senior-review      4. branch-wrap-up
 ┌─────────────┐      ┌─────────────┐      ┌─────────────┐      ┌─────────────┐
 │   CADRER    │ ───▶ │ IMPLÉMENTER │ ───▶ │   RELIRE    │ ───▶ │  CLÔTURER   │
 │ issue+branche│      │ boucle auto │      │ reviewers   │      │ commit+PR   │
 │ +MR/PR shell │      │ quality-gated│     │ aveugles    │      │ +capture    │
 └─────────────┘      └─────────────┘      └─────────────┘      └─────────────┘

 à tout moment : vide-contexte (persiste les insights en mémoire avant /clear)
```

| # | Skill | Rôle | Entrée → Sortie |
|---|---|---|---|
| 1 | [`issue-mr`](plugins/issue-mr) | **Cadrer.** Transforme une description de tâche en issue bien formée + branche + MR/PR shell (GitLab `glab` / GitHub `gh`, auto-détecté). Mode ANALYSE pour les tâches floues : exploration du code, design tranché avec l'utilisateur, issue-spec structurée. | idée floue → issue `#N` + branche `N-slug` |
| 2 | [`feature-loop`](plugins/feature-loop) | **Implémenter.** Boucle autonome quality-gated : writer ≠ test-writer ≠ reviewer aveugle, gate objectif (build/lint/tests + mutation check) avant toute revue LLM, smoke test live obligatoire. `--issue=N` consomme directement l'issue produite par issue-mr. | issue/spec → code livré + rapport |
| 3 | [`senior-review`](plugins/senior-review) | **Relire.** Revue niveau senior en seconde paire d'yeux : reviewers aveugles par dimension (correctness/sécurité/design/tests), findings vérifiés par receipts, lisibilité tranchée par un script (`readable.py`, dérogation motivée possible), passe finale sur un autre modèle. Tiers `--quick` / standard / `--deep`. | diff/branche/PR → verdict + findings prouvés |
| 4 | [`branch-wrap-up`](plugins/branch-wrap-up) | **Clôturer.** Review déléguée à senior-review, proposition de commit conventionnel, suggestion push + MR/PR, capture de connaissances (CLAUDE.md/mémoire). Propose-only : l'utilisateur valide chaque action git. | branche finie → commitée, poussée, documentée |
| — | [`ticket`](plugins/ticket) | **Livrer un ticket.** Le chemin du milieu entre coder à la main et l'équipe d'agents de feature-loop : lit le ticket et le code qu'il touche, plan par un agent fort, test rouge au plus près du réel (e2e rejouable, captures par profil d'appareil), exécution TDD déléguée, vérification par la session principale, puis `senior-review --loop` jusqu'à un tour qui ne corrige ni bloquant ni important. | ticket → MR/PR prouvée + rétrospective |
| — | [`vide-contexte`](plugins/vide-contexte) | **Mémoriser.** Orthogonal au pipeline : avant un `/clear`, extrait les insights non-déductibles de la conversation et les persiste en fichiers mémoire (dédup contre l'index). Une fois par mois, `consolide` fusionne les doublons et retire le périmé, avec validation. | conversation → mémoire persistante |
| — | [`book-distill`](plugins/book-distill) | **Distiller.** Hors pipeline dev : lit un livre (PDF/EPUB) et produit une fiche de lecture markdown fidèle et pédagogique — cartographie Adler A/B/C, notes verbatim-first, distillation thématique, contrepoints, citations vérifiées mot à mot contre le texte (`check-claim.py`), boucle qualité ≥ 85/100. | livre → fiche de lecture vérifiée |
| — | [`tech-article`](plugins/tech-article) | **Rédiger.** Hors pipeline dev : écrit un article de blog technique qui sonne humain, pas IA — story-first, tueur d'AI-slop (EN + FR), mécaniques de fluidité (vieux-neuf, mot fort en fin), coupe à l'essentiel, diagramme seulement s'il le mérite. | sujet/brouillon → article qui ne sent pas l'IA |
| — | [`code-mentor`](plugins/code-mentor) | **Enseigner.** Orthogonal au pipeline : fait monter en compétence pendant qu'on code — ralentit à chaque décision clé, explique le POURQUOI (pas le quoi), garde l'humain actif (predict-before-reveal, teach-back), anti cognitive-offloading. | session de code → compétence + leçon markdown |
| — | [`skill-builder`](plugins/skill-builder) | **Concevoir.** Méta : les principes + checklist pour écrire un SKILL.md qui se déclenche vraiment et reste focalisé — skill vs CLAUDE.md/hook/MCP, pourquoi une description déclenche, packaging. Complète le Skill Creator d'Anthropic (couche jugement). | idée/SKILL.md → skill qui déclenche, focalisé |
| — | [`rediger-cir`](plugins/rediger-cir) | **Justifier (CIR).** Hors pipeline dev : rédige le dossier technique du Crédit d'Impôt Recherche français — trame CIROCO, critères de Frascati, démarche expérimentale (échecs valorisés), vérif biblio externe (anti-hallucination), radar 8 axes. Gabarits neutres, sans donnée d'entreprise. | opération R&D → dossier qui résiste au contrôle |

## Comment ils travaillent ensemble

Les jointures sont câblées dans les skills eux-mêmes — pas besoin de les orchestrer à la main :

- **issue-mr → feature-loop** : en fin de SCAFFOLD, issue-mr suggère `feature-loop --issue=N` ; feature-loop charge l'issue comme spec et reprend la branche `N-slug`. Dans l'autre sens, si feature-loop reçoit une spec trop vague, il propose d'invoquer issue-mr (mode ANALYSE) avant de boucler.
- **feature-loop → branch-wrap-up** : en sortie de run, feature-loop suggère `branch-wrap-up --no-review` — sa review interne en aveugle tient lieu de passe senior-review, pas de double review. Si feature-loop a déjà commité (mode auto-commit), branch-wrap-up le détecte et saute directement au push/MR.
- **senior-review → branch-wrap-up** : sur verdict `approve` d'un travail local, senior-review suggère `branch-wrap-up --no-review` pour la clôture.
- **branch-wrap-up → senior-review / issue-mr** : branch-wrap-up ne review jamais lui-même, il délègue à senior-review (cible adaptée : working tree ou `--base`). Et si le travail non commité est hors-sujet ou la branche protégée, il redirige vers issue-mr (mode ISOLER) — isolation ≠ clôture.
- **ticket → issue-mr / senior-review / branch-wrap-up** : ticket ouvre le ticket par issue-mr si on le lui demande, boucle avec `senior-review --loop` et laisse le bloc commit à `branch-wrap-up --no-review` quand le commit n'est pas autorisé. Chaque appel est conditionnel : sans le skill voisin, ticket écrit son repli.
- **Capture mémoire sans doublons** : feature-loop écrit ses insights de run, branch-wrap-up et vide-contexte lisent l'existant avant de proposer — chaque insight n'est persisté qu'une fois.

**Usage typique.** Tâche complète : `/issue-mr <description>` → `/feature-loop --issue=N` → `/branch-wrap-up --no-review`. Travail fait à la main : `/branch-wrap-up` (il déclenche senior-review tout seul). Juste une relecture : `/senior-review`. Tâche floue : `/issue-mr --analyse` d'abord.

## Installation

### Via le marketplace (recommandé)

Ce dépôt est un **marketplace Claude Code**. On l'ajoute une fois, puis on installe les skills voulus :

```bash
/plugin marketplace add ohugonnot/claude-skills
/plugin                                          # parcourir l'onglet Discover
/plugin install feature-loop@web-developpeur-skills
/reload-plugins
```

Chaque skill est un plugin installable séparément (`feature-loop`, `senior-review`, `issue-mr`, `ticket`, `branch-wrap-up`, `book-distill`, `vide-contexte`, `tech-article`, `code-mentor`, `skill-builder`, `rediger-cir`). On peut tout prendre ou juste ce qu'on veut.

### À la main (sans le marketplace)

En symlink, pour rester synchronisé avec le repo :

```bash
git clone https://github.com/ohugonnot/claude-skills.git ~/claude-skills
for s in issue-mr feature-loop senior-review ticket branch-wrap-up vide-contexte book-distill tech-article code-mentor skill-builder rediger-cir; do
  ln -s ~/claude-skills/plugins/$s/skills/$s ~/.claude/skills/$s
done
```

Les skills s'invoquent ensuite via `/issue-mr`, `/feature-loop`, `/senior-review`, `/ticket`, `/branch-wrap-up`, `/vide-contexte`, `/book-distill`, `/tech-article`, `/code-mentor`, `/skill-builder`, `/rediger-cir` — ou se déclenchent automatiquement quand la demande correspond à leur description.

### Bootstrap d'une machine

Au-delà des skills, ce dépôt installe aussi la **config Claude Code** (méthodo, réglages, statusline, templates de mémoire) — un poste opérationnel en deux commandes :

```bash
git clone https://github.com/ohugonnot/claude-skills.git ~/claude-skills
bash ~/claude-skills/bootstrap.sh
```

`bootstrap.sh` symlinke la config et les skills depuis le repo (source de vérité unique, zéro dérive) et copie le template de profil dans `~/.claude/rules/profil.md`. Idempotent, il sauvegarde tout fichier réel avant de le remplacer. Détail dans [`config/`](config/).

Restent locaux et jamais publiés : la mémoire perso, l'allowlist de permissions, l'auth (gh, MCP). Les fichiers `*.example` montrent quoi remplir.

## Garanties communes

- **Propose-only sur git** : aucun skill ne commit, push ou merge sans validation explicite de l'utilisateur.
- **Reviewer ≠ auteur** : le code est toujours relu par un agent qui ne l'a pas écrit.
- **Zéro hardcode projet** : labels, branche cible, scopes de commit, langue — découverts live dans chaque repo.
- **Versionnés** : chaque skill porte un `skill_version` semver et son `CHANGELOG.md`.

## Notes

- Chaque skill garde son `CHANGELOG.md` et, pour feature-loop/senior-review, un `lessons.md` (leçons distillées run après run, anonymisées).
- Avant chaque commit d'un skill : `python3 scripts/check_release.py` (versions alignées entre `plugin.json`, la marketplace, `skill_version` et le CHANGELOG ; liens `reference/` et renvois `§` qui existent ; ni tiret cadratin ni mot de la liste privée dans le texte ajouté). Sortie non nulle = ne pas committer ; `--no-denylist` seulement sur décision humaine.
- L'historique `.archive/` (versions antérieures, données nommées) n'est volontairement pas publié.

## Auteur

[Odilon Hugonnot](https://www.web-developpeur.com/) — développeur full-stack senior. Sur le même site : [21 cours interactifs gratuits](https://www.web-developpeur.com/apprendre/) (dont [coder avec l'IA sans devenir un vibe codeur](https://www.web-developpeur.com/apprendre/coder-avec-ia/)), un [blog technique](https://www.web-developpeur.com/blog/) et la [bibliothèque de fiches de lecture](https://www.web-developpeur.com/bibliotheque/) que `book-distill` alimente.
