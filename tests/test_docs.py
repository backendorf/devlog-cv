"""A documentação não pode citar arquivo que não existe, seção que saiu do PLANO.md nem dado pessoal."""
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = [ROOT / n for n in ("README.md", "AGENTS.md", "PLANO.md", "private/README.md")] + sorted((ROOT / "docs").glob("*.md"))


def test_links_e_caminhos_citados_existem():
    tracked = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout.split("\0")
    names = {Path(t).name for t in tracked}
    broken = []
    for doc in DOCS:
        text = doc.read_text(encoding="utf-8")
        for link in re.findall(r"\]\((?!https?:)([^)#]+)", text):
            if not (doc.parent / link).exists():
                broken.append((doc.name, link))
        # `scripts/x.py`, `validate.yml`: basta o arquivo existir em algum lugar do repo.
        for path in re.findall(r"`([\w./-]+\.(?:py|js|sh|yml))`", text):
            if Path(path).name not in names:
                broken.append((doc.name, path))
    assert broken == []


def test_codigo_nao_cita_secao_do_plano():
    files = [p for d in ("scripts", "functions", ".github/workflows", "pub/css") for p in (ROOT / d).rglob("*")
             if p.is_file() and "__pycache__" not in p.parts]
    assert [p.name for p in files if re.search(r"PLANO\.md, seç", p.read_text(encoding="utf-8"))] == []


def test_documentacao_nao_traz_dados_pessoais():
    """Nome, contatos e projetos são lidos dos próprios dados, para não ficarem escritos aqui."""
    cv = json.loads((ROOT / "cv.json").read_text(encoding="utf-8"))
    name, contacts = cv["meta"]["name"], [c["label"] for c in cv["contacts"]]
    allowlist = ROOT / "private/allowlist.json"  # opcional
    projects = [p["project"] for p in json.loads(allowlist.read_text(encoding="utf-8")).values()] if allowlist.exists() else []
    terms = name.split() + contacts + projects
    found = []
    for doc in DOCS:
        text = doc.read_text(encoding="utf-8")
        found += [(doc.name, t) for t in terms if re.search(rf"(?<!\w){re.escape(t)}(?!\w)", text, re.I)]
        found += [(doc.name, u) for u in re.findall(r"[\w-]+\.pages\.dev", text)]
    assert found == []


def test_ferramentas_nao_trazem_dados_pessoais():
    """Páginas, scripts, testes e workflows servem para qualquer pessoa: nome e contatos ficam só nos dados."""
    cv = json.loads((ROOT / "cv.json").read_text(encoding="utf-8"))
    terms = cv["meta"]["name"].split() + [c["label"] for c in cv["contacts"]]
    files = [p for d in ("scripts", "tests", "schemas", "functions", ".github") for p in (ROOT / d).rglob("*")
             if p.is_file() and "__pycache__" not in p.parts] + list(ROOT.glob("*.html"))
    assert [(p.name, t) for p in files for t in terms if t.lower() in p.read_text(encoding="utf-8").lower()] == []


def test_paginas_nao_carregam_nada_de_fora():
    for page in ("index.html", "portfolio.html", "timeline.html"):
        text = (ROOT / page).read_text(encoding="utf-8")
        assert re.findall(r"<(?:script|link|img|iframe)[^>]+(?:src|href)=[\"']https?://[^\"']+", text) == [], page
