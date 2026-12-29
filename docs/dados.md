# DEVLOG: dados e privacidade

Todos os JSON têm um schema em `schemas/`, conferido por `scripts/validate.py`. Os campos exatos estão lá; aqui fica o que o schema não diz.

## Princípios

1. **Negar por padrão.** Nada do trabalho em repos de terceiros vai ao site sem regra explícita.
2. **Publicação por lista de permissão**, em `scripts/build.sh` e em `functions/_middleware.js`.
3. **Fonte única.** Cada informação mora em um arquivo só.

## O que pode ir ao site

| Pode | Não pode |
|---|---|
| Mês e nome público do projeto, definido pelo autor | Nome real de repo ou de cliente (salvo se for o nome público) |
| Skills de `skills.json` | Título de PR, mensagem de commit, link de repo privado |
| Resumo técnico do projeto, revisado no PR | Números, valores e dados comerciais |
| Nota escrita pelo autor | Conteúdo das autoavaliações e contagens de PRs |

Funcionalidades e integrações do cliente podem aparecer no resumo (decidido em 2026-12-19).

## Limites

- A Cloudflare recebe uma cópia do repo inteiro a cada build, inclusive `private/`.
- Se o repo ficar público, `private/` fica pública junto, com todo o histórico.
- A senha é compartilhada com recrutadores. O que eles não podem ler fica fora do site.

## Arquivos públicos

### `cv.json`

Textos do CV, em pt e en. Cursos e certificações não ficam aqui: vêm de `timeline.json`. `meta.updated` alimenta a "Última atualização", e a validação reprova se for anterior ao último commit do arquivo.

### `timeline.json`

Fonte única de carreira, certificações, cursos, eventos e vídeos.

- `date` é a data real e serve para ordenar. A tela mostra só mês e ano; `precision: "year"` mostra só o ano.
- `type` segue este critério (decidido em 2026-12-19):
  - `certificate`: credencial difícil de obter, como exame ou micro-certificação da Adobe
  - `course`: curso, trilha ou nivelamento concluído, mesmo com certificado e código
  - `event`: certificado de presença ou participação
  - `career`: marco de carreira
  - `video`: vídeo do canal do autor no YouTube, com título e data de lá
- `show_in` (`cv`, `ats`, `timeline`) decide onde o item aparece; `relevance: 3` gera aviso na autoavaliação quando o item é posterior à última revisão do CV. Curso com `["ats", "timeline"]` fica fora do CV, mas pode entrar no PDF de uma vaga.
- `image` fica em `pub/img/certs/`, com nome igual ao `id`, até cerca de 200 KB, sem dado pessoal além do nome.

### `portfolio.json`

- `sections` agrupa os projetos: `cases` (com foto) e `rows` (só texto).
- Cada afirmação vem dos relatórios, do CV ou do autor. Nada de número, resultado ou adjetivo sem registro.
- A validação reprova imagem que não existe, a não ser que o item tenha `pending: true`.

### `skills.json`

Vocabulário amplo de propósito, para a coleta reconhecer mais coisas. **Estar na lista não autoriza a aparecer no CV:** lá só entra o que o autor mais usou, segundo os relatórios. Skills comportamentais (`category: soft`) só são marcadas pelo autor, e a validação as recusa em `monthly/`.

### `monthly/`

Resumo público de cada mês, derivado dos relatórios privados e da allowlist **atual**.

- Só aparece projeto com texto em `project_summaries`. Mês sem nenhum não é publicado, salvo se tiver `note`.
- `note` é escrita pelo autor e nunca é apagada pelos geradores.
- `personal_projects` e `project_skills` são preenchidos por script.
- `index.json` lista os meses e fica no git. Se dois PRs conflitarem nele, regenerar com `python3 scripts/publish.py --sem-resumo`.

## Arquivos privados

### `private/allowlist.json`

Liga o repo real ao nome público. É opcional: repo fora dela entra só no relatório privado.

```json
{
  "empresa-x/loja-web": {
    "project": "Loja Web",
    "stack": ["magento", "php"],
    "publish": true
  }
}
```

- `stack` usa ids de `skills.json` e é declarada pelo autor.
- `personal: true` marca projeto pessoal.
- `timeline: false` mantém o projeto autorizado no CV e no portfólio, mas fora da timeline.
- `source: "gitlab"` indica projeto importado à mão (ver [automacao.md](automacao.md)).
- Repos com o mesmo nome público viram um projeto só.

### `private/reports/`

Relatório completo de cada mês: `.json` com os dados e `.md` gerado a partir dele. Guarda frentes de trabalho, skills, contagens, tamanho das entregas, revisões e as respostas das autoavaliações. Não guarda textos originais de PR ou commit. O nome do repo ou do cliente pode aparecer aqui (decidido em 2026-12-17).

### `private/pdi.json`

Metas escritas pelo autor. Cada uma tem prazo, evidência esperada e uma pergunta própria. `every_week` faz a pergunta toda semana; `done` tira a meta da autoavaliação.

### Outros

Os demais arquivos estão descritos em `private/README.md`.
