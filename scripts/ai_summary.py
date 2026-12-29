"""Frentes de trabalho e skills do mês com Gemini (decidido pelo autor em 2026-12-17).

Entrada (só em memória, nunca gravada): por projeto, os PRs mesclados (título, começo da descrição,
caminhos dos arquivos alterados) e as mensagens de commit do mês. Em repo pessoal da allowlist sem PR
no mês, também o código no último commit do mês (README, lista de arquivos e trechos de configuração),
para os commits genéricos ("Initial commit") virarem frente (autor, 2026-12-24). Só GitHub. Antes do
envio, e-mails, links, tokens e hashes são removidos.

A IA não escreve prosa livre sobre o mês. Ela só agrupa os itens (PRs e commits) em frentes de
trabalho concretas (módulo, integração, regra de negócio) e descreve cada uma em duas frases: o que
mudou no sistema e como, tecnicamente. Os pesos (PRs, commits, linhas) e o resumo do mês são
calculados por script (worklog.month_summary), a partir dos itens que a IA atribuiu a cada frente.

Uma chamada por projeto: falha ou tempo esgotado afeta só aquele projeto ("ai.status" = parcial).
Se o modelo principal esgota as tentativas ou a cota, o projeto é tentado no modelo reserva
("ai.fallback" registra onde). GEMINI_MODEL e GEMINI_FALLBACK_MODEL aceitam "auto" (padrão): o
script lista os modelos da chave e usa o gemini-N-flash mais recente (nomes mudam e saem do ar).
"auto-lite" faz o mesmo com o flash-lite, que tem cota própria.

Salvaguardas:
- Item inexistente, frente genérica ("correções diversas", "melhorias") e projeto inventado são
  descartados; cada item conta em uma frente só.
- Skills só de skills.json, sem as comportamentais (category "soft"). O que a IA reconhece fora da lista vira sugestão no relatório privado
  (skill_candidates), para o autor decidir se entra em skills.json.
- Links, e-mails e referências a PR/issue (#123) são removidos da saída.
- Sem GOOGLE_API_KEY, o relatório sai sem frentes e marcado ("ai.status" = off).
- A IA não escreve autoavaliação nem campos humanos.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Callable

import requests

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODEL = "auto"  # sem GEMINI_MODEL: o flash mais recente disponível para a chave
MAX_ITEMS = 250  # por projeto
MAX_FILES = 25  # caminhos por PR
BODY_CHARS = 600
COMMIT_CHARS = 400
TIMEOUT = 180
RETRY_WAIT = (20, 60, 120, 180)
FALLBACK_MODEL = "auto"  # reserva: o flash mais recente que não seja o principal
MAX_PROMPT_CHARS = 60000  # itens de um projeto; acima disso, descrições e arquivos são encurtados
RETRY_STATUS = {429, 500, 502, 503, 504}
SMALL_ITEMS = 15  # projeto com até isso de itens vai junto com outros pequenos numa chamada só
BATCH_ITEMS = 60  # itens por chamada conjunta
KINDS = ("feature", "correcao", "refatoracao", "performance", "integracao", "infra", "teste", "manutencao")

REDACT = [
    (re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b"), "[cpf]"),
    (re.compile(r"\b[0-9A-Z]{2}\.[0-9A-Z]{3}\.[0-9A-Z]{3}/[0-9A-Z]{4}-\d{2}\b|\b\d{14}\b"), "[cnpj]"),
    (re.compile(r"(?<![\w.-])(?:\+?55[\s-]?)?(?:\(\d{2}\)|\d{2})[\s-]?9?\d{4}[\s-]?\d{4}(?![\w-])"), "[telefone]"),
    (re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"), "[email]"),
    (re.compile(r"https?://\S+"), "[link]"),
    (re.compile(r"\b(ghp|gho|ghs|github_pat)_[A-Za-z0-9_]+"), "[token]"),
    (re.compile(r"\b[0-9a-f]{12,40}\b"), "[hash]"),
]
BODY_NOISE = [
    re.compile(r"<!--.*?-->", re.S),
    re.compile(r"!\[[^\]]*\]\([^)]*\)"),  # imagens
    re.compile(r"^\s*[-*]\s*\[[ xX]\].*$", re.M),  # checklists de template
    re.compile(r"<[^>]+>"),
]
CLEAN_OUTPUT = [
    (re.compile(r"https?://\S+"), ""),
    (re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"), ""),
    (re.compile(r"\b(PR|pull request|issue)\s*#?\d+\b", re.I), ""),
    (re.compile(r"(?<![\w&])#\d+\b"), ""),
]
GENERIC = re.compile(
    r"^(corre[çc](ão|ões|oes)|ajustes?|melhorias?|manuten[çc](ão|ões)|refatora[çc](ão|ões)|diversos|outros|"
    r"geral|bugs?|fixes|tarefas)( (diversas|diversos|gerais|de c[óo]digo|pontuais|variad[oa]s|no c[óo]digo|"
    r"de bugs?|e melhorias|e ajustes))*$", re.I)

PROMPT = """Você é um arquiteto de software revisando o trabalho de um desenvolvedor em {month}.
Escreva em português do Brasil. Devolva APENAS JSON válido.

