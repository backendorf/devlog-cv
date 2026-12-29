"""Testes da coleta e dos relatórios (scripts/worklog.py, selfreview.py), com GitHub falso."""
import datetime as dt
import json
from json import dumps as json_dumps
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import selfreview  # noqa: E402
import validate  # noqa: E402
import worklog  # noqa: E402

ALLOWLIST = {
    "Acme-Corp/loja-checkout": {"project": "Loja Web", "stack": ["magento", "php"], "publish": True},
    "acme-corp/api-interna": {"project": "API de Pedidos", "stack": ["laravel", "php"], "publish": False},
}
SOURCES = [
    {"name": "acme", "token_secret": "GH_TOKEN_ACME", "author": "luca-acme", "token_expires": "2027-01-10"},
    {"name": "beta", "token_secret": "GH_TOKEN_BETA", "author": "luca-beta"},
]
ENV = {"GH_TOKEN_ACME": "x", "GH_TOKEN_BETA": "y"}


def ident(token):
    return {"login": "dono-" + token, "expires": "2027-01-05" if token == "x" else None}


def pr(repo, number, title, body=""):
    return {"repository_url": f"https://api.github.com/repos/{repo}", "number": number, "title": title,
            "body": body, "html_url": f"https://github.com/{repo}/pull/{number}"}


def commit(repo, sha, message):
    return {"sha": sha, "repository": {"full_name": repo}, "commit": {"message": message}}


def pc(login, sha="s", merge=False, name="", date=None):
    """Commit da lista de commits de um PR."""
    author = {"name": name, **({"date": date} if date else {})}
    return {"sha": sha, "author": {"login": login} if login else None,
            "commit": {"author": author}, "parents": [{}, {}] if merge else [{}]}


class FakeGitHub:
    def __init__(self, merged, reviewed, fail_token=None, commits=(), pr_commits=None, pr_files=None):
        self.merged, self.reviewed, self.fail_token = merged, reviewed, fail_token
        self.commits = list(commits)
        self.pr_files = pr_files or {}  # número do PR -> arquivos
        self.pr_commits = pr_commits or {}  # número do PR -> commits; padrão: um commit de luca-acme
        self.calls = []

    def __call__(self, url, params, token):
        self.calls.append((url, params, token))
        if token == self.fail_token:
            raise worklog.SourceError("HTTP 401")
        if url.endswith("/search/commits"):
            return {"total_count": len(self.commits), "items": self.commits}
        if "/pulls/" in url and url.endswith("/commits"):
            number = int(url.split("/pulls/")[1].split("/")[0])
            return self.pr_commits.get(number, [pc("luca-acme")])
        if "/commits/" in url:
            return {"stats": {"additions": 5, "deletions": 1},
                    "files": [{"filename": f"app/code/Acme/{url.rsplit('/', 1)[1]}.php", "additions": 5, "deletions": 1}]}
        if url.endswith("/files"):
            number = int(url.split("/pulls/")[1].split("/")[0])
            if number in self.pr_files:
                return self.pr_files[number] if params.get("page", 1) == 1 else []
            return [{"filename": "app/code/Acme/Checkout/Plugin/QuotePlugin.php", "additions": 8, "deletions": 2},
                    {"filename": "app/code/Acme/Checkout/etc/di.xml", "additions": 2, "deletions": 0}]
        if url.endswith("/search/issues"):
            items = self.reviewed if "reviewed-by" in params["q"] else self.merged
            return {"total_count": len(items), "items": items}
        return {"created_at": "2026-11-02T10:00:00Z", "merged_at": "2026-11-04T10:00:00Z",
                "additions": 10, "deletions": 2, "changed_files": 3, "comments": 1, "review_comments": 2}


@pytest.fixture(autouse=True)
def gemini_models(monkeypatch):
    """Lista de modelos falsa: os testes nunca consultam a API do Google."""
    import ai_summary
    monkeypatch.setattr(ai_summary, "list_models",
                        lambda key: ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite",
                                     "gemini-3.9-flash-preview", "gemini-3.5-pro"])


@pytest.fixture
def repo(tmp_path):
    shutil.copytree(ROOT / "schemas", tmp_path / "schemas")
    shutil.copytree(ROOT / "pub/img/certs", tmp_path / "pub/img/certs")
    for name in ("skills.json", "timeline.json", "cv.json"):
        shutil.copy(ROOT / name, tmp_path / name)
    (tmp_path / "private").mkdir()
    (tmp_path / "private/allowlist.json").write_text(json.dumps(ALLOWLIST))
    (tmp_path / "private/sources.json").write_text(json.dumps(SOURCES))
    return tmp_path


def test_periods():
    assert worklog.month_period("2026-02").end == dt.date(2026, 2, 28)
    assert worklog.month_period("2026-12").end == dt.date(2026, 12, 31)
    assert worklog.previous_month(dt.date(2026, 1, 1)) == "2025-12"
    assert worklog.previous_week(dt.date(2026, 1, 5)) == "2026-W01"
    w = worklog.week_period("2026-W50")
    assert w.start.weekday() == 0 and (w.end - w.start).days == 6
    assert worklog.months_between("2025-11", "2026-02") == ["2025-11", "2025-12", "2026-01", "2026-02"]
    assert worklog.weeks_of_month("2026-01") == ["2026-W01", "2026-W02", "2026-W03", "2026-W04", "2026-W05"]
    with pytest.raises(ValueError):
        worklog.months_between("2026-03", "2026-01")


def test_collect_everything_the_token_reaches_and_dedupes():
    gh = FakeGitHub(
        merged=[pr("acme-corp/loja-checkout", 1, "feat: checkout"), pr("outra/fora-da-lista", 9, "x")],
        reviewed=[pr("acme-corp/api-interna", 5, "fix: pedidos")],
        commits=[commit("acme-corp/loja-checkout", "a1", "feat: frete\n\ndetalhes"),
                 commit("outra/fora-da-lista", "b2", "fix: cache")],
    )
    col = worklog.collect(worklog.month_period("2026-11"), ALLOWLIST, SOURCES, get=gh, env=ENV, identify=ident)
    # As duas fontes veem os mesmos PRs e commits: cada um entra uma vez. Repo fora da allowlist
    # entra com o nome do repo.
    assert sorted((d["project"], d["listed"]) for d in col.deliveries) == [
        ("Loja Web", True), ("outra/fora-da-lista", False)]
    assert col.commits == {"Loja Web": 1, "outra/fora-da-lista": 1}
    assert col.texts["Loja Web"] == {
        "commits": ["feat: frete\n\ndetalhes"],
        "prs": [{"title": "feat: checkout", "body": "", "lines": 12,
                 "files": ["app/code/Acme/Checkout/Plugin/QuotePlugin.php", "app/code/Acme/Checkout/etc/di.xml"]}]}
    d = next(d for d in col.deliveries if d["listed"])
    assert d["days_to_merge"] == 2.0 and d["comments_received"] == 3
    assert col.reviews == [{"project": "API de Pedidos", "listed": True}]
    # Métricas sem número, título nem link de PR.
    dump = json.dumps([col.deliveries, col.reviews]).lower()
    for leak in ("checkout", "github.com", "number", "title", "url"):
        assert leak not in dump
    assert col.complete
    # Autor do sources.json tem prioridade; validade lida da API quando o arquivo não informa.
    assert "author:luca-acme" in gh.calls[0][1]["q"]
    assert col.sources[0]["expires"] == "2027-01-10"


def test_sources_discovered_from_secrets(tmp_path):
    env = {"SECRETS_JSON": '{"GH_TOKEN_ZETA": "t", "github_token": "g", "GOOGLE_API_KEY": "k"}'}
    assert worklog.discover_sources(env) == [{"name": "zeta", "token_secret": "GH_TOKEN_ZETA"}]
    assert worklog.load_config(tmp_path, env) == ({}, [{"name": "zeta", "token_secret": "GH_TOKEN_ZETA"}])
    assert worklog.load_config(tmp_path, {}) is None
    gh = FakeGitHub(merged=[pr("x/y", 2, "t")], reviewed=[])
    col = worklog.collect(worklog.month_period("2026-11"), {}, worklog.discover_sources(env), get=gh, env=env,
                          identify=lambda t: {"login": "luca", "expires": "2026-12-30"})
    assert "author:luca" in gh.calls[0][1]["q"]
    assert worklog.expiring_tokens(col.sources, dt.date(2026, 12, 17)) == [("fonte-1", "2026-12-30")]


