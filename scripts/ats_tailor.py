"""Versão do ATS sob medida para UMA vaga (decidido pelo autor em 2026-12-19). Usado por ats-vaga.yml.

O CV é um só (cv.json). Para uma vaga, a IA (Gemini) só ESCOLHE e REORDENA o que já existe:
- palavras-chave da seção "Competências-Chave", tiradas de uma lista fechada do que o autor mais usou
  (stack do CV ou 6+ meses nos relatórios privados; curso sozinho não basta);
- a ordem das descrições de cada experiência (permutação dos itens existentes; nenhum é reescrito);
- quais cursos e certificações aparecem, e em que ordem;
- o idioma, quando pedido "auto" (o da vaga).

A IA não escreve texto nenhum que vá ao PDF. O script descarta palavra-chave fora da lista,
índice inexistente e curso que não está no ATS. Saída: tailor.json, lido por index.html via
window.__ATS_TAILOR__ (scripts/ats_pdf.js).

Uso:
  python scripts/ats_tailor.py vaga.txt --lang auto --out out/tailor.json
Requer GOOGLE_API_KEY. Modelo: GEMINI_MODEL (padrão "auto").
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ats_review  # noqa: E402  (redact, call_gemini)

ROOT = Path(__file__).resolve().parent.parent
MAX_KEYWORDS = 15
MAX_COURSES = 15
MIN_MONTHS = 6

PROMPT = """Você adapta um CV a UMA vaga sem inventar nada. Devolva APENAS JSON válido.
Você só pode escolher e reordenar itens que já existem nas listas abaixo. Não escreva texto novo.

1. idioma: {lang_rule}
2. palavras_chave: até {max_kw} itens COPIADOS EXATAMENTE de palavras_permitidas, na ordem de
   importância para a vaga. Só o que a vaga pede ou que é diretamente relacionado. Pode ser menos.
3. ordem_experiencia: para cada empresa, a lista de índices das descrições, da mais para a menos
   relevante para a vaga. Use todos os índices existentes, cada um uma vez.
4. cursos: até {max_courses} ids de cursos_disponiveis, do mais para o menos relevante para a vaga.
   Deixe de fora os que não têm relação com a vaga.

Saída:
{{"idioma": "pt", "palavras_chave": ["..."], "ordem_experiencia": {{"empresa-id": [0, 1]}}, "cursos": ["id"]}}

palavras_permitidas:
{keywords}

experiencias (empresa-id: índice: descrição):
{experience}

cursos_disponiveis (id: título):
{courses}

