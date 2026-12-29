#!/usr/bin/env python3
"""Validação dos dados do site (docs/dados.md).

Verifica:
  1. JSON Schemas (schemas/) de todos os arquivos de dados.
  2. Integridade: ids únicos, datas reais, skills conhecidas, imagens existentes.
  3. CV (cv.json, perfil único): stack mapeada em skills.json (aviso).
  4. Trava de privacidade (com --dist): nada de private/ (repos reais, organizações) aparece nos
     arquivos publicados, e os resumos mensais só citam projetos e skills permitidos.

Uso:
  python3 scripts/validate.py                 # dados
  python3 scripts/validate.py --dist dist     # dados + trava de privacidade sobre o que será publicado

Sai com código 1 se houver erro. Avisos não reprovam.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parent.parent
TEXT_SUFFIXES = {".html", ".json", ".txt", ".css", ".js", ".md", ".xml", ".svg"}
MIN_TERM_LENGTH = 4
# Mesmas proibições de scripts/month_summary.py para o resumo público escrito pela IA.
SUMMARY_FORBIDDEN = [re.compile(p, f) for p, f in (
    (r"https?://|www\.", re.I), (r"\S+@\S+|@\w", 0), (r"#\d", 0), (r"%", 0),
    (r"R\$|US\$|\$\s?\d|€|£", 0), (r"\d{3,}", 0), (r"\b(PR|pull request)s?\s*\d", re.I))]


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def error(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)



def check_cv_updated(report: "Report", root: Path, cv: dict) -> None:
    """meta.updated (data da última atualização do CV) não pode ser anterior ao último commit de cv.json.

    Só confere com histórico completo: num clone raso o primeiro commit parece criar todos os arquivos.
    """
    updated = (cv.get("meta") or {}).get("updated")
    if not updated or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(updated)):
        report.error("cv.json: meta.updated ausente ou fora do formato AAAA-MM-DD")
        return
    import subprocess

    def git(*args: str) -> str:
        try:
            return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=20).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""

    if git("rev-parse", "--is-shallow-repository") != "false":
        return
    # Um commit só é a criação do repo (cópia do modelo), não uma edição do CV.
    commits = git("log", "--format=%cs", "--", "cv.json").split()
    last = commits[0] if len(commits) > 1 else ""
    if last and updated < last:
        report.error(f"cv.json: meta.updated ({updated}) é anterior ao último commit de cv.json ({last}); atualize a data")

def load_json(path: Path):
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def schema_registry(schemas_dir: Path) -> Registry:
    resources = []
    for path in schemas_dir.glob("*.schema.json"):
        schema = load_json(path)
        resources.append((schema["$id"], Resource.from_contents(schema)))
    return Registry().with_resources(resources)


def check_schema(report: Report, registry: Registry, schemas_dir: Path, schema_name: str, path: Path) -> bool:
    schema = load_json(schemas_dir / schema_name)
    validator = Draft202012Validator(schema, registry=registry)
    ok = True
    for err in sorted(validator.iter_errors(load_json(path)), key=lambda e: list(e.path)):
        location = "/".join(str(p) for p in err.path) or "(raiz)"
        report.error(f"{path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}: {location}: {err.message}")
        ok = False
    return ok


def is_real_date(value: str) -> bool:
    try:
        dt.date.fromisoformat(value)
        return True
    except ValueError:
        return False


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def skill_lookup(skills: list[dict]) -> dict[str, str]:
    """Mapeia nome, nome em pt/en e aliases (normalizados) para o id da skill."""
    lookup: dict[str, str] = {}
    for skill in skills:
        names = {skill["id"], skill["name"]["pt"], skill["name"]["en"], *skill.get("aliases", [])}
        for name in names:
            lookup[normalize(name)] = skill["id"]
    return lookup


def validate_data(root: Path, report: Report) -> dict:
    schemas_dir = root / "schemas"
    registry = schema_registry(schemas_dir)
    ctx: dict = {}

    # Skills
    skills_path = root / "skills.json"
    check_schema(report, registry, schemas_dir, "skills.schema.json", skills_path)
    skills = load_json(skills_path)["skills"]
    skill_ids = [s["id"] for s in skills]
    for dup in {i for i in skill_ids if skill_ids.count(i) > 1}:
        report.error(f"skills.json: id duplicado '{dup}'")
    ctx["skill_ids"] = set(skill_ids)
    ctx["soft_ids"] = {s["id"] for s in skills if s["category"] == "soft"}
    ctx["skill_lookup"] = skill_lookup(skills)

    # Timeline pública e privada
    seen_ids: dict[str, str] = {}
    for rel in ("timeline.json", "private/timeline.json"):
        path = root / rel
        if not path.exists():
            continue
        if not check_schema(report, registry, schemas_dir, "timeline.schema.json", path):
            continue
        for ev in load_json(path)["events"]:
            where = f"{rel}: {ev['id']}"
            if ev["id"] in seen_ids:
                report.error(f"{where}: id repetido (também em {seen_ids[ev['id']]})")
            seen_ids[ev["id"]] = rel
            if not is_real_date(ev["date"]):
                report.error(f"{where}: data inexistente '{ev['date']}'")
            for skill in ev.get("skills", []):
                if skill not in ctx["skill_ids"]:
                    report.error(f"{where}: skill '{skill}' não existe em skills.json")
            if "image" in ev and not (root / ev["image"]).exists():
                report.error(f"{where}: imagem '{ev['image']}' não encontrada")

    # CV (perfil único desde 2026-12-19)
    cv_path = root / "cv.json"
    check_schema(report, registry, schemas_dir, "profile.schema.json", cv_path)
    check_cv_updated(report, root, load_json(cv_path))
    for group in load_json(cv_path).get("tech_stack", {}).values():
        for item in group.get("items", []):
            if normalize(item) not in ctx["skill_lookup"]:
                report.warn(f"cv.json: stack '{item}' não está em skills.json (nome ou alias)")

    # Portfólio: toda imagem existe, menos a marcada como pendente
    portfolio_path = root / "portfolio.json"
    if portfolio_path.exists() and check_schema(report, registry, schemas_dir, "portfolio.schema.json", portfolio_path):
        for section in load_json(portfolio_path)["sections"]:
            for item in section.get("cases", []) + section.get("rows", []):
                if "image" in item and not item.get("pending") and not (root / item["image"]).exists():
                    report.error(f"portfolio.json: imagem '{item['image']}' não encontrada")

    # Configuração privada
    allowlist_path = root / "private/allowlist.json"
    ctx["allowlist"] = {}
    if allowlist_path.exists() and check_schema(report, registry, schemas_dir, "allowlist.schema.json", allowlist_path):
        ctx["allowlist"] = load_json(allowlist_path)
        for repo, cfg in ctx["allowlist"].items():
            for skill in cfg["stack"]:
                if skill not in ctx["skill_ids"]:
                    report.error(f"private/allowlist.json: {repo}: skill '{skill}' não existe em skills.json")
    sources_path = root / "private/sources.json"
    ctx["sources"] = []
    if sources_path.exists() and check_schema(report, registry, schemas_dir, "sources.schema.json", sources_path):
        ctx["sources"] = load_json(sources_path)
    if (root / "private/pdi.json").exists():
        check_schema(report, registry, schemas_dir, "pdi.schema.json", root / "private/pdi.json")
    for example, schema in (("allowlist.example.json", "allowlist.schema.json"),
                            ("sources.example.json", "sources.schema.json"),
                            ("pdi.example.json", "pdi.schema.json")):
        if (root / "private" / example).exists():
            check_schema(report, registry, schemas_dir, schema, root / "private" / example)

    # Relatórios privados: schema estrito e nenhum link (nome do repo é permitido; decisão de 2026-12-17)
    reports_dir = root / "private/reports"
    if reports_dir.exists():
        for path in sorted(reports_dir.glob("*")):
            if path.suffix == ".json":
                check_schema(report, registry, schemas_dir, "report.schema.json", path)
            if path.suffix in (".json", ".md"):
                text = path.read_text(encoding="utf-8").lower()
                if re.search(r"https?://|github\.com|/pull/", text):
                    report.error(f"private/reports/{path.name}: contém link (relatórios não guardam links)")

    # Resumos mensais públicos
    monthly_dir = root / "monthly"
    if monthly_dir.exists():
        index_path = monthly_dir / "index.json"
        months_on_disk = sorted(p.stem for p in monthly_dir.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9].json"))
        if index_path.exists():  # versionado (a Cloudflare serve a raiz sem build) e refeito pelos geradores e pelo build
            check_schema(report, registry, schemas_dir, "monthly-index.schema.json", index_path)
            listed = load_json(index_path).get("months", [])
            if sorted(listed) != months_on_disk:
                report.error("monthly/index.json não corresponde aos arquivos de monthly/")
        elif months_on_disk:
            report.error("monthly/index.json ausente: sem ele a timeline publicada não mostra os meses")
        public_projects = {cfg["project"] for cfg in ctx["allowlist"].values()
                           if cfg["publish"] and cfg.get("timeline", True)}
        for month in months_on_disk:
            path = monthly_dir / f"{month}.json"
            if not check_schema(report, registry, schemas_dir, "monthly.schema.json", path):
                continue
            data = load_json(path)
            if data["month"] != month:
                report.error(f"monthly/{month}.json: campo month '{data['month']}' não bate com o nome do arquivo")
            for skill in data["skills"] + data["new_skills"]:
                if skill not in ctx["skill_ids"]:
                    report.error(f"monthly/{month}.json: skill '{skill}' não existe em skills.json")
                elif skill in ctx["soft_ids"]:
                    report.error(f"monthly/{month}.json: skill comportamental '{skill}' não vem de commit")
            for lang, text in (data.get("summary") or {}).items():
                if any(rx.search(text) for rx in SUMMARY_FORBIDDEN):
                    report.error(f"monthly/{month}.json: summary.{lang} com link, número, valor ou @")
            for project in data.get("personal_projects", []):
                if project not in data["projects"]:
                    report.error(f"monthly/{month}.json: projeto pessoal '{project}', que não está em projects")
            for project, found in (data.get("project_skills") or {}).items():
                if project not in data["projects"]:
                    report.error(f"monthly/{month}.json: skills de '{project}', que não está em projects")
                extra = sorted(set(found) - set(data.get("skills", [])))
                if extra:
                    report.error(f"monthly/{month}.json: skills de '{project}' fora das skills do mês: {', '.join(extra)}")
            for project, texts in (data.get("project_summaries") or {}).items():
                if project not in data["projects"]:
                    report.error(f"monthly/{month}.json: resumo de '{project}', que não está em projects")
                for lang, text in texts.items():
                    if any(rx.search(text) for rx in SUMMARY_FORBIDDEN):
                        report.error(f"monthly/{month}.json: resumo de '{project}' ({lang}) com link, número, valor ou @")
            if ctx["allowlist"]:
                for project in data["projects"]:
                    if project not in public_projects:
                        report.error(f"monthly/{month}.json: projeto '{project}' não é público na timeline (allowlist)")
    return ctx


PUBLIC_PROFILES = ("cv.json",)


def public_logins(root: Path) -> set[str]:
    """Logins do GitHub que o próprio CV publica (links github.com/<login> nos perfis): são públicos,
    então o dono de um repo pessoal na allowlist não é termo privado. Necessário porque, com os
    secrets GH_TOKEN_*, não há private/sources.json com o login do autor."""
    logins: set[str] = set()
    for name in PUBLIC_PROFILES:
        path = root / name
        if path.exists():
            logins |= {m.lower() for m in re.findall(r"github\.com/([A-Za-z0-9-]+)", path.read_text(encoding="utf-8"))}
    return logins


# Repos com nome de palavra técnica comum (ex.: empresa/checkout, .../core): barrar a
# palavra barraria o site inteiro (checkout, core-web-vitals). Dono e caminho completo seguem barrados.
GENERIC_WORDS = {"checkout", "core", "cart", "catalog", "theme", "admin", "frontend", "backend", "api",
                 "search", "payment", "shipping", "customer", "product", "store", "website", "docs"}


def compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def in_public_name(term: str, public_names: set[str]) -> bool:
    """O termo é (ou está dentro de) um nome público escolhido pelo autor.

    Ex.: repo "devenv" com nome "Devenv (ambiente local)"; repo "lojaazul" com nome
    "Loja Azul (Adobe Commerce)" (comparado sem espaços e pontuação)."""
    rx = re.compile(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])")
    return any(rx.search(name) or compact(name).startswith(compact(term)) for name in public_names)


def private_terms(allowlist: dict, sources: list[dict], logins: set[str] = frozenset()) -> set[str]:
    """Termos que nunca podem aparecer em arquivos publicados.

    Nome completo do repo, organização e nome do repo não publicado (ignorando termos curtos e os que
    o autor escolheu como nome público do projeto), e nomes de fonte. Contas pessoais (login de autor e dono
    de repo com personal: true) são públicas por definição (aparecem nos contatos do CV) e não entram.
    """
    public_names = {normalize(cfg["project"]) for cfg in allowlist.values() if cfg.get("publish")}
    personal = {normalize(src["author"]) for src in sources if src.get("author")} | {normalize(x) for x in logins}
    # Dono de repo marcado como pessoal ("conta própria", ex.: a conta do GitLab) é conta do autor,
    # que aparece no e-mail e nos contatos: não é termo privado. O caminho completo continua barrado.
    personal |= {normalize(repo.split("/", 1)[0]) for repo, cfg in allowlist.items() if cfg.get("personal")}
    terms: set[str] = set()
    for repo, cfg in allowlist.items():
        owner, name = repo.split("/", 1)
        terms.add(normalize(repo))
        # Nome do repo de projeto publicado pode aparecer (ex.: integração "pagarme"); a organização e o
        # caminho completo, nunca.
        for part in ((owner,) if cfg.get("publish") else (owner, name)):
            if (len(part) >= MIN_TERM_LENGTH and normalize(part) not in personal | GENERIC_WORDS
                    and not in_public_name(normalize(part), public_names)):
                terms.add(normalize(part))
    for src in sources:
        if len(src["name"]) >= MIN_TERM_LENGTH and normalize(src["name"]) not in public_names | personal:
            terms.add(normalize(src["name"]))
    return terms


def check_privacy(dist: Path, allowlist: dict, sources: list[dict], report: Report,
                  logins: set[str] = frozenset()) -> None:
    if not dist.exists():
        report.error(f"pasta de publicação '{dist}' não existe (rode scripts/build.sh antes)")
        return
    for path in dist.rglob("*"):
        rel = path.relative_to(dist)
        if path.is_dir():
            continue
        if rel.parts[0] == "private" or path.suffix == ".md" or rel.name.startswith("."):
            report.error(f"publicação: arquivo proibido '{rel}'")
    terms = private_terms(allowlist, sources, logins)
    # Logins pessoais são públicos (contatos do CV); removidos antes da busca para não gerar falso positivo
    # quando contêm o nome de uma fonte (ex.: login "luca-acme" e fonte "acme").
    personal = sorted({normalize(src["author"]) for src in sources if src.get("author")} | {normalize(x) for x in logins},
                      key=len, reverse=True)
    if not terms:
        return
    patterns = {term: re.compile(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])") for term in terms}
    for path in dist.rglob("*"):
        if not path.is_file() or path.suffix not in TEXT_SUFFIXES:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore").lower()
        for login in personal:
            text = text.replace(login, " ")
        for term, pattern in patterns.items():
            if pattern.search(text):
                report.error(f"privacidade: '{path.relative_to(dist)}' contém um termo privado da allowlist/fontes")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dist", type=Path, help="pasta gerada por scripts/build.sh para a trava de privacidade")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)

    report = Report()
    ctx = validate_data(args.root, report)
    if args.dist:
        check_privacy(args.dist, ctx.get("allowlist", {}), ctx.get("sources", []), report, public_logins(args.root))

    for warning in report.warnings:
        print(f"AVISO: {warning}")
    for error in report.errors:
        print(f"ERRO: {error}")
    print(f"{len(report.errors)} erro(s), {len(report.warnings)} aviso(s).")
    return 1 if report.errors else 0


if __name__ == "__main__":
    sys.exit(main())