def test_failed_or_missing_token_marks_incomplete():
    gh = FakeGitHub(merged=[], reviewed=[], fail_token="y")
    col = worklog.collect(worklog.month_period("2026-11"), ALLOWLIST, SOURCES, get=gh, env=ENV, identify=ident)
    assert {s["name"]: s["status"] for s in col.sources} == {"fonte-1": "ok", "fonte-2": "incomplete"}
    col = worklog.collect(worklog.month_period("2026-11"), ALLOWLIST, SOURCES, get=gh, env={"GH_TOKEN_ACME": "x"}, identify=ident)
    assert not col.complete and col.sources[1]["error"] == "token ausente"


def test_token_from_secrets_json_and_expiry():
    assert worklog.token_for(SOURCES[0], {"SECRETS_JSON": json.dumps({"GH_TOKEN_ACME": "t"})}) == "t"
    assert worklog.token_for(SOURCES[0], {}) is None
    assert worklog.expiring_tokens(SOURCES, dt.date(2026, 12, 17)) == [("acme", "2027-01-10")]
    assert worklog.expiring_tokens(SOURCES, dt.date(2026, 11, 1)) == []


RESUMO = {"pt": "Texto técnico.", "en": "Technical text."}


def TEXTO(report, groups, only):
    """IA falsa: um resumo por projeto pedido (sem texto, o projeto não vai ao site)."""
    return {p: RESUMO for p in only}


def make_report(repo, month, merged, backfill=False):
    gh = FakeGitHub(merged=merged, reviewed=[])
    col = worklog.collect(worklog.month_period(month), ALLOWLIST, SOURCES[:1], get=gh, env=ENV, identify=ident)
    report = worklog.build_report(col, ALLOWLIST, repo / "private/reports", backfill)
    worklog.write_outputs(repo, report, ALLOWLIST, TEXTO)
    return report


def test_monthly_outputs_are_private_and_valid(repo):
    r1 = make_report(repo, "2026-10", [pr("acme-corp/api-interna", 3, "feat: pedidos")])
    r2 = make_report(repo, "2026-11", [pr("acme-corp/loja-checkout", 1, "feat: checkout segredo"),
                                       pr("acme-corp/api-interna", 4, "fix"),
                                       pr("cliente-x/repo-sigiloso", 8, "feat: sigilo")])
    # Repo fora da allowlist: pelo nome do repo no privado, nunca no público.
    unlisted = [p for p in r2["projects"] if not p["listed"]]
    assert [p["project"] for p in unlisted] == ["cliente-x/repo-sigiloso"]
    # O relatório privado não guarda títulos, mensagens nem links.
    for name in ("2026-11.json", "2026-11.md"):
        private_text = (repo / "private/reports" / name).read_text().lower()
        for leak in ("segredo", "sigilo\"", "github.com", "/pull/", "#1", "feat:"):
            assert leak not in private_text, (name, leak)
    assert r1["skills"] == ["laravel", "php"] and r1["new_skills"] == []  # primeiro mês: sem base de comparação
    assert r2["new_skills"] == ["magento"]
    # Mês só com projeto não publicável: sem arquivo público.
    assert not (repo / "monthly/2026-10.json").exists()
    public = json.loads((repo / "monthly/2026-11.json").read_text())
    assert public == {"month": "2026-11", "projects": ["Loja Web"], "skills": ["magento", "php"],
                      "new_skills": ["magento"], "project_skills": {"Loja Web": ["magento", "php"]},
                      "project_summaries": {"Loja Web": RESUMO}}
    assert json.loads((repo / "monthly/index.json").read_text()) == {"months": ["2026-11"]}
    text = (repo / "monthly/2026-11.json").read_text().lower()
    for leak in ("acme", "checkout", "segredo", "api de pedidos", "laravel", "github.com", "cliente-x", "sigil"):
        assert leak not in text
    # Campos humanos vazios e prontos para o PR; o .md existe.
    assert r2["learned"] == "" and r2["highlights"] == ""
    assert r2["projects"][0]["size"] == {"small": 1, "medium": 0, "large": 0}
    assert (repo / "private/reports/2026-11.md").exists()
    # A validação e a trava de privacidade aceitam o resultado.
    report = validate.Report()
    validate.validate_data(repo, report)
    assert report.errors == []


def test_monthly_is_idempotent(repo):
    merged = [pr("acme-corp/loja-checkout", 1, "feat")]
    first = make_report(repo, "2026-11", merged)
    second = make_report(repo, "2026-11", merged)
    first.pop("generated_at"), second.pop("generated_at")
    assert first == second
    assert json.loads((repo / "monthly/index.json").read_text()) == {"months": ["2026-11"]}


def test_backfill_has_no_human_fields(repo):
    r = make_report(repo, "2025-03", [pr("acme-corp/loja-checkout", 1, "feat")], backfill=True)
    assert r["backfill"] is True
    assert "learned" not in r and "self_reviews" not in r and "highlights" not in r
    assert "retroativo" in (repo / "private/reports/2025-03.md").read_text()


class FakeSession:
    def __init__(self, issues, comments):
        self.headers = {}
        self.issues, self.comments, self.sent = issues, comments, []

    def request(self, method, url, timeout, **kw):
        self.sent.append((method, url, kw.get("json")))

        class Resp:
            status_code = 200

            def __init__(self, data):
                self._data = data
                self.content = b"x"

            def json(self):
                return self._data

        if url.endswith("/issues") and method == "GET":
            return Resp(self.issues)
        if "/comments" in url:
            return Resp(self.comments)
        if method == "POST" and url.endswith("/issues"):
            return Resp({"number": 42})
        return Resp({})


def test_issue_upsert_and_literal_answers(tmp_path):
    session = FakeSession([], [])
    repo = selfreview.Repo("luca/cv", "t", session)
    assert repo.upsert_issue("Autoavaliação 2026-W50", "corpo") == ("criada", 42)
    issue = {"number": 7, "title": "Autoavaliação 2026-W50"}
    session = FakeSession([issue], [
        {"user": {"login": "Luca"}, "body": "Entreguei X.\n"},
        {"user": {"login": "bot"}, "body": "ignorar"},
    ])
    repo = selfreview.Repo("luca/cv", "t", session)
    assert repo.upsert_issue("Autoavaliação 2026-W50", "novo") == ("atualizada", 7)
    assert ("PATCH", "https://api.github.com/repos/luca/cv/issues/7", {"body": "novo"}) in session.sent
    result = selfreview.collect_answers(repo, ["2026-W50"], tmp_path)
    assert result["answered"] == 1
    assert (tmp_path / "2026-W50.md").read_text() == "# Autoavaliação 2026-W50\n\nEntreguei X.\n"


def test_issue_body_without_activity():
    col = worklog.Collection(worklog.week_period("2026-W50"), sources=[{"name": "acme", "status": "ok"}])
    body = selfreview.issue_body("2026-W50", "2026-12-07", "2026-12-13", col, ["Token expira"])
    assert "Sem PRs mesclados" in body and "Token expira" in body
    asked = [q for k, _, q in selfreview.SECTIONS if k not in ("fiz", "metas")]
    assert all(q in body for q in asked)
    assert "Cumpri o que quis mudar" not in body and "Metas do PDI" not in body  # sem compromisso nem metas


def test_monthly_cli_skips_open_months(capsys, monkeypatch):
    import monthly
    monkeypatch.setattr(worklog, "load_config", lambda root: None)
    today = dt.date.today()
    current = f"{today:%Y-%m}"
    last = worklog.previous_month(today)
    assert monthly.main(["--from", last, "--to", current, "--backfill", "--dry-run"]) == 0
    assert f"Ignorados (mês atual ou futuro, ainda não encerrado): {current}" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        monthly.main(["--month", current, "--dry-run"])
    assert f"o último mês encerrado é {last}" in capsys.readouterr().err


def test_validation_rejects_identifiable_private_report(repo):
    make_report(repo, "2026-11", [pr("acme-corp/loja-checkout", 1, "feat")])
    path = repo / "private/reports/2026-11.json"
    data = json.loads(path.read_text())
    data["projects"][0]["url"] = "https://github.com/acme-corp/loja-checkout/pull/1"
    path.write_text(json.dumps(data))
    report = validate.Report()
    validate.validate_data(repo, report)
    assert any("2026-11.json" in e for e in report.errors)