VAGA:
<<<
{job}
>>>
"""


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text)).strip().lower()


def ats_courses(root: Path) -> list[dict]:
    """Cursos que o PDF por vaga pode usar (fetchCourses('ats') em index.html): curso/certificação, tela ats, relevância ≥ 1."""
    events = load(root / "timeline.json")["events"]
    items = [e for e in events if e["type"] in ("course", "certificate")
             and (not e.get("show_in") or "ats" in e["show_in"])]
    return sorted(items, key=lambda e: e["date"], reverse=True)


def allowed_keywords(root: Path, lang: str) -> list[str]:
    """Skills que o autor realmente mais usou: as da stack do CV (com o nome que aparece no CV) e as
    que aparecem em MIN_MONTHS+ meses nos relatórios privados. Curso sozinho não basta, e
    comportamentais (soft) ficam de fora. Um nome por skill."""
    skills = {s["id"]: s for s in load(root / "skills.json")["skills"] if s["category"] != "soft"}
    lookup = {}
    for s in skills.values():
        for key in [s["id"], s["name"]["pt"], s["name"]["en"], *s.get("aliases", [])]:
            lookup[norm(key)] = s["id"]
    names: dict[str, str] = {}
    cv = load(root / "cv.json")
    for group in cv["tech_stack"].values():
        for item in group["items"]:
            names.setdefault(lookup.get(norm(item), item), item)
    months: Counter = Counter()
    for path in glob.glob(str(root / "private/reports/*.json")):
        seen = set()
        for project in load(Path(path)).get("projects", []):
            seen |= set(project.get("skills") or [])
        months.update(seen)
    for sid, n in months.items():
        if n >= MIN_MONTHS and sid in skills:
            names.setdefault(sid, skills[sid]["name"][lang])
    return sorted(names.values(), key=str.lower)


def validate(raw: dict, *, keywords: list[str], companies: dict[str, int], course_ids: list[str],
             lang: str) -> tuple[dict, list[str]]:
    """Mantém só o que existe. Devolve (tailor, descartes)."""
    dropped: list[str] = []
    raw = raw if isinstance(raw, dict) else {}
    if lang == "auto":
        lang = raw.get("idioma") if raw.get("idioma") in ("pt", "en") else "pt"
    by_norm = {norm(k): k for k in keywords}
    chosen: list[str] = []
    for k in raw.get("palavras_chave", []) or []:
        hit = by_norm.get(norm(k)) if isinstance(k, str) else None
        if hit and hit not in chosen:
            chosen.append(hit)
        elif not hit:
            dropped.append(f"palavra-chave fora da lista: {k}")
    order: dict[str, list[int]] = {}
    for cid, idx in (raw.get("ordem_experiencia") or {}).items():
        if cid not in companies or not isinstance(idx, list):
            dropped.append(f"empresa inexistente: {cid}")
            continue
        clean = []
        for i in idx:
            if isinstance(i, int) and 0 <= i < companies[cid] and i not in clean:
                clean.append(i)
            else:
                dropped.append(f"índice inválido em {cid}: {i}")
        if clean:
            order[cid] = clean
    courses: list[str] = []
    for c in raw.get("cursos", []) or []:
        if c in course_ids and c not in courses:
            courses.append(c)
        else:
            dropped.append(f"curso inexistente: {c}")
    tailor = {"lang": lang, "keywords": chosen[:MAX_KEYWORDS], "experience_order": order,
              "courses": courses[:MAX_COURSES]}
    return tailor, dropped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("vaga", type=Path)
    parser.add_argument("--lang", choices=("auto", "pt", "en"), default="auto")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    key = os.environ.get("GOOGLE_API_KEY")
    if not key:
        print("GOOGLE_API_KEY ausente.")
        return 1
    model = os.environ.get("GEMINI_MODEL") or "auto"
    if model in ("auto", "auto-lite", "auto-pro"):
        import ai_summary
        tier = {"auto-lite": "lite", "auto-pro": "pro"}.get(model, "flash")
        model = ai_summary.pick_model(ai_summary.list_models(key), set(), tier=tier) or "gemini-flash-latest"

    job = ats_review.redact(args.vaga.read_text(encoding="utf-8")).strip()
    if len(job) < 80:
        print("Descrição da vaga curta demais.")
        return 1
    prompt_lang = "pt" if args.lang == "auto" else args.lang  # listas no idioma pedido; auto: pt
    cv = load(ROOT / "cv.json")
    companies = {c["id"]: len(c["descriptions"]) for c in cv["experience"]["companies"]}
    courses = ats_courses(ROOT)
    keywords = allowed_keywords(ROOT, prompt_lang)
    experience = "\n".join(f"{c['id']}: {i}: {d[prompt_lang]}" + "".join(f" / {it[prompt_lang]}" for it in d.get("items", []))
                           for c in cv["experience"]["companies"] for i, d in enumerate(c["descriptions"]))
    lang_rule = ('"pt" ou "en", o idioma em que a vaga está escrita.' if args.lang == "auto"
                 else f'sempre "{args.lang}".')
    prompt = PROMPT.format(lang_rule=lang_rule, max_kw=MAX_KEYWORDS, max_courses=MAX_COURSES,
                           keywords="\n".join(keywords), experience=experience,
                           courses="\n".join(f"{e['id']}: {e['title'][prompt_lang]}" for e in courses),
                           job=job)
    raw = ats_review.call_gemini(prompt, key, model)
    tailor, dropped = validate(raw, keywords=keywords, companies=companies,
                               course_ids=[e["id"] for e in courses], lang=args.lang)
    if args.lang == "auto" and tailor["lang"] == "en":
        # Palavras-chave foram oferecidas em pt: troca pelo nome em en da mesma skill.
        pt_to_en = {s["name"]["pt"]: s["name"]["en"] for s in load(ROOT / "skills.json")["skills"]}
        tailor["keywords"] = [pt_to_en.get(k, k) for k in tailor["keywords"]]
    tailor["model"] = model
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(tailor, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Idioma: {tailor['lang']} · palavras-chave: {len(tailor['keywords'])} · "
          f"cursos: {len(tailor['courses'])} · descartes: {len(dropped)} · modelo: {model}")
    for d in dropped:
        print(f"  descartado: {d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
