"""Testes da avaliação ATS contra vaga (scripts/ats_review.py), sem chamar o Gemini."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import ats_review  # noqa: E402

CV = "Luca\nluca@example.com · +55 11 9 9999-0000 · github.com/luca\nEmpresa 08/2020 - 12/2025\nPHP, Magento 2, Docker"


def test_redact_contacts_but_keep_periods():
    text = ats_review.redact(CV)
    assert "example.com" not in text and "9999" not in text and "github.com" not in text
    assert "08/2020 - 12/2025" in text and "Magento 2" in text


def test_invented_evidence_counts_as_absent():
    cv = ats_review.redact(CV)
    result = {"requisitos": [
        {"requisito": "PHP", "tipo": "obrigatorio", "evidencia": "PHP, Magento 2", "status": "atende"},
        {"requisito": "Kubernetes", "tipo": "obrigatorio", "evidencia": "Kubernetes em produção", "status": "atende"},
        {"requisito": "AWS", "tipo": "desejavel", "evidencia": None, "status": "ausente"},
        {"requisito": "Go", "tipo": "x", "evidencia": None, "status": "talvez"},
    ]}
    checked = ats_review.check_run(result, cv)["requisitos"]
    assert [i["status"] for i in checked] == ["atende", "ausente", "ausente", "ausente"]
    assert checked[1]["verificacao"] == "citação não encontrada no CV" and checked[1]["evidencia"] is None
    assert checked[3]["tipo"] == "obrigatorio"


def test_summary_counts_and_instability():
    a = {"requisitos": [{"requisito": "PHP", "tipo": "obrigatorio", "status": "atende"},
                        {"requisito": "AWS", "tipo": "desejavel", "status": "ausente"}]}
    b = {"requisitos": [{"requisito": "php", "tipo": "obrigatorio", "status": "parcial"},
                        {"requisito": "AWS", "tipo": "desejavel", "status": "ausente"}]}
    s = ats_review.summarize([a, b])
    assert s["contagem"]["obrigatorio"]["atende"] == 1 and s["contagem"]["desejavel"]["ausente"] == 1
    assert s["instaveis"] == ["php"]


def test_base_so_vale_com_trecho_conferido():
    items = [{"requisito": r, "tipo": "obrigatorio", "status": s, "evidencia": None, "sugestao": None}
             for r, s in (("Docker", "ausente"), ("Java", "ausente"), ("CI/CD", "parcial"))]
    base = [{"id": "B1", "fonte": "relatório 2026-01, Devenv", "texto": "Ambiente local com Docker Compose e CI"}]
    ats_review.apply_base(items, {"requisitos": [
        {"n": 1, "evidencias": [{"id": "B1", "trecho": "ambiente local com Docker"}, {"id": "B9", "trecho": "ambiente local"}]},
        {"n": 2, "evidencias": [{"id": "B1", "trecho": "cinco anos de Java"}]},
        {"n": 3, "evidencias": [{"id": "B1", "trecho": "Docker Compose e CI"}]},
        {"n": 7, "evidencias": []}]}, base)
    assert [i["status"] for i in items] == ["na_base", "ausente", "parcial"]
    assert len(items[0]["base"]) == 1 and "base" not in items[1] and items[2]["base"]
    assert ats_review.count(items)["obrigatorio"] == {"atende": 0, "parcial": 1, "ausente": 1, "na_base": 1}


def test_execucao_completa_sem_rede(tmp_path, monkeypatch, capsys):
    vaga, texto = tmp_path / "vaga.txt", tmp_path / "cv.txt"
    vaga.write_text("PHP e Docker", encoding="utf-8")
    texto.write_text("Desenvolvedor PHP", encoding="utf-8")
    monkeypatch.setenv("GOOGLE_API_KEY", "x")
    monkeypatch.setenv("GEMINI_MODEL", "modelo")
    monkeypatch.setattr(ats_review.knowledge_base, "build", lambda *_: [
        {"id": "B1", "fonte": "relatório 2026-01, Devenv", "texto": "Ambiente local com Docker Compose"}])

    def fake(prompt, *_):
        if "REGISTROS:" in prompt:
            return {"requisitos": [{"n": 1, "evidencias": [{"id": "B1", "trecho": "local com Docker Compose"}]}]}
        return {"requisitos": [{"requisito": "PHP", "status": "atende", "evidencia": "Desenvolvedor PHP"},
                               {"requisito": "Docker", "status": "ausente", "evidencia": None}]}
    monkeypatch.setattr(ats_review, "call_gemini", fake)
    assert ats_review.main([str(vaga), "--text", str(texto), "--out", str(tmp_path / "out")]) == 0
    md = (tmp_path / "out/vaga-cv.md").read_text(encoding="utf-8")
    assert "na base, fora do CV" in md and "relatório 2026-01, Devenv" in md
    assert "1 na base" in capsys.readouterr().out

    def quebra(prompt, *_):
        if "REGISTROS:" in prompt:
            raise RuntimeError("Gemini indisponível")
        return fake(prompt)
    monkeypatch.setattr(ats_review, "call_gemini", quebra)
    assert ats_review.main([str(vaga), "--text", str(texto), "--out", str(tmp_path / "out")]) == 0
    assert "não foi consultada" in (tmp_path / "out/vaga-cv.md").read_text(encoding="utf-8")
