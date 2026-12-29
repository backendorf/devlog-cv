// Lista de permissão do site, aplicada pela Cloudflare Pages a cada requisição (docs/dados.md).
// Vale mesmo se o painel servir a raiz do repo sem o build: o que não está aqui devolve 404.
// O caminho é decodificado antes de comparar, porque _redirects compara o texto como veio.
// Arquivo novo a publicar entra aqui e em scripts/build.sh.
const PAGES = ['/', '/index', '/index.html', '/portfolio', '/portfolio.html', '/timeline', '/timeline.html'];
const FILES = ['/cv.json', '/timeline.json', '/portfolio.json', '/skills.json', '/robots.txt'];
const FOLDERS = ['/monthly/', '/pub/'];

export function allowed(pathname) {
    let path = pathname;
    try {
        for (let i = 0; i < 5 && path !== decodeURIComponent(path); i++) path = decodeURIComponent(path);
    } catch {
        return false;
    }
    if (/%|\\|\.\.|\/\/|\/\.|\0/.test(path)) return false;
    return PAGES.includes(path) || FILES.includes(path) || FOLDERS.some(f => path.startsWith(f));
}

// Senha do site: segredo SITE_PASSWORD no painel (Settings > Variables and Secrets), nunca no repo.
// Quem acerta recebe um cookie assinado com a própria senha: trocá-la derruba todos os acessos.
const COOKIE = '__Host-cv_access';
const DAYS = 30;
const WRONG_DELAY = 1000; // ms
const encoder = new TextEncoder();

function key(password) {
    return crypto.subtle.importKey('raw', encoder.encode(password), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign', 'verify']);
}

async function newCookie(password) {
    const expires = String(Date.now() + DAYS * 864e5);
    const signature = new Uint8Array(await crypto.subtle.sign('HMAC', await key(password), encoder.encode(expires)));
    const hex = [...signature].map(b => b.toString(16).padStart(2, '0')).join('');
    return `${COOKIE}=${expires}.${hex}; Path=/; Max-Age=${DAYS * 86400}; HttpOnly; Secure; SameSite=Lax`;
}

async function hasAccess(request, password) {
    const match = (request.headers.get('Cookie') || '').match(new RegExp(`(?:^|;\\s*)${COOKIE}=(\\d{1,15})\\.([0-9a-f]{64})(?:;|$)`));
    if (!match || Number(match[1]) < Date.now()) return false;
    const signature = Uint8Array.from(match[2].match(/../g), h => parseInt(h, 16));
    return crypto.subtle.verify('HMAC', await key(password), signature, encoder.encode(match[1]));
}

// Compara por HMAC, em tempo constante, para a resposta não revelar o quanto a tentativa acertou.
async function matches(attempt, password) {
    const k = await key(password);
    return crypto.subtle.verify('HMAC', k, await crypto.subtle.sign('HMAC', k, encoder.encode(attempt)), encoder.encode(password));
}

const PRIVATE = { 'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex, nofollow', 'Referrer-Policy': 'no-referrer', 'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY' };

const TEXTS = {
    pt: { lang: 'pt-br', title: 'Acesso privado', hint: 'Digite a senha para continuar.', label: 'Senha', button: 'Entrar', wrong: 'Senha incorreta.', off: 'O acesso está em manutenção. Tente mais tarde.' },
    en: { lang: 'en', title: 'Private access', hint: 'Enter the password to continue.', label: 'Password', button: 'Enter', wrong: 'Incorrect password.', off: 'Access is under maintenance. Please try again later.' }
};

function loginPage(request, status, message) {
    const t = TEXTS[/^pt\b/i.test(request.headers.get('Accept-Language') || '') ? 'pt' : 'en'];
    const form = message === 'off' ? `<p>${t.off}</p>` : `<p>${t.hint}</p>
<form method="post"><input id="p" aria-label="${t.label}" type="password" name="password" autocomplete="current-password" required autofocus><button>${t.button}</button></form>
${message ? `<p class="error" role="alert">${t[message]}</p>` : ''}`;
    const html = `<!DOCTYPE html>
<html lang="${t.lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex, nofollow"><title>${t.title}</title>
<style>
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px;box-sizing:border-box;font:15px/1.5 Inter,system-ui,sans-serif;color:#1e293b;background:#fff}
main{width:100%;max-width:320px}h1{margin:0 0 4px;font-size:18px;font-weight:600;color:#0f172a}p{margin:0 0 16px;font-size:14px;color:#64748b}
input,button{width:100%;box-sizing:border-box;font:inherit;border-radius:4px;padding:8px 12px}
input{border:1px solid #cbd5e1;margin-bottom:12px}input:focus-visible,button:focus-visible{outline:2px solid #0f172a;outline-offset:2px}
button{border:0;background:#0f172a;color:#fff;font-size:14px;font-weight:500;cursor:pointer}.error{margin:12px 0 0;color:#b91c1c}
</style></head><body><main><h1>${t.title}</h1>
${form}</main></body></html>`;
    return new Response(html, { status, headers: { ...PRIVATE, 'Content-Type': 'text/html; charset=utf-8' } });
}

export async function onRequest({ request, next, env }) {
    const url = new URL(request.url);
    // Página ATS unificada com o CV: link antigo cai no CV (a senha do link segue junto).
    if (url.pathname === '/ats' || url.pathname === '/ats.html') return Response.redirect(url.origin + '/' + url.search, 302);
    if (!allowed(url.pathname)) {
        return new Response('Not found', { status: 404, headers: { 'X-Robots-Tag': 'noindex, nofollow' } });
    }
    if (url.pathname === '/robots.txt') return next();

    const password = env && env.SITE_PASSWORD;
    const isPage = PAGES.includes(url.pathname);
    // Sem o segredo configurado, o site fecha em vez de abrir.
    if (!password) return isPage ? loginPage(request, 503, 'off') : new Response('Unavailable', { status: 503, headers: PRIVATE });

    let attempt = null;
    if (isPage && request.method === 'POST') {
        try {
            attempt = String((await request.formData()).get('password') || '');
        } catch {
            attempt = '';
        }
    } else if (isPage && url.searchParams.has('pwd')) {
        attempt = url.searchParams.get('pwd');
    }
    const access = await hasAccess(request, password);
    if (attempt !== null) {
        const right = await matches(attempt, password);
        if (!right && !access) {
            // Atrasa quem testa senhas em sequência. O que protege mesmo é a senha ser longa.
            await new Promise(resolve => setTimeout(resolve, WRONG_DELAY));
            return loginPage(request, 401, 'wrong');
        }
        // Recarrega sem a senha na barra de endereço nem no histórico.
        url.searchParams.delete('pwd');
        const headers = { ...PRIVATE, Location: url.pathname + url.search };
        if (right) headers['Set-Cookie'] = await newCookie(password);
        return new Response(null, { status: 303, headers });
    }
    if (!access) return isPage ? loginPage(request, 401) : new Response('Unauthorized', { status: 401, headers: PRIVATE });

    const page = await next();
    const response = new Response(page.body, page);
    response.headers.set('Cache-Control', 'private, max-age=0, must-revalidate');
    response.headers.set('X-Frame-Options', 'DENY');
    return response;
}
