"""Coleta do trabalho no GitHub e montagem dos relatórios (docs/automacao.md).

Usa a API REST do GitHub com os tokens de leitura de cada fonte. IA só em scripts/ai_summary.py.

Regras que este módulo garante:
- Coleta tudo o que cada token alcança (PRs mesclados, revisões, commits da branch padrão).
- Nenhum relatório grava link, número ou título de PR, nem mensagem de commit. Títulos e mensagens
  ficam só em memória, para o resumo e as skills feitos pela IA (scripts/ai_summary.py).
- O nome do projeto é o da allowlist ou, fora dela, o nome do repo (só no relatório privado).
- O arquivo público monthly/AAAA-MM.json só leva projetos da allowlist com publish: true e as skills
  deles; nada de nome de repo, título, link ou contagem.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import requests

API = "https://api.github.com"
ROOT = Path(__file__).resolve().parent.parent
SEARCH_LIMIT = 1000  # a busca do GitHub devolve no máximo 1.000 resultados por consulta


# --------------------------------------------------------------------------------------------
# Períodos
# --------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Period:
    label: str  # "2026-W50" ou "2026-11"
    start: dt.date
    end: dt.date  # inclusive

    @property
    def query(self) -> str:
        return f"{self.start.isoformat()}..{self.end.isoformat()}"


def month_period(label: str) -> Period:
    year, month = (int(x) for x in label.split("-"))
    start = dt.date(year, month, 1)
    nxt = dt.date(year + (month == 12), month % 12 + 1, 1)
    return Period(f"{year:04d}-{month:02d}", start, nxt - dt.timedelta(days=1))


def week_period(label: str) -> Period:
    year, week = label.split("-W")
    start = dt.date.fromisocalendar(int(year), int(week), 1)
    return Period(label, start, start + dt.timedelta(days=6))


def previous_month(today: dt.date) -> str:
    last = today.replace(day=1) - dt.timedelta(days=1)
    return f"{last.year:04d}-{last.month:02d}"


def previous_week(today: dt.date) -> str:
    year, week, _ = (today - dt.timedelta(days=7)).isocalendar()
    return f"{year:04d}-W{week:02d}"


MAX_RANGE_MONTHS = 4  # coleta retroativa e resumos refeitos: blocos pequenos (cota, tempo, revisão)


def months_between(first: str, last: str) -> list[str]:
    """Meses de first a last, do mais antigo para o mais novo."""
    out, cur = [], month_period(first)
    end = month_period(last)
    if cur.start > end.start:
        raise ValueError("mês inicial depois do final")
    while cur.start <= end.start:
        out.append(cur.label)
        cur = month_period(previous_month(cur.end + dt.timedelta(days=32)))
    return out


def weeks_of_month(label: str) -> list[str]:
    """Semanas ISO cuja quinta-feira cai no mês (convenção ISO para atribuir semana a mês)."""
    period = month_period(label)
    day = period.start
    weeks = []
    while day <= period.end:
        if day.weekday() == 3:
            year, week, _ = day.isocalendar()
            weeks.append(f"{year:04d}-W{week:02d}")
        day += dt.timedelta(days=1)
    return weeks


# --------------------------------------------------------------------------------------------
# Configuração privada
# --------------------------------------------------------------------------------------------

TOKEN_PREFIX = "GH_TOKEN_"


def discover_sources(env: dict | None = None) -> list[dict]:
    """Uma fonte por secret GH_TOKEN_* (ex.: GH_TOKEN_ACME vira a fonte "acme")."""
    env = os.environ if env is None else env
    names = {k for k in env if k.startswith(TOKEN_PREFIX)}
    try:
        names |= {k for k in json.loads(env.get("SECRETS_JSON") or "{}") if k.startswith(TOKEN_PREFIX)}
    except json.JSONDecodeError:
        pass
    return [{"name": n[len(TOKEN_PREFIX):].lower().replace("_", "-"), "token_secret": n} for n in sorted(names)]


def load_config(root: Path = ROOT, env: dict | None = None) -> tuple[dict, list[dict]] | None:
    """(allowlist, fontes). Allowlist ausente = {}. Fontes: private/sources.json ou os secrets GH_TOKEN_*.

    None quando não há nenhuma fonte.
    """
    allowlist_path = root / "private/allowlist.json"
    sources_path = root / "private/sources.json"
    allowlist = json.loads(allowlist_path.read_text(encoding="utf-8")) if allowlist_path.exists() else {}
    if sources_path.exists():
        sources = json.loads(sources_path.read_text(encoding="utf-8"))
    else:
        sources = discover_sources(env)
    return (allowlist, sources) if sources else None


def refuse_public_repo(env: dict | None = None, get=None) -> str | None:
    """Motivo para não coletar, ou None. Relatório, issue e log de um repo público ficam à vista de todos,
    e eles descrevem trabalho em repos privados. Na dúvida (API fora do ar), não coleta."""
    env = os.environ if env is None else env
    repo = env.get("GITHUB_REPOSITORY")
    if not repo:
        return None  # fora do GitHub Actions
    headers = {"Accept": "application/vnd.github+json"}
    if env.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {env['GITHUB_TOKEN']}"
    try:
        resp = (get or requests.get)(f"{API}/repos/{repo}", headers=headers, timeout=30)
        if resp.status_code == 200 and resp.json().get("private") is True:
            return None
        if resp.status_code == 200:
            return "este repositório é público. Os relatórios descrevem trabalho privado: use uma cópia privada."
        return f"não foi possível confirmar que o repositório é privado (HTTP {resp.status_code})."
    except requests.RequestException as exc:
        return f"não foi possível confirmar que o repositório é privado ({type(exc).__name__})."


def token_for(source: dict, env: dict | None = None) -> str | None:
    """Token da fonte: variável de ambiente com o nome do secret, ou SECRETS_JSON (toJSON(secrets))."""
    env = os.environ if env is None else env
    name = source["token_secret"]
    if env.get(name):
        return env[name]
    try:
        return json.loads(env.get("SECRETS_JSON") or "{}").get(name) or None
    except json.JSONDecodeError:
        return None


def expiring_tokens(sources: list[dict], today: dt.date, days: int = 30) -> list[tuple[str, str]]:
    """Fontes cujo token expira em até `days` dias (token_expires do sources.json ou lido da API)."""
    out = []
    for src in sources:
        exp = src.get("token_expires") or src.get("expires")
        if exp and dt.date.fromisoformat(exp) - today <= dt.timedelta(days=days):
            out.append((src["name"], exp))
    return out


# --------------------------------------------------------------------------------------------
# Cliente HTTP com espera no limite de requisições
# --------------------------------------------------------------------------------------------

Getter = Callable[[str, dict, str], dict]


class SourceError(Exception):
    pass


def http_get(url: str, params: dict, token: str, retries: int = 4) -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    for attempt in range(retries + 1):
        resp = requests.get(url, params=params, headers=headers, timeout=30)
        if resp.status_code in (403, 429) and attempt < retries and (
            "retry-after" in resp.headers or resp.headers.get("x-ratelimit-remaining") == "0"
        ):
            if "retry-after" in resp.headers:
                wait = int(resp.headers["retry-after"])
            else:
                wait = max(1, int(resp.headers.get("x-ratelimit-reset", time.time() + 60)) - int(time.time()))
            time.sleep(min(wait + 1, 120))
            continue
        if resp.status_code >= 400:
            # Não inclui o corpo: pode ecoar nomes de repo no log público do Actions.
            raise SourceError(f"HTTP {resp.status_code}")
        return resp.json()
    raise SourceError("limite de requisições")


def http_identify(token: str) -> dict:
    """Login do dono do token e, para tokens fine-grained, a data de expiração (cabeçalho da API)."""
    resp = requests.get(f"{API}/user", timeout=30, headers={
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    if resp.status_code >= 400:
        raise SourceError(f"HTTP {resp.status_code}")
    exp = resp.headers.get("github-authentication-token-expiration", "")[:10]
    data = resp.json()
    return {"login": data["login"], "name": data.get("name") or "", "expires": exp or None}


def search_prs(get: Getter, token: str, query: str) -> list[dict]:
    items, page = [], 1
    while True:
        data = get(f"{API}/search/issues", {"q": query, "per_page": 100, "page": page}, token)
        batch = data.get("items", [])
        items.extend(batch)
        if len(batch) < 100 or len(items) >= min(data.get("total_count", 0), SEARCH_LIMIT):
            break
        page += 1
    if data.get("total_count", 0) > SEARCH_LIMIT:
        raise SourceError("mais de 1.000 resultados; dividir o período")
    return items


MAX_PR_COMMITS = 300  # acima disso o PR é promoção/merge de branch de qualquer forma
MAX_OWN_COMMIT_DETAILS = 40


def author_emails(env: dict) -> set[str]:
    """E-mails de commit do autor além dos vinculados à conta (secret AUTHOR_EMAILS)."""
    raw = env.get("AUTHOR_EMAILS") or ""
    if not raw and env.get("SECRETS_JSON"):
        try:
            raw = json.loads(env["SECRETS_JSON"]).get("AUTHOR_EMAILS") or ""
        except (ValueError, AttributeError):
            raw = ""
    return {e.strip().lower() for e in raw.split(",") if "@" in e}


def is_merge(c: dict) -> bool:
    return len(c.get("parents") or []) > 1


def is_mine(c: dict, me: "Me") -> bool:
    # E-mail do commit (ex.: o corporativo, não vinculado à conta) vem antes do login.
    email = ((c.get("commit") or {}).get("author") or {}).get("email", "").strip().lower()
    if email and email in me.emails:
        return True
    login = ((c.get("author") or {}).get("login") or "").lower()
    if login:
        return login in me.logins
    # Commit com e-mail não vinculado a conta do GitHub: cai para o nome do autor, exato ou
    # parecido (contém o login ou o sobrenome, sem acentos nem pontuação; ex.: "luca.montanari").
    raw = ((c.get("commit") or {}).get("author") or {}).get("name", "")
    return bool(raw.strip()) and (raw.strip().lower() in me.names or name_matches(raw, me))


def commit_kind(c: dict, me: "Me") -> str:
    """Só para o diagnóstico no log (contagens, nunca e-mails ou nomes): por que um commit de PR
    dele não contou como dele."""
    if ((c.get("author") or {}).get("login") or ""):
        return "outra conta do GitHub"
    email = ((c.get("commit") or {}).get("author") or {}).get("email", "").strip().lower()
    domains = {e.split("@", 1)[1] for e in me.emails}
    if email and email.split("@")[-1] in domains:
        return "sem conta, mesmo domínio do AUTHOR_EMAILS (outro endereço)"
    return "sem conta, outro e-mail"


def name_matches(raw: str, me: "Me") -> bool:
    """Nome de autor do commit contém um login ou uma palavra do nome do autor com 5+ letras.
    Palavras curtas (ex.: "luca") ficam de fora para não pegar outras pessoas."""
    name = _norm(raw)
    hints = {_norm(x) for x in me.logins} | {_norm(w) for n in me.names for w in n.split()}
    return bool(name) and any(len(h) >= 5 and h in name for h in hints)


def _norm(text: str) -> str:
    import unicodedata
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", plain)


@dataclass
class Me:
    """Quem é o autor nas fontes: logins de todos os tokens (e `author` de sources.json), nomes e
    e-mails de commit extras (secret AUTHOR_EMAILS, separados por vírgula; nunca gravados)."""
    logins: set
    names: set
    emails: set = field(default_factory=set)


def pr_commits(get: Getter, repo: str, number: int, token: str) -> list[dict]:
    items, page = [], 1
    while len(items) < MAX_PR_COMMITS:
        batch = get(f"{API}/repos/{repo}/pulls/{number}/commits", {"per_page": 100, "page": page}, token)
        if not isinstance(batch, list):
            break
        items.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return items


def own_work(get: Getter, repo: str, number: int, detail: dict, token: str, me: Me,
             diag: dict | None = None) -> dict | None:
    """O que do PR é do autor. None: o PR não tem commit dele (promoção, release, merge de branch).

    Commits de merge não contam. PR só com commits dele: arquivos do próprio PR. PR misto: arquivos
    só dos commits dele (até MAX_OWN_COMMIT_DETAILS consultas). Nos dois casos, linhas de código de
    terceiros e geradas (THIRD_PARTY) não contam: ficam em `excluded_lines`."""
    commits = [c for c in pr_commits(get, repo, number, token) if not is_merge(c)]
    own = [c for c in commits if is_mine(c, me)]
    if commits and not own:
        if diag is not None:
            for c in commits:
                diag[commit_kind(c, me)] = diag.get(commit_kind(c, me), 0) + 1
        return None
    dates = [((c.get("commit") or {}).get("author") or {}).get("date") for c in own]
    last_own = max((dt.date.fromisoformat(d[:10]) for d in dates if d), default=None)
    out = _own_lines(get, repo, number, detail, token, commits, own)
    out["last_own"] = last_own
    return out


def _own_lines(get: Getter, repo: str, number: int, detail: dict, token: str,
               commits: list[dict], own: list[dict]) -> dict:
    if not commits or len(own) == len(commits):  # sem lista de commits, fica com o PR inteiro
        files = pr_files(get, repo, number, token)
        if not files:
            return {"additions": detail.get("additions", 0), "deletions": detail.get("deletions", 0),
                    "changed_files": detail.get("changed_files", 0), "files": [], "excluded_lines": 0}
        out = count_lines(files)
        # PR com mais arquivos do que a API lista (3.000): o resto é tratado como de terceiros.
        listed = sum(f.get("additions", 0) + f.get("deletions", 0) for f in files)
        out["excluded_lines"] += max(0, detail.get("additions", 0) + detail.get("deletions", 0) - listed)
        return out
    files: dict[str, dict] = {}
    for c in own[:MAX_OWN_COMMIT_DETAILS]:
        data = get(f"{API}/repos/{repo}/commits/{c['sha']}", {}, token)
        for f in data.get("files", []):
            if f.get("filename"):
                acc = files.setdefault(f["filename"], {"filename": f["filename"], "additions": 0, "deletions": 0})
                acc["additions"] += f.get("additions", 0)
                acc["deletions"] += f.get("deletions", 0)
    return count_lines(list(files.values()))


# Código de terceiros, gerado ou binário: não é trabalho escrito pelo autor e distorce o volume
# (ex.: upgrade do Adobe Commerce com vendor/ versionado, tema comprado copiado para app/design).
THIRD_PARTY = re.compile(
    r"(^|/)(vendor|node_modules|bower_components|generated|var|dist|build)/"
    r"|^(lib/web|lib/internal|setup/|dev/tests/|pub/static|pub/media)"
    r"|^app/(code|design/(frontend|adminhtml))/(Amasty|Mageplaza|Olegnax|Mirasvit|Aheadworks|Magefan|MageWorx|"
    r"Webkul|Smartwave|Wyomind|Xtento|Magestore|Swissup|Infortis|Porto|Codazon|Bss|Firebear|Klevu|Yotpo)/"
    r"|(^|/)(composer\.lock|package-lock\.json|yarn\.lock|pnpm-lock\.yaml)$"
    r"|\.(min\.js|min\.css|map|png|jpe?g|gif|svg|webp|ico|woff2?|ttf|eot|otf|pdf|zip|gz|mp4|webm)$",
    re.I)


def count_lines(files: list[dict]) -> dict:
    """Linhas e arquivos do autor, sem os de THIRD_PARTY; só os dele vão para a IA."""
    mine = [f for f in files if not THIRD_PARTY.search(f["filename"])]
    others = [f for f in files if THIRD_PARTY.search(f["filename"])]
    return {"additions": sum(f.get("additions", 0) for f in mine),
            "deletions": sum(f.get("deletions", 0) for f in mine),
            "changed_files": len(mine), "files": [f["filename"] for f in mine],
            "excluded_lines": sum(f.get("additions", 0) + f.get("deletions", 0) for f in others)}


def repo_of(item: dict) -> str:
    # repository_url: https://api.github.com/repos/dono/nome
    return "/".join(item["repository_url"].rstrip("/").split("/")[-2:])


# --------------------------------------------------------------------------------------------
# Coleta
# --------------------------------------------------------------------------------------------

@dataclass
class Collection:
    """Resultado da coleta.

    Guarda métricas por projeto. O nome do projeto é o da allowlist ou, fora dela, o nome do repo.
    Títulos, descrições e arquivos de PR e mensagens de commit ficam só em `texts`, em memória,
    para o resumo da IA: nunca são gravados (write_outputs não os recebe).
    """
    period: Period
    sources: list[dict] = field(default_factory=list)  # {"name", "status", "error"?, "expires"?}
    deliveries: list[dict] = field(default_factory=list)  # métricas de cada PR mesclado, sem título nem link
    reviews: list[dict] = field(default_factory=list)  # {"project", "listed"}
    commits: dict = field(default_factory=dict)  # projeto -> quantidade de commits
    ignored_prs: int = 0  # PRs dele sem commit dele (promoção/release/merge de branch): fora de tudo
    ignored_diag: dict = field(default_factory=dict)  # só para o log: por que os commits não contaram
    email_commits: int = 0  # só para o log: commits achados pela busca por AUTHOR_EMAILS
    stale_prs: int = 0  # PRs mesclados no mês com o trabalho dele bem anterior: fora (STALE_PR_DAYS)
    texts: dict = field(default_factory=dict)  # projeto -> {"commits": [msg], "prs": [{title, body, files, lines}]} (só em memória)
    # projeto -> {"readme", "arquivos", "trechos"}: código do repo pessoal no último commit do mês,
    # para a IA entender commits genéricos ("Initial commit", "Update"). Só em memória, nunca gravado.
    code: dict = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        return all(s["status"] == "ok" for s in self.sources)

    def _texts(self, project: str) -> dict:
        return self.texts.setdefault(project, {"commits": [], "prs": []})

    def add_pr(self, project: str, title: str, body: str = "", files: list[str] | None = None,
               lines: int = 0) -> None:
        title = (title or "").strip()
        if title:
            self._texts(project)["prs"].append({"title": title[:200], "body": (body or "")[:1500],
                                                "files": list(files or [])[:60], "lines": lines})

    def add_commit(self, project: str, message: str) -> None:
        message = (message or "").strip()
        if message:
            self._texts(project)["commits"].append(message[:600])


MAX_FILE_PAGES = 30  # a API lista até 3.000 arquivos por PR


def pr_files(get: Callable, repo: str, number: int, token: str) -> list[dict]:
    """Arquivos do PR com linhas por arquivo ({filename, additions, deletions}). Falha não
    interrompe a coleta: o PR entra com os totais do próprio PR e sem arquivos."""
    out: list[dict] = []
    try:
        for page in range(1, MAX_FILE_PAGES + 1):
            batch = get(f"{API}/repos/{repo}/pulls/{number}/files", {"per_page": 100, "page": page}, token)
            if not isinstance(batch, list):
                break
            out += [{"filename": f["filename"], "additions": f.get("additions", 0), "deletions": f.get("deletions", 0)}
                    for f in batch if isinstance(f, dict) and f.get("filename")]
            if len(batch) < 100:
                break
    except (SourceError, requests.RequestException, KeyError, ValueError):
        return []
    return out


CODE_SKIP = re.compile(r"(^|/)(vendor|node_modules|dist|build|\.git|\.github|i18n|fonts?|images?|img|media)/|"
                       r"\.(png|jpe?g|gif|svg|ico|webp|woff2?|ttf|eot|map|lock|min\.js|min\.css|zip|pdf)$", re.I)
CODE_KEY_FILES = ("composer.json", "package.json", "manifest.json", "etc/module.xml", "etc/di.xml",
                  "etc/config.xml", "etc/adminhtml/system.xml", "etc/frontend/di.xml", "etc/webapi.xml",
                  "etc/db_schema.xml", "etc/events.xml", "etc/crontab.xml", "Dockerfile", "docker-compose.yml")
CODE_MAX_PATHS = 200
CODE_README_CHARS = 4000
CODE_FILE_CHARS = 1500
CODE_MAX_FILES = 6


def _decode(content: dict) -> str:
    import base64
    try:
        return base64.b64decode(content.get("content") or "").decode("utf-8", "replace")
    except (ValueError, TypeError):
        return ""


def repo_code(get: Getter, repo: str, sha: str, token: str) -> dict | None:
    """README, lista de arquivos e trechos de configuração do repo em `sha`. Falha devolve None
    (o projeto segue só com os commits). Usado só em repos pessoais da allowlist."""
    try:
        tree = get(f"{API}/repos/{repo}/git/trees/{sha}", {"recursive": "1"}, token)
        paths = [t["path"] for t in tree.get("tree", []) if t.get("type") == "blob" and not CODE_SKIP.search(t["path"])]
        out: dict = {"arquivos": paths[:CODE_MAX_PATHS]}
        try:
            readme = _decode(get(f"{API}/repos/{repo}/readme", {"ref": sha}, token))
            if readme.strip():
                out["readme"] = readme[:CODE_README_CHARS]
        except SourceError:
            pass  # repo sem README
        snippets = {}
        for path in sorted(paths, key=lambda x: (x.count("/"), x)):
            if len(snippets) >= CODE_MAX_FILES:
                break
            if any(path == k or path.endswith("/" + k) for k in CODE_KEY_FILES):
                try:
                    text = _decode(get(f"{API}/repos/{repo}/contents/{path}", {"ref": sha}, token))
                except SourceError:
                    continue
                if text.strip():
                    snippets[path] = text[:CODE_FILE_CHARS]
        if snippets:
            out["trechos"] = snippets
        return out if paths else None
    except (SourceError, requests.RequestException, KeyError, ValueError, TypeError, AttributeError):
        return None


def describe(repo: str, allowed: dict) -> dict:
    """Configuração do repo: da allowlist ou, fora dela, o nome do repo (sem stack, nunca publicado)."""
    if repo.lower() in allowed:
        return {**allowed[repo.lower()][1], "listed": True}
    return {"project": repo, "stack": [], "publish": False, "listed": False}


def search_commits(get: Getter, token: str, query: str) -> list[dict]:
    items, page = [], 1
    while True:
        data = get(f"{API}/search/commits", {"q": query, "per_page": 100, "page": page}, token)
        batch = data.get("items", [])
        items.extend(batch)
        if len(batch) < 100 or len(items) >= min(data.get("total_count", 0), SEARCH_LIMIT):
            break
        page += 1
    return items


def collect(period: Period, allowlist: dict, sources: list[dict], get: Getter = http_get,
            env: dict | None = None, identify: Callable[[str], dict] = http_identify) -> Collection:
    """PRs mesclados, revisões e commits no período, de tudo o que o token alcança, sem duplicatas.

    Números e títulos de PR e links só existem em memória; títulos e mensagens de commit vão para
    `texts` (resumo da IA) e não são gravados.
    """
    allowed = {repo.lower(): (repo, cfg) for repo, cfg in allowlist.items()}
    col = Collection(period)
    seen_d, seen_r, seen_c = set(), set(), set()
    # Identidade do autor em todas as fontes, antes da coleta: um PR visto por um token pode ter
    # commits feitos com a conta de outro token.
    who_by_index: dict[int, dict | Exception] = {}
    for index, src in enumerate(sources, 1):
        token = token_for(src, env)
        if token:
            try:
                who_by_index[index] = identify(token)
            except (SourceError, requests.RequestException, KeyError, ValueError) as exc:
                who_by_index[index] = exc
    me = Me(logins={(s.get("author") or "").lower() for s in sources if s.get("author")}
            | {w["login"].lower() for w in who_by_index.values() if isinstance(w, dict)},
            names={w["name"].strip().lower() for w in who_by_index.values()
                   if isinstance(w, dict) and (w.get("name") or "").strip()},
            emails=author_emails(os.environ if env is None else env))
    for index, src in enumerate(sources, 1):
        # Nome anônimo: o nome do secret pode identificar a empresa. A ordem é a de sources.json
        # ou, sem ele, a ordem alfabética dos secrets GH_TOKEN_*.
        label = f"fonte-{index}"
        token = token_for(src, env)
        if not token:
            col.sources.append({"name": label, "status": "incomplete", "error": "token ausente"})
            continue
        try:
            who = who_by_index[index]
            if isinstance(who, Exception):
                raise who
            author = src.get("author") or who["login"]
            expires = src.get("token_expires") or who.get("expires")
            merged = search_prs(get, token, f"is:pr is:merged author:{author} merged:{period.query}")
            reviewed = search_prs(get, token, f"is:pr reviewed-by:{author} -author:{author} merged:{period.query}")
            for item in merged:
                repo = repo_of(item)
                if (repo.lower(), item["number"]) in seen_d:
                    continue
                cfg = describe(repo, allowed)
                seen_d.add((repo.lower(), item["number"]))
                detail = get(f"{API}/repos/{repo}/pulls/{item['number']}", {}, token)
                mine = own_work(get, repo, item["number"], detail, token, me, col.ignored_diag)
                if mine is None:
                    col.ignored_prs += 1
                    continue
                # PR parado meses e mesclado agora: o trabalho é de quando ele escreveu os commits
                # (que a busca de commits já conta no mês certo), não do mês do merge.
                last_own = mine.pop("last_own", None)
                if last_own and last_own < period.start - dt.timedelta(days=STALE_PR_DAYS):
                    col.stale_prs += 1
                    continue
                created = dt.datetime.fromisoformat(detail["created_at"].replace("Z", "+00:00"))
                merged_at = dt.datetime.fromisoformat(detail["merged_at"].replace("Z", "+00:00"))
                col.deliveries.append({
                    "project": cfg["project"],
                    "listed": cfg["listed"],
                    "days_to_merge": round((merged_at - created).total_seconds() / 86400, 1),
                    "additions": mine["additions"],
                    "deletions": mine["deletions"],
                    "changed_files": mine["changed_files"],
                    "excluded_lines": mine["excluded_lines"],
                    "comments_received": detail.get("comments", 0) + detail.get("review_comments", 0),
                })
                col.add_pr(cfg["project"], item.get("title", ""), item.get("body") or "",
                           mine["files"], mine["additions"] + mine["deletions"])
            for item in reviewed:
                repo = repo_of(item)
                if (repo.lower(), item["number"]) in seen_r:
                    continue
                cfg = describe(repo, allowed)
                col.reviews.append({"project": cfg["project"], "listed": cfg["listed"]})
                seen_r.add((repo.lower(), item["number"]))
            # Commits: a busca só vê a branch padrão de cada repo. E-mails extras pegam commits
            # feitos com e-mail não vinculado à conta (a busca por author: não os encontra).
            queries = [f"author:{author}"] + [f"author-email:{e}" for e in sorted(me.emails)]
            found = []
            last_personal: dict[str, tuple[str, str, str]] = {}  # repo -> (sha, data, projeto)
            for q in queries:
                batch = search_commits(get, token, f"{q} merge:false author-date:{period.query}")
                if q.startswith("author-email:"):
                    col.email_commits += len(batch)
                found.extend(batch)
            for item in found:
                sha = item.get("sha")
                repo = item.get("repository", {}).get("full_name")
                if not sha or not repo or sha in seen_c:
                    continue
                cfg = describe(repo, allowed)
                col.commits[cfg["project"]] = col.commits.get(cfg["project"], 0) + 1
                col.add_commit(cfg["project"], item.get("commit", {}).get("message", ""))
                seen_c.add(sha)
                if cfg.get("personal") and cfg["listed"]:
                    when = item.get("commit", {}).get("author", {}).get("date") or ""
                    if repo not in last_personal or when > last_personal[repo][1]:
                        last_personal[repo] = (sha, when, cfg["project"])
            for repo, (sha, _, project) in sorted(last_personal.items()):
                if project in col.code or col.texts.get(project, {}).get("prs"):
                    continue  # com PR, título e arquivos já dizem o que foi feito
                code = repo_code(get, repo, sha, token)
                if code:
                    col.code[project] = code
            col.sources.append({"name": label, "status": "ok", **({"expires": expires} if expires else {})})
        except (SourceError, requests.RequestException, KeyError, ValueError) as exc:
            col.sources.append({"name": label, "status": "incomplete", "error": str(exc) or type(exc).__name__})
    # Diagnóstico de identidade, só no log e só com contagens.
    kinds = ", ".join(f"{k}: {v}" for k, v in sorted(col.ignored_diag.items())) or "nenhum"
    print(f"  {period.label}: identidade: {len(me.emails)} e-mail(s) em AUTHOR_EMAILS; "
          f"{col.email_commits} commit(s) pela busca por e-mail; {col.ignored_prs} PR(s) ignorado(s), "
          f"commits deles por tipo: {kinds}; código lido de {len(col.code)} repo(s) pessoal(is) sem PR",
          file=sys.stderr, flush=True)
    return col


# --------------------------------------------------------------------------------------------
# Relatório mensal
# --------------------------------------------------------------------------------------------

# Sobe quando a coleta muda o que conta (2 = só o trabalho do autor, sem promoções e merges;
# 3 = linhas sem código de terceiros, gerado ou binário).
# Relatório de versão menor é refeito pelo backfill mesmo estando completo.
COLLECTOR_VERSION = 3
STALE_PR_DAYS = 45  # último commit dele no PR antes disso (contado do início do mês): não é do mês

SIZE_LIMITS = (50, 500)  # linhas alteradas: pequena < 50 <= média < 500 <= grande


def size_of(d: dict) -> str:
    lines = d["additions"] + d["deletions"]
    return "small" if lines < SIZE_LIMITS[0] else "medium" if lines < SIZE_LIMITS[1] else "large"


def median(values: list[float]) -> float | None:
    if not values:
        return None
    v = sorted(values)
    mid = len(v) // 2
    return round(v[mid] if len(v) % 2 else (v[mid - 1] + v[mid]) / 2, 1)


def summarize_projects(col: Collection, allowlist: dict, ai: dict | None = None) -> list[dict]:
    publish = {cfg["project"]: cfg["publish"] for cfg in allowlist.values()}
    stacks = {cfg["project"]: cfg["stack"] for cfg in allowlist.values()}
    ai_projects = (ai or {}).get("projects", {})
    names = sorted({d["project"] for d in col.deliveries} | {r["project"] for r in col.reviews} | set(col.commits))
    out = []
    for name in names:
        ds = [d for d in col.deliveries if d["project"] == name]
        listed = name in publish
        found = ai_projects.get(name, {})
        skills = sorted(set(stacks.get(name, [])) | set(found.get("skills", [])))
        out.append({
            "project": name,
            "listed": listed,
            "publish": publish.get(name, False),
            "deliveries": len(ds),
            "reviews": sum(1 for r in col.reviews if r["project"] == name),
            "commits": col.commits.get(name, 0),
            "additions": sum(d["additions"] for d in ds),
            "deletions": sum(d["deletions"] for d in ds),
            "changed_files": sum(d["changed_files"] for d in ds),
            "comments_received": sum(d["comments_received"] for d in ds),
            "median_days_to_merge": median([d["days_to_merge"] for d in ds]),
            "size": {s: sum(1 for d in ds if size_of(d) == s) for s in ("small", "medium", "large")},
            "skills": skills,
            "themes": found.get("themes", []),
            "uncategorized": found.get("uncategorized", 0),
        })
    return out


KIND_LABELS = {"feature": "funcionalidade", "correcao": "correção", "refatoracao": "refatoração",
               "performance": "performance", "integracao": "integração", "infra": "infra", "teste": "teste",
               "manutencao": "manutenção", "outro": "outro"}


def pct(part: int, total: int) -> str:
    return f"{round(100 * part / total)}%" if total else "0%"


def theme_weight(t: dict) -> str:
    parts = []
    if t["prs"]:
        parts.append(f"{t['prs']} PR{'s' if t['prs'] > 1 else ''}")
    if t["commits"]:
        parts.append(f"{t['commits']} commit{'s' if t['commits'] > 1 else ''}")
    if t["lines"]:
        parts.append(f"{t['lines']} linhas alteradas")
    return ", ".join(parts)


def month_summary(projects: list[dict], top: int = 5) -> str:
    """Resumo do mês calculado das frentes (sem texto livre da IA): onde foi o trabalho, de que tipo
    e quais frentes pesaram mais."""
    work = {p["project"]: p["deliveries"] + p["commits"] for p in projects if p["deliveries"] + p["commits"]}
    total = sum(work.values())
    if not total:
        return ""
    ranked = sorted(work.items(), key=lambda kv: -kv[1])
    out = ["Trabalho por projeto (PRs + commits): "
           + ", ".join(f"{name} {pct(n, total)}" for name, n in ranked) + "."]
    themes = [(p["project"], t) for p in projects for t in p.get("themes", [])]
    if themes:
        kinds: dict[str, int] = {}
        for _, t in themes:
            kinds[t["kind"]] = kinds.get(t["kind"], 0) + t["prs"] + t["commits"]
        counted = sum(kinds.values())
        out.append("Por tipo, nas frentes identificadas: " + ", ".join(
            f"{KIND_LABELS.get(k, k)} {pct(n, counted)}" for k, n in sorted(kinds.items(), key=lambda kv: -kv[1])) + ".")
        themes.sort(key=lambda pt: (-(pt[1]["prs"] + pt[1]["commits"]), -pt[1]["lines"]))
        out.append("Frentes de maior peso: " + "; ".join(
            f"{t['name']} ({name}; {KIND_LABELS.get(t['kind'], t['kind'])}; {theme_weight(t)})"
            for name, t in themes[:top]) + ".")
        loose = sum(p.get("uncategorized", 0) for p in projects)
        if loose:
            out.append(f"Itens sem frente concreta: {loose}.")
    return " ".join(out)


def project_skills(projects: set[str], report_projects: list[dict]) -> list[str]:
    skills: set[str] = set()
    for p in report_projects:
        if p["project"] in projects:
            skills.update(p["skills"])
    return sorted(skills)


def earlier_skills(reports_dir: Path, month: str) -> set[str]:
    seen: set[str] = set()
    for path in reports_dir.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9].json"):
        if path.stem < month:
            seen.update(json.loads(path.read_text(encoding="utf-8")).get("skills", []))
    return seen


def chronological_new_skills(reports: list[dict]) -> dict[str, list[str]]:
    """Mês -> skills que aparecem pela primeira vez, em ordem cronológica de todos os relatórios.

    O primeiro mês com skills não tem com o que comparar e fica sem "novas". Recalculado na
    publicação porque um retroativo acrescenta meses anteriores aos já coletados."""
    seen: set[str] = set()
    out: dict[str, list[str]] = {}
    for report in sorted(reports, key=lambda r: r["month"]):
        skills = report.get("skills", [])
        out[report["month"]] = [s for s in skills if s not in seen] if seen else []
        seen.update(skills)
    return out


def kept_projects(path: Path, allowlist: dict, collected: set[str]) -> list[dict]:
    """Projetos do relatório anterior vindos de fonte fora da coleta (allowlist "source": "gitlab"):
    refazer o mês não pode apagá-los, porque a coleta só lê o GitHub."""
    manual = {cfg["project"] for cfg in allowlist.values() if cfg.get("source") and cfg["source"] != "github"}
    if not manual or not path.exists():
        return []
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return []
    return [p for p in old.get("projects", []) if p.get("project") in manual and p["project"] not in collected]


def build_report(col: Collection, allowlist: dict, reports_dir: Path, backfill: bool,
                 self_reviews: dict | None = None, now: dt.datetime | None = None,
                 ai: dict | None = None) -> dict:
    """Relatório do mês. `ai` é o resultado de ai_summary.summarize (ou None sem IA)."""
    month = col.period.label
    projects = summarize_projects(col, allowlist, ai)
    projects += kept_projects(reports_dir / f"{month}.json", allowlist, {p["project"] for p in projects})
    skills = project_skills({p["project"] for p in projects}, projects)
    before = earlier_skills(reports_dir, month)
    report = {
        "month": month,
        "generated_at": (now or dt.datetime.now(dt.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "backfill": backfill,
        "collector_version": COLLECTOR_VERSION,
        "sources": col.sources,
        "complete": col.complete,
        "ai": (ai or {}).get("status", {"status": "off"}),
        "summary": month_summary(projects),
        "projects": projects,
        "skills": skills,
        "new_skills": [s for s in skills if s not in before] if before else [],
        "skill_candidates": (ai or {}).get("skill_candidates", []),
        "counts": {
            "prs": len(col.deliveries),
            "reviews": len(col.reviews),
            "commits": sum(col.commits.values()),
            "additions": sum(d["additions"] for d in col.deliveries),
            "deletions": sum(d["deletions"] for d in col.deliveries),
            "median_days_to_merge": median([d["days_to_merge"] for d in col.deliveries]),
            "ignored_prs": col.ignored_prs,
            "stale_prs": col.stale_prs,
            "excluded_lines": sum(d.get("excluded_lines", 0) for d in col.deliveries),
        },
    }
    if not backfill:
        # Campos humanos, preenchidos pelo autor no PR de revisão.
        report["highlights"] = ""
        report["learned"] = ""
        report["change"] = ""
        reviews = dict(self_reviews or {"weeks": [], "answered": 0, "unanswered": 0})
        report["pdi"] = reviews.pop("pdi", None) or {"decisions": [], "goals": [], "commitments": []}
        report["self_reviews"] = reviews
    return report


def is_done(reports_dir: Path, month: str, backfill: bool = True) -> bool:
    """Mês já pronto: relatório completo, IA ok e coleta na versão atual. Mês fechado não muda,
    então não vale refazer (gasta cota do Gemini e chamadas ao GitHub)."""
    path = reports_dir / f"{month}.json"
    if not path.exists():
        return False
    try:
        r = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return False
    if not backfill and r.get("backfill"):
        return False  # o mensal normal acrescenta campos humanos e autoavaliações ao retroativo
    return (r.get("complete") is True and r.get("ai", {}).get("status") in ("ok", "sem dados")
            and r.get("collector_version", 0) >= COLLECTOR_VERSION)


def public_groups(report: dict, allowlist: dict) -> dict[str, set[str]]:
    """{nome público: nomes no relatório} dos projetos liberados com trabalho no mês.

    Usa a allowlist *atual*, não a da coleta: um relatório antigo guarda o nome do repo e um novo,
    o nome público; os dois são resolvidos aqui. Vários repos com o mesmo nome público viram um só.
    `timeline: false` esconde da timeline um projeto que continua autorizado para o site.
    """
    by_name: dict[str, dict] = {}
    for repo, cfg in allowlist.items():
        by_name[repo.lower()] = cfg
        by_name[cfg["project"].lower()] = cfg
    groups: dict[str, set[str]] = {}
    for p in report["projects"]:
        cfg = by_name.get(p["project"].lower())
        if cfg and cfg["publish"] and cfg.get("timeline", True) and (p["deliveries"] or p["commits"]):
            groups.setdefault(cfg["project"], set()).add(p["project"])
    return groups


def public_summary(report: dict, allowlist: dict) -> dict | None:
    """Resumo público mínimo: só projetos da allowlist atual com publish: true. None se não houver."""
    groups = public_groups(report, allowlist)
    if not groups:
        return None
    skills = project_skills(set().union(*groups.values()), report["projects"])
    new = [s for s in report["new_skills"] if s in skills]
    out = {"month": report["month"], "projects": sorted(groups), "skills": skills, "new_skills": new}
    by_project = {name: project_skills(groups[name], report["projects"]) for name in sorted(groups)}
    by_project = {name: found for name, found in by_project.items() if found}
    if by_project:
        out["project_skills"] = by_project  # exibidas embaixo de cada projeto na timeline
    personal = sorted({cfg["project"] for cfg in allowlist.values() if cfg.get("personal")} & set(groups))
    if personal:
        out["personal_projects"] = personal
    return out


def report_markdown(report: dict) -> str:
    lines = [f"# Relatório {report['month']}", ""]
    if report["backfill"]:
        lines += ["Relatório retroativo: sem campos humanos e sem autoavaliações.", ""]
    incomplete = [s for s in report["sources"] if s["status"] != "ok"]
    if incomplete:
        lines += ["**Fontes incompletas (os números abaixo estão abaixo do real):**", ""]
        lines += [f"- {s['name']}: {s.get('error', '')}" for s in incomplete] + [""]
    ai = report["ai"]
    if ai.get("status") != "ok":
        lines += [f"Resumo por IA: {ai.get('status')}{' (' + ai['error'] + ')' if ai.get('error') else ''}.", ""]
    if ai.get("fallback"):
        lines += [f"Modelo reserva usado em: {ai['fallback']}.", ""]
    if report["summary"]:
        lines += ["## Resumo", "", report["summary"], "",
                  "_Pesos calculados por script; frentes agrupadas por IA"
                  + (f" ({ai['model']})" if ai.get("model") else "") + ", revisar._", ""]
    c = report["counts"]
    mdays = c["median_days_to_merge"] if c["median_days_to_merge"] is not None else "-"
    lines += [
        "## Números", "",
        f"- PRs mesclados: {c['prs']}"
        + (f" (fora {c['ignored_prs']} de promoção/merge de branch, sem commit seu)" if c.get("ignored_prs") else "")
        + (f" (fora {c['stale_prs']} com seus commits de meses antes, só mesclados agora)" if c.get("stale_prs") else ""),
        f"- Revisões: {c['reviews']}",
        f"- Commits (branch padrão): {c['commits']}",
        f"- Linhas: +{c['additions']} / -{c['deletions']}"
        + (f" (fora {c['excluded_lines']} de código de terceiros, gerado ou binário)" if c.get("excluded_lines") else ""),
        f"- Mediana de dias até o merge: {mdays}",
        "",
        "## Skills", "",
        f"- Do mês: {', '.join(report['skills']) or 'nenhuma'}",
        f"- Novas: {', '.join(report['new_skills']) or 'nenhuma'}",
        *([f"- Sugeridas pela IA, fora de skills.json: {', '.join(report['skill_candidates'])}"]
          if report.get("skill_candidates") else []), "",
        "## Projetos", "",
    ]
    if not report["projects"]:
        lines.append("Nenhum.")
    for p in report["projects"]:
        s = p["size"]
        md = p["median_days_to_merge"] if p["median_days_to_merge"] is not None else "-"
        lines += [
            f"### {p['project']}", "",
            f"{p['deliveries']} PRs ({s['small']} pequenas, {s['medium']} médias, {s['large']} grandes) · "
            f"{p['reviews']} revisões · {p['commits']} commits · +{p['additions']}/-{p['deletions']} linhas · "
            f"mediana {md} dias até o merge · {p['comments_received']} comentários recebidos", "",
        ]
        if p["skills"]:
            lines += [f"Skills: {', '.join(p['skills'])}", ""]
        for t in p.get("themes", []):
            lines += [f"#### {t['name']}", "",
                      f"{KIND_LABELS.get(t['kind'], t['kind'])} · {theme_weight(t)}"
                      + (f" · {', '.join(t['skills'])}" if t["skills"] else ""), ""]
            if t["detail"]:
                lines += [f"- O que mudou: {t['detail']}"]
            if t["technical"]:
                lines += [f"- Como: {t['technical']}"]
            lines.append("")
        if p.get("uncategorized"):
            lines += [f"Itens sem frente concreta: {p['uncategorized']}.", ""]
    lines.append(f"Tamanho por linhas alteradas: pequena < {SIZE_LIMITS[0]} ≤ média < {SIZE_LIMITS[1]} ≤ grande.")
    if not report["backfill"]:
        sr = report["self_reviews"]
        lines += [
            "", "## Autoavaliações", "",
            f"Semanas respondidas: {sr['answered']}; sem resposta: {sr['unanswered']}.", "",
            *pdi_markdown(report.get("pdi")),
            "## Destaques", "", report["highlights"] or "(preencher no PR)", "",
            "## Aprendi", "", report["learned"] or "(preencher no PR)", "",
            "## Quero mudar", "", report["change"] or "(preencher no PR)",
        ]
    return "\n".join(lines) + "\n"


def pdi_markdown(pdi: dict | None) -> list[str]:
    """Seção PDI do relatório: textos do autor sem alteração, só agrupados."""
    if not pdi or not any(pdi.get(k) for k in ("decisions", "goals", "commitments")):
        return []
    lines = ["## PDI", "", "_Respostas das autoavaliações, sem alteração, agrupadas por script._", ""]
    if pdi.get("decisions"):
        lines += ["### Decisões técnicas", ""] + [f"- {d['week']}: {d['text']}" for d in pdi["decisions"]] + [""]
    if pdi.get("goals"):
        lines += ["### Evidências por meta", ""]
        for gid in dict.fromkeys(g["goal"] for g in pdi["goals"]):
            lines += [f"- **{gid}**"] + [f"  - {g['week']}: {g['text']}" for g in pdi["goals"] if g["goal"] == gid]
        lines.append("")
    if pdi.get("commitments"):
        c = pdi["commitments"]
        done = sum(1 for x in c if x["followup"] == "sim")
        part = sum(1 for x in c if x["followup"] == "parcial")
        lines += ["### Compromissos", "", f"Cumpridos: {done} · parciais: {part} · de {len(c)}.", ""]
        lines += [f"- {x['week']}: {x['text']} → **{x['followup']}**"
                  + (f" ({x['followup_text']})" if x.get("followup_text") and x["followup"] == "respondido" else "")
                  for x in c] + [""]
    return lines


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


Blurb = Callable[[dict, dict, list], "dict | None"]  # (relatório, grupos públicos, projetos a resumir)


def write_public(root: Path, report: dict, allowlist: dict, blurb: Blurb | None = None,
                 force: bool = False) -> list[Path]:
    """Grava (ou apaga) monthly/AAAA-MM.json do mês e refaz monthly/index.json.

    `note` (escrita pelo autor) é sempre mantida. `project_summaries` (IA, month_summary.py, um texto
    por projeto público) é mantido para os projetos que continuam no mês; `blurb` só é chamado para
    os que não têm texto, ou para todos com `force`. Se a IA falhar, fica o texto anterior do projeto
    (com `force` também: melhor o anterior que nenhum). O antigo `summary` do mês inteiro só fica
    enquanto nenhum projeto tiver texto próprio.
    """
    public = public_summary(report, allowlist)
    ppath = root / "monthly" / f"{report['month']}.json"
    old = json.loads(ppath.read_text(encoding="utf-8")) if ppath.exists() else {}
    written = []
    if public is None:
        if ppath.exists():
            ppath.unlink()
    else:
        kept = {k: v for k, v in (old.get("project_summaries") or {}).items() if k in public["projects"]}
        texts = {} if force else dict(kept)
        missing = [p for p in public["projects"] if p not in texts]
        if missing and blurb is not None:
            texts.update(blurb(report, public_groups(report, allowlist), missing) or {})
        for k, v in kept.items():
            texts.setdefault(k, v)
        if texts:
            public["project_summaries"] = {p: texts[p] for p in public["projects"] if p in texts}
        elif old.get("summary") and set(old.get("projects", [])) <= set(public["projects"]):
            public["summary"] = old["summary"]
        if old.get("note"):
            public["note"] = old["note"]
        public = visible_only(public, report, allowlist)
        if public is None:
            if ppath.exists():
                ppath.unlink()
        else:
            write_json(ppath, public)
            written.append(ppath)
    months = sorted(p.stem for p in (root / "monthly").glob("[0-9][0-9][0-9][0-9]-[0-9][0-9].json"))
    write_json(root / "monthly/index.json", {"months": months})
    return written + [root / "monthly/index.json"]


def visible_only(public: dict, report: dict, allowlist: dict) -> dict | None:
    """Só projetos com texto vão ao site (decidido pelo autor em 2026-12-22): projeto sem resumo não
    aparece, nem as skills dele; mês sem nenhum projeto com texto não é publicado. Exceções: o mês
    com `note` do autor ou com o `summary` antigo do mês inteiro continua como está."""
    if public.get("note") or public.get("summary"):
        return public
    texts = public.get("project_summaries") or {}
    keep = [p for p in public["projects"] if p in texts]
    if not keep:
        return None
    if len(keep) == len(public["projects"]):
        return public
    groups = public_groups(report, allowlist)
    skills = project_skills(set().union(*(groups[p] for p in keep)), report["projects"])
    out = {**public, "projects": keep, "skills": skills,
           "new_skills": [s for s in public["new_skills"] if s in skills]}
    if "project_skills" in out:
        out["project_skills"] = {p: v for p, v in out["project_skills"].items() if p in keep}
        if not out["project_skills"]:
            del out["project_skills"]
    if "personal_projects" in out:
        out["personal_projects"] = [p for p in out["personal_projects"] if p in keep]
        if not out["personal_projects"]:
            del out["personal_projects"]
    return out


def write_outputs(root: Path, report: dict, allowlist: dict, blurb: Blurb | None = None) -> list[Path]:
    """Grava relatório privado, resumo público e índice. Idempotente: sobrescreve o mês."""
    month = report["month"]
    written = []
    rjson = root / "private/reports" / f"{month}.json"
    write_json(rjson, report)
    rmd = rjson.with_suffix(".md")
    rmd.write_text(report_markdown(report), encoding="utf-8")
    written += [rjson, rmd]
    written += write_public(root, report, allowlist, blurb, force=True)  # relatório novo: resumo novo
    return written