Entrada: um ou mais projetos, cada um com seus itens de trabalho. PRs (id P*) têm título, começo da descrição e
arquivos alterados. Commits (id C*) têm a mensagem. Os ids valem dentro do projeto.

Tarefa: em cada projeto, separadamente, agrupar os itens em FRENTES DE TRABALHO e descrever cada uma com detalhe técnico.
Uma frente é um assunto concreto do sistema: um módulo, integração, funcionalidade, regra de negócio ou problema
(ex.: "Integração de pagamento Pix", "Endereço de cobrança no checkout de visitante", "CNPJ alfanumérico no cadastro").
Proibido criar frentes genéricas ("Correções diversas", "Melhorias", "Refatoração de código", "Ajustes de interface").
Item que não se encaixa num assunto concreto fica fora de qualquer frente.

Para cada frente:
- nome: 2 a 7 palavras, com o nome do módulo, integração ou regra que aparece nos itens.
- tipo: um de {kinds} (o que predomina).
- itens: ids dos itens da frente. Cada id em no máximo uma frente.
- entrega: 1 ou 2 frases sobre o que mudou no comportamento do sistema: regras, campos, telas, fluxos, casos de borda.
- tecnico: 1 a 3 frases sobre COMO foi feito, com base nos arquivos e textos: camadas e componentes tocados
  (ex.: plugin/interceptor, observer, preference, resolver GraphQL, endpoint REST, model/repository, setup patch/db_schema,
  template .phtml, componente Alpine/Knockout/Vue, layout XML, configuração di.xml, job/cron, fila, cache, testes),
  padrões e decisões visíveis. Cite nomes de módulos e componentes; não liste caminhos completos.
- skills: ids de skills_permitidas evidenciados diretamente pelos itens ou arquivos da frente. Pode ser [].
- skills_novas: tecnologias, padrões ou práticas evidentes nos itens que NÃO estão em skills_permitidas
  (ex.: "Redis", "REST API", "MySQL", "testes de integração"). Nome curto. Pode ser [].

Projeto com "codigo" (README, arquivos e trechos de configuração do repositório no fim do mês): use-o só para
entender o que commits genéricos ("Initial commit", "Update", "first commit") entregaram. O commit que cria o
repositório ou traz o módulo pode formar a frente do próprio módulo, descrita pelo que o código mostra (o que o
módulo faz, onde se integra, configurações). Não descreva partes do código que nenhum commit do mês tocou.

Regras: use só o que está nos itens; não invente impacto, números, resultados ou motivação. Sem adjetivos nem elogios.
Não cite números de PR, links, hashes, e-mails ou nomes de pessoas.

Saída (um objeto por projeto recebido, com o nome exatamente como recebido):
{{"projetos": [{{"projeto": "", "frentes": [{{"nome": "", "tipo": "", "itens": ["P1", "C2"], "entrega": "", "tecnico": "", "skills": [], "skills_novas": []}}]}}]}}

