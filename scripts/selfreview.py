"""Autoavaliação semanal: issue no próprio repositório e cópia literal das respostas (docs/automacao.md).

A automação abre a issue com os dados da semana e as perguntas, e depois copia LITERALMENTE os
comentários do autor para private/reviews/AAAA-Www.md. Ela nunca escreve, resume ou interpreta
as respostas: só as separa pelas perguntas (títulos), para o relatório mensal listar decisões,
evidências por meta do PDI e se o compromisso da semana anterior foi cumprido.

Metas do PDI: private/pdi.json (opcional, escrito pelo autor). Sem ele, a pergunta das metas não aparece.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import requests

API = "https://api.github.com"
LABEL = "autoavaliacao"
# (chave, título curto usado no modelo de resposta, pergunta). Ordem da issue.
SECTIONS = [
    ("fiz", "Fiz o que quis mudar?", "Cumpri o que quis mudar na semana anterior? (sim, parcial ou não, e por quê)"),
    ("entregas", "Entreguei", "O que entreguei de mais relevante?"),
    ("decisao", "Decisão técnica", "Qual decisão técnica tomei ou influenciei? Que alternativa descartei e por quê?"),
    ("metas", "Metas do PDI", "Respostas às perguntas das metas em foco (uma linha por meta: id: resposta)"),
    ("aprendi", "Aprendi", "O que aprendi ou estudei?"),
    ("travou", "Travou", "O que travou e por quê?"),
    ("mudar", "Quero mudar", "O que quero mudar na próxima semana?"),
]
GOAL_QUESTION = "Que evidência de progresso tive nesta meta?"
FOCUS_GOALS = 2  # metas de prazo mais próximo que recebem pergunta própria a cada semana
QUESTIONS = [q for _, _, q in SECTIONS]
FOLLOWUP = {"sim": "sim", "parcial": "parcial", "parcialmente": "parcial", "nao": "não", "não": "não"}


def title_for(week: str) -> str:
    return f"Autoavaliação {week}"


def load_goals(root: Path) -> list[dict]:
    """Metas do PDI de private/pdi.json: [{"id", "goal", "evidence"?}]. Ausente: []."""
    path = root / "private/pdi.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8")).get("goals", [])


def _heading_key(line: str) -> str | None:
    """Chave da seção se a linha for um título (### Entreguei, 1. O que entreguei...?, **Aprendi**)."""
    text = re.sub(r"^\s*(#+|\d+[.)]|[-*])\s*", "", line).strip().strip("*_").strip().rstrip(":").strip()
    norm = text.casefold()
    if not norm:
        return None
    for key, label, question in SECTIONS:
        for cand in (label, question, question.split(" (")[0]):
            c = cand.casefold().rstrip("?").strip()
            if norm.rstrip("?").strip() == c:
                return key
    return None


def parse_answers(text: str) -> dict[str, str]:
    """Separa a resposta pelos títulos das perguntas. Texto fora de qualquer título vai para "outros".
    O conteúdo de cada seção é copiado sem alteração (só espaços nas pontas)."""
    out: dict[str, list[str]] = {}
    key = "outros"
    for line in text.splitlines():
        found = _heading_key(line)
        if found:
            key = found
            continue
        out.setdefault(key, []).append(line)
    return {k: "\n".join(v).strip() for k, v in out.items() if "\n".join(v).strip()}


def followup_status(text: str) -> str:
    """sim, parcial ou não pela primeira palavra; outra resposta: "respondido"."""
    m = re.match(r"\W*(\w+)", text.casefold())
    return FOLLOWUP.get(m.group(1), "respondido") if m else "respondido"


def goal_focus(goals: list[dict]) -> tuple[list[dict], list[dict]]:
    """(metas em foco, outras metas), sem as concluídas (`done`). Em foco: as FOCUS_GOALS de prazo mais
    próximo (vencidas primeiro, sem prazo por último) e as marcadas com `every_week`."""
    open_goals = sorted((g for g in goals if not g.get("done")), key=lambda g: g.get("until", "9999-99"))
    near = [g for g in open_goals if not g.get("every_week")][:FOCUS_GOALS]
    focus = near + [g for g in open_goals if g.get("every_week")]
    return focus, [g for g in open_goals if g not in focus]


def deadline_text(until: str | None, today: str) -> str:
    """"prazo: 02/2027, faltam 2 meses", contado em meses a partir da data da semana (AAAA-MM-DD)."""
    if not until:
        return "sem prazo"
    left = (int(until[:4]) - int(today[:4])) * 12 + int(until[5:7]) - int(today[5:7])
    when = ("vence neste mês" if left == 0 else f"falta{'m' if left > 1 else ''} {left} {'meses' if left > 1 else 'mês'}"
            if left > 0 else "prazo vencido")
    return f"prazo: {until[5:7]}/{until[:4]}, {when}"


def goal_lines(text: str, goals: list[dict]) -> list[tuple[str, str]]:
    """[(id da meta ou "geral", texto)] a partir de linhas "id: evidência"."""
    ids = {g["id"].casefold(): g["id"] for g in goals}
    out = []
    for line in text.splitlines():
        line = re.sub(r"^\s*[-*]\s*", "", line).strip()
        if not line:
            continue
        head, sep, rest = line.partition(":")
        gid = ids.get(head.strip().casefold()) if sep else None
        out.append((gid, rest.strip()) if gid else ("geral", line))
    return out


class Repo:
    """Acesso ao próprio repositório com o GITHUB_TOKEN do workflow."""

    def __init__(self, repo: str | None = None, token: str | None = None, session=None):
        self.repo = repo or os.environ["GITHUB_REPOSITORY"]
        self.owner = self.repo.split("/")[0]
        self.session = session or requests.Session()
        self.session.headers.update({
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token or os.environ['GITHUB_TOKEN']}",
            "X-GitHub-Api-Version": "2022-11-28",
        })

    def _req(self, method: str, path: str, **kw):
        resp = self.session.request(method, f"{API}/repos/{self.repo}{path}", timeout=30, **kw)
        if resp.status_code >= 400 and not (method == "POST" and path == "/labels" and resp.status_code == 422):
            raise RuntimeError(f"{method} {path}: HTTP {resp.status_code}")
        return resp.json() if resp.content else None

    def find_issue(self, title: str) -> dict | None:
        page = 1
        while True:
            items = self._req("GET", "/issues", params={"labels": LABEL, "state": "all", "per_page": 100, "page": page})
            for issue in items:
                if issue["title"] == title and "pull_request" not in issue:
                    return issue
            if len(items) < 100:
                return None
            page += 1

    def upsert_issue(self, title: str, body: str) -> tuple[str, int]:
        """Cria a issue ou atualiza o corpo da existente (idempotente)."""
        self._req("POST", "/labels", json={"name": LABEL, "color": "cccccc"})
        issue = self.find_issue(title)
        if issue:
            self._req("PATCH", f"/issues/{issue['number']}", json={"body": body})
            return "atualizada", issue["number"]
        created = self._req("POST", "/issues", json={"title": title, "body": body, "labels": [LABEL]})
        return "criada", created["number"]

    def owner_comments(self, number: int) -> list[dict]:
        out, page = [], 1
        while True:
            items = self._req("GET", f"/issues/{number}/comments", params={"per_page": 100, "page": page})
            out += [c for c in items if c["user"]["login"].lower() == self.owner.lower()]
            if len(items) < 100:
                return out
            page += 1