def test_issue_body_has_no_titles_or_links():
    gh = FakeGitHub(merged=[pr("cliente-x/repo-sigiloso", 3, "feat: segredo")], reviewed=[])
    col = worklog.collect(worklog.week_period("2026-W50"), ALLOWLIST, SOURCES[:1], get=gh, env=ENV, identify=ident)
    body = selfreview.issue_body("2026-W50", "2026-12-07", "2026-12-13", col, []).lower()
    assert "cliente-x/repo-sigiloso: 1 pr(s)" in body
    for leak in ("segredo", "#3", "github.com"):
        assert leak not in body


def test_ai_summary_validates_output_and_never_writes_texts(repo):
    import ai_summary
    gh = FakeGitHub(merged=[pr("acme-corp/loja-checkout", 1, "feat: checkout segredo",
                               "<!-- modelo-interno -->Valida cartão no plugin. Ver https://jira.x/1 e dev@cliente.com\n- [ ] testado")],
                    reviewed=[],
                    commits=[commit("cliente-x/repo-sigiloso", "c3", "fix: sigilo em dev@cliente.com https://x.io/y"),
                             commit("acme-corp/loja-checkout", "c4", "feat: checkout segredo")])
    col = worklog.collect(worklog.month_period("2026-11"), ALLOWLIST, SOURCES[:1], get=gh, env=ENV, identify=ident)
    sent = []

    def fake_call(prompt, key, model):
        sent.append(prompt)
        if "Loja Web" in prompt:
            return {"frentes": [
                {"nome": "Validação de cartão no checkout (PR #12)", "tipo": "feature", "itens": ["P1", "P9"],
                 "entrega": "Checkout passa a validar o cartão antes do pedido (https://github.com/a/b).",
                 "tecnico": "Plugin no QuotePlugin registrado em di.xml.",
                 "skills": ["magento", "Hyvä Themes", "cobol", "communication"], "skills_novas": ["Kafka", "PHP", "x/y#1"]},
                {"nome": "Correções diversas", "tipo": "correcao", "itens": ["P1"], "entrega": "x", "tecnico": "x"},
            ]}
        return {"frentes": [{"nome": "Cache de sessão", "tipo": "bug", "itens": ["C1"], "entrega": "a", "tecnico": "b"}],
                "projects": [{"project": "inventado"}]}

    ai = ai_summary.summarize(col, call=fake_call, env={"GOOGLE_API_KEY": "k"}, root=repo, small=0)
    # Uma chamada por projeto. Dados pessoais, links e lixo de template saem antes do envio;
    # o arquivo e a descrição vão; commit de squash repetido não vai.
    assert len(sent) == 2
    loja = next(p for p in sent if "Loja Web" in p)
    for leak in ("dev@cliente.com", "https://", "modelo-interno", "testado"):
        assert leak not in loja
    assert "Valida cartão no plugin" in loja and "QuotePlugin.php" in loja and '"C1"' not in loja
    # Saída validada: frente genérica e item inexistente descartados, sem links nem #número,
    # skills só de skills.json, sugestões fora da lista à parte.
    t = ai["projects"]["Loja Web"]["themes"]
    assert [x["name"] for x in t] == ["Validação de cartão no checkout"]
    assert t[0]["prs"] == 1 and t[0]["lines"] == 12 and t[0]["skills"] == ["hyva", "magento", "php"]
    assert "http" not in t[0]["detail"] and t[0]["technical"].startswith("Plugin")
    assert ai["skill_candidates"] == ["Kafka"]
    assert ai["projects"]["cliente-x/repo-sigiloso"]["themes"][0]["kind"] == "outro"
    assert set(ai["projects"]) == {"Loja Web", "cliente-x/repo-sigiloso"}
    report = worklog.build_report(col, ALLOWLIST, repo / "private/reports", False, ai=ai)
    worklog.write_outputs(repo, report, ALLOWLIST)
    assert "Validação de cartão no checkout (Loja Web; funcionalidade; 1 PR, 12 linhas alteradas)" in report["summary"]
    assert report["ai"] == {"status": "ok", "model": "gemini-3.8-flash"}  # "auto": flash estável mais recente
    md = (repo / "private/reports/2026-11.md").read_text()
    assert "- Como: Plugin no QuotePlugin" in md and "Kafka" in md
    text = (repo / "private/reports/2026-11.json").read_text() + md
    for leak in ("segredo", "fix: sigilo", "dev@cliente.com", "Valida cartão no plugin"):
        assert leak not in text
    errors = validate.Report()
    validate.validate_data(repo, errors)
    assert errors.errors == []


def test_ai_summary_failure_affects_only_that_project(repo):
    import ai_summary
    gh = FakeGitHub(merged=[pr("acme-corp/loja-checkout", 1, "feat: frete")], reviewed=[],
                    commits=[commit("outra/repo", "c1", "fix: cache")])
    col = worklog.collect(worklog.month_period("2026-11"), ALLOWLIST, SOURCES[:1], get=gh, env=ENV, identify=ident)

    def fake_call(prompt, key, model):
        if "outra/repo" in prompt:
            raise RuntimeError("HTTP 503 após 4 tentativas")
        return {"frentes": [{"nome": "Cálculo de frete", "tipo": "feature", "itens": ["P1"], "entrega": "a", "tecnico": "b"}]}

    ai = ai_summary.summarize(col, call=fake_call, env={"GOOGLE_API_KEY": "k"}, root=repo, small=0)
    assert ai["status"]["status"] == "parcial" and ai["status"]["error"].startswith("outra/repo: ") and "HTTP 503" in ai["status"]["error"]
    assert list(ai["projects"]) == ["Loja Web"]


def test_call_gemini_retries_timeouts_and_503(monkeypatch):
    import ai_summary
    import requests

    class Resp:
        def __init__(self, code):
            self.status_code = code

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": '{"frentes": []}'}]}}]}

    seq = [requests.Timeout(), Resp(503), Resp(200)]

    def post(*a, **k):
        r = seq.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(ai_summary.requests, "post", post)
    waits = []
    assert ai_summary.call_gemini("p", "k", "m", sleep=waits.append) == {"frentes": []}
    assert waits == [20, 60]
    seq[:] = [Resp(503)] * 5
    with pytest.raises(RuntimeError, match="HTTP 503 após 5"):
        ai_summary.call_gemini("p", "k", "m", sleep=waits.append)


def test_fallback_model_and_large_projects_are_trimmed(repo):
    import ai_summary
    big = [pr("acme-corp/loja-checkout", n, f"feat: item {n}", "descrição longa " * 80) for n in range(1, 120)]
    gh = FakeGitHub(merged=big, reviewed=[])
    col = worklog.collect(worklog.month_period("2026-11"), ALLOWLIST, SOURCES[:1], get=gh, env=ENV, identify=ident)
    items = ai_summary.build_items(col.texts["Loja Web"])
    assert len(items) == 119 and len(json_dumps(items, ensure_ascii=False)) <= ai_summary.MAX_PROMPT_CHARS
    calls = []

    def fake_call(prompt, key, model):
        calls.append(model)
        if model == "principal":
            raise RuntimeError("HTTP 503 UNAVAILABLE: overloaded após 5 tentativas")
        return {"frentes": [{"nome": "Cálculo de frete", "tipo": "feature", "itens": ["P1"], "entrega": "a", "tecnico": "b"}]}

    ai = ai_summary.summarize(col, call=fake_call, env={"GOOGLE_API_KEY": "k", "GEMINI_MODEL": "principal"}, root=repo, small=0)
    assert calls == ["principal", "gemini-3.8-flash"]
    # Principal esgotado num projeto: os próximos do mês vão direto ao reserva.
    calls.clear()
    gh2 = FakeGitHub(merged=[pr("acme-corp/loja-checkout", 1, "feat: frete")], reviewed=[],
                     commits=[commit("outra/repo", "c1", "fix: cache")])
    col2 = worklog.collect(worklog.month_period("2026-11"), ALLOWLIST, SOURCES[:1], get=gh2, env=ENV, identify=ident)
    ai_summary.summarize(col2, call=fake_call, env={"GOOGLE_API_KEY": "k", "GEMINI_MODEL": "principal"}, root=repo, small=0)
    assert calls == ["principal", "gemini-3.8-flash", "gemini-3.8-flash"]
    assert ai["status"] == {"status": "ok", "model": "principal", "fallback": "Loja Web: gemini-3.8-flash"}
    report = worklog.build_report(col, ALLOWLIST, repo / "private/reports", True, ai=ai)
    assert "Modelo reserva usado em: Loja Web" in worklog.report_markdown(report)


