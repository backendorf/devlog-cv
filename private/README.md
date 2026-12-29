# private/

Nada nesta pasta é publicado no site (ver `docs/dados.md`). O build copia só uma lista de permissão e recusa qualquer arquivo daqui.

**"Não publicado" não é "secreto".** O conteúdo fica no histórico do git e é visível para quem tem acesso ao repositório. Por isso, use sempre uma cópia privada; a coleta se recusa a rodar em repositório público.

Os modelos (`*.example.json`) usam nomes fictícios. Copie sem o `.example` e edite:

- `allowlist.json`: repos reais → nome público do projeto, stack e permissão de publicação. Sem ele, nada vai ao site.
- `pdi.json`: suas metas, usadas nas perguntas da autoavaliação semanal.
- `sources.json`: opcional, só para fixar outro login de autor ou a validade de um token.

Criados pelas automações ou por você:

- `reports/`: relatórios mensais completos (`.json` e `.md`)
- `reviews/`: respostas das autoavaliações, copiadas literalmente das issues
- `vagas/`: descrições de vagas (opcional)
- `respostas-portfolio.md`: opcional; uma linha `- ` por informação sobre projetos sem registro no Git, usada na comparação com vagas
