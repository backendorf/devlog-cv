"""Resumos públicos por projeto do mês (monthly/AAAA-MM.json, campo project_summaries), pelo Gemini.

Entrada: só as frentes de trabalho dos projetos públicos do mês, já guardadas no relatório privado
(sem nova coleta). Saída: para cada projeto, um parágrafo em pt e en sobre o que foi feito e como,
com o detalhe técnico das frentes (funcionalidades, integrações, padrões e stack).

O texto vai ao site, então o script descarta o parágrafo de um projeto se encontrar: link, e-mail, @,
número de PR, porcentagem, valor em dinheiro, número com 3 ou mais dígitos, nome de repo ou
organização que não seja público, primeira pessoa, ou tamanho acima do limite. Projetos descartados
são pedidos de novo uma vez, com o motivo. Sem chave, sem frentes ou com erro: sem resumo, e a
timeline mostra só o nome do projeto. Revisão humana no PR antes de ir ao ar; `note` (humano) aparece
acima dos projetos.

Modelo: GEMINI_SUMMARY_MODEL (padrão "auto-pro": o Pro mais recente da chave; se ele cair por cota
ou erro, o flash e depois o flash-lite).
"""
from __future__ import annotations

import json
import os
import re
from typing import Callable

import requests

import ai_summary
from validate import GENERIC_WORDS, in_public_name

MAX_CHARS = 1200  # por projeto e idioma: trava contra texto descontrolado, não meta de tamanho
MAX_THEMES = 60
WAITS = (15, 45)  # poucas tentativas: um mês sem resumo é melhor que uma Action presa
TIMEOUT = 180
DEFAULT_MODEL = "auto-pro"

PROMPT = """Você escreve a parte pública de um mês na timeline profissional de um desenvolvedor sênior
que mira cargos de arquitetura técnica. Mês: {month}.

Abaixo, as frentes de trabalho de cada projeto público (privadas, só para você entender o trabalho).
Para CADA projeto da lista, escreva um parágrafo em português e outro em inglês dizendo O QUE foi
entregue e COMO, com detalhe técnico concreto: funcionalidades e fluxos (ex.: método de pagamento
Pix no checkout, CNPJ alfanumérico no cadastro B2B), integrações, padrões e mecanismos usados
(ex.: mixins KnockoutJS, plugins PHP, layout XML, GraphQL, filas, service worker) e o motivo técnico
quando houver. Cubra as frentes mais relevantes; use quantas frases forem necessárias, sem enrolar.

Estilo: impessoal e factual, frases nominais ou sujeito oculto ("Implementação de...", "Refatoração
de..."), nunca primeira pessoa (eu, implementei, desenvolvi), sem adjetivos de autopromoção e sem
repetir o nome do projeto no texto.

Proibido: números, métricas, porcentagens, valores, prazos, nomes de pessoas, links, números de PR,
nomes de repositório ou de organização, dados de negócio do cliente (vendas, faturamento, estratégia
comercial, campanhas).
{retry}
Responda só JSON, com as chaves exatamente iguais aos nomes da lista:
{{"projetos": {{"<nome do projeto>": {{"pt": "...", "en": "..."}}}}}}

PROJETOS: {projects}

FRENTES:
{themes}
"""

FIRST_PERSON = re.compile(
    r"\b(?i:eu|meu|minha|meus|minhas|implementei|desenvolvi|realizei|refatorei|atuei|criei|ajustei|corrigi|"
    r"trabalhei|fiz|integrei|otimizei|migrei|construí|participei|my)\b|\bI\b")

FORBIDDEN = [
    re.compile(r"https?://|www\.", re.I),
    re.compile(r"\S+@\S+|@\w"),
    re.compile(r"#\d"),
    re.compile(r"%"),
    re.compile(r"R\$|US\$|\$\s?\d|€|£"),
    re.compile(r"\d{3,}"),
    re.compile(r"\b(PR|pull request)s?\s*\d", re.I),
]


def themes_for(report: dict, groups: dict[str, set[str]]) -> dict[str, list[dict]]:
    """Frentes de cada projeto público (nome público -> frentes). Projeto sem frentes fica de fora."""
    out: dict[str, list[dict]] = {}
    by_report_name = {name: public for public, names in groups.items() for name in names}
    for p in report.get("projects", []):
        public = by_report_name.get(p["project"])
        if not public:
            continue
        for t in p.get("themes", []):
            out.setdefault(public, []).append({"frente": t.get("name", ""), "tipo": t.get("kind", ""),
                                               "o_que": t.get("detail", ""), "como": t.get("technical", "")})
    return {k: v[:MAX_THEMES] for k, v in sorted(out.items())}


def banned_terms(report: dict, groups: dict[str, set[str]]) -> set[str]:
    """Nomes que não podem aparecer: repo e organização de todos os projetos do relatório.

    O nome público escolhido na allowlist é liberado mesmo que coincida com parte do nome do repo, e o
    nome de um repo publicado também (ex.: integração "pagarme"); a organização e o caminho, nunca."""
    public = {name.lower() for name in groups}
    published = {n for names in groups.values() for n in names}
    terms: set[str] = set()
    for p in report.get("projects", []):
        name = p["project"]
        if name in public or "/" not in name:
            continue
        terms.add(name.lower())
        owner, repo = name.split("/", 1)
        for part in ((owner,) if name in published else (owner, repo)):
            if len(part) >= 4 and part.lower() not in GENERIC_WORDS and not in_public_name(part.lower(), public):
                terms.add(part.lower())
    return terms