skills_permitidas:
{skills}

PROJETOS:
{items}
"""


def redact(text: str) -> str:
    for pattern, repl in REDACT:
        text = pattern.sub(repl, text)
    return text


def clean_body(text: str) -> str:
    for pattern in BODY_NOISE:
        text = pattern.sub(" ", text)
    return re.sub(r"\s+", " ", redact(text)).strip()[:BODY_CHARS]


def clean(text: str) -> str:
    for pattern, repl in CLEAN_OUTPUT:
        text = pattern.sub(repl, text)
    return re.sub(r"\s{2,}", " ", re.sub(r"\(\s*\)", "", text)).strip()


def build_items(texts: dict) -> list[dict]:
    """Itens de um projeto para a IA: PRs (P1..) e commits (C1..), sem repetir o mesmo texto."""
    items, seen = [], set()
    for pr in texts.get("prs", []):
        title = redact(pr["title"])
        seen.add(title.lower())
        item = {"id": f"P{len(items) + 1}", "titulo": title, "linhas": pr.get("lines", 0)}
        body = clean_body(pr.get("body") or "")
        if body:
            item["descricao"] = body
        if pr.get("files"):
            item["arquivos"] = [redact(f) for f in pr["files"][:MAX_FILES]]
        items.append(item)
    n = 0
    for message in texts.get("commits", []):
        text = re.sub(r"\s+", " ", redact(message)).strip()[:COMMIT_CHARS]
        if text.lower() in seen or message.splitlines()[0].strip().lower() in seen:
            continue  # commit de squash com o mesmo texto do PR
        seen.add(text.lower())
        n += 1
        items.append({"id": f"C{n}", "mensagem": text})
    return fit(items[:MAX_ITEMS])


def code_context(code: dict) -> dict:
    """Código do repo para a IA, com e-mails, links, tokens e hashes removidos."""
    out = {}
    if code.get("readme"):
        out["readme"] = redact(code["readme"])
    if code.get("arquivos"):
        out["arquivos"] = [redact(p) for p in code["arquivos"]]
    if code.get("trechos"):
        out["trechos"] = {redact(k): redact(v) for k, v in code["trechos"].items()}
    return out


def fit(items: list[dict], limit: int = MAX_PROMPT_CHARS) -> list[dict]:
    """Encurta o envio de projetos grandes (envio grande demora e falha mais com 503/timeout):
    menos arquivos e descrição menor, depois sem arquivos, depois sem descrição."""
    def size(xs):
        return len(json.dumps(xs, ensure_ascii=False))
    steps = [(10, 300), (0, 200), (0, 0)]
    for n_files, n_body in steps:
        if size(items) <= limit:
            break
        items = [{k: (v[:n_files] if k == "arquivos" else v[:n_body] if k == "descricao" else v)
                  for k, v in i.items() if not ((k == "arquivos" and not n_files) or (k == "descricao" and not n_body))}
                 for i in items]
    return items


class ModelDown(RuntimeError):
    """O modelo não deve mais ser tentado nesta execução (tentativas esgotadas ou cota diária)."""


def quota_info(resp) -> tuple[bool, float]:
    """(cota diária esgotada?, espera pedida pelo Google em segundos) de um 429."""
    try:
        details = resp.json().get("error", {}).get("details", [])
    except (ValueError, AttributeError):
        return False, 0.0
    daily, delay = False, 0.0
    for d in details if isinstance(details, list) else []:
        if not isinstance(d, dict):
            continue
        for v in d.get("violations") or []:
            if isinstance(v, dict) and "perday" in str(v.get("quotaId", "")).lower():
                daily = True
        m = re.fullmatch(r"(\d+(?:\.\d+)?)s", str(d.get("retryDelay", "")))
        if m:
            delay = float(m.group(1))
    return daily, delay


def call_gemini(prompt: str, key: str, model: str, sleep: Callable[[float], None] = time.sleep,
                waits: tuple = RETRY_WAIT, timeout: float = TIMEOUT) -> dict:
    """Uma chamada, com novas tentativas em 429/5xx, tempo esgotado e queda de conexão. No 429,
    espera o que o Google pedir (retryDelay); cota diária esgotada não é tentada de novo."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}}
    last, wait = "indisponível", 0.0
    for attempt in range(len(waits) + 1):
        if attempt:
            sleep(max(waits[attempt - 1], wait))
        wait = 0.0
        try:
            resp = requests.post(url, json=body, headers={"x-goog-api-key": key}, timeout=timeout)
        except (requests.Timeout, requests.ConnectionError) as exc:
            last = type(exc).__name__
            continue
        if resp.status_code == 429:
            daily, wait = quota_info(resp)
            if daily:
                raise ModelDown(f"HTTP 429{google_error(resp)} (cota diária esgotada)")
        if resp.status_code in RETRY_STATUS:
            last = f"HTTP {resp.status_code}{google_error(resp)}"
            continue
        if resp.status_code == 404:  # modelo inexistente ou retirado
            raise ModelDown(f"HTTP 404{google_error(resp)}")
        if resp.status_code >= 400:
            raise RuntimeError(f"HTTP {resp.status_code}{google_error(resp)}")
        return json.loads(resp.json()["candidates"][0]["content"]["parts"][0]["text"])
    raise ModelDown(f"{last} após {len(waits) + 1} tentativas")


