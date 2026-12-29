# DEVLOG: automação

Scripts em `scripts/`, executados por GitHub Actions. Tudo o que altera arquivos sai como PR; nada é publicado sem merge.

## Workflows

| Workflow | Quando | Saída |
|---|---|---|
| `validate.yml` | Todo PR e segunda | Schemas, integridade, privacidade, testes e ATS |
| `weekly-review.yml` | Segunda, 07:41 em Brasília | Issue de autoavaliação |
| `monthly-report.yml` | Dia 1, 06:23 em Brasília | PR com o relatório do mês anterior |
| `assets.yml` | Quando uma página muda | CSS e bibliotecas gravados na branch, ou PR se for na `main` |
| `publish.yml` | Todo dia, 06:17, e quando a allowlist muda | PR com `monthly/`, se mudou |
| `backfill.yml` | Manual, até 4 meses por vez | PR com meses passados |
| `ats-vaga.yml` | Manual, por vaga | Artefato com o PDF do CV e a avaliação |

O GitHub pode atrasar os agendamentos em algumas horas.

## Segredos e variáveis do GitHub

| Nome | Uso |
|---|---|
| `GH_TOKEN_<NOME>` | Uma fonte de coleta por secret. Token fine-grained, só leitura: Metadata, Contents e Pull requests |
| `AUTHOR_EMAILS` | E-mails antigos de commit do autor, separados por vírgula. Sem ele, PRs feitos com eles são descartados |
| `GOOGLE_API_KEY` | Gemini. Sem ela, o relatório sai sem frentes de trabalho |
| `GEMINI_MODEL`, `GEMINI_SUMMARY_MODEL` | Opcionais. Por padrão, o script escolhe o modelo estável mais recente; `auto-lite` usa o flash-lite, com cota própria |

O repo precisa permitir que Actions criem PRs (Settings → Actions → General).

## Autoavaliação semanal

`weekly.py` abre uma issue com os dados da semana, o compromisso da semana anterior, as perguntas fixas, uma pergunta sobre decisão técnica e as metas do PDI. A pergunta própria aparece nas duas metas de prazo mais próximo e nas `every_week`.

O autor responde em comentário. O relatório mensal copia as respostas **literalmente** para `private/reviews/`; nenhuma IA as escreve ou resume. A semana pertence ao mês da sua quinta-feira. A issue também avisa sobre token perto de expirar, fonte com falha e CV defasado.

## Relatório mensal

1. `worklog.py` coleta com cada token tudo o que ele alcança e remove duplicatas.
2. `ai_summary.py` agrupa as entregas em frentes de trabalho.
3. O script calcula pesos, skills novas e contagens.
4. `month_summary.py` escreve um parágrafo por projeto público.
5. A trava de privacidade roda, e `open_pr.sh` abre o PR.

Refazer um mês sobrescreve os arquivos dele, sem duplicar PR. Mês já completo é pulado; `force` refaz.

### O que conta como trabalho do autor

- Autoria pelo login dos tokens, por `AUTHOR_EMAILS` ou pelo nome do autor do commit.
- PR sem commit dele (como promoção de `develop` para `main`) e commit de merge ficam fora.
- Linhas de terceiros não contam: `vendor/`, `node_modules/`, lockfiles, minificados, binários e módulos de fornecedores.
- Em repo pessoal sem PR no mês, a coleta lê também o README, a lista de arquivos e até 6 arquivos de configuração, só em memória. **Repo de cliente nunca tem o código lido.**

### Limites da coleta

- Só alcança o que algum token acessa hoje. Repos de empregos anteriores podem estar fora.
- A busca de commits só vê a branch padrão, até 1.000 resultados por busca.
- Fonte com falha é marcada como incompleta, em vez de aparecer como mês vazio.
- Não há coletor de GitLab. Os projetos de lá foram importados à mão e são mantidos quando um mês é refeito (`kept_projects` em `worklog.py`).

## Uso de IA

O Gemini recebe os textos em memória, sem e-mails, telefones, CPF, CNPJ, links, tokens nem hashes. Nomes de pessoas não são detectados. O script confere a resposta:

| Tarefa | O que o script descarta |
|---|---|
| Frentes de trabalho | Frente genérica, item inexistente, skill fora de `skills.json`, links e números de PR |
| Resumo público do projeto | Link, número de PR, porcentagem, valor, número de 3+ dígitos, primeira pessoa, nome não público |
| CV por vaga | Tudo o que não estiver nas listas fechadas |
| Avaliação de vaga | Citação que não exista no CV ou na base |

Se um modelo falha ou esgota a cota, o projeto vai ao reserva. Falha em um projeto não derruba os outros.

Não verificado: no uso gratuito, o Google pode usar o conteúdo enviado para melhorar produtos.

## CV por vaga

`ats-vaga.yml` recebe a vaga (texto colado ou arquivo em `private/vagas/`), um nome opcional e o idioma. O CV publicado não muda.

1. `vaga_input.py` lê a entrada e corrige o nome.
2. `ats_tailor.py` pede à IA só escolhas sobre o que já existe: palavras-chave entre as skills mais usadas (stack do CV ou 6+ meses nos relatórios), ordem das descrições e cursos exibidos. Nenhum texto do PDF é escrito pela IA.
3. `ats_pdf.js` aplica as escolhas em `index.html` e imprime o PDF.
4. `ats_review.py` compara cada requisito com o CV.

A avaliação procura o que faltou no CV em toda a base (`knowledge_base.py`: relatórios, skills, timeline, portfólio e respostas). "Na base, fora do CV" é sugestão para o autor, nunca mudança automática. O PDI não entra, por ser plano, e projeto não liberado aparece sem nome.

**Não há nota geral, de propósito.** Não existe nota universal de ATS, e as contagens da IA variam entre execuções. Vale ler a tabela, não o número.

`ats_check.js` é a parte determinística: confere que todo o conteúdo do CV aparece como texto. Por isso, o texto impresso precisa continuar completo e em ordem de leitura.

## Convenções dos workflows

- Permissões mínimas por job, `concurrency` e `timeout-minutes`.
- Actions fixadas por SHA e dependências por versão.
- Workflow que usa token de leitura nunca dispara por `pull_request`.
- A coleta se recusa a rodar se o repositório for público: relatório, issue e log ficariam à vista de todos.
- Os que coletam aceitam `dry_run`, que só mostra o resultado no log.
