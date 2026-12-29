#!/usr/bin/env node
/* Bake the default view of every page with the page's own renderer (assets/mu.js), so the content
   is in the HTML source and matches what the browser draws.

     node build/bake.mjs                 m/ and p/ pages (and index.html with --index)
     node build/bake.mjs --index         also the homepage (the GitHub Action does this; the PC
                                         refresh does not, because it never commits index.html)
     node build/bake.mjs --only SLUG...  limit to these page slugs
     node build/bake.mjs --check         write nothing, exit 1 when a page would change
     node build/bake.mjs --shells        rewrite m/template.html, p/template.html and the homepage
                                         shell around its baked content, stamping ?v=<hash of the
                                         assets> so a changed stylesheet or script is fetched fresh

   Each baked container is a <div id="..." data-prerendered="1"> ... </div><!--/id--> pair, so a
   re-bake replaces exactly that block. Deterministic: no clock, no locale (mu.js formats numbers
   itself), links baked for /matchups/ (the canonical host); on any other host the page's script
   re-renders on interaction with its own ROOT. Called by build/prerender_matchup_tables.py. */
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const args = process.argv.slice(2);
const has = f => args.includes(f);
const only = has('--only') ? new Set(args.slice(args.indexOf('--only') + 1).filter(a => !a.startsWith('--'))) : null;
const read = p => fs.readFileSync(path.join(REPO, p), 'utf8').replace(/\r\n/g, '\n');   // a CRLF checkout bakes like LF; pages are written LF
const json = p => JSON.parse(read(p));

// mu.js in a sandbox with no document: only its pure renderers are defined
const ctx = { console };
ctx.globalThis = ctx;
vm.createContext(ctx);
vm.runInContext(read('assets/mu.js'), ctx, { filename: 'assets/mu.js' });
const MU = ctx.MU;
const env = MU.env;
env.root = '/matchups/';
env.heads = json('data/headshots/face-fill.json');
env.base = json('data/x/base.json');
env.pages = new Set(env.base.m || []);
env.ytd = env.base.ytdLabel;
env.seasons = env.base.seasons || [];
const index = json('data/player_index.json');
env.index = new Set(index.map(p => p.slug));

export const ASSET_V = crypto.createHash('sha256').update(read('assets/mu.js')).update(read('assets/mu.css')).digest('hex').slice(0, 10);

function put(html, id, inner, attrs) {
  const re = new RegExp('<(div|span) id="' + id + '"([^>]*)>[\\s\\S]*?</(div|span)><!--/' + id + '-->');
  const m = re.exec(html);
  if (!m) throw new Error('no #' + id + ' block');
  // keep the container's own attributes (class, aria-*), replace only the bake markers
  const own = (m[2] || '').replace(/\s+data-(prerendered|off)="[^"]*"/g, '');
  const a = own + Object.entries(Object.assign({ 'data-prerendered': '1' }, attrs || {})).map(([k, v]) => ' ' + k + '="' + MU.fmt.esc(v) + '"').join('');
  return html.replace(re, () => '<' + m[1] + ' id="' + id + '"' + a + '>' + inner + '</' + m[1] + '><!--/' + id + '-->');
}

function bakeM(html, slug) {
  const m = json('data/m/' + slug + '.json');
  const model = MU.toModel(m);
  env.ytd = env.base.ytdLabel; env.seasons = env.base.seasons;
  const st = { off: model.dirs[0].off.slug, win: 'all', ph: 'all' };
  const [main] = model.dirs;
  html = put(html, 'hdrMeasure', MU.measureHtml(model.A, model.B));
  html = put(html, 'picker', MU.pickerHtml({ off: main.off, def: main.def }));
  return put(html, 'content', MU.renderPair(model, st), { 'data-off': st.off });
}

const MIN_LINE = /\n {2}minPoss: (\d+), {7}\/\/ hide tiny-sample opponents by default; toggle in filter bar\n/;
function bakeP(html, slug) {
  const p = json('data/p/' + slug + '.json');
  const mm = MIN_LINE.exec(html);
  if (!mm) throw new Error('no minPoss line');
  const st = { view: 'off', win: 'all', ph: 'all', browse: 'all', min: +mm[1], q: '', sort: 'poss', desc: true };
  const h = MU.playerHead(p);
  html = put(html, 'title', '<h1>' + h.title + '</h1>');
  html = put(html, 'subtitle', h.sub);
  html = put(html, 'picker', MU.pickerHtml({ off: { id: String(p.playerId), slug: p.slug, name: p.name } }));
  return put(html, 'oppContainer', MU.oppList(p, st));
}