def list_models(key: str) -> list[str]:
    """Modelos da chave que aceitam generateContent (sem o prefixo "models/")."""
    resp = requests.get("https://generativelanguage.googleapis.com/v1beta/models", params={"pageSize": 1000},
                        headers={"x-goog-api-key": key}, timeout=30)
    if resp.status_code >= 400:
        raise RuntimeError(f"lista de modelos: HTTP {resp.status_code}{google_error(resp)}")
    return [m["name"].removeprefix("models/") for m in resp.json().get("models", [])
            if "generateContent" in m.get("supportedGenerationMethods", [])]


AUTO_NAMES = ("auto", "auto-lite", "auto-pro")


def pick_model(names: list[str], exclude: set, lite: bool = False, tier: str | None = None) -> str | None:
    """O gemini-N-flash estável mais recente fora de `exclude`; sem ele, o flash-lite mais recente.

    Com `lite` (GEMINI_MODEL="auto-lite") ou tier "lite", a ordem se inverte: flash-lite primeiro. O
    flash-lite tem cota própria, útil quando a cota diária do flash acaba. Com tier "pro"
    ("auto-pro"), o Pro mais recente vem antes (estável antes de preview), depois flash e flash-lite."""
    tier = tier or ("lite" if lite else "flash")
    flash, flash_lite = r"gemini-(\d+(?:\.\d+)?)-flash", r"gemini-(\d+(?:\.\d+)?)-flash-lite"
    order = {"lite": [flash_lite, flash], "flash": [flash, flash_lite],
             "pro": [r"gemini-(\d+(?:\.\d+)?)-pro", r"gemini-(\d+(?:\.\d+)?)-pro-preview(?:-[\d-]+)?",
                     flash, flash_lite]}[tier]
    if tier == "pro":  # Pro novo costuma sair só como preview: vale a versão mais alta, estável no empate
        found = [(float(m.group(1)), i == 0, n) for i, pattern in enumerate(order[:2]) for n in names
                 if n not in exclude for m in [re.fullmatch(pattern, n)] if m]
        if found:
            return max(found)[2]
        order = order[2:]
    for pattern in order:
        found = [(float(m.group(1)), n) for n in names if n not in exclude
                 for m in [re.fullmatch(pattern, n)] if m]
        if found:
            return max(found)[1]
    return None


def google_error(resp) -> str:
    """Status e começo da mensagem de erro do Google (ex.: UNAVAILABLE, modelo sobrecarregado)."""
    try:
        err = resp.json().get("error", {})
        return f" {err.get('status', '')}: {redact(str(err.get('message', '')))[:120]}".rstrip(": ")
    except (ValueError, AttributeError):
        return ""


