#!/usr/bin/env bash
# Build de publicação para a Cloudflare Pages.
#
# Copia para dist/ SOMENTE os arquivos listados abaixo (lista de permissão).
# Qualquer arquivo fora da lista não é publicado: private/, *.md, scripts/, .github/ etc.
# Para publicar um arquivo novo, ele precisa ser acrescentado aqui de propósito.
#
# Configuração no painel da Cloudflare Pages:
#   Build command:          bash scripts/build.sh
#   Build output directory: dist
set -euo pipefail

cd "$(dirname "$0")/.."

PUBLISH=(
  index.html
  portfolio.html
  timeline.html
  cv.json
  timeline.json
  portfolio.json
  skills.json
  monthly
  robots.txt
  _headers
  pub
)

rm -rf dist
mkdir -p dist

for item in "${PUBLISH[@]}"; do
  if [ ! -e "$item" ]; then
    echo "ERRO: '$item' está na lista de publicação mas não existe." >&2
    exit 1
  fi
  cp -R "$item" dist/
done

# Lista de meses da timeline: refeita aqui a partir dos arquivos. Também fica no git (monthly/index.json),
# para funcionar mesmo se a Cloudflare Pages servir a raiz do repo sem este build; os geradores a mantêm em dia.
python3 - <<'PY'
import json, pathlib
d = pathlib.Path("dist/monthly")
d.mkdir(parents=True, exist_ok=True)
months = sorted(p.stem for p in d.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9].json"))
(d / "index.json").write_text(json.dumps({"months": months}, indent=2) + "\n", encoding="utf-8")
PY

# Trava: nada privado ou interno pode chegar ao dist/, mesmo que alguém o acrescente à lista.
forbidden=$(find dist \( -path 'dist/private*' -o -name '*.md' -o -path 'dist/scripts*' -o -path 'dist/.github*' -o -name '.*' \) -print)
if [ -n "$forbidden" ]; then
  echo "ERRO: arquivos que não podem ser publicados foram encontrados em dist/:" >&2
  echo "$forbidden" >&2
  exit 1
fi

echo "Publicação gerada em dist/ ($(find dist -type f | wc -l | tr -d ' ') arquivos)."