function bakeIndex(html) {
  const H = json('data/x/home.json');
  html = put(html, 'homeMain', MU.renderHome(H));
  return put(html, 'chips', MU.chipsHtml(H));
}

/* ---------- shells ---------- */
const LEGEND_CSS = fs.readFileSync(path.join(REPO, 'build', 'apply_ui_tweaks.py'), 'utf8').match(/LEGEND_CSS = """([\s\S]*?)"""/)[1];
const FONTS = '<link href="https://hoopsmatic.com/fonts/css2?family=DM+Sans:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600&display=swap" rel="stylesheet">\n';
const STYLE = '<style>\n' + LEGEND_CSS + '</style>\n';
// assets/ resolves under hoopsmatic.com's injected <base href="/matchups/"> (and on the homepage
// everywhere); a page without a <base> (the github.io mirror) adds the right path itself.
const loadCss = root => '<link rel="stylesheet" href="assets/mu.css?v=' + ASSET_V + '">\n<script>\nconst ROOT = ' + root + ';\n' +
  'if (!document.querySelector("base") && ROOT + "assets/mu.css" !== new URL("assets/mu.css", location.href).pathname) {\n' +
  '  const l = document.createElement("link"); l.rel = "stylesheet"; l.href = ROOT + "assets/mu.css?v=' + ASSET_V + '"; document.head.appendChild(l);\n}\n</script>\n';
const loadJs = boot => '<script>\n(function () {\n  var s = document.createElement("script");\n  s.src = ROOT + "assets/mu.js?v=' + ASSET_V + '";\n  s.onload = function () { ' + boot + ' };\n  document.body.appendChild(s);\n})();\n</script>\n';
const SCALE = '    <span class="scale"><span>scored less</span><span class="bar"></span><span>scored more</span></span>\n';
const legend = body => '  <div class="heat-legend" data-legend="heat">\n' + SCALE + '    ' + body + '\n  </div>\n';
const PAGE_ROOT = 'location.pathname.replace(/\\/(m|p)\\/[^/]*$/, "/")';

function mShell() {
  return '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="UTF-8">\n<meta name="viewport" content="width=device-width, initial-scale=1.0">\n' +
    '<title>NBA Head-to-Head Matchup | HoopsMatic</title>\n' +
    '<meta name="description" content="NBA head-to-head matchup stats: career H2H possessions, points, FG% between two players since 2017-18.">\n' +
    '<meta property="og:type" content="article">\n' + FONTS + STYLE + loadCss(PAGE_ROOT) + '</head>\n<body>\n<div class="container">\n' +
    '  <div class="mu-hdr">\n  <div class="matchup-hdr" id="hdr">\n    <div id="hdrMeasure"></div><!--/hdrMeasure-->\n  </div>\n  </div>\n' +
    '  <div id="picker"></div><!--/picker-->\n' +
    '  <div id="content"><p class="empty">Loading…</p></div><!--/content-->\n' +
    legend('Gap vs. his usual scoring rate: blue, the scorer scored less per 100 matchup possessions with this defender on him than against everyone else (good for the defense); orange, more (good for the offense). Grey or pale, the gap is within what chance produces at that sample. Under 100 possessions: Limited sample, no gap.') +
    '</div>\n<script>\nconst MU_CONF = { kind: "m" };\nfunction setTitle(state) { document.title = `${state.data.playerA.name} vs ${state.data.playerB.name} — NBA Head-to-Head Stats | HoopsMatic`; }\n</script>\n' +
    loadJs('MU.boot({ kind: "m", root: ROOT, slug: location.pathname.replace(/^.*\\//, "").replace(/\\.html$/, ""), defaultOff: document.getElementById("content").getAttribute("data-off") || "" });') +
    '</body>\n</html>\n';
}