def issue_body(week: str, start: str, end: str, col, warnings: list[str],
               previous: str | None = None, goals: list[dict] | None = None) -> str:
    """Corpo da issue: compromisso da semana anterior (literal), metas do PDI, números anonimizados
    da semana (por projeto, sem PRs) e as perguntas, com um modelo de resposta para copiar."""
    goals = goals or []
    lines = [f"Semana {week} ({start} a {end}).", ""]
    if previous:
        lines += ["## Compromisso da semana anterior", ""] + [f"> {l}" if l else ">" for l in previous.splitlines()] + [""]
    focus, others = goal_focus(goals)
    if focus:
        lines += ["## Metas em foco", ""]
        for g in focus:
            lines += [f"- `{g['id']}`: {g['goal']} ({deadline_text(g.get('until'), end)})"]
            lines += [f"  - Evidência esperada: {g['evidence']}"] if g.get("evidence") else []
            lines += [f"  - **{g.get('question') or GOAL_QUESTION}**"]
        lines.append("")
    if others:
        lines += ["## Outras metas do PDI", "", "Só para lembrar. Se alguma andou, acrescente uma linha com o id dela.", ""]
        lines += [f"- `{g['id']}`: {g['goal']} ({deadline_text(g.get('until'), end)})" for g in others] + [""]
    if warnings:
        lines += ["## Avisos", ""] + [f"- {w}" for w in warnings] + [""]
    if col is not None and (col.deliveries or col.reviews):
        lines += ["## Números da semana", ""]
        projects = sorted({d["project"] for d in col.deliveries} | {r["project"] for r in col.reviews})
        for p in projects:
            ds = [d for d in col.deliveries if d["project"] == p]
            n_r = sum(1 for r in col.reviews if r["project"] == p)
            added = sum(d["additions"] for d in ds)
            removed = sum(d["deletions"] for d in ds)
            lines.append(f"- {p}: {len(ds)} PR(s) mesclado(s), {n_r} revisão(ões), +{added}/-{removed} linhas")
        lines.append("")
    elif col is not None:
        lines += ["Sem PRs mesclados ou revisões nas fontes configuradas. Estudo, férias e trabalho fora do "
                  "GitHub também contam.", ""]
    if col is not None:
        bad = [s["name"] for s in col.sources if s["status"] != "ok"]
        if bad:
            lines += [f"Fontes incompletas: {', '.join(bad)}.", ""]
    asked = [(k, label, q) for k, label, q in SECTIONS
             if not (k == "fiz" and not previous) and not (k == "metas" and not focus)]
    lines += ["## Perguntas", "", "Responda em um ou mais comentários. Pode citar cliente e projeto; **evite links e "
              "dados sensíveis**. O texto é copiado sem alteração para o relatório mensal (privado).", ""]
    lines += [f"{i}. {q}" for i, (_, _, q) in enumerate(asked, 1)]
    lines += ["", "Modelo para copiar (os títulos separam as respostas no relatório; pode deixar seção vazia):", "",
              "```markdown"]
    for key, label, _ in asked:
        lines.append(f"### {label}")
        lines += [f"- {g['id']}: " for g in focus] if key == "metas" else [""]
    lines.append("```")
    return "\n".join(lines) + "\n"


