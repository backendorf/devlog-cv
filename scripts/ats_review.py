"""Avaliação do CV contra UMA vaga específica, com Gemini (docs/automacao.md). Opcional.

Não produz nota solta. Produz, por requisito da vaga: onde aparece no CV (citação literal) ou
"ausente", e uma sugestão. A contagem final é feita por este script, não pelo modelo.

Salvaguardas:
- O texto avaliado é o texto visível do index.html (gerado por scripts/ats_check.js com ATS_TEXT_DIR),
  sem e-mail, telefone e links.
- Cada citação devolvida pelo modelo é conferida no texto do CV; citação que não existe é marcada
  como inválida e o requisito conta como ausente (o modelo não pode inventar evidência).
- Roda a mesma vaga N vezes e mostra os requisitos cujo status oscilou: status instável não deve
  ser usado para decidir nada.
- Requisito que não aparece por inteiro no CV é procurado no resto da base (knowledge_base.py: relatórios,
  timeline, portfólio). A citação também é conferida; "na_base" quer dizer "há registro, mas não no CV".
- Não altera o CV.

Uso:
  python scripts/ats_review.py private/vagas/2026-12-17-empresa.md --text ats-text/cv-pt.txt --out saida [--runs 2]
Requer GOOGLE_API_KEY. Modelo: GEMINI_MODEL (conferir o nome atual na documentação do Gemini).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import textwrap
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import knowledge_base  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODEL = "auto"  # sem GEMINI_MODEL: escolhido pela lista de modelos da chave
STATUSES = ("atende", "parcial", "ausente")
NA_BASE = "na_base"  # só o script atribui: ausente no CV, com registro conferido na base
MIN_QUOTE = 12

REDACTIONS = [
    (re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"), "[email]"),
    (re.compile(r"https?://\S+|\b[\w-]+(\.[\w-]+)*\.(com|br|io|dev|net|org)(/\S*)?", re.I), "[link]"),
    (re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b"), "[cpf]"),
]

PROMPT = """Você é um recrutador técnico crítico avaliando um CV contra UMA vaga. Devolva APENAS JSON válido.
Regras:
- Liste cada requisito da vaga (técnico ou de experiência), na ordem em que aparece, sem inventar requisitos.
- "tipo": "obrigatorio" ou "desejavel", conforme a vaga. Na dúvida, "obrigatorio".
- "evidencia": trecho COPIADO LITERALMENTE do CV que comprova o requisito, ou null. Não parafraseie.
- "status": "atende" (evidência clara), "parcial" (relacionada, mas incompleta) ou "ausente".
- "sugestao": o que falta no CV para esse requisito, em uma frase. Não sugira inventar experiência.
- Sem elogios, sem nota geral, sem adjetivos.
- Dados insuficientes: explique em "limitacoes".
Saída:
{"requisitos": [{"requisito": "...", "tipo": "obrigatorio", "evidencia": "..." , "status": "atende", "sugestao": "..."}],
 "limitacoes": ["..."]}

VAGA:
<<<
{job}
>>>

CV:
<<<
{cv}
>>>
"""

BASE_PROMPT = """Procure, nos registros de trabalho de um desenvolvedor, evidência para requisitos de UMA vaga.
Devolva APENAS JSON válido.
Regras:
- Avalie TODOS os requisitos, um por um. Para cada um, use só os registros listados abaixo dele.
- Cite até 2 registros que o comprovem. Usar a tecnologia pedida num projeto já comprova experiência com ela.
- "id": o id do registro. "trecho": texto COPIADO LITERALMENTE desse registro, sem traduzir nem parafrasear.
- Tecnologia parecida não comprova: Magento/Adobe Commerce não comprova AEM; JavaScript não comprova Java.
- Curso ou vídeo comprova estudo, nunca experiência profissional nem anos de experiência.
- Requisito com vários itens: só cite se o registro comprovar o principal.
- Sem evidência direta, devolva "evidencias": []. Na dúvida, devolva vazio.
Saída:
{"requisitos": [{"n": 1, "evidencias": [{"id": "B1", "trecho": "..."}]}]}