function pShell() {
  const btn = (k, v, l, on) => '<button type="button" data-' + k + '="' + v + '" aria-pressed="' + (on ? 'true' : 'false') + '">' + l + '</button>';
  return '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="UTF-8">\n<meta name="viewport" content="width=device-width, initial-scale=1.0">\n' +
    '<title>NBA Matchup Database | HoopsMatic</title>\n' +
    '<meta name="description" content="NBA player matchup stats: career H2H possessions, points, FG% on every defender they\'ve faced since 2017-18.">\n' +
    '<meta property="og:type" content="profile">\n' + FONTS + STYLE + loadCss(PAGE_ROOT) + '</head>\n<body>\n<div class="container">\n' +
    '  <div class="mu-hdr">\n    <div id="title"><h1>Loading…</h1></div><!--/title-->\n    <p class="measure"><span id="subtitle"></span><!--/subtitle--></p>\n' +
    '    <p class="measure"><b>Tracked matchups</b> count the possessions where one player was the primary defender on the other, from NBA tracking, 2017-18 on. For every game against a player, open <a href="https://hoopsmatic.com/head-to-head/">Full game head to head</a>.</p>\n  </div>\n' +
    '  <div id="picker"></div><!--/picker-->\n' +
    '  <div id="playerControls" class="controls">\n' +
    '    <div class="toggle" role="group" aria-label="View">' + btn('view', 'off', 'On offense', true) + btn('view', 'def', 'On defense', false) + '</div>\n' +
    '    <div class="toggle" role="group" aria-label="Browse"><span class="tl">Browse</span>' + btn('browse', 'all', 'Full table', true) + btn('browse', 'freq', 'Most frequent assignments', false) +
    btn('browse', 'drop', 'Biggest scoring drops against a defender', false) + btn('browse', 'jump', 'Biggest scoring jumps against a defender', false) + '</div>\n' +
    '    <div class="toggle" role="group" aria-label="Seasons"><span class="tl">Seasons</span>' + btn('win', 'all', 'All seasons', true) + btn('win', 'ytd', 'This season', false) + btn('win', 'last3', 'Last 3', false) + btn('win', 'last5', 'Last 5', false) + '</div>\n' +
    '    <div class="toggle" role="group" aria-label="Phase"><span class="tl">Phase</span>' + btn('ph', 'all', 'All games', true) + btn('ph', 'RS', 'Regular season', false) + btn('ph', 'PO', 'Playoffs', false) + '</div>\n' +
    '    <div class="toggle" role="group" aria-label="Minimum sample"><span class="tl">Minimum matchup possessions</span>' +
    '<button class="pill" data-minposs="0">All</button><button class="pill" data-minposs="20">20+</button><button class="pill on" data-minposs="50">50+</button><button class="pill" data-minposs="100">100+</button><button class="pill" data-minposs="200">200+</button></div>\n' +
    '    <div class="ol-search"><label class="tl" for="oppSearch" style="display:block;font-size:.7rem;font-weight:700;color:var(--text-secondary);margin-bottom:.25rem">Find an opponent</label><input class="pk-in" id="oppSearch" type="search" placeholder="Opponent name" autocomplete="off" spellcheck="false"></div>\n' +
    '  </div>\n' +
    '  <div id="oppContainer"><p class="empty">Loading…</p></div><!--/oppContainer-->\n' +
    legend('Gap vs. usual: the scorer\'s points per 100 matchup possessions against this opponent minus his rate against every other defender over the same span. Blue, he scored less (good for the defense); orange, more (good for the offense). Pale or grey, within what chance produces at that sample. Under 100 possessions: Limited sample, no gap.') +
    '</div>\n<script>\nconst MU_CONF = {\n  kind: "p",\n  minPoss: 50,       // hide tiny-sample opponents by default; toggle in filter bar\n};\nfunction setTitle(state) { document.title = `${state.data.name} — NBA Matchup Stats | HoopsMatic`; }\n</script>\n' +
    loadJs('MU.boot({ kind: "p", root: ROOT, slug: location.pathname.replace(/^.*\\//, "").replace(/\\.html$/, ""), minPoss: MU_CONF.minPoss });') +
    '</body>\n</html>\n';
}

