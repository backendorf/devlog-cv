#!/usr/bin/env node
/*
 * Gera o PDF do CV (index.html de dist/) como o botão "Baixar PDF" faria, com a adaptação por vaga
 * de scripts/ats_tailor.py injetada em window.__ATS_TAILOR__. Usado por ats-vaga.yml.
 *
 * Uso:  node scripts/ats_pdf.js <tailor.json> <saida.pdf> [pasta-de-publicacao]   (padrão: dist)
 * Grava também <saida>.txt com o texto visível (para scripts/ats_review.py).
 */
const http = require('http');
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright');

const [tailorPath, outPath, distArg] = process.argv.slice(2);
if (!tailorPath || !outPath) {
    console.error('Uso: node scripts/ats_pdf.js <tailor.json> <saida.pdf> [dist]');
    process.exit(2);
}
const DIST = path.resolve(distArg || 'dist');
const tailor = JSON.parse(fs.readFileSync(tailorPath, 'utf8'));
const TYPES = { '.html': 'text/html', '.json': 'application/json', '.css': 'text/css', '.js': 'text/javascript', '.png': 'image/png', '.jpg': 'image/jpeg', '.webp': 'image/webp' };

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

(async () => {
    const server = await serve(DIST);
    const base = `http://127.0.0.1:${server.address().port}`;
    const browser = await chromium.launch();
    const context = await browser.newContext();
    await context.addInitScript((t) => {
        localStorage.setItem('lang', t.lang);
        window.__ATS_TAILOR__ = t;
    }, tailor);
    const page = await context.newPage();
    await page.goto(`${base}/index.html`);
    await page.waitForFunction(() => window.Alpine && Alpine.$data(document.body).isReady === true, null, { timeout: 20000 });
    await page.waitForLoadState('networkidle');
    await page.emulateMedia({ media: 'print' });
    fs.mkdirSync(path.dirname(path.resolve(outPath)), { recursive: true });
    await page.pdf({ path: outPath, format: 'A4', printBackground: false, preferCSSPageSize: true });
    const text = await page.evaluate(() => document.querySelector('article.cv').innerText);
    fs.writeFileSync(outPath.replace(/\.pdf$/i, '') + '.txt', text);
    await browser.close();
    server.close();
    console.log(`PDF: ${outPath}`);
})().catch((e) => { console.error(e); process.exit(1); });
