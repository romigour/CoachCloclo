// Captures du guide, prises sur une appli CoachCloclo déjà lancée (lecture seule).
// Usage : node --experimental-websocket docs/guide/shots.mjs [nom…]
//   COACH_URL (défaut http://127.0.0.1:8765), CHROME (chemin de chrome.exe / msedge.exe),
//   SHOTS_OUT (dossier de sortie, défaut docs/guide/img), SHOTS_FULL=1 (pleine page, pour repérer).
import { spawn } from 'node:child_process';
import { mkdtempSync, writeFileSync, mkdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const BASE = (process.env.COACH_URL || 'http://127.0.0.1:8765').replace(/\/+$/, '');
const OUT = process.env.SHOTS_OUT || join(dirname(fileURLToPath(import.meta.url)), 'img');
const CHROME = process.env.CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const FULL = process.env.SHOTS_FULL === '1';
const DESK = [1080, 675];
const PHONE = [390, 844];
// Départ de la génération suivie (lu dans PARCOURS_REQUEST) : l'écran Côtes l'affiche comme « Ton départ ».
const START = (() => {
  try { return JSON.stringify(JSON.parse(process.env.PARCOURS_REQUEST || '').start) ?? ''; } catch { return ''; }
})();

// hash : écran ; waitFor : sélecteur qui prouve le chargement ;
// scrollTo : élément amené en haut ; clip : capture limitée à l'élément (avec marge).
// click : texte exact d'un bouton à cliquer avant la capture (ouvre un formulaire, ne valide rien),
//   ou 'css=…' : premier élément qui répond au sélecteur.
// storage : clés posées dans sessionStorage avant d'ouvrir l'écran (la première est obligatoire) ;
// local : de même dans localStorage (facultatives).
// Un sélecteur peut être 'text=…' : premier élément dont le texte commence par …
export const SHOTS = [
  { name: 'week', hash: '#/week', waitFor: 'main h1' },
  { name: 'week-plan', hash: '#/week', waitFor: 'main h1', scrollTo: 'section[aria-label="Séance sélectionnée"]' },
  { name: 'goals', hash: '#/goal', waitFor: 'ul.goals' },
  { name: 'goals-close', hash: '#/goal', waitFor: 'ul.goals', clip: 'ul.goals' },
  { name: 'event', hash: '#/week', waitFor: 'main h1', click: 'Signaler un imprévu' },
  { name: 'race', hash: '#/race/6', waitFor: 'text=À retenir le matin' },
  { name: 'race-phases', hash: '#/race/6', waitFor: 'text=Pendant la course', scrollTo: 'text=Pendant la course' },
  // Parcours : reprend une génération déjà lancée dans l'appli (PARCOURS_JOB = son id, lu dans
  // sessionStorage['parcours.job'] de l'onglet qui l'a lancée). Les générations vivent en mémoire de l'appli.
  { name: 'parcours', hash: '#/parcours', waitFor: 'text=Télécharger le GPX',
    storage: { 'parcours.job': process.env.PARCOURS_JOB || '', 'parcours.request': process.env.PARCOURS_REQUEST || '' },
    local: { 'parcours.start': START } },
  // Côtes : même principe avec un relevé déjà lancé (CLIMBS_JOB = sessionStorage['parcours.climbs.job']) ;
  // la première côte de la liste est ouverte pour montrer sa fiche.
  { name: 'cotes', hash: '#/parcours/cotes', waitFor: 'button.climb', click: 'css=button.climb',
    storage: { 'parcours.climbs.job': process.env.CLIMBS_JOB || '', 'parcours.climbs.request': process.env.CLIMBS_REQUEST || '' },
    local: { 'parcours.start': START } },
  { name: 'stats-top', hash: '#/stats', waitFor: 'main h1' },
  { name: 'stats-run', hash: '#/stats/progress', waitFor: 'main h1' },
  { name: 'stats-records', hash: '#/stats/races', waitFor: 'main h1', viewport: [1600, 900],
    clip: ['section[aria-labelledby="races-title"]', 'section[aria-labelledby="rec-title"]'] },
  { name: 'stats-dark', hash: '#/stats', waitFor: 'main h1', scheme: 'dark' },
  // téléphone : barre fine en haut et onglets en bas, la page se lit sans défiler
  { name: 'm-week', hash: '#/week', waitFor: 'main h1', viewport: PHONE, mobile: true },
  { name: 'm-stats', hash: '#/stats', waitFor: 'main h1', viewport: PHONE, mobile: true },
];

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function cdp(port) {
  for (let i = 0; i < 50; i++) {
    try {
      const tabs = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
      const page = tabs.find((t) => t.type === 'page');
      if (page) {
        const ws = new WebSocket(page.webSocketDebuggerUrl);
        await new Promise((ok, ko) => { ws.onopen = ok; ws.onerror = ko; });
        let id = 0;
        const waiting = new Map();
        ws.onmessage = (m) => {
          const msg = JSON.parse(m.data);
          if (msg.method === 'Fetch.requestPaused') onPaused(msg.params);
          if (msg.id && waiting.has(msg.id)) {
            const { ok, ko } = waiting.get(msg.id);
            waiting.delete(msg.id);
            msg.error ? ko(new Error(msg.error.message)) : ok(msg.result);
          }
        };
        const send = (method, params = {}) => new Promise((ok, ko) => {
          waiting.set(++id, { ok, ko });
          ws.send(JSON.stringify({ id, method, params }));
        });
        // Lecture seule : toute requête d'écriture (POST, PUT, PATCH, DELETE), quelle que soit son URL,
        // reçoit une réponse vide sans quitter Chrome. Évite la synchro Garmin et l'analyse Claude
        // lancées à chaque chargement. Limite : un GET peut écrire côté appli (ex. la stratégie Jour J
        // est créée à sa première lecture) ; ne capturer que des écrans déjà calculés.
        const onPaused = (p) => {
          if (p.request.method === 'GET') return send('Fetch.continueRequest', { requestId: p.requestId });
          console.log(`  bloqué : ${p.request.method} ${p.request.url.replace(BASE, '')}`);
          return send('Fetch.fulfillRequest', { requestId: p.requestId, responseCode: 200,
            responseHeaders: [{ name: 'Content-Type', value: 'application/json' }], body: Buffer.from('{}').toString('base64') });
        };
        await send('Fetch.enable', { patterns: [{ urlPattern: '*' }] });
        return { send, close: () => ws.close() };
      }
    } catch { /* Chrome pas encore prêt */ }
    await sleep(200);
  }
  throw new Error('Chrome ne répond pas sur le port de débogage');
}

// Code exécuté dans la page : trouve un élément par sélecteur CSS ou par 'text=…'.
const FIND = `(sel) => {
  if (!sel.startsWith('text=')) return document.querySelector(sel);
  const t = sel.slice(5);
  let best = null;
  for (const el of document.querySelectorAll('main *')) {
    if ((el.innerText || '').trim().startsWith(t)) best = el;  // le dernier dans l'ordre du document gagne
  }
  if (!best) return null;
  // remonte jusqu'à la carte / section qui le contient
  return best.closest('section, article, .card, li') || best;
}`;

async function evalJs(send, expr) {
  const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.text);
  return r.result.value;
}

