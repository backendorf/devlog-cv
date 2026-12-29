#!/usr/bin/env bash
# Gera as bibliotecas servidas pelo próprio site, nas versões fixadas em package-lock.json:
#   pub/css/tailwind.css         só as classes usadas nas páginas, mais a declaração da fonte
#   pub/js/alpine.min.js         cópia do pacote npm
#   pub/fonts/inter-latin.woff2  fonte Inter, só caracteres latinos
# Rodar com `npm run assets` depois de mudar classes nas páginas ou a versão das bibliotecas.
# O resultado fica no git, para o site funcionar mesmo se a Cloudflare servir a raiz sem build.
set -euo pipefail
cd "$(dirname "$0")/.."

mkdir -p pub/js pub/fonts
node_modules/.bin/tailwindcss -c scripts/tailwind.config.js -i scripts/tailwind.css -o pub/css/tailwind.css --minify
version=$(node -p "require('./node_modules/alpinejs/package.json').version")
{ echo "/*! Alpine.js v$version | MIT License | https://alpinejs.dev */"; cat node_modules/alpinejs/dist/cdn.min.js; } > pub/js/alpine.min.js
inter=node_modules/@fontsource-variable/inter
cp "$inter/files/inter-latin-wght-normal.woff2" pub/fonts/inter-latin.woff2
cp "$inter/LICENSE" pub/fonts/LICENSE.txt
