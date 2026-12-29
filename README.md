# DEVLOG - CV, portfólio, timeline e PDI

Site estático, protegido por senha. O repositório também guarda as automações que transformam commits e PRs em relatórios mensais de trabalho, usados no CV, na timeline e no PDI (plano de desenvolvimento individual).

## Arquitetura

```text
GitHub (tokens só de leitura)
   │  coleta mensal (scripts/worklog.py + Gemini)
   ▼
private/reports/ ──── allowlist ────► monthly/ ─┐
(completo, nunca publicado)      (mínimo)       │
                                                ▼
                     cv.json, timeline.json ► HTML estático
                                                │ scripts/build.sh ► dist/
                                                ▼
                     Cloudflare Pages: functions/_middleware.js
                     (lista de permissão + senha) ► visitante
```

| Parte | Tecnologia |
|---|---|
| Páginas | HTML, Tailwind CSS e Alpine.js, sem framework nem bundler |
| Dados | JSON validado por JSON Schema (`schemas/`) |
| Senha e acesso | Cloudflare Pages Functions |
| Automação | Python e Node, em GitHub Actions |
| IA | Gemini, só para resumir e escolher, com a saída conferida por script |

## Como usar

Tudo roda no GitHub e na Cloudflare; não é preciso instalar nada.

### 1. Criar a sua cópia, privada

Clique em **Use this template → Create a new repository** e escolha **Private**. **Não use fork:** fork de repositório público também é público, e as automações gravam relatórios de trabalho em `private/`. Por segurança, a coleta se recusa a rodar em repositório público.

### 2. Colocar os seus dados

O modelo vem com uma pessoa fictícia. Edite pelo próprio GitHub `cv.json`, `timeline.json` e `portfolio.json`, e troque as imagens de `pub/img/`. Ao mudar o CV, atualize também a data em `meta.updated`. Os meses de exemplo em `monthly/` somem quando o seu primeiro relatório é publicado; se não quiser esperar, apague os arquivos e deixe `monthly/index.json` com `{"months": []}`. Para liberar projetos no site, copie `private/allowlist.example.json` para `private/allowlist.json`; para usar metas na autoavaliação, faça o mesmo com `private/pdi.example.json`. Os formatos estão em [docs/dados.md](docs/dados.md).

### 3. Publicar na Cloudflare Pages

Em Workers & Pages, crie um projeto do Pages ligado ao repositório, com a branch `main` como produção:

| Configuração | Valor |
|---|---|
| Build command | `bash scripts/build.sh` |
| Build output directory | `dist` |
| Secret `SITE_PASSWORD` | Uma senha longa, em Production e Preview |

Sem o secret, o site responde 503. Mudar a senha só vale a partir da publicação seguinte e encerra todos os acessos. Um link com `?pwd=SENHA` no final entra direto.

### 4. Configurar as chaves no GitHub

Em Settings → Secrets and variables → Actions:

| Secret | Obrigatório | O que é |
|---|---|---|
| `GH_TOKEN_<NOME>` | Para os relatórios | Token fine-grained só de leitura (Metadata, Contents e Pull requests). Um por conta ou empresa |
| `GOOGLE_API_KEY` | Para os textos e as vagas | Chave do Gemini |
| `AUTHOR_EMAILS` | Não | E-mails antigos de commit, separados por vírgula |

Em Settings → Actions → General, ative "Allow GitHub Actions to create and approve pull requests".

Colete só o que você tem autorização para usar. Os títulos e as descrições de PRs vão para o Gemini.

### 5. Rodar

Na aba Actions, em Run workflow:

| Workflow | Para quê |
|---|---|
| Relatório mensal | O mês anterior. Marque `dry_run` na primeira vez, para só ver o resultado no log |
| Coleta retroativa | Meses passados, até 4 por vez |
| Autoavaliação semanal | A issue com as perguntas da semana |
| CV ATS para uma vaga (PDF) | Cole a descrição da vaga e baixe o PDF, com a avaliação de cada requisito |

Os relatórios chegam como PR. Revise e faça o merge: a Cloudflare publica sozinha. Depois disso, o mensal e o semanal rodam pelo calendário.

## Como mudar o site

Edite pelo GitHub, em uma branch nova, e abra um PR:

- A Cloudflare publica uma prévia da branch, com a mesma senha.
- Se uma página mudou, o workflow "Atualizar CSS e bibliotecas" gera o CSS e grava na branch.
- As verificações rodam em todo PR: formato dos dados, privacidade, testes e leitura do CV por sistemas de recrutamento (ATS).

O merge na `main` publica.

## Decisões de projeto

- **Negar por padrão.** O histórico de trabalho vem de repositórios privados de terceiros. Um projeto só chega ao site se estiver liberado na allowlist, e um arquivo só é servido se estiver na lista de permissão.
- **Duas barreiras na publicação.** O build copia apenas o que está listado, e o middleware repete a checagem a cada requisição. A segunda existe porque a primeira depende de configuração no painel.
- **Senha no servidor, sem banco.** O cookie leva a validade e um HMAC dela, com a senha como chave. Não há sessão a guardar, e trocar a senha invalida tudo.
- **IA não escreve o CV.** Ela agrupa entregas, resume o mês e escolhe a ordem do que já existe. Contagens vêm de script, citações são conferidas e o que sai das listas é descartado.
- **Nada automático vai ao ar.** Toda saída das automações chega por PR e depende de revisão.
- **Site estático.** Três páginas e poucos dados não justificam framework. O custo é alguma repetição entre elas.

## O que dá para reaproveitar

As ferramentas não dependem de quem as usa: login e autoria vêm dos tokens, e o conteúdo fica em JSON.

| Ferramenta | O que faz | Do que precisa |
|---|---|---|
| Relatório mensal | Transforma PRs e commits de vários tokens em um relatório por projeto | `GH_TOKEN_<NOME>`; `GOOGLE_API_KEY` para os textos |
| Autoavaliação semanal | Abre uma issue com os dados da semana e perguntas ligadas às suas metas | `GH_TOKEN_<NOME>`, `private/pdi.json` |
| CV por vaga | Gera um PDF que reordena o CV para uma vaga, sem inventar nada | `cv.json`, `GOOGLE_API_KEY` |
| Avaliação de vaga | Compara cada requisito com o CV e com todo o histórico, citando a origem | `cv.json`, `GOOGLE_API_KEY` |
| Checagem de ATS | Confere que o CV sai como texto legível | `cv.json` |
| Site com senha | Protege um site estático na Cloudflare Pages | `SITE_PASSWORD` |

**São dados, não ferramenta:** `private/`, `cv.json`, `timeline.json`, `portfolio.json`, `monthly/` e `pub/img/`. Aqui são todos fictícios.

## Documentação

| Arquivo | Para quê |
|---|---|
| [docs/dados.md](docs/dados.md) | Formato dos dados, privacidade e o que pode ir ao site |
| [docs/automacao.md](docs/automacao.md) | Workflows, coleta, uso de IA e CV por vaga |
| [docs/conteudo-e-visual.md](docs/conteudo-e-visual.md) | Regras de texto e de design das três páginas |
| [PLANO.md](PLANO.md) | O que falta nas ferramentas |
| [AGENTS.md](AGENTS.md) | Regras para agentes de IA que trabalham no repositório |

Licença [MIT](LICENSE). O código foi desenvolvido com apoio de agentes de IA, com direção e revisão humanas por PR.
