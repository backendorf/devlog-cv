"""Testes da lista de permissão da Cloudflare (functions/_middleware.js), executada com o Node."""
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def allowed(paths: list[str]) -> list[bool]:
    code = ("const fs = require('fs');"
            "const src = fs.readFileSync('functions/_middleware.js', 'utf8');"
            "import('data:text/javascript,' + encodeURIComponent(src)).then(m =>"
            " console.log(JSON.stringify(JSON.parse(process.argv[1]).map(p => m.allowed(p)))));")
    out = subprocess.run(["node", "-e", code, json.dumps(paths)], cwd=ROOT, capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_o_que_nao_e_publico_devolve_404():
    names = [p.name for p in ROOT.iterdir() if p.name not in ("monthly", "pub", "index.html", "portfolio.html",
             "timeline.html", "cv.json", "timeline.json", "portfolio.json", "skills.json", "robots.txt")]
    paths = [f"/{n}" for n in names] + ["/private/pdi.json", "/%70rivate/pdi.json", "/private%2Fpdi.json",
             "/%2570rivate/pdi.json", "//private/pdi.json", "/pub/../private/pdi.json", "/pub/%2e%2e/private/pdi.json",
             "/pub/..%2Fprivate/pdi.json", "/pub/%5c..%5cprivate", "/PLANO%2Emd", "/%zz", "/pub/.git/config"]
    assert [p for p, ok in zip(paths, allowed(paths)) if ok] == []


def test_tudo_o_que_o_build_publica_abre():
    items = re.search(r"PUBLISH=\((.*?)\)", (ROOT / "scripts/build.sh").read_text(), re.S)[1].split()
    paths = ["/", "/timeline", "/portfolio", "/pub/img/cora%C3%A7%C3%A3o.webp"]
    paths += [f"/{i}/x.json" if (ROOT / i).is_dir() else f"/{i}" for i in items if i != "_headers"]
    assert [p for p, ok in zip(paths, allowed(paths)) if not ok] == []


FLOW = """
const fs = require('fs');
const src = fs.readFileSync('functions/_middleware.js', 'utf8');
import('data:text/javascript,' + encodeURIComponent(src)).then(async m => {
    const out = {};
    const PASS = 'senha de teste é longa';
    const call = async (path, { method = 'GET', cookie, body, env = { SITE_PASSWORD: PASS } } = {}) => {
        const headers = { 'Accept-Language': 'pt-BR' };
        if (cookie) headers.Cookie = cookie;
        if (body !== undefined) headers['Content-Type'] = 'application/x-www-form-urlencoded';
        const request = new Request('https://cv.test' + path, { method, headers, body });
        const r = await m.onRequest({ request, env, next: async () => new Response('CONTEUDO') });
        return { status: r.status, text: await r.text(), location: r.headers.get('Location'), cookie: r.headers.get('Set-Cookie'), cache: r.headers.get('Cache-Control'), frame: r.headers.get('X-Frame-Options') };
    };
    const q = encodeURIComponent(PASS);
    out.semCookie = await call('/');
    out.json = await call('/cv.json');
    out.img = await call('/pub/img/foto.webp');
    out.robots = await call('/robots.txt');
    out.semSegredo = await call('/', { env: {} });
    out.semSegredoVazia = await call('/?pwd=', { env: { SITE_PASSWORD: '' } });
    const start = Date.now();
    out.errada = await call('/', { method: 'POST', body: 'password=errada' });
    out.espera = Date.now() - start;
    out.vazia = await call('/?pwd=');
    out.certa = await call('/timeline', { method: 'POST', body: 'password=' + q });
    out.link = await call('/portfolio?a=1&pwd=' + q);
    out.linkAts = await call('/ats?pwd=' + q);
    const cookie = out.certa.cookie.split(';')[0];
    out.comCookie = await call('/cv.json', { cookie: 'x=1; ' + cookie });
    out.privado = await call('/private/pdi.json', { cookie });
    const [name, value] = cookie.split('=');
    const [exp, sig] = value.split('.');
    out.adulterado = await call('/cv.json', { cookie: `${name}=${Number(exp) + 1}.${sig}` });
    out.vencido = await call('/cv.json', { cookie: `${name}=1.${sig}` });
    out.senhaTrocada = await call('/cv.json', { cookie, env: { SITE_PASSWORD: 'outra' } });
    console.log(JSON.stringify(out));
});
"""


def test_senha_conferida_no_servidor():
    run = subprocess.run(["node", "-e", FLOW], cwd=ROOT, capture_output=True, text=True, check=True)
    r = json.loads(run.stdout)
    for blocked in ("semCookie", "json", "img", "errada", "vazia", "adulterado", "vencido", "senhaTrocada"):
        assert r[blocked]["status"] == 401 and "CONTEUDO" not in r[blocked]["text"], blocked
        assert not r[blocked]["cookie"] and r[blocked]["cache"] == "no-store", blocked
    for closed in ("semSegredo", "semSegredoVazia"):
        assert r[closed]["status"] == 503 and "CONTEUDO" not in r[closed]["text"], closed
    assert "Senha incorreta" in r["errada"]["text"] and "Senha incorreta" not in r["semCookie"]["text"]
    assert (r["certa"]["status"], r["certa"]["location"]) == (303, "/timeline")
    assert all(flag in r["certa"]["cookie"] for flag in ("__Host-", "HttpOnly", "Secure", "SameSite=Lax"))
    assert (r["link"]["status"], r["link"]["location"]) == (303, "/portfolio?a=1") and r["link"]["cookie"]
    assert r["linkAts"]["location"].startswith("https://cv.test/?pwd=")
    assert r["comCookie"]["text"] == "CONTEUDO" and r["comCookie"]["cache"].startswith("private")
    assert r["espera"] >= 900  # atraso a cada senha errada
    assert r["semCookie"]["frame"] == r["comCookie"]["frame"] == "DENY"
    assert r["robots"]["text"] == "CONTEUDO" and r["privado"]["status"] == 404


def test_paginas_nao_trazem_senha():
    for page in ("index.html", "portfolio.html", "timeline.html"):
        text = (ROOT / page).read_text(encoding="utf-8")
        assert not re.search(r"PWD_SECRET|access_granted|isAuthenticated|accessPassword|authError|uiText\('unlock", text), page
