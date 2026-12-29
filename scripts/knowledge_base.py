"""Base de conhecimento do autor em registros curtos, para comparar com uma vaga (ats_review.py).

Fontes: relatórios mensais, skills por mês, timeline, portfólio e respostas sobre lojas sem registro
no Git. As metas do PDI ficam de fora: são planos, não experiência.

Privacidade: projeto que não está liberado na allowlist aparece como "projeto não liberado", e o nome
do repo ou da organização é trocado por "[projeto]" no texto, antes de qualquer envio à IA.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import month_summary  # noqa: E402
import validate  # noqa: E402

HIDDEN = "projeto não liberado"
TYPES = {"course": "curso", "certificate": "certificação", "event": "evento", "video": "vídeo"}


def _json(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def mask(text: str, terms: set[str]) -> str:
    for term in sorted(terms, key=len, reverse=True):
        text = re.sub(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", "[projeto]", text, flags=re.I)
    return text


def portfolio_points(data: dict) -> list[tuple[str, str]]:
    """(projeto, tópico em português) de portfolio.json."""
    return [(item["name"], point["pt"]) for section in data.get("sections", [])
            for item in section.get("cases", []) + section.get("rows", []) for point in item.get("points", [])]


def build(root: Path, today: dt.date) -> list[dict]:
    """[{id, fonte, texto}], com nomes não liberados já removidos."""
    allowlist = _json(root / "private/allowlist.json", {})
    public: dict[str, str] = {}
    for repo, cfg in allowlist.items():
        if cfg.get("publish"):
            public[repo.lower()] = public[cfg["project"].lower()] = cfg["project"]
    reports = [_json(p, {}) for p in sorted((root / "private/reports").glob("20*.json"))]

    logins = validate.public_logins(root)
    terms = validate.private_terms(allowlist, _json(root / "private/sources.json", []), logins)
    groups: dict[str, set[str]] = {}
    for r in reports:
        for p in r["projects"]:
            if name := public.get(p["project"].lower()):
                groups.setdefault(name, set()).add(p["project"])
    for r in reports:
        terms |= month_summary.banned_terms(r, groups)
    terms -= logins

    rows: list[tuple[str, str]] = []
    months: dict[str, list[str]] = {}
    for r in reports:
        for skill in r.get("skills", []):
            months.setdefault(skill, []).append(r["month"])
        for p in r["projects"]:
            label = public.get(p["project"].lower(), HIDDEN)
            for t in p.get("themes", []):
                text = ". ".join(x.strip().rstrip(".") for x in (t.get("name"), t.get("detail"), t.get("technical")) if x)
                rows.append((f"relatório {r['month']}, {label}", text))
    names = {s["id"]: s for s in _json(root / "skills.json", {}).get("skills", [])}
    for skill, found in sorted(months.items(), key=lambda kv: -len(kv[1])):
        label = names[skill]["name"]["pt"] if skill in names else skill
        rows.append(("skills dos relatórios", f"{label}: usado em {len(found)} meses, de {found[0]} a {found[-1]}"))
    for e in _json(root / "timeline.json", {}).get("events", []):
        if e["date"] <= today.isoformat():
            text = ". ".join(x for x in (e["title"]["pt"], (e.get("description") or {}).get("pt"), e.get("issuer")) if x)
            rows.append((f"{TYPES.get(e['type'], 'timeline')}, {e['date'][:7]}", text))
    rows += [(f"portfólio, {name}", text) for name, text in portfolio_points(_json(root / "portfolio.json", {}))]
    notes = root / "private/respostas-portfolio.md"
    if notes.exists():
        rows += [("respostas do autor", line[2:].replace("**", "")) for line in
                 notes.read_text(encoding="utf-8").splitlines() if line.startswith("- ") and "sem resposta" not in line]
    # O nome liberado do projeto fica na fonte; o texto é que passa pela máscara.
    return [{"id": f"B{i}", "fonte": fonte, "texto": mask(text, terms)} for i, (fonte, text) in enumerate(rows, 1)]


# Palavras de anúncio de vaga, que não dizem o que procurar.
STOP = set("""a as o os e ou de da do das dos em no na nos nas com para por um uma sem sob ate mais que como ser
experiencia experiencias conhecimento conhecimentos solida solido avancada avancado forte pratica vivencia dominio
desejavel obrigatorio anos ano nivel area areas uso uma sobre etc projeto projetos
the of and or in on with for to an at by from as using experience knowledge strong solid advanced years year
familiarity understanding proficiency ability skills work working plus""".split())


def tokens(text: str) -> set[str]:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return {t for t in re.findall(r"[a-z0-9]+[+#]*", plain) if len(t) > 1 and t not in STOP}


def candidates(requirement: str, base: list[dict], limit: int = 15) -> list[dict]:
    """Registros que citam termos do requisito, do mais ao menos específico (termo raro pesa mais).

    A base inteira num só pedido fazia a IA deixar passar registros óbvios; a escolha por termos é do
    script, e a IA só decide se o registro comprova o requisito."""
    index = [(b, tokens(b["texto"])) for b in base]
    weight = {}
    for t in tokens(requirement):
        if found := sum(t in ts for _, ts in index):
            weight[t] = math.log(1 + len(index) / found)
    scored = [(sum(w for t, w in weight.items() if t in ts), i, b) for i, (b, ts) in enumerate(index)]
    return [b for score, _, b in sorted(scored, key=lambda x: (-x[0], -x[1])) if score][:limit]
