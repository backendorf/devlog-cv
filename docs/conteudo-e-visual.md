# DEVLOG: conteúdo e visual

Regras de texto e design das três páginas.

## Princípios

1. **Verdade antes de impressão.** Só entra o que o autor sustenta em uma entrevista.
2. **Dizer o que foi feito**, em tópicos curtos e concretos, sem adjetivo, clichê nem tom de vendedor.
3. **Lista, nunca bloco de texto**, para detalhes.
4. **Menos itens, mais relevantes.**

## CV

- **"Sobre":** geral, sobre toda a trajetória, sem projeto, cliente nem período.
- **Stack:** só o que o autor mais usou, pelos meses de evidência nos relatórios.
- **Experiências:** um tópico por frente ou projeto em `descriptions`, com detalhes em `items`. Saem dos relatórios e dos projetos liberados, quando houver.
- **Certificações e cursos:** certificações e só cursos que servem para qualquer stack, agrupados por `courseGroups()`.
- O PDF sai por `window.print()`, em A4 e coluna única.

## Portfólio

- É a página visual: sempre que houver foto, exibir, e grande.
- Usa a largura total. É a única tela fora da coluna estreita (confirmado em 2026-12-28).
- Todo item com foto usa o mesmo formato, um por linha: foto em 2/3 da largura e texto ao lado, alternando de lado (no celular, foto em cima), na ordem de `portfolio.json`. Vale também para reconhecimentos. Os sem foto vão para colunas de texto.
- `pending: true` marca foto ainda não enviada, que aparece sozinha quando o arquivo existir. **Nunca remover a imagem de um projeto.**
- Imagens em WebP, com até 1920 px de largura.
- `captured` (AAAA-MM) mostra a legenda "Página inicial em …", porque a loja pode ter mudado depois.
- O período vem de `monthly/`, pelo nome do projeto, ou de `period`, informado pelo autor.
- Captura de sistema interno não pode mostrar dados de clientes.

## Timeline

- Mostra mês e ano, nunca o dia, e nenhum texto de validade.
- Descrições e resumos aparecem com uma frase por item (`lines()`). Cada frase precisa fazer sentido sozinha.
- `timeline.html#certificate` e `#course` abrem a lista já filtrada; o CV usa esses links, que não saem no PDF.
- Título clicável: com `link`, abre a credencial ou a página, com um ícone ao lado; só com `image`, abre a imagem do certificado. O código da credencial só aparece quando não há link.
- No trabalho do mês, cada projeto mostra o resumo e as próprias skills. Projeto pessoal leva a marca "Projeto pessoal" e tem filtro próprio.
- Os projetos pessoais exibidos são escolhidos na allowlist (`timeline: false` esconde).
- Uma nota no topo diz que os resumos mensais são gerados por IA.

**Mostrador de anos.** A partir de 1280 px, fica fixo na borda esquerda, em duas colunas:

- O ano e o mês do item na linha de leitura ficam no centro; os outros diminuem e somem com a distância.
- O mês é sempre menor que qualquer ano. A coluna de meses é contínua: depois de janeiro vem dezembro do ano anterior.
- No fim da página, a linha de leitura desce para que os últimos itens também passem.
- Abaixo de 1280 px, vira uma faixa no topo com os anos lado a lado.
- Clicar em um ano leva até ele.

## Visual

O padrão é o da timeline, com classes comuns em `pub/css/style.css`:

- Inter, cinzas slate, fundo branco, coluna `max-w-3xl` centralizada.
- Títulos de seção e rótulos em caixa alta espaçada (`.cv-section > h2`, `.ds-label`).
- Data acima do título, detalhes em `text-sm text-slate-600`, skills separadas por " · ".
- Linha vertical com marcador nas experiências (`.rail`), escondida no PDF.

Sem cores de destaque, gradientes, animações, pílulas, emojis, ícones decorativos ou placeholders.

**Exceção:** na timeline, cada tipo tem um ícone e uma cor sóbria, só no marcador e no rótulo, repetidos nos filtros como legenda.

| Tipo | Ícone | Cor |
|---|---|---|
| Carreira | Maleta | Quase preto |
| Trabalho do mês | Código | Azul |
| Certificação | Selo | Verde |
| Curso | Livro | Cinza |
| Evento | Calendário | Roxo |
| Vídeo | Player | Terracota |

A tela de senha fica em `functions/_middleware.js` e não carrega nada externo: título, uma frase, campo e botão.

## Idiomas e dependências

As três páginas têm pt e en, com a escolha guardada em `localStorage` (`lang`); sem escolha, segue o navegador. Tailwind, Alpine.js e a fonte Inter são servidos pelo próprio site, com versão fixada em `package-lock.json` e gerados por `scripts/assets.sh`. As páginas não carregam nada de fora.

O site não deve ser indexado: `robots.txt`, a meta tag `robots` e o cabeçalho `X-Robots-Tag` bloqueiam.
