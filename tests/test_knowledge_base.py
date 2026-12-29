"""Testes da base de conhecimento (scripts/knowledge_base.py)."""
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import knowledge_base  # noqa: E402

TODAY = dt.date(2026, 12, 28)


def test_projeto_nao_liberado_perde_o_nome(tmp_path):
    (tmp_path / "private/reports").mkdir(parents=True)
    (tmp_path / "private/allowlist.json").write_text(json.dumps(
        {"acme/loja-x": {"project": "Loja X", "stack": [], "publish": True}}), encoding="utf-8")
    theme = {"name": "Frete", "detail": "Ajuste na Segredo e na acme.", "technical": "Módulo Segredo_Frete."}
    (tmp_path / "private/reports/2026-01.json").write_text(json.dumps({"month": "2026-01", "skills": ["php"], "projects": [
        {"project": "acme/loja-x", "themes": [theme]}, {"project": "acme/segredo", "themes": [theme]}]}), encoding="utf-8")
    rows = knowledge_base.build(tmp_path, TODAY)
    assert [r["fonte"] for r in rows][:2] == ["relatório 2026-01, Loja X", "relatório 2026-01, projeto não liberado"]
    text = json.dumps(rows, ensure_ascii=False).lower()
    assert "segredo" not in text and "acme" not in text
    assert "php: usado em 1 meses, de 2026-01 a 2026-01" in text


def write_base(root):
    """Base mínima com uma linha de cada fonte."""
    (root / "private/reports").mkdir(parents=True)
    themes = [{"name": "API de pedidos", "detail": "Consulta de pedidos em Laravel.", "technical": "Rotas em Laravel e telas em Vue.js."},
              {"name": "Importador", "detail": "Script de importação em Python.", "technical": "Leitura de CSV."},
              {"name": "Deploy", "detail": "Deploy automatizado.", "technical": "Workflow no GitHub Actions."},
              {"name": "Menu", "detail": "Menu do site.", "technical": "Componente em JavaScript."}]
    files = {
        "private/allowlist.json": {"acme/loja-x": {"project": "Loja X", "stack": [], "publish": True}},
        "private/reports/2026-01.json": {"month": "2026-01", "skills": ["php"], "projects": [{"project": "acme/loja-x", "themes": themes}]},
        "private/pdi.json": {"goals": [{"id": "meta", "goal": "Aprender Kubernetes"}]},
        "timeline.json": {"events": [
            {"id": "a", "date": "2026-01-10", "type": "course", "title": {"pt": "Curso de SQL", "en": "SQL course"}},
            {"id": "b", "date": "2026-02-10", "type": "certificate", "title": {"pt": "Certificação em nuvem", "en": "Cloud certification"}}]},
        "portfolio.json": {"sections": [{"cases": [{"name": "Loja X", "points": [{"pt": "Busca com filtros.", "en": "Search."}]}]}]},
    }
    for path, data in files.items():
        (root / path).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    (root / "private/respostas-portfolio.md").write_text("- **Loja Y:** carrinho e frete.\n", encoding="utf-8")


def test_base_tem_todas_as_fontes_e_nenhuma_meta(tmp_path):
    write_base(tmp_path)
    rows = knowledge_base.build(tmp_path, TODAY)
    kinds = {r["fonte"].split(",")[0].split(" ")[0] for r in rows}
    assert {"relatório", "skills", "portfólio", "respostas", "curso", "certificação"} <= kinds
    assert "Kubernetes" not in json.dumps(rows, ensure_ascii=False)


def test_candidatos_por_requisito(tmp_path):
    write_base(tmp_path)
    rows = knowledge_base.build(tmp_path, TODAY)
    for req, term in (("Experiência com Laravel", "laravel"), ("Vue.js", "vue"), ("Python", "python"),
                      ("GitHub Actions para deploy automatizado", "github actions")):
        found = knowledge_base.candidates(req, rows)
        assert 0 < len(found) <= 15 and term in found[0]["texto"].lower()
    assert knowledge_base.candidates("Experiência sólida com Kubernetes", rows) == []
    assert not any("javascript" in r["texto"].lower() for r in knowledge_base.candidates("Java", rows))