async function shoot(send, s) {
  const [w, h] = s.viewport || DESK;
  await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 2, mobile: !!s.mobile });
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: s.scheme || 'light' }] });
  await send('Page.navigate', { url: 'about:blank' });  // repart d'une page neuve (ni dialogue ni défilement)
  await sleep(200);
  if (s.storage) {
    if (!Object.values(s.storage)[0]) throw new Error(`${s.name} : storage incomplet (variable d'environnement manquante)`);
    await send('Page.navigate', { url: BASE + '/' });
    await sleep(500);
    await evalJs(send, `(() => { const kv = ${JSON.stringify(s.storage)}, lv = ${JSON.stringify(s.local || {})};
      for (const k in kv) if (kv[k]) sessionStorage.setItem(k, kv[k]);
      for (const k in lv) if (lv[k]) localStorage.setItem(k, lv[k]); })()`);
  }
  await send('Page.navigate', { url: BASE + '/' + s.hash });
  const found = await evalJs(send, `(async () => { const f = ${FIND};
    for (let i = 0; i < 150; i++) { if (f(${JSON.stringify(s.waitFor)})) return true; await new Promise(r => setTimeout(r, 100)); }
    return false; })()`);
  if (!found) throw new Error(`${s.name} : ${s.waitFor} introuvable`);
  // attend la fin des bandeaux « Synchronisation… » / « Analyse… » et des chargements
  await evalJs(send, `(async () => { for (let i = 0; i < 300; i++) {
    if (!document.querySelector('.busy') && !/Synchronisation…|Chargement/.test(document.body.innerText)) return;
    await new Promise(r => setTimeout(r, 100)); } })()`);
  await sleep(1500);  // graphiques et requêtes secondaires
  if (s.click) {
    const ok = await evalJs(send, `(() => { const c = ${JSON.stringify(s.click)};
      const b = c.startsWith('css=') ? document.querySelector(c.slice(4))
        : [...document.querySelectorAll('button')].find(b => b.innerText.trim() === c);
      if (b) b.click(); return !!b; })()`);
    if (!ok) throw new Error(`${s.name} : bouton ${s.click} introuvable`);
    await sleep(800);
  }
  // clip peut être une liste de sélecteurs : la capture couvre alors leur rectangle englobant.
  const target = s.clip || s.scrollTo;
  let clip;
  if (target) {
    const sels = [target].flat();
    const rect = await evalJs(send, `(() => { const f = ${FIND};
      const els = ${JSON.stringify(sels)}.map(f); if (els.some(e => !e)) return null;
      els[0].scrollIntoView({ block: 'start' }); window.scrollBy(0, -16);
      const rs = els.map(e => e.getBoundingClientRect());
      const x = Math.min(...rs.map(r => r.left)), y = Math.min(...rs.map(r => r.top));
      const right = Math.max(...rs.map(r => r.right)), bottom = Math.max(...rs.map(r => r.bottom));
      return { x, y: y + window.scrollY, width: right - x, height: bottom - y }; })()`);
    if (!rect) throw new Error(`${s.name} : ${target} introuvable`);
    await sleep(500);
    if (s.clip) {
      const m = 12;
      clip = { x: Math.max(0, rect.x - m), y: Math.max(0, rect.y - m), width: rect.width + 2 * m, height: rect.height + 2 * m, scale: 1 };
    }
  }
  const params = { format: 'jpeg', quality: Number(process.env.SHOTS_QUALITY || 80) };
  if (clip) { params.clip = clip; params.captureBeyondViewport = true; }
  if (FULL && !clip) params.captureBeyondViewport = true;
  if (FULL && !clip) {
    const height = await evalJs(send, 'document.documentElement.scrollHeight');
    await send('Emulation.setDeviceMetricsOverride', { width: w, height, deviceScaleFactor: 1, mobile: !!s.mobile });
    await evalJs(send, 'window.scrollTo(0, 0)');
    await sleep(500);
  }
  const { data } = await send('Page.captureScreenshot', params);
  const file = join(OUT, `${s.name}.jpg`);
  writeFileSync(file, Buffer.from(data, 'base64'));
  console.log(`${s.name} -> ${file} (${Math.round(Buffer.from(data, 'base64').length / 1024)} Ko)`);
}

const wanted = process.argv.slice(2);
const list = wanted.length ? SHOTS.filter((s) => wanted.includes(s.name)) : SHOTS;
mkdirSync(OUT, { recursive: true });
const profile = mkdtempSync(join(tmpdir(), 'coach-shots-'));
const port = 9333;
const chrome = spawn(CHROME, ['--headless=new', `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`,
  '--hide-scrollbars', '--no-first-run', 'about:blank'], { stdio: 'ignore' });
let failed = 0;
try {
  const { send, close } = await cdp(port);
  await send('Page.enable');
  await send('Runtime.enable');
  for (const s of list) {
    try { await shoot(send, s); } catch (e) { failed++; console.error(`ÉCHEC ${e.message}`); }
  }
  close();
} finally {
  chrome.kill();
  await sleep(500);
  try { rmSync(profile, { recursive: true, force: true }); } catch { /* profil verrouillé */ }
}
process.exit(failed ? 1 : 0);