def load_skills(root: Path = ROOT) -> dict[str, str]:
    """id -> id, e nomes/aliases normalizados -> id (a IA às vezes devolve o nome).

    Skills comportamentais (category "soft") ficam de fora: commit não prova comunicação ou
    liderança, então só o autor as marca (timeline, PDI, CV). A IA nem as recebe na lista.
    """
    skills = json.loads((root / "skills.json").read_text(encoding="utf-8"))["skills"]
    lookup = {}
    for s in skills:
        if s["category"] == "soft":
            continue
        for key in [s["id"], s["name"]["pt"], s["name"]["en"], *s.get("aliases", [])]:
            lookup[key.strip().lower()] = s["id"]
    return lookup


def parse_themes(raw, items: list[dict], lookup: dict[str, str]) -> tuple[list[dict], list[str]]:
    """Valida a saída da IA. Devolve (frentes, skills sugeridas fora de skills.json)."""
    by_id = {i["id"]: i for i in items}
    used: set[str] = set()
    themes, candidates = [], set()
    for f in raw.get("frentes", []) if isinstance(raw, dict) else []:
        if not isinstance(f, dict):
            continue
        name = clean(str(f.get("nome") or ""))[:80]
        ids = [i for i in f.get("itens", []) if isinstance(i, str) and i in by_id and i not in used]
        if not name or not ids or GENERIC.match(name):
            continue
        used.update(ids)
        kind = str(f.get("tipo") or "").lower().replace("ç", "c").replace("ã", "a")
        skills = sorted({lookup[s.strip().lower()] for s in f.get("skills", []) + f.get("skills_novas", [])
                         if isinstance(s, str) and s.strip().lower() in lookup})
        for s in f.get("skills_novas", []):
            s = clean(s).strip() if isinstance(s, str) else ""
            if s and len(s) <= 40 and s.lower() not in lookup and not re.search(r"[#/@]|\d{3,}", s):
                candidates.add(s)
        themes.append({
            "name": name,
            "kind": kind if kind in KINDS else "outro",
            "prs": sum(1 for i in ids if i.startswith("P")),
            "commits": sum(1 for i in ids if i.startswith("C")),
            "lines": sum(by_id[i].get("linhas", 0) for i in ids),
            "detail": clean(str(f.get("entrega") or ""))[:600],
            "technical": clean(str(f.get("tecnico") or ""))[:900],
            "skills": skills,
        })
    themes.sort(key=lambda t: (-(t["prs"] + t["commits"]), -t["lines"], t["name"]))
    return themes, sorted(candidates, key=str.lower)


def batches(work: dict, small: int = SMALL_ITEMS, alone: set | None = None) -> list[list[str]]:
    """Projetos grandes (ou com código, `alone`) sozinhos; pequenos juntos, até BATCH_ITEMS itens e
    MAX_PROMPT_CHARS por chamada."""
    out, group, n, chars = [], [], 0, 0
    for name, items in work.items():
        if len(items) > small or name in (alone or ()):
            out.append([name])
            continue
        size = len(json.dumps(items, ensure_ascii=False))
        if group and (n + len(items) > BATCH_ITEMS or chars + size > MAX_PROMPT_CHARS):
            out.append(group)
            group, n, chars = [], 0, 0
        group.append(name)
        n, chars = n + len(items), chars + size
    if group:
        out.append(group)
    return out


def by_project(raw, batch: list[str]) -> dict:
    """Resposta da IA separada por projeto do lote. Projeto fora do lote é descartado."""
    if not isinstance(raw, dict):
        return {}
    if "projetos" not in raw and len(batch) == 1:
        return {batch[0]: raw}  # resposta no formato de um projeto só
    out = {}
    for p in raw.get("projetos") if isinstance(raw.get("projetos"), list) else []:
        if isinstance(p, dict) and p.get("projeto") in batch and p["projeto"] not in out:
            out[p["projeto"]] = p
    return out