def week_answers(repo: Repo, week: str) -> dict[str, str]:
    """Respostas do autor na issue da semana, separadas por pergunta. Sem issue ou sem resposta: {}."""
    issue = repo.find_issue(title_for(week))
    comments = repo.owner_comments(issue["number"]) if issue else []
    return parse_answers("\n\n".join(c["body"] for c in comments))


def pdi_digest(parsed: dict[str, dict[str, str]], goals: list[dict], next_week: dict[str, str] | None = None) -> dict:
    """Decisões, evidências por meta e compromissos do mês, com o texto do autor sem alteração.

    `parsed`: {semana: respostas}, em ordem. O cumprimento do compromisso da semana W vem da resposta
    "Fiz o que quis mudar?" da semana seguinte (`next_week` para a última semana do mês)."""
    weeks = list(parsed)
    digest = {"decisions": [], "goals": [], "commitments": []}
    for i, week in enumerate(weeks):
        ans = parsed[week]
        if ans.get("decisao"):
            digest["decisions"].append({"week": week, "text": ans["decisao"]})
        for gid, text in goal_lines(ans.get("metas", ""), goals):
            digest["goals"].append({"week": week, "goal": gid, "text": text})
        if ans.get("mudar"):
            nxt = parsed[weeks[i + 1]] if i + 1 < len(weeks) else (next_week or {})
            done = nxt.get("fiz")
            digest["commitments"].append({"week": week, "text": ans["mudar"],
                                          "followup": followup_status(done) if done else "sem resposta",
                                          **({"followup_text": done} if done else {})})
    return digest


def collect_answers(repo: Repo, weeks: list[str], reviews_dir: Path, write: bool = True,
                    goals: list[dict] | None = None, next_week: str | None = None) -> dict:
    """Copia literalmente as respostas das semanas para private/reviews/ e conta as respondidas.
    Também devolve o resumo para o PDI (pdi_digest), sem reescrever nenhuma resposta."""
    result = {"weeks": [], "answered": 0, "unanswered": 0}
    parsed: dict[str, dict[str, str]] = {}
    for week in weeks:
        issue = repo.find_issue(title_for(week))
        comments = repo.owner_comments(issue["number"]) if issue else []
        answered = bool(comments)
        result["weeks"].append({"week": week, "issue": issue["number"] if issue else None, "answered": answered})
        result["answered" if answered else "unanswered"] += 1
        if answered and write:
            reviews_dir.mkdir(parents=True, exist_ok=True)
            text = f"# {title_for(week)}\n\n" + "\n\n---\n\n".join(c["body"].strip() for c in comments) + "\n"
            (reviews_dir / f"{week}.md").write_text(text, encoding="utf-8")
        parsed[week] = parse_answers("\n\n".join(c["body"] for c in comments))
    nxt = week_answers(repo, next_week) if next_week else None
    result["pdi"] = pdi_digest(parsed, goals or [], nxt)
    return result