REQUISITOS E REGISTROS:
{base}
"""


PHONE = re.compile(r"\+?\d[\d\s().-]{7,}\d")


def redact(text: str) -> str:
    # Telefone: só sequências com 10+ dígitos (não confunde com períodos como "08/2020 - 12/2025").
    text = PHONE.sub(lambda m: "[telefone]" if len(re.sub(r"\D", "", m.group())) >= 10 else m.group(), text)
    for pattern, repl in REDACTIONS:
        text = pattern.sub(repl, text)
    return text


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def call_gemini(prompt: str, key: str, model: str) -> dict:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
    }
    for attempt in range(4):
        resp = requests.post(url, json=body, headers={"x-goog-api-key": key}, timeout=120)
        if resp.status_code in (429, 500, 503) and attempt < 3:
            time.sleep(10 * (attempt + 1))
            continue
        resp.raise_for_status()
        text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text)
    raise RuntimeError("Gemini indisponível")


def check_run(result: dict, cv: str) -> dict:
    """Valida a estrutura e confere cada citação no texto do CV."""
    cv_norm = normalize(cv)
    out = []
    for item in result.get("requisitos", []):
        req = str(item.get("requisito", "")).strip()
        if not req:
            continue
        status = item.get("status") if item.get("status") in STATUSES else "ausente"
        evidence = item.get("evidencia")
        valid = bool(evidence) and normalize(str(evidence)) in cv_norm
        if status != "ausente" and not valid:
            status, note = "ausente", "citação não encontrada no CV"
        else:
            note = None
        out.append({
            "requisito": req,
            "tipo": "desejavel" if item.get("tipo") == "desejavel" else "obrigatorio",
            "evidencia": evidence if valid else None,
            "status": status,
            "sugestao": item.get("sugestao"),
            **({"verificacao": note} if note else {}),
        })
    return {"requisitos": out, "limitacoes": list(result.get("limitacoes", []))}


def base_prompt(items: list[dict], base: list[dict]) -> str | None:
    """Pedido com os registros candidatos de cada requisito, ou None se nenhum cita os termos."""
    blocks = []
    for n, item in enumerate(items, 1):
        if rows := knowledge_base.candidates(item["requisito"], base):
            blocks.append("\n".join([f"## {n}. {item['requisito']}",
                                     *(f"{b['id']} [{b['fonte']}] {b['texto']}" for b in rows)]))
    return BASE_PROMPT.replace("{base}", "\n\n".join(blocks)) if blocks else None


def apply_base(items: list[dict], result: dict, base: list[dict]) -> None:
    """Anota em cada requisito os registros da base cujo trecho existe mesmo; ausente vira na_base."""
    by_id = {b["id"]: b for b in base}
    for found in result.get("requisitos", []):
        n = found.get("n")
        if not isinstance(n, int) or not 1 <= n <= len(items):
            continue
        valid = []
        for ev in found.get("evidencias") or []:
            row, quote = by_id.get(ev.get("id")), str(ev.get("trecho") or "").strip()
            if row and len(quote) >= MIN_QUOTE and normalize(quote) in normalize(row["texto"]):
                valid.append({"fonte": row["fonte"], "trecho": quote})
        if valid:
            items[n - 1]["base"] = valid[:2]
            if items[n - 1]["status"] == "ausente":
                items[n - 1]["status"] = NA_BASE


def count(items: list[dict]) -> dict:
    counts = {t: {s: 0 for s in (*STATUSES, NA_BASE)} for t in ("obrigatorio", "desejavel")}
    for item in items:
        counts[item["tipo"]][item["status"]] += 1
    return counts


def summarize(runs: list[dict]) -> dict:
    """Contagem pelo script (não pelo modelo) e requisitos com status instável entre execuções."""
    by_req: dict[str, set[str]] = {}
    for run in runs:
        for item in run["requisitos"]:
            by_req.setdefault(normalize(item["requisito"]), set()).add(item["status"])
    unstable = sorted(r for r, s in by_req.items() if len(s) > 1)
    sizes = {len(r["requisitos"]) for r in runs}
    return {"contagem": count(runs[0]["requisitos"]), "instaveis": unstable, "requisitos_por_execucao": sorted(sizes)}


def to_markdown(report: dict) -> str:
    s = report["resumo"]
    lines = [f"# Avaliação ATS: {report['vaga']}", "",
             f"Perfil: {report['texto']} · modelo: {report['modelo']} · execuções: {report['execucoes']}", "",
             "Sem nota geral (ver docs/automacao.md). Contagem da primeira execução:", ""]
    for tipo, c in s["contagem"].items():
        lines.append(f"- {tipo}: {c['atende']} atende, {c['parcial']} parcial, "
                     f"{c[NA_BASE]} na base mas fora do CV, {c['ausente']} ausente")
    if s["instaveis"]:
        lines += ["", "**Status instável entre execuções (não usar para decidir):**", ""]
        lines += [f"- {r}" for r in s["instaveis"]]
    if len(s["requisitos_por_execucao"]) > 1:
        lines += ["", f"Número de requisitos variou entre execuções: {s['requisitos_por_execucao']}."]
    lines += ["", "| Requisito | Tipo | Status | Evidência no CV | Na base de conhecimento | Sugestão |",
              "|---|---|---|---|---|---|"]
    for item in report["execucoes_detalhe"][0]["requisitos"]:
        ev = " ".join((item["evidencia"] or item.get("verificacao") or "").split()).replace("|", "/")
        base = "<br>".join(f"{textwrap.shorten(b['trecho'], 160, placeholder='…')} ({b['fonte']})" for b in item.get("base", [])).replace("|", "/")
        status = "**na base, fora do CV**" if item["status"] == NA_BASE else item["status"]
        lines.append(f"| {item['requisito']} | {item['tipo']} | {status} | {ev} | {base} | {item['sugestao'] or ''} |")
    lim = report["execucoes_detalhe"][0]["limitacoes"]
    if lim:
        lines += ["", "Limitações apontadas:", ""] + [f"- {x}" for x in lim]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("vaga", type=Path, help="arquivo da vaga em private/vagas/")
    parser.add_argument("--text", type=Path, required=True, help="texto visível do index.html (perfil-idioma.txt)")
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--no-base", action="store_true", help="compara só com o CV")
    args = parser.parse_args(argv)

    key = os.environ.get("GOOGLE_API_KEY")
    if not key:
        print("GOOGLE_API_KEY ausente.")
        return 1
    model = os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL
    if model in ("auto", "auto-lite"):  # mesmo critério do relatório (flash ou flash-lite mais recente)
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import ai_summary
        model = ai_summary.pick_model(ai_summary.list_models(key), set(), lite=model == "auto-lite") \
            or "gemini-flash-latest"
    cv = redact(args.text.read_text(encoding="utf-8"))
    job = redact(args.vaga.read_text(encoding="utf-8"))
    prompt = PROMPT.replace("{job}", job).replace("{cv}", cv)

    runs = [check_run(call_gemini(prompt, key, model), cv) for _ in range(max(1, args.runs))]
    resumo = summarize(runs)  # antes da base: a oscilação compara só a leitura do CV
    first = runs[0]
    pending = [i for i in first["requisitos"] if i["status"] != "atende"]
    base = [] if args.no_base else knowledge_base.build(ROOT, dt.date.today())
    if pending and base:
        for row in base:
            row["texto"] = redact(row["texto"])
        try:
            if prompt_base := base_prompt(pending, base):
                apply_base(pending, call_gemini(prompt_base, key, model), base)
        except (requests.RequestException, RuntimeError, ValueError, KeyError) as exc:
            print(f"Base de conhecimento não consultada: {type(exc).__name__}")
            first["limitacoes"].append("A base de conhecimento não foi consultada (erro na IA): \"ausente\" "
                                       "aqui quer dizer só que não está no CV.")
        resumo["contagem"] = count(first["requisitos"])
    report = {
        "vaga": args.vaga.stem,
        "texto": args.text.stem,
        "modelo": model,
        "data": dt.date.today().isoformat(),
        "execucoes": len(runs),
        "registros_da_base": len(base),
        "resumo": resumo,
        "execucoes_detalhe": runs,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    target = args.out / f"{args.vaga.stem}-{args.text.stem}"
    target.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    target.with_suffix(".md").write_text(to_markdown(report), encoding="utf-8")
    c = report["resumo"]["contagem"]["obrigatorio"]
    print(f"Obrigatórios: {c['atende']} atende, {c['parcial']} parcial, {c[NA_BASE]} na base, "
          f"{c['ausente']} ausente; "
          f"instáveis: {len(report['resumo']['instaveis'])}; registros da base: {len(base)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
