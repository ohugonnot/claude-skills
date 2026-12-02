# Cas git rares

## Scinder une MR

Quand une partie dépend d'un autre déploiement ou d'un autre relecteur :

1. Nouveau ticket, branche depuis la base à jour, `git cherry-pick` des commits qui partent, gate relancée sur la nouvelle branche.
2. Les retirer de la branche d'origine (`git rebase --onto <commit>^ <commit>`), relancer sa gate et pousser avec `--force-with-lease`, jamais `--force`. Réécrire une branche déjà poussée se demande.
3. Chaque MR reprend sa description et ses preuves : rien ne doit citer ce qui est parti.

## Lire les retours non résolus d'une MR

GitLab : `glab mr view N --unresolved -P 100`, puis `-p 2`, `-p 3` tant que la page est pleine.

GitHub : la conversation par `gh pr view N --comments`. Les fils de revue en ligne par GraphQL, seule route qui dit si un fil est résolu ; `{owner}` et `{repo}` sont remplis par `gh` depuis le dépôt courant :

```bash
gh api graphql --paginate -F owner='{owner}' -F repo='{repo}' -F number=N -f query='
query($owner: String!, $repo: String!, $number: Int!, $endCursor: String) {
  repository(owner: $owner, name: $repo) { pullRequest(number: $number) {
    reviewThreads(first: 100, after: $endCursor) {
      pageInfo { hasNextPage endCursor }
      nodes { isResolved comments(first: 100) { nodes { author { login } body path line } } }
    } } } }' --jq '.data.repository.pullRequest.reviewThreads.nodes[] | select(.isResolved | not)'
```

Un fil de plus de 100 commentaires est tronqué : le signaler plutôt que le croire complet.
