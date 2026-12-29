"""CV por vaga: a IA só escolhe entre o que existe; o resto é descartado (sem chamar o Gemini)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import ats_tailor  # noqa: E402

KEYWORDS = ["PHP", "Magento 2", "JavaScript"]
COMPANIES = {"empresa-a": 4, "empresa-b": 2}
COURSES = ["c1", "c2", "c3"]


def run(raw, lang="auto"):
    return ats_tailor.validate(raw, keywords=KEYWORDS, companies=COMPANIES, course_ids=COURSES, lang=lang)


def test_descarta_o_que_nao_existe():
    tailor, dropped = run({
        "idioma": "en",
        "palavras_chave": ["javascript", "Kubernetes", "PHP", "PHP"],
        "ordem_experiencia": {"empresa-a": [3, 0, 9, 0, "1"], "inventada": [0]},
        "cursos": ["c2", "c9", "c2"],
    })
    assert tailor == {"lang": "en", "keywords": ["JavaScript", "PHP"],
                      "experience_order": {"empresa-a": [3, 0]}, "courses": ["c2"]}
    assert any("Kubernetes" in d for d in dropped)
    assert any("inventada" in d for d in dropped)
    assert any("c9" in d for d in dropped)


def test_idioma_forcado_prevalece_e_saida_invalida_vira_vazia():
    tailor, _ = run({"idioma": "en"}, lang="pt")
    assert tailor["lang"] == "pt"
    tailor, _ = run("não é json", lang="auto")
    assert tailor == {"lang": "pt", "keywords": [], "experience_order": {}, "courses": []}


def test_palavras_permitidas_sao_so_as_mais_usadas():
    allowed = ats_tailor.allowed_keywords(ROOT, "pt")
    stack = {i for g in ats_tailor.load(ROOT / "cv.json")["tech_stack"].values() for i in g["items"]}
    assert stack <= set(allowed)
    soft = {s["name"]["pt"] for s in ats_tailor.load(ROOT / "skills.json")["skills"] if s["category"] == "soft"}
    assert not soft & set(allowed)
