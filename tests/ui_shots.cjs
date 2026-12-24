// Real headless Chromium: signs in to a running Ship and screenshots every page, collecting console errors.
//   NODE_PATH=<folder with @sparticuz/chromium and puppeteer-core> node tests/ui_shots.cjs http://127.0.0.1:8800 email password outdir
const chromium0 = require('@sparticuz/chromium'); const chromium = chromium0.default || chromium0; const puppeteer = require('puppeteer-core'); const fs = require('fs');
const [base, email, pw, out = '/tmp/rdshots', theme = 'light', W = '1440', H = '900'] = process.argv.slice(2);
fs.mkdirSync(out, { recursive: true });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
(async () => {
  const b = await puppeteer.launch({ executablePath: await chromium.executablePath(), headless: true, args: chromium.args });
  const p = await b.newPage(); await p.setViewport({ width: +W, height: +H, deviceScaleFactor: 1 });
  const errs = []; p.on('pageerror', (e) => errs.push('pageerror ' + e.message)); p.on('console', (m) => { if (m.type() === 'error') errs.push('console ' + m.text()); });
  await p.evaluateOnNewDocument((t) => localStorage.setItem('rd-theme', t), theme);
  await p.goto(base + '/', { waitUntil: 'networkidle0' });
  await p.screenshot({ path: `${out}/00-signin-${theme}.png` });
  await p.type('input[name=email]', email); await p.type('input[name=password]', pw);
  await Promise.all([p.click('button.primary'), sleep(1500)]);
  const pages = (process.env.PAGES || '#/,#/apps,#/new,#/catalog,#/servers,#/security,#/activity,#/settings,#/account,#/apps/1/deploys,#/apps/1/env,#/apps/1/settings,#/apps/3/deploys,#/apps/2/settings').split(',');
  let i = 1;
  for (const h of pages) {
    await p.evaluate((x) => { location.hash = x; }, h); await sleep(h.includes('deploys') ? 2500 : 1300);
    const name = String(i++).padStart(2, '0') + '-' + h.replace(/[#/]+/g, '-').replace(/^-|-$/g, '') + `-${theme}.png`;
    await p.screenshot({ path: `${out}/${name}`, fullPage: true });
  }
  console.log(JSON.stringify({ shots: i - 1, errors: errs }));
  await b.close();
})().catch((e) => { console.error(e); process.exit(1); });
