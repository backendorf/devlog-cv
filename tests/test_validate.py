"""Testes da validação e da trava de privacidade (scripts/validate.py)."""
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import validate  # noqa: E402

ALLOWLIST = {
    "acme-corp/loja-checkout": {"project": "Loja Web", "stack": ["magento", "php"], "publish": True},
    "acme-corp/api-interna": {"project": "API de Pedidos", "stack": ["laravel"], "publish": False},
}
SOURCES = [{"name": "acme", "token_secret": "GH_TOKEN_ACME", "author": "luca-acme"}]


@pytest.fixture
def repo(tmp_path):
    """Cópia mínima do repositório com os dados reais."""
    for name in ("schemas", "pub/img/certs"):
        shutil.copytree(ROOT / name, tmp_path / name)
    for name in ("skills.json", "timeline.json", "cv.json"):
        shutil.copy(ROOT / name, tmp_path / name)
    (tmp_path / "private").mkdir()
    return tmp_path


def write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def run(root: Path, dist: Path | None = None) -> validate.Report:
    report = validate.Report()
    ctx = validate.validate_data(root, report)
    if dist is not None:
        validate.check_privacy(dist, ctx.get("allowlist", {}), ctx.get("sources", []), report,
                               validate.public_logins(root))
    return report


def test_dados_atuais_do_repositorio_sao_validos():
    report = validate.Report()
    validate.validate_data(ROOT, report)
    assert report.errors == []


def test_id_repetido_e_skill_desconhecida_reprovam(repo):
    data = json.loads((repo / "timeline.json").read_text())
    first = data["events"][0]
    data["events"].append(dict(first))
    data["events"][1]["skills"] = ["skill-inexistente"]
    write(repo / "timeline.json", data)
    errors = " ".join(run(repo).errors)
    assert "id repetido" in errors
    assert "skill-inexistente" in errors


def test_data_inexistente_reprova(repo):
    data = json.loads((repo / "timeline.json").read_text())
    data["events"][0]["date"] = "2026-02-30"
    write(repo / "timeline.json", data)
    assert any("data inexistente" in e for e in run(repo).errors)


def test_duracao_fixa_no_perfil_reprova(repo):
    data = json.loads((repo / "cv.json").read_text())
    data["experience"]["companies"][0]["duration"] = {"pt": "3 meses", "en": "3 months"}
    write(repo / "cv.json", data)
    assert run(repo).errors


def test_publicacao_com_nome_de_organizacao_reprova(repo, tmp_path):
    write(repo / "private/allowlist.json", ALLOWLIST)
    write(repo / "private/sources.json", SOURCES)
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<p>Trabalho na Acme-Corp</p>", encoding="utf-8")
    assert any("termo privado" in e for e in run(repo, dist).errors)


def test_publicacao_com_nome_real_do_repo_reprova(repo, tmp_path):
    write(repo / "private/allowlist.json", ALLOWLIST)
    dist = tmp_path / "dist"
    dist.mkdir()
    write(dist / "monthly/2026-05.json", {"note": "ver acme-corp/loja-checkout"})
    assert any("termo privado" in e for e in run(repo, dist).errors)


def test_nome_publico_do_projeto_e_login_pessoal_sao_permitidos(repo, tmp_path):
    write(repo / "private/allowlist.json", ALLOWLIST)
    write(repo / "private/sources.json", SOURCES)
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "timeline.html").write_text("Loja Web · github.com/luca-acme", encoding="utf-8")
    assert run(repo, dist).errors == []


def test_arquivo_de_private_ou_markdown_na_publicacao_reprova(repo, tmp_path):
    dist = tmp_path / "dist"
    write(dist / "private/reports/2026-05.json", {})
    (dist / "trajetoria.md").write_text("texto pessoal", encoding="utf-8")
    errors = " ".join(run(repo, dist).errors)
    assert "private/reports/2026-05.json" in errors
    assert "trajetoria.md" in errors


def test_resumo_mensal_com_campo_extra_reprova(repo):
    write(repo / "private/allowlist.json", ALLOWLIST)
    write(repo / "monthly/index.json", {"months": ["2026-05"]})
    write(repo / "monthly/2026-05.json", {
        "month": "2026-05", "projects": ["Loja Web"], "skills": ["magento"], "new_skills": [],
        "pr_titles": ["Corrige checkout do cliente X"],
    })
    assert any("pr_titles" in e for e in run(repo).errors)


def test_resumo_mensal_com_projeto_nao_publico_reprova(repo):
    write(repo / "private/allowlist.json", ALLOWLIST)
    write(repo / "monthly/index.json", {"months": ["2026-05"]})
    write(repo / "monthly/2026-05.json", {
        "month": "2026-05", "projects": ["API de Pedidos"], "skills": ["laravel"], "new_skills": [],
    })
    assert any("não é público" in e for e in run(repo).errors)


def test_indice_mensal_desatualizado_reprova(repo):
    write(repo / "monthly/index.json", {"months": []})
    write(repo / "monthly/2026-05.json", {"month": "2026-05", "projects": [], "skills": [], "new_skills": []})
    assert any("index.json" in e for e in run(repo).errors)