def summarize(col, call: Callable[[str, str, str], dict] = call_gemini, env: dict | None = None,
              root: Path = ROOT, small: int = SMALL_ITEMS, down: set | None = None,
              discover: Callable[[str], list[str]] | None = None) -> dict:
    """{"status", "projects": {nome: {"themes", "skills", "uncategorized"}}, "skill_candidates"}.

    `down`: modelos fora do ar nesta execução, compartilhado entre os meses de um backfill para não
    gastar tentativas (e cota) num modelo que já falhou."""
    env = os.environ if env is None else env
    key = env.get("GOOGLE_API_KEY")
    model = env.get("GEMINI_MODEL") or DEFAULT_MODEL
    fallback = env.get("GEMINI_FALLBACK_MODEL") or FALLBACK_MODEL
    work = {name: build_items(t) for name, t in sorted(col.texts.items())}
    work = {name: items for name, items in work.items() if items}
    code = {name: code_context(c) for name, c in getattr(col, "code", {}).items() if name in work}
    empty = {"projects": {}, "skill_candidates": []}
    if not work:
        return {"status": {"status": "sem dados"}, **empty}
    if not key:
        return {"status": {"status": "off", "error": "GOOGLE_API_KEY ausente"}, **empty}
    lookup = load_skills(root)
    skill_list = json.dumps(sorted(set(lookup.values())))
    projects, candidates, errors, used_fallback = {}, set(), [], []
    down = set() if down is None else down
    discover = discover or list_models
    available: list[str] | None = None

    def resolve(name: str, exclude: set) -> str | None:
        nonlocal available
        if name not in AUTO_NAMES:
            return name
        if available is None:
            try:
                available = discover(key)
            except (RuntimeError, requests.RequestException, KeyError, ValueError):
                available = []
        return pick_model(available, exclude, tier={"auto-pro": "pro", "auto-lite": "lite"}.get(name, "flash"))

    model = resolve(model, set(down)) or model
    models = [model]
    for batch in batches(work, small, alone={n for n, c in code.items() if c}):
        payload = [{"projeto": name, "itens": work[name], **({"codigo": code[name]} if code.get(name) else {})}
                   for name in batch]
        prompt = PROMPT.format(month=col.period.label, kinds=", ".join(KINDS), skills=skill_list,
                               items=json.dumps(payload, ensure_ascii=False, indent=1))
        raw, failures = None, []
        if model in down and len(models) == 1:
            reserve = resolve(fallback, set(down) | {model})
            if reserve and reserve != model:
                models.append(reserve)
        for m in models:  # pode crescer no laço: o reserva entra quando o principal cai
            if m in down:
                failures.append(f"{m}: indisponível nesta execução, não tentado")
                continue
            try:
                raw = call(prompt, key, m)
            except (RuntimeError, requests.RequestException, KeyError, IndexError, ValueError) as exc:
                failures.append(f"{m}: {str(exc) or type(exc).__name__}")
                if isinstance(exc, ModelDown) or "tentativas" in str(exc) or "cota diária" in str(exc):
                    down.add(m)  # não insistir neste modelo nos próximos projetos e meses
                    if m == model and len(models) == 1:
                        reserve = resolve(fallback, set(down) | {model})
                        if reserve and reserve != model:
                            models.append(reserve)
                continue
            if m != model:
                used_fallback.append(f"{', '.join(batch)}: {m}")
            break
        if raw is None:
            errors.append(f"{', '.join(batch)}: {'; '.join(failures)}")
            continue
        for name, found in by_project(raw, batch).items():
            items = work[name]
            themes, new = parse_themes(found, items, lookup)
            candidates.update(new)
            covered = sum(t["prs"] + t["commits"] for t in themes)
            projects[name] = {"themes": themes, "skills": sorted({s for t in themes for s in t["skills"]}),
                              "uncategorized": len(items) - covered}
    status = {"status": "ok" if not errors else ("parcial" if projects else "erro"), "model": model}
    if errors:
        status["error"] = " | ".join(errors)[:800]
    if used_fallback:
        status["fallback"] = "; ".join(used_fallback)[:300]
    return {"status": status, "projects": projects, "skill_candidates": sorted(candidates, key=str.lower)}
