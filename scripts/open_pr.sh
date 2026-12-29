#!/usr/bin/env bash
# Commita os arquivos gerados numa branch e abre (ou atualiza) o PR para a main.
# Uso: scripts/open_pr.sh <branch> <título> <corpo>
# PR_PATHS: pastas a commitar (padrão: private/reports private/reviews monthly).
# Idempotente: a branch é recriada a partir da main a cada execução e o PR existente é reaproveitado.
# Requer GH_TOKEN (GITHUB_TOKEN do workflow) e GITHUB_REPOSITORY.
set -euo pipefail

branch="$1"; title="$2"; body="$3"

read -r -a paths <<< "${PR_PATHS:-private/reports private/reviews monthly}"
for p in "${paths[@]}"; do [ -e "$p" ] && git add -A "$p"; done
if git diff --cached --quiet; then
  echo "Nada mudou; nenhum PR."
  exit 0
fi

git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git checkout -B "$branch"
git commit -q -m "$title"
git push -q --force origin "$branch"

owner="${GITHUB_REPOSITORY%%/*}"
open=$(gh api "repos/$GITHUB_REPOSITORY/pulls?head=$owner:$branch&state=open" --jq 'length')
if [ "$open" = "0" ]; then
  gh api "repos/$GITHUB_REPOSITORY/pulls" -f title="$title" -f head="$branch" -f base=main -f body="$body" --jq '.html_url'
else
  echo "PR já aberto para $branch; atualizado pelo push."
fi