def test_ai_summary_off_without_key():
    import ai_summary
    gh = FakeGitHub(merged=[pr("x/y", 1, "feat")], reviewed=[])
    col = worklog.collect(worklog.month_period("2026-11"), {}, SOURCES[:1], get=gh, env=ENV, identify=ident)
    ai = ai_summary.summarize(col, call=lambda *a: pytest.fail("não deve chamar"), env={})
    assert ai["status"] == {"status": "off", "error": "GOOGLE_API_KEY ausente"}


def test_only_authors_own_work_counts():
    gh = FakeGitHub(
        merged=[pr("acme-corp/loja-checkout", 1, "feat: só meu"),
                pr("acme-corp/loja-checkout", 2, "release: develop para main"),
                pr("acme-corp/loja-checkout", 3, "feat: misto"),
                pr("acme-corp/loja-checkout", 4, "feat: e-mail não vinculado")],
        reviewed=[],
        pr_commits={
            1: [pc("luca-acme", "a"), pc("luca-acme", "m", merge=True)],
            2: [pc("colega", "b"), pc("outra", "c"), pc("luca-acme", "m2", merge=True)],
            3: [pc("luca-acme", "d1"), pc("colega", "e"), pc("dono-x", "d2")],
            4: [pc(None, "f", name="Luca Montanari")],
        })
    who = lambda t: {"login": "dono-" + t, "name": "Luca Montanari", "expires": None}
    col = worklog.collect(worklog.month_period("2026-11"), ALLOWLIST, SOURCES[:1], get=gh, env=ENV, identify=who)
    # Promoção (só commits de outros + merge) fica fora de tudo, inclusive do texto da IA.
    assert col.ignored_prs == 1 and len(col.deliveries) == 3
    assert "release: develop para main" not in [p["title"] for p in col.texts["Loja Web"]["prs"]]
    # PR misto: só os commits do autor (login do token ou de sources.json), via detalhe do commit.
    mixed = col.deliveries[1]
    assert (mixed["additions"], mixed["deletions"], mixed["changed_files"]) == (10, 2, 2)
    files = col.texts["Loja Web"]["prs"][1]["files"]
    assert files == ["app/code/Acme/d1.php", "app/code/Acme/d2.php"]
    # PR só dele: números do próprio PR.
    assert col.deliveries[0]["additions"] == 10 and col.deliveries[0]["changed_files"] == 2
    # Busca de commits sem commits de merge.
    queries = [params["q"] for url, params, _ in gh.calls if url.endswith("/search/commits")]
    assert queries and all("merge:false" in q and "author:luca-acme" in q for q in queries)
    report = worklog.build_report(col, ALLOWLIST, Path("/nao-existe"), True)
    assert report["counts"]["ignored_prs"] == 1
    assert "fora 1 de promoção/merge de branch" in worklog.report_markdown(report)


def test_commit_email_from_secret_counts_as_authors():
    """E-mail corporativo não vinculado à conta (secret AUTHOR_EMAILS, via SECRETS_JSON)."""
    corp = {"sha": "g", "author": None, "parents": [{}],
            "commit": {"author": {"name": "luca-dev", "email": "Luca@Empresa.example"}}}
    gh = FakeGitHub(merged=[pr("acme-corp/loja-checkout", 5, "feat: e-mail corporativo")], reviewed=[],
                    pr_commits={5: [corp]})
    who = lambda t: {"login": "dono-" + t, "name": "Luca Montanari", "expires": None}
    env = {**ENV, "SECRETS_JSON": json.dumps({"AUTHOR_EMAILS": "luca@empresa.example, x"})}
    col = worklog.collect(worklog.month_period("2026-11"), ALLOWLIST, SOURCES[:1], get=gh, env=env, identify=who)
    assert col.ignored_prs == 0 and len(col.deliveries) == 1
    queries = [params["q"] for url, params, _ in gh.calls if url.endswith("/search/commits")]
    assert any("author-email:luca@empresa.example" in q for q in queries)
    # Sem o secret, o mesmo PR é descartado (comportamento anterior).
    gh2 = FakeGitHub(merged=[pr("acme-corp/loja-checkout", 5, "feat")], reviewed=[], pr_commits={5: [corp]})
    col2 = worklog.collect(worklog.month_period("2026-11"), ALLOWLIST, SOURCES[:1], get=gh2, env=ENV, identify=who)
    assert col2.ignored_prs == 1


def test_small_projects_share_one_call(repo):
    import ai_summary
    gh = FakeGitHub(merged=[pr("acme-corp/loja-checkout", 1, "feat: frete")], reviewed=[],
                    commits=[commit("outra/repo", "c1", "fix: cache"), commit("mais/um", "c2", "feat: busca")])
    col = worklog.collect(worklog.month_period("2026-11"), ALLOWLIST, SOURCES[:1], get=gh, env=ENV, identify=ident)
    prompts = []

    def fake_call(prompt, key, model):
        prompts.append(prompt)
        return {"projetos": [
            {"projeto": "Loja Web", "frentes": [{"nome": "Cálculo de frete", "tipo": "feature", "itens": ["P1"],
                                                 "entrega": "a", "tecnico": "b"}]},
            {"projeto": "outra/repo", "frentes": [{"nome": "Cache de catálogo", "tipo": "correcao", "itens": ["C1"],
                                                   "entrega": "a", "tecnico": "b"}]},
            {"projeto": "inventado", "frentes": [{"nome": "X", "tipo": "feature", "itens": ["C1"]}]},
        ]}

    ai = ai_summary.summarize(col, call=fake_call, env={"GOOGLE_API_KEY": "k"}, root=repo)
    # Três projetos pequenos, uma chamada; projeto fora do lote descartado; sem resposta, sem frentes.
    assert len(prompts) == 1 and all(n in prompts[0] for n in ("Loja Web", "outra/repo", "mais/um"))
    assert sorted(ai["projects"]) == ["Loja Web", "outra/repo"]
    assert ai["projects"]["outra/repo"]["themes"][0]["name"] == "Cache de catálogo"
    assert ai_summary.batches({"a": [1] * 20, "b": [1] * 3, "c": [1] * 50, "d": [1] * 10}) == [["a"], ["c"], ["b", "d"]]


