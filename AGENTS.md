# AGENTS.md

Regras para agentes de IA no DEVLOG (CV, portfólio, timeline e PDI). Comece pelo [README](README.md) (arquitetura, comandos, publicação). Estado e pendências: [PLANO.md](PLANO.md).

Leia antes de mexer em:

- dados, allowlist ou qualquer coisa que vá ao ar: [docs/dados.md](docs/dados.md)
- workflows, coleta, IA ou CV por vaga: [docs/automacao.md](docs/automacao.md)
- textos ou telas: [docs/conteudo-e-visual.md](docs/conteudo-e-visual.md)

## Onde fica cada coisa

| Caminho | O que é |
|---|---|
| `index.html`, `cv.json` | CV, perfil único; é também a versão para ATS e PDF |
| `portfolio.html`, `portfolio.json` | Portfólio: página e dados |
| `timeline.html`, `timeline.json` | Timeline; fonte única de cursos, certificações, carreira, eventos e vídeos |
| `monthly/` | Resumo público de cada mês; só os geradores escrevem ali |
| `skills.json`, `schemas/` | Vocabulário de skills e JSON Schemas |
| `pub/` | CSS, JavaScript, fonte e imagens (`pub/img/certs/`: certificados) |
| `private/` | Relatórios, allowlist, PDI e respostas; nunca publicada (ver `private/README.md`) |
| `functions/_middleware.js` | Lista de permissão e senha, a cada requisição |
| `scripts/`, `tests/`, `.github/workflows/` | Automações, validação e testes |

## Regras que não podem ser quebradas

**Privacidade**

1. `private/` nunca é publicada.
2. Trabalho feito em repo de terceiros só vai ao site se o projeto estiver em `private/allowlist.json` com nome público e `publish: true`.
3. Títulos, descrições, arquivos, links e números de PR e mensagens de commit não são gravados em lugar nenhum, nem em `private/`.
4. Arquivo novo que deva ir ao ar entra em **dois** lugares: `scripts/build.sh` e `functions/_middleware.js`.
5. A senha fica só no secret `SITE_PASSWORD` da Cloudflare: nunca no repo, no chat ou no código das páginas.
6. Todo arquivo publicado é legível por quem tem a senha. Item privado não vai em arquivo público.
7. O que entra no git fica no histórico. Na dúvida, não commitar.
8. A documentação não cita nome, contato, endereço do site, cliente nem projeto do autor. O que for pessoal vai para `private/`.

**Conteúdo**

1. Nunca inventar cargo, número, resultado ou competência.
2. Mudança no CV (texto, título ou stack) passa pelo autor antes.
3. Tecnologia sem experiência profissional não é citada no texto do CV. Só aparece como curso.
4. Nunca remover imagem de projeto do portfólio. Se o arquivo não existir, manter o caminho.
5. A IA nunca escreve autoavaliações nem campos preenchidos pelo autor.

**Processo**

1. Automação não altera o CV e não publica sem PR revisado.
2. Durações e datas de atualização são calculadas, nunca texto fixo. Ao editar `cv.json`, atualizar `meta.updated`.
3. Manter o site estático e simples; não recriar perfis de CV nem `ats.html`.

## Antes de concluir

1. `npm run assets`, se mudou classe do Tailwind nas páginas (gera `pub/css/tailwind.css`, `pub/js/` e `pub/fonts/`; não editar à mão)
2. `bash scripts/build.sh`
3. `python3 -m pytest -q tests`
4. `python3 scripts/validate.py --dist dist`, **depois do commit** (compara `meta.updated` com o git)
5. `node scripts/ats_check.js dist`, se o CV mudou
6. Olhar as páginas alteradas em um navegador, no computador e no celular
7. Atualizar a documentação afetada. Registrar a regra em vigor, não o histórico, que já está no git