def test_root_redirects_cover_every_unpublished_path():
    """Se o build não estiver configurado, a raiz do repo é servida: _redirects precisa cobrir o resto."""
    rules = {line.split()[0] for line in (ROOT / "_redirects").read_text().splitlines()
             if line.strip() and not line.startswith("#")}
    published = {"index.html", "portfolio.html", "timeline.html", "cv.json",
                 "timeline.json", "portfolio.json", "skills.json", "robots.txt", "_headers", "_redirects", "pub", "monthly",
                 ".git", "node_modules", "dist", "__pycache__", ".pytest_cache", ".gitignore"}
    for path in ROOT.iterdir():
        if path.name in published and path.name != "dist":
            continue
        rule = f"/{path.name}/*" if path.is_dir() else f"/{path.name}"
        assert rule in rules, f"{path.name} seria servido sem o build: falta '{rule}' em _redirects"


def test_login_publicado_no_cv_nao_e_termo_privado_sem_sources_json(repo, tmp_path):
    # Com secrets GH_TOKEN_* não há sources.json; o login vem do link github.com/<login> do CV.
    cv = (repo / "cv.json").read_text(encoding="utf-8")
    (repo / "cv.json").write_text(re.sub(r"github\.com/[\w-]+", "github.com/montanari", cv), encoding="utf-8")
    assert "montanari" in validate.public_logins(repo)
    write(repo / "private/allowlist.json", {
        "montanari/painel-web": {"project": "Painel Web", "stack": ["laravel"], "publish": True},
        "cliente-x/loja-sigilosa": {"project": "Loja Web", "stack": ["magento"], "publish": True},
    })
    dist = tmp_path / "dist"
    write(dist / "index.json", {"github": "https://github.com/montanari", "projeto": "Painel Web"})
    assert run(repo, dist).errors == []
    # O nome do repo que é o próprio nome público (só muda a grafia) não revela nada a mais.
    write(dist / "index.json", {"texto": "trabalho em painel-web"})
    assert run(repo, dist).errors == []
    # Organização de cliente e caminho do repo continuam proibidos (o nome do repo publicado pode aparecer).
    for leak in ("cliente-x", "cliente-x/loja-sigilosa"):
        write(dist / "index.json", {"texto": f"trabalho em {leak}"})
        assert run(repo, dist).errors, leak


def test_public_repo_name_inside_chosen_public_name_is_allowed():
    allowlist = {
        "luca/devenv": {"project": "Devenv (ambiente local Magento 2)", "stack": ["docker"], "publish": True},
        "cliente-x/loja-sigilosa": {"project": "Loja Web", "stack": ["magento"], "publish": True},
    }
    terms = validate.private_terms(allowlist, [])
    assert "devenv" not in terms  # o próprio autor escolheu o nome que contém o do repo
    assert "loja-sigilosa" not in terms and "cliente-x" in terms and "luca/devenv" in terms


def test_nome_generico_e_nome_publico_sem_espacos_nao_sao_termos_privados():
    allowlist = {
        "agencia-x/core": {"project": "Agência · módulos", "stack": ["magento"], "publish": True},
        "agencia-x/lojaazul": {"project": "Loja Azul (Adobe Commerce)", "stack": ["magento"], "publish": True},
    }
    terms = validate.private_terms(allowlist, [])
    assert "core" not in terms and "lojaazul" not in terms
    assert "agencia-x" in terms and "agencia-x/core" in terms


def test_dono_de_repo_pessoal_nao_e_termo_privado():
    allowlist = {
        "contapropria/modulo-x": {"project": "Módulo X", "stack": ["magento"], "publish": True, "personal": True},
        "cliente-y/loja": {"project": "Loja Y", "stack": ["magento"], "publish": True},
    }
    terms = validate.private_terms(allowlist, [])
    assert "contapropria" not in terms  # conta própria (aparece no e-mail do CV)
    assert "contapropria/modulo-x" in terms and "cliente-y" in terms


def test_indice_mensal_ausente_reprova(repo):
    # A Cloudflare serve a raiz sem build: sem o índice no git, a timeline publicada fica sem os meses.
    write(repo / "monthly/2026-05.json", {"month": "2026-05", "projects": [], "skills": [], "new_skills": []})
    assert any("ausente" in e for e in run(repo).errors)


def test_skills_de_projeto_fora_das_skills_do_mes_reprova(repo):
    write(repo / "private/allowlist.json", ALLOWLIST)
    write(repo / "monthly/index.json", {"months": ["2026-05"]})
    write(repo / "monthly/2026-05.json", {
        "month": "2026-05", "projects": ["Loja Web"], "skills": ["magento"], "new_skills": [],
        "project_skills": {"Loja Web": ["magento", "php"]},
    })
    assert any("fora das skills do mês" in e for e in run(repo).errors)


def test_cv_sem_data_de_atualizacao_reprova(repo):
    data = json.loads((repo / "cv.json").read_text())
    del data["meta"]["updated"]
    write(repo / "cv.json", data)
    assert any("meta.updated" in e for e in run(repo).errors)


def test_cv_com_data_anterior_ao_commit_reprova(repo):
    import subprocess

    def commit():
        for cmd in (["add", "cv.json"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "cv"]):
            subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True)

    data = json.loads((repo / "cv.json").read_text())
    data["meta"]["updated"] = "2000-01-01"
    write(repo / "cv.json", data)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True, capture_output=True)
    commit()
    assert not any("anterior ao último commit" in e for e in run(repo).errors)  # cópia recém-criada do modelo
    data["meta"]["name"] = "Outro Nome"
    write(repo / "cv.json", data)
    commit()
    assert any("anterior ao último commit" in e for e in run(repo).errors)