def unsafe_reason(text: str, terms: set[str]) -> str | None:
    """Motivo para descartar o texto, ou None se pode ir ao site. Vai só para o log (privado)."""
    if not text:
        return "vazio"
    if len(text) > MAX_CHARS:
        return f"tamanho {len(text)} > {MAX_CHARS}"
    for rx in FORBIDDEN:
        if rx.search(text):
            return f"padrão proibido {rx.pattern!r}"
    if m := FIRST_PERSON.search(text):
        return f"primeira pessoa {m.group(0)!r}"
    low = text.lower()
    for term in sorted(terms):
        if term in low:
            return f"nome privado {term!r}"
    return None


class Summarizer:
    """Resumos de vários meses numa execução. Resolve o modelo uma vez; se ele cair (cota, 404,
    tentativas esgotadas), passa para o seguinte (Pro, flash, flash-lite) e, sem nenhum, os meses
    seguintes saem sem resumo em vez de tentar de novo cada um."""

    def __init__(self, call: Callable[..., dict] = ai_summary.call_gemini, env: dict | None = None,
                 discover: Callable[[str], list[str]] | None = None, log: Callable[[str], None] = print):
        self.env = os.environ if env is None else env
        self.call, self.discover, self.log = call, discover or ai_summary.list_models, log
        self.model: str | None = None
        self.down: set[str] = set()
        self.available: list[str] | None = None
        self.off: str | None = None  # motivo para não chamar mais a IA nesta execução

    def _model(self, key: str) -> str | None:
        if self.model is None:
            name = self.env.get("GEMINI_SUMMARY_MODEL") or DEFAULT_MODEL
            model: str | None = name
            if name in ai_summary.AUTO_NAMES:
                if self.available is None:
                    try:
                        self.available = self.discover(key)
                    except (RuntimeError, requests.RequestException, KeyError, ValueError):
                        self.available = []
                tier = {"auto-pro": "pro", "auto-lite": "lite"}.get(name, "flash")
                model = ai_summary.pick_model(self.available, self.down, tier=tier)
            elif name in self.down:
                model = None
            if not model:
                self.off = self.off or "nenhum modelo disponível para a chave"
            self.model = model or ""
        return self.model or None

    def _ask(self, month: str, key: str, themes: dict, retry: str) -> dict | None:
        prompt = PROMPT.format(month=month, projects=json.dumps(list(themes), ensure_ascii=False), retry=retry,
                               themes=json.dumps(themes, ensure_ascii=False, indent=1))
        while self._model(key):
            self.log(f"{month}: pedindo resumos de {len(themes)} projeto(s) ({self.model})")
            try:
                raw = self.call(prompt, key, self.model, waits=WAITS, timeout=TIMEOUT)
            except ai_summary.ModelDown as exc:
                self.log(f"{month}: {self.model} indisponível ({str(exc)[:160]}); tentando o próximo modelo")
                self.down.add(self.model)
                self.off, self.model = str(exc)[:200] or "modelo indisponível", None
                continue
            except (RuntimeError, requests.RequestException, KeyError, IndexError, ValueError) as exc:
                self.log(f"{month}: resumos não gerados ({str(exc)[:200] or type(exc).__name__})")
                return None
            self.off = None
            return raw.get("projetos") if isinstance(raw, dict) and isinstance(raw.get("projetos"), dict) else None
        self.log(f"{month}: sem resumo (IA desligada nesta execução: {self.off})")
        return None

    def __call__(self, report: dict, groups: dict[str, set[str]], only: list[str] | None = None) -> dict:
        """{nome público: {"pt", "en"}} só com os projetos aprovados pela trava. Nunca levanta exceção:
        falha aqui não impede a publicação."""
        month = report["month"]
        key = self.env.get("GOOGLE_API_KEY")
        themes = themes_for(report, groups)
        if only is not None:
            themes = {k: v for k, v in themes.items() if k in only}
        if not key or not themes:
            return {}
        terms = banned_terms(report, groups)
        done: dict[str, dict] = {}
        retry = ""
        for _ in range(2):
            raw = self._ask(month, key, themes, retry)
            if raw is None:
                break
            failed = {}
            for name in themes:
                item = raw.get(name) if isinstance(raw.get(name), dict) else {}
                out = {lang: re.sub(r"\s+", " ", str(item.get(lang) or "")).strip() for lang in ("pt", "en")}
                reasons = [f"{lang}: {r}" for lang in out if (r := unsafe_reason(out[lang], terms))]
                if reasons:
                    failed[name] = "; ".join(reasons)
                else:
                    done[name] = out
            for name, why in failed.items():
                self.log(f"{month}: resumo de {name} descartado pela trava ({why})")
            if not failed:
                break
            themes = {n: themes[n] for n in failed}
            retry = ("\nNa tentativa anterior estes textos foram recusados; corrija: "
                     + json.dumps(failed, ensure_ascii=False) + "\n")
        self.log(f"{month}: {len(done)} resumo(s) ok")
        return done


def summarize(report: dict, groups: dict[str, set[str]], call: Callable[..., dict] = ai_summary.call_gemini,
              env: dict | None = None, discover: Callable[[str], list[str]] | None = None,
              log: Callable[[str], None] = print, only: list[str] | None = None) -> dict:
    """Um mês só (atalho para Summarizer)."""
    return Summarizer(call, env, discover, log)(report, groups, only)