def test_daily_quota_stops_at_once_and_retry_delay_is_honored(monkeypatch):
    import ai_summary

    class Resp:
        def __init__(self, code, details=()):
            self.status_code, self.details = code, list(details)

        def json(self):
            if self.status_code == 200:
                return {"candidates": [{"content": {"parts": [{"text": '{"projetos": []}'}]}}]}
            return {"error": {"status": "RESOURCE_EXHAUSTED", "message": "quota", "details": self.details}}

    per_minute = [{"violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]},
                  {"retryDelay": "45s"}]
    per_day = [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]
    seq = [Resp(429, per_minute), Resp(200)]
    monkeypatch.setattr(ai_summary.requests, "post", lambda *a, **k: seq.pop(0))
    waits = []
    ai_summary.call_gemini("p", "k", "m", sleep=waits.append)
    assert waits == [45]  # maior que a espera padrão (20 s)
    seq[:] = [Resp(429, per_day)]
    with pytest.raises(ai_summary.ModelDown, match="cota diária"):
        ai_summary.call_gemini("p", "k", "m", sleep=waits.append)
    assert waits == [45]  # nenhuma nova tentativa


def test_finished_months_are_skipped(repo, monkeypatch):
    import monthly
    reports = repo / "private/reports"
    reports.mkdir(parents=True)
    base = {"complete": True, "ai": {"status": "ok"}, "collector_version": worklog.COLLECTOR_VERSION, "backfill": True}
    (reports / "2026-09.json").write_text(json.dumps(base))
    (reports / "2026-10.json").write_text(json.dumps({**base, "ai": {"status": "parcial"}}))
    (reports / "2026-08.json").write_text(json.dumps({**base, "collector_version": 1}))
    assert worklog.is_done(reports, "2026-09") and not worklog.is_done(reports, "2026-10")
    assert not worklog.is_done(reports, "2026-08") and not worklog.is_done(reports, "2026-07")
    assert not worklog.is_done(reports, "2026-09", backfill=False)  # mensal normal completa o retroativo
    seen = []
    monkeypatch.setattr(worklog, "ROOT", repo)
    monkeypatch.setattr(worklog, "load_config", lambda root: (ALLOWLIST, SOURCES[:1]))
    monkeypatch.setattr(worklog, "collect", lambda period, *a, **k: seen.append(period.label) or
                        worklog.Collection(period))
    monthly.main(["--from", "2026-08", "--to", "2026-10", "--backfill", "--dry-run"])
    assert seen == ["2026-08", "2026-10"]
    seen.clear()
    monthly.main(["--from", "2026-08", "--to", "2026-10", "--backfill", "--dry-run", "--force"])
    assert seen == ["2026-08", "2026-09", "2026-10"]


def test_auto_model_picks_latest_stable_flash_and_skips_removed(repo):
    import ai_summary
    names = ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.9-flash-preview"]
    assert ai_summary.pick_model(names, set()) == "gemini-3.8-flash"
    assert ai_summary.pick_model(names, {"gemini-3.8-flash"}) == "gemini-3.5-flash"
    assert ai_summary.pick_model(["gemini-3.5-flash-lite"], set()) == "gemini-3.5-flash-lite"
    lite = names + ["gemini-3.5-flash-lite", "gemini-3.8-flash-lite"]
    assert ai_summary.pick_model(lite, set(), lite=True) == "gemini-3.8-flash-lite"
    assert ai_summary.pick_model(["gemini-3.8-flash"], set(), lite=True) == "gemini-3.8-flash"
    # Principal com cota diária esgotada e reserva configurado que saiu do ar (404): o mês
    # seguinte nem tenta os dois.
    gh = FakeGitHub(merged=[pr("acme-corp/loja-checkout", 1, "feat: frete")], reviewed=[])
    col = worklog.collect(worklog.month_period("2026-11"), ALLOWLIST, SOURCES[:1], get=gh, env=ENV, identify=ident)
    calls = []

    def fake_call(prompt, key, model):
        calls.append(model)
        if model == "gemini-3.8-flash":
            raise ai_summary.ModelDown("HTTP 429 RESOURCE_EXHAUSTED (cota diária esgotada)")
        raise ai_summary.ModelDown("HTTP 404 NOT_FOUND")

    down = set()
    env = {"GOOGLE_API_KEY": "k", "GEMINI_FALLBACK_MODEL": "gemini-2.5-flash"}
    ai = ai_summary.summarize(col, call=fake_call, env=env, root=repo, down=down)
    assert calls == ["gemini-3.8-flash", "gemini-2.5-flash"] and ai["status"]["status"] == "erro"
    ai_summary.summarize(col, call=fake_call, env=env, root=repo, down=down)
    # Os dois que caíram não são tentados de novo; "auto" escolhe o próximo flash disponível.
    assert calls == ["gemini-3.8-flash", "gemini-2.5-flash", "gemini-3.5-flash"]
    # Com reserva "auto", vai ao flash seguinte da lista.
    calls.clear()

    def quota_then_ok(prompt, key, model):
        calls.append(model)
        if model == "gemini-3.8-flash":
            raise ai_summary.ModelDown("HTTP 429 (cota diária esgotada)")
        return {"frentes": []}

    ai = ai_summary.summarize(col, call=quota_then_ok, env={"GOOGLE_API_KEY": "k"}, root=repo)
    assert calls == ["gemini-3.8-flash", "gemini-3.5-flash"]
    assert ai["status"]["fallback"] == "Loja Web: gemini-3.5-flash"


def test_third_party_and_generated_lines_do_not_count():
    files = [
        {"filename": "app/code/Luca/Frete/Model/Calc.php", "additions": 40, "deletions": 5},
        {"filename": "vendor/magento/module-catalog/Model/Product.php", "additions": 900000, "deletions": 800000},
        {"filename": "app/design/frontend/Olegnax/athlete2/web/css/source/_theme.less", "additions": 137000, "deletions": 0},
        {"filename": "composer.lock", "additions": 3000, "deletions": 2500},
        {"filename": "app/design/frontend/Luca/loja/web/js/menu.min.js", "additions": 1, "deletions": 1},
        {"filename": "app/design/frontend/Luca/loja/web/css/source/_extend.less", "additions": 12, "deletions": 3},
        {"filename": "pub/static/frontend/x.css", "additions": 50, "deletions": 0},
    ]
    gh = FakeGitHub(merged=[pr("acme-corp/loja-checkout", 1, "chore: upgrade 2.4.8")], reviewed=[],
                    pr_files={1: files})
    col = worklog.collect(worklog.month_period("2026-05"), ALLOWLIST, SOURCES[:1], get=gh, env=ENV, identify=ident)
    d = col.deliveries[0]
    assert (d["additions"], d["deletions"], d["changed_files"]) == (52, 8, 2)
    assert d["excluded_lines"] == 900000 + 800000 + 137000 + 5500 + 2 + 50
    # Só os arquivos do autor vão para a IA.
    assert col.texts["Loja Web"]["prs"][0]["files"] == [
        "app/code/Luca/Frete/Model/Calc.php", "app/design/frontend/Luca/loja/web/css/source/_extend.less"]
    report = worklog.build_report(col, ALLOWLIST, Path("/nao-existe"), True)
    assert report["counts"]["additions"] == 52 and report["counts"]["excluded_lines"] == d["excluded_lines"]
    assert "fora 1842552 de código de terceiros" in worklog.report_markdown(report)


def test_publicar_usa_a_allowlist_atual_sem_nova_coleta(repo):
    import publish
    # Coletado sem allowlist: o relatório guarda o nome do repo, e nada vai ao público.
    gh = FakeGitHub(merged=[pr("acme-corp/loja-checkout", 1, "feat: checkout"),
                            pr("acme-corp/loja-admin", 2, "feat: admin"),
                            pr("cliente-x/repo-sigiloso", 3, "feat: sigilo")], reviewed=[])
    col = worklog.collect(worklog.month_period("2026-11"), {}, SOURCES[:1], get=gh, env=ENV, identify=ident)
    report = worklog.build_report(col, {}, repo / "private/reports", True)
    report["projects"][0]["skills"] = ["magento"]
    worklog.write_outputs(repo, report, {})
    assert not (repo / "monthly/2026-11.json").exists()
    private_before = (repo / "private/reports/2026-11.json").read_text()

    # Liberado depois: dois repos com o mesmo nome público viram um projeto; o de fora continua fora.
    allowlist = {"acme-corp/loja-checkout": {"project": "Loja Web", "stack": ["php"], "publish": True},
                 "Acme-Corp/loja-admin": {"project": "Loja Web", "stack": ["php"], "publish": True}}
    (repo / "private/allowlist.json").write_text(json.dumps(allowlist))
    (repo / "monthly/2020-01.json").write_text("{}")  # mês público sem relatório privado: sai
    assert publish.publish(repo) == []  # sem texto (sem IA), o projeto não vai ao site
    assert publish.publish(repo, TEXTO) == ["2026-11"]
    public = json.loads((repo / "monthly/2026-11.json").read_text())
    assert public["projects"] == ["Loja Web"]
    text = (repo / "monthly/2026-11.json").read_text().lower()
    assert "sigilo" not in text and "acme" not in text and "loja-" not in text
    assert (repo / "private/reports/2026-11.json").read_text() == private_before

    # Retirado (publish: false): o mês some da timeline.
    for cfg in allowlist.values():
        cfg["publish"] = False
    (repo / "private/allowlist.json").write_text(json.dumps(allowlist))
    assert publish.publish(repo) == []
    assert not (repo / "monthly/2026-11.json").exists()


def _report_com_frentes():
    return {"month": "2026-07", "new_skills": [], "projects": [
        {"project": "acme-corp/loja-checkout", "deliveries": 2, "commits": 3, "skills": ["magento"],
         "themes": [{"name": "Checkout", "kind": "refatoracao", "detail": "checkout reescrito",
                     "technical": "Hyvä e GraphQL", "skills": ["magento"]}]},
        {"project": "cliente-x/repo-sigiloso", "deliveries": 1, "commits": 0, "skills": ["php"],
         "themes": [{"name": "Segredo", "kind": "feature", "detail": "projeto sigiloso", "technical": "x",
                     "skills": ["php"]}]}]}


ALLOW_LOJA = {"acme-corp/loja-checkout": {"project": "Loja Web", "stack": ["php"], "publish": True}}


def test_resumo_publico_por_projeto_so_ve_projetos_publicos_e_passa_pela_trava():
    import month_summary
    report = _report_com_frentes()
    groups = worklog.public_groups(report, ALLOW_LOJA)
    seen = []
    ok = {"pt": "Refatoração do checkout em Hyvä com GraphQL e método de pagamento Pix.",
          "en": "Checkout refactoring on Hyvä with GraphQL and Pix payment method."}

    def call(prompt, key, model, **kw):
        seen.append(prompt)
        return {"projetos": {"Loja Web": ok}}

    env = {"GOOGLE_API_KEY": "k", "GEMINI_SUMMARY_MODEL": "m"}
    assert month_summary.summarize(report, groups, call=call, env=env, log=lambda m: None) == {"Loja Web": ok}
    assert "sigiloso" not in seen[0] and "loja-checkout" not in seen[0]  # só frentes públicas, pelo nome público
    assert "Loja Web" in seen[0]
    for bad in ("Entregou 120 tarefas.", "Ver https://x.io", "Aumento de 30% na conversão.", "Trabalho em acme-corp/loja-checkout.",
                "Trabalho para cliente-x.", "PR 12 mesclado.", "Receita de R$ 5 mil.", "Implementei o checkout.",
                "a" * 1300):
        calls = []

        def always_bad(*a, b=bad, **kw):
            calls.append(1)
            return {"projetos": {"Loja Web": {"pt": b, "en": "ok"}}}
        assert month_summary.summarize(report, groups, call=always_bad, env=env, log=lambda m: None) == {}, bad
        assert len(calls) == 2  # uma nova tentativa com o motivo
    assert month_summary.summarize(report, groups, call=call, env={}) == {}  # sem chave, sem resumo

    def broken(*a, **kw):
        raise RuntimeError("HTTP 500")
    assert month_summary.summarize(report, groups, call=broken, env=env, log=lambda m: None) == {}


def test_publicar_mantem_resumos_por_projeto_e_nota(repo):
    report = _report_com_frentes()
    calls = []

    def blurb(rep, groups, only):
        calls.append(sorted(only))
        return {p: {"pt": f"Texto {len(calls)}", "en": f"Text {len(calls)}"} for p in only}

    worklog.write_public(repo, report, ALLOW_LOJA, blurb)
    path = repo / "monthly/2026-07.json"
    data = json.loads(path.read_text())
    assert data["project_summaries"]["Loja Web"]["pt"] == "Texto 1" and calls == [["Loja Web"]]
    data["note"] = {"pt": "Escrito pelo autor", "en": "Written by the author"}
    path.write_text(json.dumps(data))
    worklog.write_public(repo, report, ALLOW_LOJA, blurb)  # nada mudou: sem nova chamada
    data = json.loads(path.read_text())
    assert len(calls) == 1 and data["project_summaries"]["Loja Web"]["pt"] == "Texto 1" and data["note"]["pt"] == "Escrito pelo autor"
    worklog.write_public(repo, report, ALLOW_LOJA, blurb, force=True)
    assert json.loads(path.read_text())["project_summaries"]["Loja Web"]["pt"] == "Texto 2"
    allow2 = dict(ALLOW_LOJA, **{"cliente-x/repo-sigiloso": {"project": "Projeto X", "stack": ["php"], "publish": True}})
    worklog.write_public(repo, report, allow2, blurb)  # projeto novo: só ele é pedido
    data = json.loads(path.read_text())
    assert calls[-1] == ["Projeto X"] and data["project_summaries"]["Loja Web"]["pt"] == "Texto 2"
    assert data["project_summaries"]["Projeto X"]["pt"] == "Texto 3" and data["note"]["pt"] == "Escrito pelo autor"
    worklog.write_public(repo, report, allow2, lambda r, g, o: {}, force=True)  # IA falhou: ficam os anteriores
    assert set(json.loads(path.read_text())["project_summaries"]) == {"Loja Web", "Projeto X"}
    worklog.write_public(repo, report, ALLOW_LOJA, blurb)  # Projeto X saiu: o texto dele também
    assert set(json.loads(path.read_text())["project_summaries"]) == {"Loja Web"}


def test_resumo_publico_troca_de_modelo_quando_um_cai_e_desliga_sem_nenhum():
    import ai_summary
    import month_summary
    report = _report_com_frentes()
    groups = worklog.public_groups(report, ALLOW_LOJA)
    used, found = [], []
    ok = {"pt": "Refatoração do checkout.", "en": "Checkout refactoring."}

    def call(prompt, key, model, **kw):
        used.append(model)
        if model == "gemini-9.9-pro":
            raise ai_summary.ModelDown("HTTP 429 (cota diária esgotada)")
        return {"projetos": {"Loja Web": ok}}

    names = ["gemini-9.9-pro", "gemini-9.9-flash", "gemini-9.9-flash-lite"]
    s = month_summary.Summarizer(call=call, env={"GOOGLE_API_KEY": "k"}, discover=lambda k: (found.append(1), names)[1],
                                 log=lambda m: None)
    assert s(report, groups) == {"Loja Web": ok} and s(dict(report, month="2026-08"), groups) == {"Loja Web": ok}
    assert used == ["gemini-9.9-pro", "gemini-9.9-flash", "gemini-9.9-flash"] and len(found) == 1

    def down(prompt, key, model, **kw):
        used.append(model)
        raise ai_summary.ModelDown("HTTP 429 (cota diária esgotada)")
    used.clear()
    s = month_summary.Summarizer(call=down, env={"GOOGLE_API_KEY": "k"}, discover=lambda k: names, log=lambda m: None)
    assert s(report, groups) == {} and s(dict(report, month="2026-08"), groups) == {}
    assert len(used) == 3  # cada modelo uma vez; o mês seguinte nem chama
    assert ai_summary.pick_model(["gemini-9.9-pro-preview-05-06", "gemini-9.9-flash"], set(), tier="pro") == "gemini-9.9-pro-preview-05-06"


GOALS = [{"id": "decisoes-arquitetura", "goal": "Liderar decisões de arquitetura"},
         {"id": "agentes-ia", "goal": "Levar agentes de IA ao time"}]


def test_issue_traz_compromisso_anterior_e_metas_do_pdi():
    body = selfreview.issue_body("2026-W51", "2026-12-14", "2026-12-20", None, [],
                                 previous="Focar em testes e2e.", goals=GOALS)
    assert "> Focar em testes e2e." in body
    assert "`decisoes-arquitetura`: Liderar decisões de arquitetura" in body
    assert all(q in body for q in selfreview.QUESTIONS)
    assert "### Fiz o que quis mudar?" in body and "- agentes-ia: " in body  # modelo para copiar


def test_metas_em_foco_pelo_prazo_com_pergunta_propria():
    goals = [{"id": "longe", "goal": "L", "until": "2027-12", "question": "Pergunta longe?"},
             {"id": "habito", "goal": "H", "until": "2027-12", "every_week": True, "question": "Tem tema?"},
             {"id": "segunda", "goal": "S", "until": "2027-04"},
             {"id": "feita", "goal": "F", "until": "2027-01", "done": "2026-12"},
             {"id": "primeira", "goal": "P", "until": "2027-02", "question": "Qual a nota?"}]
    focus, others = selfreview.goal_focus(goals)
    assert [g["id"] for g in focus] == ["primeira", "segunda", "habito"] and [g["id"] for g in others] == ["longe"]
    body = selfreview.issue_body("2026-W52", "2026-12-21", "2026-12-27", None, [], goals=goals)
    assert "Qual a nota?" in body and "Tem tema?" in body and selfreview.GOAL_QUESTION in body
    assert "prazo: 02/2027, faltam 2 meses" in body and "Pergunta longe?" not in body and "feita" not in body
    assert "- longe: " not in body  # só na lista, fora do modelo de resposta
    assert selfreview.goal_lines("- longe: andou", goals) == [("longe", "andou")]  # mas pode ser respondida
    assert selfreview.deadline_text("2027-01", "2026-12-27").endswith("falta 1 mês")
    assert selfreview.deadline_text("2026-12", "2026-12-27").endswith("vence neste mês")
    assert selfreview.deadline_text("2026-11", "2026-12-27").endswith("prazo vencido")
    # Todas concluídas: a pergunta das metas não aparece.
    assert "Metas" not in selfreview.issue_body("2026-W52", "2026-12-21", "2026-12-27", None, [], goals=goals[3:4])


def test_respostas_separadas_sem_alterar_o_texto_e_resumo_do_pdi():
    # Formato livre (como a W50 respondida) e com o modelo da issue.
    w50 = ("O que entreguei de mais relevante?\n- iniciei desenvolvimento com agentes na loja\n"
           "O que aprendi ou estudei?\n aprendi playwright\n"
           "O que quero mudar na próxima semana?\nescrever ADR do checkout")
    w51 = ("### Fiz o que quis mudar?\nParcial: rascunho feito\n\n### Decisão técnica\n"
           "GraphQL em vez de REST no checkout, por causa do cache\n\n### Metas do PDI\n"
           "- decisoes-arquitetura: ADR do checkout em revisão\n- outra coisa solta\n\n### Quero mudar\nfechar a ADR")
    parsed = {"2026-W50": selfreview.parse_answers(w50), "2026-W51": selfreview.parse_answers(w51)}
    assert parsed["2026-W50"]["entregas"] == "- iniciei desenvolvimento com agentes na loja"
    assert parsed["2026-W50"]["mudar"] == "escrever ADR do checkout"
    digest = selfreview.pdi_digest(parsed, GOALS, next_week={"fiz": "não, faltou tempo"})
    assert digest["decisions"] == [{"week": "2026-W51", "text": "GraphQL em vez de REST no checkout, por causa do cache"}]
    assert {"week": "2026-W51", "goal": "decisoes-arquitetura", "text": "ADR do checkout em revisão"} in digest["goals"]
    assert {"week": "2026-W51", "goal": "geral", "text": "outra coisa solta"} in digest["goals"]
    assert [(c["week"], c["followup"]) for c in digest["commitments"]] == [("2026-W50", "parcial"), ("2026-W51", "não")]
    md = "\n".join(worklog.pdi_markdown(digest))
    assert "Cumpridos: 0 · parciais: 1 · de 2." in md and "GraphQL em vez de REST" in md


def test_relatorio_mensal_leva_o_pdi_e_passa_no_schema(repo):
    gh = FakeGitHub(merged=[pr("acme-corp/loja-checkout", 1, "feat")], reviewed=[])
    col = worklog.collect(worklog.month_period("2026-11"), ALLOWLIST, SOURCES[:1], get=gh, env=ENV, identify=ident)
    reviews = {"weeks": [{"week": "2026-W45", "issue": 3, "answered": True}], "answered": 1, "unanswered": 0,
               "pdi": {"decisions": [{"week": "2026-W45", "text": "fila em vez de cron"}], "goals": [],
                       "commitments": [{"week": "2026-W45", "text": "x", "followup": "sim", "followup_text": "sim"}]}}
    report = worklog.build_report(col, ALLOWLIST, repo / "private/reports", False, reviews)
    assert "pdi" not in report["self_reviews"] and report["pdi"]["decisions"][0]["text"] == "fila em vez de cron"
    worklog.write_outputs(repo, report, ALLOWLIST)
    assert "## PDI" in (repo / "private/reports/2026-11.md").read_text()
    result = validate.Report()
    validate.validate_data(repo, result)
    assert not [e for e in result.errors if "2026-11" in e], result.errors


def test_new_skills_are_recomputed_in_chronological_order(repo):
    # 2026 coletado antes; um retroativo acrescenta 2025. "Novas" valem para a ordem real dos meses.
    reports = [
        {"month": "2026-03", "skills": ["docker", "laravel"]},
        {"month": "2025-01", "skills": ["php", "magento"]},
        {"month": "2025-06", "skills": ["php", "docker"]},
    ]
    assert worklog.chronological_new_skills(reports) == {
        "2025-01": [],  # primeiro mês: sem base de comparação
        "2025-06": ["docker"],
        "2026-03": ["laravel"],
    }


def test_pr_merged_long_after_authors_commits_does_not_count_in_merge_month():
    # PR parado ~11 meses e mesclado em novembro: o trabalho é de quando ele escreveu os commits.
    gh = FakeGitHub(
        merged=[pr("acme-corp/loja-checkout", 1, "feat: atual"), pr("acme-corp/loja-checkout", 2, "feat: antigo")],
        reviewed=[],
        pr_commits={1: [pc("luca-acme", "a", date="2026-11-03T10:00:00Z")],
                    2: [pc("luca-acme", "b", date="2025-12-10T10:00:00Z"), pc("colega", "c", date="2026-11-02T10:00:00Z")]},
    )
    col = worklog.collect(worklog.month_period("2026-11"), ALLOWLIST, SOURCES[:1], get=gh, env=ENV, identify=ident)
    assert len(col.deliveries) == 1 and col.stale_prs == 1
    assert len(col.texts["Loja Web"]["prs"]) == 1  # o antigo também não vai para a IA
    report = worklog.build_report(col, ALLOWLIST, Path("/nao-existe"), True)
    assert report["counts"]["stale_prs"] == 1
    assert "só mesclados agora" in worklog.report_markdown(report)


def test_month_summary_allows_repo_name_inside_public_name():
    import month_summary
    report = {"projects": [{"project": "luca/devenv"}, {"project": "cliente-x/loja-sigilosa"}]}
    groups = {"Devenv (ambiente local Magento 2)": {"luca/devenv"}}
    terms = month_summary.banned_terms(report, groups)
    assert "devenv" not in terms and "loja-sigilosa" in terms


def test_resumo_antigo_do_mes_fica_ate_haver_texto_por_projeto(repo):
    report = _report_com_frentes()
    (repo / "monthly").mkdir(exist_ok=True)
    antigo = {"pt": "Checkout reescrito na Loja Web.", "en": "Checkout rewritten on Loja Web."}
    (repo / "monthly/2026-07.json").write_text(json.dumps({"month": "2026-07", "projects": ["Loja Web"], "skills": [],
                                                          "new_skills": [], "summary": antigo}))
    worklog.write_public(repo, report, ALLOW_LOJA, blurb=lambda r, g, o: {})  # IA falhou: fica o antigo
    assert json.loads((repo / "monthly/2026-07.json").read_text())["summary"] == antigo
    texto = {"pt": "Refatoração do checkout.", "en": "Checkout refactoring."}
    worklog.write_public(repo, report, ALLOW_LOJA, blurb=lambda r, g, o: {"Loja Web": texto})
    data = json.loads((repo / "monthly/2026-07.json").read_text())
    assert "summary" not in data and data["project_summaries"] == {"Loja Web": texto}


def test_trava_do_resumo_diz_o_motivo():
    import month_summary
    assert month_summary.unsafe_reason("a" * 1300, set()).startswith("tamanho 1300")
    assert month_summary.unsafe_reason("Desenvolvi o checkout.", set()) == "primeira pessoa 'Desenvolvi'"
    assert month_summary.unsafe_reason("veja o repo-sigiloso", {"repo-sigiloso"}) == "nome privado 'repo-sigiloso'"
    assert month_summary.unsafe_reason("Checkout reescrito.", set()) is None


def test_repo_com_nome_generico_nao_barra_a_palavra():
    import month_summary
    report = {"projects": [{"project": "agencia-x/checkout"}]}
    terms = month_summary.banned_terms(report, {})
    assert "checkout" not in terms and "agencia-x/checkout" in terms and "agencia-x" in terms


def test_identity_diagnostic_counts_only(capsys):
    me = worklog.Me(logins={"luca"}, names={"luca montanari"}, emails={"luca@empresa.com"})
    diag = {}
    other_account = {"author": {"login": "outra"}, "commit": {"author": {"email": "x@y.com"}}, "parents": [{}]}
    same_domain = {"author": None, "commit": {"author": {"email": "d.b@empresa.com"}}, "parents": [{}]}
    unknown = {"author": None, "commit": {"author": {"email": "a@b.com", "name": "Fulano"}}, "parents": [{}]}
    get = lambda url, params, token: [other_account, same_domain, unknown] if url.endswith("/commits") else {}
    assert worklog.own_work(get, "o/r", 1, {}, "t", me, diag) is None
    assert diag == {"outra conta do GitHub": 1,
                    "sem conta, mesmo domínio do AUTHOR_EMAILS (outro endereço)": 1,
                    "sem conta, outro e-mail": 1}
    assert "empresa.com" not in "".join(diag)


def test_unlinked_commit_with_similar_name_is_authors():
    me = worklog.Me(logins={"luca"}, names={"luca montanari"})
    mine = {"author": None, "commit": {"author": {"email": "x@pc.local", "name": "Luca.Montanari"}}}
    other = {"author": None, "commit": {"author": {"email": "y@pc.local", "name": "Luca Silva"}}}
    assert worklog.is_mine(mine, me)
    assert not worklog.is_mine(other, me)


def test_projeto_sem_resumo_nao_vai_ao_site(repo):
    allow = {"acme-corp/loja": {"project": "Loja Web", "stack": ["magento"], "publish": True},
             "luca/mod": {"project": "Módulo", "stack": ["php"], "publish": True, "personal": True}}
    report = {"month": "2026-07", "new_skills": ["magento", "php"], "projects": [
        {"project": "acme-corp/loja", "deliveries": 1, "commits": 0, "skills": ["magento"]},
        {"project": "luca/mod", "deliveries": 0, "commits": 2, "skills": ["php"]}]}
    worklog.write_public(repo, report, allow, lambda r, g, o: {"Loja Web": RESUMO})
    public = json.loads((repo / "monthly/2026-07.json").read_text())
    # Só o projeto com texto; skills e marca de pessoal do outro também saem.
    assert public["projects"] == ["Loja Web"] and public["skills"] == ["magento"]
    assert public["new_skills"] == ["magento"] and "personal_projects" not in public
    # Nenhum projeto com texto: o mês não é publicado.
    worklog.write_public(repo, {**report, "month": "2026-08"}, allow, lambda r, g, o: {})
    assert not (repo / "monthly/2026-08.json").exists()


class FakeRepoGitHub(FakeGitHub):
    """Repo pessoal com README e module.xml, para a leitura do código."""

    def __call__(self, url, params, token):
        import base64
        if "/git/trees/" in url:
            self.calls.append((url, params, token))
            return {"tree": [{"path": "README.md", "type": "blob"}, {"path": "etc/module.xml", "type": "blob"},
                             {"path": "Model/Cnpj.php", "type": "blob"}, {"path": "vendor/x/y.php", "type": "blob"},
                             {"path": "view/web/logo.png", "type": "blob"}]}
        if url.endswith("/readme") or "/contents/" in url:
            self.calls.append((url, params, token))
            text = "Consulta de CNPJ. Contato: a@b.com" if url.endswith("/readme") else "<module name=\"Acme_Cnpj\"/>"
            return {"content": base64.b64encode(text.encode()).decode()}
        return super().__call__(url, params, token)


def personal_commit(sha="abc", date="2026-11-10T10:00:00Z", repo="luca-acme/cnpj"):
    return {"sha": sha, "repository": {"full_name": repo},
            "commit": {"message": "Initial commit", "author": {"date": date, "name": "Luca"}}, "author": {"login": "luca-acme"}}


def test_repo_pessoal_sem_pr_le_o_codigo_do_ultimo_commit():
    allow = {"luca-acme/cnpj": {"project": "CNPJ", "stack": [], "publish": True, "personal": True}}
    gh = FakeRepoGitHub([], [], commits=[personal_commit("old", "2026-11-02T10:00:00Z"), personal_commit("new")])
    col = worklog.collect(worklog.month_period("2026-11"), allow, SOURCES[:1], get=gh, env=ENV,
                          identify=lambda t: {"login": "luca-acme", "name": "Luca"})
    code = col.code["CNPJ"]
    assert code["arquivos"] == ["README.md", "etc/module.xml", "Model/Cnpj.php"]
    assert code["readme"].startswith("Consulta de CNPJ")
    assert code["trechos"] == {"etc/module.xml": "<module name=\"Acme_Cnpj\"/>"}
    assert any(u.endswith("/git/trees/new") for u, _, _ in gh.calls)


def test_repo_de_cliente_nao_le_o_codigo():
    allow = {"luca-acme/cnpj": {"project": "Loja", "stack": [], "publish": True}}
    gh = FakeRepoGitHub([], [], commits=[personal_commit()])
    col = worklog.collect(worklog.month_period("2026-11"), allow, SOURCES[:1], get=gh, env=ENV,
                          identify=lambda t: {"login": "luca-acme", "name": "Luca"})
    assert col.code == {}
    assert not any("/git/trees/" in u for u, _, _ in gh.calls)


def test_codigo_vai_para_a_ia_sem_email():
    col = worklog.Collection(worklog.month_period("2026-11"))
    col.add_commit("CNPJ", "Initial commit")
    col.code["CNPJ"] = {"readme": "Consulta de CNPJ. Contato: a@b.com", "arquivos": ["etc/module.xml"]}
    prompts = []

    def fake_call(prompt, key, model):
        prompts.append(prompt)
        return {"frentes": [{"nome": "Consulta de CNPJ", "tipo": "feature", "itens": ["C1"], "entrega": "x", "tecnico": "y"}]}

    import ai_summary
    out = ai_summary.summarize(col, call=fake_call, env={"GOOGLE_API_KEY": "k", "GEMINI_MODEL": "m"})
    assert '"codigo"' in prompts[0] and "a@b.com" not in prompts[0] and "[email]" in prompts[0]
    assert out["projects"]["CNPJ"]["themes"][0]["name"] == "Consulta de CNPJ"


def test_refazer_mes_mantem_projeto_de_fonte_fora_da_coleta(tmp_path):
    allow = {"luca/envios": {"project": "Envios", "stack": [], "publish": True, "source": "gitlab"},
             "luca/loja": {"project": "Loja", "stack": [], "publish": True}}
    old = {"projects": [{"project": "Envios", "commits": 3}, {"project": "Loja", "commits": 9}]}
    (tmp_path / "2026-11.json").write_text(json.dumps(old))
    kept = worklog.kept_projects(tmp_path / "2026-11.json", allow, {"Loja"})
    assert kept == [{"project": "Envios", "commits": 3}]


def test_timeline_false_hides_project_that_stays_authorized():
    report = {"month": "2026-03", "new_skills": [], "projects": [
        {"project": "luca/a", "deliveries": 1, "commits": 0, "skills": []},
        {"project": "luca/b", "deliveries": 1, "commits": 0, "skills": []}]}
    allow = {"luca/a": {"project": "A", "stack": ["php"], "publish": True},
             "luca/b": {"project": "B", "stack": ["php"], "publish": True, "timeline": False}}
    assert set(worklog.public_groups(report, allow)) == {"A"}


def test_dados_pessoais_saem_do_texto_antes_da_ia():
    import ai_summary
    text = ai_summary.redact("CPF 123.456.789-09, CNPJ 12.345.678/0001-95 e 12.ABC.345/01DE-35, fone (49) 99999-0000, "
                             "+55 11 99999-0000, ana@loja.com")
    assert text == "CPF [cpf], CNPJ [cnpj] e [cnpj], fone [telefone], [telefone], [email]"
    keep = "Magento 2.4.7-p3, PHP 8.3, de 2025-12-10 a 2026-01-05, 1920x1080, módulo Vendor_Frete 100.2.3"
    assert ai_summary.redact(keep) == keep


def test_coleta_so_roda_em_repo_privado():
    from types import SimpleNamespace
    env = {"GITHUB_REPOSITORY": "luca/devlog", "GITHUB_TOKEN": "t"}

    def api(status, **data):
        return lambda url, headers, timeout: SimpleNamespace(status_code=status, json=lambda: data)

    assert worklog.refuse_public_repo({}) is None
    assert worklog.refuse_public_repo(env, api(200, private=True)) is None
    assert "é público" in worklog.refuse_public_repo(env, api(200, private=False))
    assert "HTTP 403" in worklog.refuse_public_repo(env, api(403))


def test_semana_sem_fontes_nao_abre_issue(tmp_path, monkeypatch):
    import weekly
    monkeypatch.setattr(worklog, "ROOT", tmp_path)
    monkeypatch.setattr(worklog, "load_config", lambda root: None)
    monkeypatch.setattr(weekly.selfreview, "Repo", lambda: pytest.fail("não deveria falar com o GitHub"))
    assert weekly.main([]) == 0


def test_publicacao_sem_relatorio_mantem_os_meses(tmp_path):
    import publish
    (tmp_path / "monthly").mkdir()
    (tmp_path / "monthly/2026-01.json").write_text("{}")
    assert publish.publish(tmp_path) == ["2026-01"] and (tmp_path / "monthly/2026-01.json").exists()
