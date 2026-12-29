#!/usr/bin/env node
/*
 * Checagem determinística do ATS (docs/automacao.md). Sem IA.
 *
 * Abre index.html de dist/ num navegador sem interface, como sai no PDF (print), em cada idioma, e confere que todo o
 * conteúdo esperado está VISÍVEL como texto (innerText ignora o que está escondido):
 * títulos de seção, empresa, cargo, período e descrições de cada experiência, formação, stack, cursos e
 * contato. Também confere que as datas seguem um único formato.
 *
 * Uso:  node scripts/ats_check.js [pasta-de-publicacao]   (padrão: dist)
 * Requer: playwright com chromium.
 * ATS_TEXT_DIR=<pasta> grava o texto visível de cada idioma em <pasta>/cv-<idioma>.txt
 * (usado por scripts/ats_review.py, que avalia exatamente o texto que um ATS leria).
 */
const http = require('http');
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright');

const DIST = path.resolve(process.argv[2] || 'dist');
const LANGS = ['pt', 'en'];
const TYPES = { '.html': 'text/html', '.json': 'application/json', '.css': 'text/css', '.js': 'text/javascript', '.png': 'image/png', '.jpg': 'image/jpeg', '.webp': 'image/webp', '.txt': 'text/plain' };

function serve(dir) {
    return new Promise((resolve) => {
        const server = http.createServer((req, res) => {
            const file = path.join(dir, decodeURIComponent(new URL(req.url, 'http://x').pathname));
            if (!file.startsWith(dir) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) {
                res.writeHead(404); return res.end();
            }
            res.writeHead(200, { 'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream' });
            fs.createReadStream(file).pipe(res);
        });
        server.listen(0, '127.0.0.1', () => resolve(server));
    });
}

function expectedTexts(lang, timeline) {
    const data = JSON.parse(fs.readFileSync(path.join(DIST, 'cv.json'), 'utf8'));
    const texts = [
        ['título experiência', data.experience.title[lang]],
        ['título formação', data.education.title[lang]],
        ['título cursos', data.certifications.title[lang]],
    ];
    data.education.items.forEach((e, i) => {
        texts.push([`formação #${i + 1}`, e.degree[lang]]);
        texts.push([`instituição #${i + 1}`, e.institution[lang]]);
        texts.push([`situação formação #${i + 1}`, e.status[lang]]);
    });
    for (const company of data.experience.companies) {
        texts.push([`empresa ${company.id}`, company.displayName || company.company]);
        texts.push([`cargo ${company.id}`, company.role[lang]]);
        company.descriptions.forEach((d, i) => {
            texts.push([`descrição ${company.id}#${i + 1}`, d[lang]]);
            (d.items || []).forEach((it, j) => texts.push([`descrição ${company.id}#${i + 1}.${j + 1}`, it[lang]]));
        });
    }
    for (const group of Object.values(data.tech_stack)) {
        for (const item of group.items) texts.push(['stack', item]);
    }
    const email = (data.contacts || []).find((c) => (c.href || '').startsWith('mailto:'));
    if (email) texts.push(['e-mail', email.label]);
    for (const ev of timeline.events) {
        const types = ['course', 'certificate'];
        const onCv = !ev.show_in || ev.show_in.includes('cv');
        if (types.includes(ev.type) && onCv) texts.push([`curso ${ev.id}`, ev.title[lang]]);
    }
    return texts;
}

(async () => {
    const server = await serve(DIST);
    const base = `http://127.0.0.1:${server.address().port}`;
    const timeline = JSON.parse(fs.readFileSync(path.join(DIST, 'timeline.json'), 'utf8'));
    const browser = await chromium.launch();
    const failures = [];

    {
        for (const lang of LANGS) {
            const profile = 'cv';
            const context = await browser.newContext();
            await context.addInitScript((l) => {
                localStorage.setItem('lang', l);
            }, lang);
            const page = await context.newPage();
            const pageErrors = [];
            page.on('pageerror', (e) => pageErrors.push(e.message));
            await page.goto(`${base}/index.html`);
            await page.waitForFunction(() => window.Alpine && Alpine.$data(document.body).isReady === true, null, { timeout: 15000 })
                .catch(() => failures.push(`${profile}/${lang}: a página não terminou de carregar`));
            await page.emulateMedia({ media: 'print' });
            const raw = await page.evaluate(() => document.querySelector('article.cv').innerText);
            if (process.env.ATS_TEXT_DIR) {
                fs.mkdirSync(process.env.ATS_TEXT_DIR, { recursive: true });
                fs.writeFileSync(path.join(process.env.ATS_TEXT_DIR, `${profile}-${lang}.txt`), raw);
            }
            // Títulos e rótulos saem em caixa alta pelo CSS: a comparação ignora maiúsculas.
            const norm = (value) => value.replace(/\s+/g, ' ').toLowerCase();
            const text = norm(raw);
            const missing = expectedTexts(lang, timeline)
                .filter(([, value]) => value && !text.includes(norm(value)))
                .map(([label]) => label);
            for (const label of missing) failures.push(`${profile}/${lang}: não visível como texto: ${label}`);
            const dates = text.match(/\b\d{4}-\d{2}\b/g);
            if (dates) failures.push(`${profile}/${lang}: datas fora do formato do CV (MM/AAAA): ${[...new Set(dates)].join(', ')}`);
            for (const e of pageErrors) failures.push(`${profile}/${lang}: erro na página: ${e}`);
            console.log(`${profile}/${lang}: ${missing.length ? missing.length + ' item(ns) ausente(s)' : 'ok'}`);
            await context.close();
        }
    }

    await browser.close();
    server.close();
    if (failures.length) {
        console.error(failures.map((f) => `ERRO: ${f}`).join('\n'));
        process.exit(1);
    }
    console.log('ATS: todo o conteúdo esperado está visível como texto.');
})();