function indexShell(old) {
  // keep the homepage's head (title, canonical, OG, JSON-LD) exactly; replace what follows
  const head = old.slice(0, old.indexOf('<link href="https://hoopsmatic.com/fonts/css2'));
  const keepUpdated = old.match(/<script>\nconst PLAYER_INDEX_URL[\s\S]*?\n\/\/ "Updated <Mon D, YYYY>"[\s\S]*?\}\)\.catch\(\(\) => \{\}\);\n/) || old.match(/<script>\n\/\/ "Updated[\s\S]*?\}\)\.catch\(\(\) => \{\}\);\n/);
  const upd = '<script>\n// "Updated <Mon D, YYYY>": the newest game in the data (meta.json\'s\n// latest_game_date, written by build/fetch_matchup_data.py on each refresh).\n' +
    'const META_URL = "data/meta.json";\nfetch(ROOT + META_URL).then(r => r.ok ? r.json() : null).then(m => {\n  const d = m && /^\\d{4}-\\d{2}-\\d{2}$/.test(m.latest_game_date || "") ? new Date(m.latest_game_date + "T12:00:00Z") : null;\n  if (!d) return;\n' +
    '  const el = document.getElementById("updatedLine");\n  el.textContent = "Updated " + d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });\n  el.hidden = false;\n  // Finished games whose numbers are not in yet: one plain line, gone once they are.\n  const wait = (m.waiting || []).filter(g => /^\\d{4}-\\d{2}-\\d{2}$/.test(g.date || "")).map(g => g.date).sort();\n  if (!wait.length) return;\n  const day = s => new Date(s + "T12:00:00Z").toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });\n  const today = new Date().toLocaleDateString("en-CA", { timeZone: "America/New_York" });\n  const last = new Date(Date.parse(today + "T12:00:00Z") - 864e5).toISOString().slice(0, 10);\n  const first = wait[0], end = wait[wait.length - 1], n = wait.length;\n  const who = first === last ? (m.latest_game_date >= last ? (n === 1 ? "One of last night\'s games is" : "Some of last night\'s games are") : "Last night\'s games are")\n    : n === 1 ? "One finished game (" + day(first) + ") is"\n    : n + " finished games (" + day(first) + (end === first ? "" : " to " + day(end)) + ") are";\n  const w = document.getElementById("waitingLine");\n  w.textContent = who + " added when " + (n === 1 ? "its" : "their") + " matchup data is ready.";\n  w.hidden = false;\n}).catch(() => {});\n</script>\n';
  void keepUpdated;
  return head + FONTS + STYLE + loadCss('location.pathname.replace(/[^/]*$/, "")') + '</head>\n<body>\n<div class="container">\n' +
    '  <header class="mu-hdr">\n    <h1>NBA Matchup Database</h1>\n    <div id="hdrMeasure"><p class="measure"><b>Tracked matchups</b>: who guarded whom, possession by possession, from NBA tracking since 2017-18. Pick a scorer and a defender. For every game two players played against each other, open <a href="https://hoopsmatic.com/head-to-head/">Full game head to head</a>.</p></div>\n' +
    '    <p class="updated" id="updatedLine" hidden></p>\n    <p class="updated" id="waitingLine" hidden></p>\n  </header>\n' +
    '  <div id="picker">' + MU.pickerHtml({ chips: '<div id="chips" class="chips"></div><!--/chips-->' }) + '</div>\n' +
    '  <div id="pairview" hidden></div>\n' +
    '  <div id="homeMain"><p class="empty">Loading…</p></div><!--/homeMain-->\n' +
    '  <section class="block" aria-labelledby="dirH"><h2 class="bh" id="dirH">Player directory</h2><div class="box pad"><label for="dirSearch" style="display:block;font-size:.78rem;font-weight:700;margin-bottom:.25rem">Find a player</label>' +
    '<input class="pk-in" id="dirSearch" placeholder="Any player with tracked matchups" autocomplete="off" spellcheck="false"><ul class="sugg" id="dirSugg" role="listbox" aria-label="Players"></ul>' +
    '<p class="note">Each player page lists every defender he has faced on offense and every scorer he has guarded.</p></div></section>\n' +
    legend('Gap vs. usual: a scorer\'s points per 100 matchup possessions against one defender minus his rate against every other defender over the same span. Blue, he scored less (good for the defense); orange, more (good for the offense).') +
    '</div>\n' + upd + loadJs('MU.boot({ kind: "home", root: ROOT });') + '</body>\n</html>\n';
}

/* ---------- run ---------- */
let changed = 0, same = 0;
const errors = [];
const write = (rel, html) => {
  const old = read(rel);
  if (old === html) { same++; return; }
  changed++;
  if (!has('--check')) fs.writeFileSync(path.join(REPO, rel), html);
};

if (has('--shells')) {
  write('m/template.html', mShell());
  write('p/template.html', pShell());
  const idx = read('index.html');
  write('index.html', indexShell(idx));
  console.log('shells: v=' + ASSET_V + ', changed ' + changed);
  process.exit(0);
}

for (const kind of ['m', 'p']) {
  for (const f of fs.readdirSync(path.join(REPO, kind)).filter(f => f.endsWith('.html') && f !== 'template.html').sort()) {
    const slug = f.slice(0, -5);
    if (only && !only.has(slug)) continue;
    const rel = kind + '/' + f;
    try {
      const html = read(rel);
      write(rel, kind === 'm' ? bakeM(html, slug) : bakeP(html, slug));
    } catch (e) { errors.push(rel + ': ' + e.message); }
  }
}
if (has('--index') && !only) {
  try { write('index.html', bakeIndex(read('index.html'))); } catch (e) { errors.push('index.html: ' + e.message); }
}
console.log((has('--check') ? 'would change: ' : 'baked: ') + changed + ', unchanged: ' + same + ', errors: ' + errors.length);
for (const e of errors.slice(0, 20)) console.error('  ! ' + e);
process.exit(errors.length || (has('--check') && changed) ? 1 : 0);
