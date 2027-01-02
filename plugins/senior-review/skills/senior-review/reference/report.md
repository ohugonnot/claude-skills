# Étape 6 — Format du rapport

Rapport structuré, concis, **commente le code jamais l'auteur**, chaque finding avec `file:line` + raison + fix concret + confiance (+ preuve de vérif si critique) :

```markdown
# Revue — <cible> (<N fichiers, M LOC>)

## Spec-coverage
<Le diff fait-il ce que le ticket #<id> demande ? — Oui / Partiel (gaps listés) / Hors-sujet>
<Scope creep éventuel : modifs hors ticket>
<Décisions non spécifiées : choix de l'implémentation que le ticket ne précisait pas, ou "aucune">

## 🔴 Bloquants (N)   <vrais merge-blockers — sinon "aucun">
1. <constat> — `file.go:42` (confiance: haute) — preuve: <vérif> — fix: <concret>

## 🟡 Importants (N)
…

## 🔵 Mineurs / suggestions (N inline, +K en plus non listés)
…

## 👍 Bien vu (≤2)
…

## Non couvert   <sinon "rien">
<dimension sans relecteur valide, ou reste non vérifié d'un rapport partiel, et pourquoi (planté, muet, plafond)>

## À savoir (≤ 10, les plus utiles d'abord)   <sinon "rien">
<faits de la section « Hors findings » des relecteurs, et fait exact d'un finding écarté comme défaut : vérifiés, dédupliqués, une ligne, `file:line` ; leurs décisions vont sous Spec-coverage>
<au-delà de 10 : le chemin du fichier hors dépôt qui porte la liste entière, jamais un simple compte>

## Verdict
<approve | request-changes | needs-discussion> — <1 phrase>
Métriques: lint <…> · typecheck <…> · tests <…/…> · SAST <…> · coût: <ligne `cost:` imprimée par `log_run.py log`>
<ligne `lisible: …` imprimée par `log_run.py log`, telle quelle ; chaque `BLOQUE` restant est aussi un 🔴 ci-dessus, avec son fichier et sa ligne>
<chaque ligne `RESTE` (ancien code retouché, encore au-dessus d'un seuil : jamais un 🔴) ; chaque ligne `DEROGE` avec sa raison, et la ligne `ATTENTION` s'il y en a une ; rien si aucune>
```
