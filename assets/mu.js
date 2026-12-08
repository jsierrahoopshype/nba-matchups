/* HoopsMatic Matchup Database: one renderer for the homepage, the pair pages (m/) and the player
   pages (p/). The same functions run in the browser and, through build/bake.mjs, at build time,
   so a baked page and the live page are the same markup.

   Data (all from this site): data/m/<a>-vs-<b>.json, data/p/<slug>.json, data/player_index.json,
   data/meta.json, data/x/base.json and data/x/home.json (build/build_derived.py),
   data/headshots/face-fill.json.

   Comparisons. "His usual rate" is the scorer's tracked points per 100 matchup possessions against
   every other defender over the same span: (his total - this pair) / (his poss - this pair's poss),
   counts first, rate last. The span is one of: all games, regular season, playoffs (2017-18 on), this
   season, last 3, last 5 seasons. The source splits phases only per listed opponent (10+ career
   possessions), so the regular-season and playoff baselines are sums over listed opponents. Below
   MIN possessions no gap is shown ("Limited sample"). */
(function (G) {
  'use strict';
  const MU = (G.MU = G.MU || {});
  const SL = ['all', 'RS', 'PO', 'ytd', 'last3', 'last5'];
  const MIN = 100, SHRINK = 600, LISTED = 9.95;
  const HS = 'https://hoopsmatic.com/img/nba-headshots/players/headshots/';
  const H2H = 'https://hoopsmatic.com/head-to-head/';
  const SITE = 'https://hoopsmatic.com/matchups/';
  const POS = { G: 'Guard', F: 'Forward', C: 'Center' };
  const env = { root: '/matchups/', heads: null, pages: null, base: null, ytd: '', seasons: [] };
  MU.env = env;

  /* ---------- formatting (no locale APIs: the baked page must not depend on the machine) ---------- */
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const grp = s => s.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  const int = n => grp(String(Math.round(n || 0)));
  const f1 = x => (x == null || !isFinite(x) ? '—' : (Math.round(x * 10) / 10).toFixed(1).replace(/^-0\.0$/, '0.0'));
  const poss = x => { const s = (Math.round((x || 0) * 10) / 10).toFixed(1); const [a, b] = s.split('.'); return grp(a) + '.' + b; };
  const rate = x => (x && x.poss > 0 ? 100 * (x.pts || 0) / x.poss : null);
  const pct = (m, a) => (a > 0 ? f1(100 * m / a) + '%' : '<span class="dash">—</span>');
  const sgn = g => (g > 0 ? '+' : g < 0 ? '−' : '') + f1(Math.abs(g));
  const hash = s => { let h = 7; for (const c of String(s)) h = (h * 31 + c.charCodeAt(0)) >>> 0; return h; };
  const pick = (arr, key) => arr[hash(key) % arr.length];
  const lastName = n => { const w = String(n || '').replace(/\s+(Jr\.?|Sr\.?|II|III|IV)$/, '').split(' '); return w[w.length - 1]; };
  MU.fmt = { esc, int, f1, poss, rate, sgn };

  /* ---------- spans ---------- */
  const seasonsFrom = n => env.seasons[Math.min(n, env.seasons.length) - 1] || '';
  function spanLabel(s) {
    if (s === 'all') return 'in all games since 2017-18';
    if (s === 'RS') return 'in regular-season games since 2017-18';
    if (s === 'PO') return 'in playoff games since 2017-18';
    if (s === 'ytd') return 'in ' + env.ytd;
    if (s === 'last3') return 'since ' + seasonsFrom(3);
    if (s === 'last5') return 'since ' + seasonsFrom(5);
    return s;
  }
  const spanOf = st => (st.win !== 'all' ? st.win : st.ph);
  MU.spanLabel = spanLabel;

  /* ---------- people, pictures, links ---------- */
  function face(p, size) {
    const f = env.heads && p && p.id != null ? env.heads[String(p.id)] : null;
    if (!f) return '';
    const dir = size > 48 ? 'face-fill-320/' : 'face-fill/';
    return '<span class="ph" style="--s:' + size + 'px"><img src="' + HS + dir + esc(f) + '" alt="" loading="lazy" width="' + size + '" height="' + size + '"></span>';
  }
  const hasPage = p => !!(env.index ? env.index.has(p.slug) : p.slug);
  const plink = p => (p.slug && hasPage(p) ? '<a href="' + env.root + 'p/' + esc(p.slug) + '.html">' + esc(p.name) + '</a>' : esc(p.name));
  const stemOf = (a, b) => [a, b].sort().join('-vs-');
  function pairHref(off, def, st) {
    const q = [];
    const stem = stemOf(off.slug, def.slug);
    const page = env.pages ? env.pages.has(stem) : false;
    if (!page) q.push('off=' + encodeURIComponent(off.slug), 'def=' + encodeURIComponent(def.slug));
    else q.push('off=' + encodeURIComponent(off.slug));
    if (st && st.win && st.win !== 'all') q.push('season=' + st.win);
    if (st && st.ph && st.ph !== 'all' && (!st.win || st.win === 'all')) q.push('phase=' + st.ph);
    return (page ? env.root + 'm/' + stem + '.html' : env.root) + '?' + q.join('&');
  }
  const h2hHref = (a, b) => H2H + '?a=' + encodeURIComponent(a.id) + '&b=' + encodeURIComponent(b.id);
  MU.pairHref = pairHref;

  /* ---------- the numbers behind every comparison ---------- */
  const ZERO = { games: 0, poss: 0, pts: 0, fgm: 0, fga: 0, fg3m: 0, fg3a: 0, ftm: 0, fta: 0, ast: 0, tov: 0 };
  function add(a, b) { const o = {}; for (const k in ZERO) o[k] = ((a && a[k]) || 0) + ((b && b[k]) || 0); return o; }
  function rowSlice(r, s) {
    if (!r) return null;
    if (s === 'all') return r.career || null;
    if (s === 'RS' || s === 'PO') return (r.byPhase || {})[s] || null;
    return (r.byWindow || {})[s] || null;
  }
  // a direction (scorer, defender) from a pair file side, or from the scorer's opponent row
  function dirFromSide(off, def, side, seasons) {
    if (!side || !side.career || !(side.career.poss > 0)) return { off, def, s: {}, bySeason: null, cp: 0 };
    const s = { all: side.career, RS: (side.byPhase || {}).RS || null, PO: (side.byPhase || {}).PO || null };
    const bs = side.bySeason || {};
    for (const [w, n] of [['ytd', 1], ['last3', 3], ['last5', 5]]) {
      let t = null;
      for (const se of seasons.slice(0, n)) if (bs[se]) t = add(t, bs[se]);
      s[w] = t;
    }
    return { off, def, s, bySeason: bs, cp: side.career.poss };
  }
  function dirFromRow(off, def, row) {
    if (!row) return { off, def, s: {}, bySeason: null, cp: 0 };
    const s = {};
    for (const k of SL) s[k] = rowSlice(row, k);
    return { off, def, s, bySeason: null, cp: (row.career || {}).poss || 0 };
  }
  // the scorer's usual rate vs every other defender in span s: {poss, pts} or null
  function usual(scorerId, x, s, pairCareerPoss) {
    const b = env.base && env.base.off[String(scorerId)];
    if (!b) return null;
    let [bp, bpts] = b[SL.indexOf(s)] || [0, 0];
    if (x && (!(s === 'RS' || s === 'PO') || pairCareerPoss >= LISTED)) { bp -= x.poss || 0; bpts -= x.pts || 0; }
    return bp > 0.05 ? { poss: bp, pts: bpts } : null;
  }
  function compare(scorerId, x, s, cp) {
    const n = x ? x.poss || 0 : 0;
    const b = usual(scorerId, x, s, cp);
    const r = rate(x), br = rate(b);
    const g = r != null && br != null ? r - br : null;
    const z = g != null && n > 0 ? g / (100 / Math.sqrt(n)) : null;
    return { n, r, br, b, g, z, ok: g != null && n >= MIN, score: g != null ? g * n / (n + SHRINK) : null };
  }
  MU.compare = compare;

  function gapChip(c) {
    if (!c || c.g == null) return '<span class="dash">—</span>';
    if (!c.ok) return '<span class="limited" title="Under ' + MIN + ' matchup possessions">Limited</span>';
    const a = Math.min(1, Math.abs(c.z) / 2.5), cls = Math.abs(c.z) < 1 ? 'zz' : c.g < 0 ? 'lo' : 'hi';
    const bg = cls === 'zz' ? '' : ' style="background:rgba(' + (cls === 'lo' ? '31,95,191' : '180,83,9') + ',' + (0.1 + 0.32 * a).toFixed(2) + ')"';
    return '<span class="gap ' + cls + '"' + bg + '>' + sgn(c.g) + '</span>';
  }
  const strength = z => (Math.abs(z) < 1 ? 'well inside what chance alone produces at this sample' :
    Math.abs(z) < 2 ? 'more than chance usually explains, but not by much' : 'large for a sample this size');

  /* ---------- the picker: offensive player and defender, one search for both ---------- */
  function pickerHtml(o) {
    o = o || {};
    const v = p => (p ? ' value="' + esc(p.name) + '" data-slug="' + esc(p.slug) + '"' : '');
    return '<form class="picker" data-picker="pair" autocomplete="off" role="search" aria-label="Pick a matchup">' +
      '<div class="pk-row"><div class="pk-field"><label for="pkOff">Offensive player</label>' +
      '<input class="pk-in" id="pkOff" name="off" placeholder="The scorer" spellcheck="false"' + v(o.off) + '>' +
      '<ul class="sugg" role="listbox" aria-label="Offensive player suggestions"></ul></div>' +
      '<div class="pk-field"><label for="pkDef">Defender</label>' +
      '<input class="pk-in" id="pkDef" name="def" placeholder="The player guarding him" spellcheck="false"' + v(o.def) + '>' +
      '<ul class="sugg" role="listbox" aria-label="Defender suggestions"></ul></div>' +
      '<div class="pk-acts"><button type="button" class="btn ghost" data-swap aria-label="Swap offensive player and defender">⇄ Swap</button>' +
      '<button type="submit" class="btn go">Show matchup</button></div></div>' +
      '<p class="pk-msg" aria-live="polite"></p>' + (o.chips || '') + '</form>';
  }
  MU.pickerHtml = pickerHtml;

  /* ---------- pair view ---------- */
  function measureHtml(A, B) {
    return '<p class="measure"><b>Tracked matchups</b> count the possessions where one player was the primary defender on the other, ' +
      'from NBA tracking, 2017-18 on. <b>Full game head to head</b> covers every game they played against each other.</p>' +
      '<nav class="views" aria-label="Views of this pair"><span aria-current="page">Tracked matchups</span>' +
      '<a href="' + h2hHref(A, B) + '">Full game head to head</a></nav>';
  }
  MU.measureHtml = measureHtml;

  function cells(x) {
    const c = (l, v, n) => '<div class="cell"><span class="l">' + l + '</span><span class="v">' + v + '</span>' + (n ? '<span class="n">' + n + '</span>' : '') + '</div>';
    return '<div class="cells">' +
      c('Matchup possessions', poss(x.poss), 'can be fractional') +
      c('Games with tracked assignment', int(x.games)) +
      c('Points', int(x.pts)) +
      c('Points per 100 matchup poss.', f1(rate(x)), 'on ' + poss(x.poss) + ' poss.') +
      c('FGM/FGA', int(x.fgm) + '/' + int(x.fga), pct(x.fgm, x.fga)) +
      c('FTM/FTA', int(x.ftm) + '/' + int(x.fta)) +
      c('Assists · Turnovers', int(x.ast) + ' · ' + int(x.tov)) +
      c('3PM/3PA', int(x.fg3m) + '/' + int(x.fg3a), pct(x.fg3m, x.fg3a)) + '</div>';
  }

  function usualHtml(d, x, s) {
    const S = d.off, D = d.def, c = compare(S.id, x, s, d.cp), k = S.slug + D.slug + s;
    let h = '<section class="usual" aria-labelledby="usualH"><h3 id="usualH">vs. his usual scoring rate</h3><div class="us-body">';
    if (c.br == null) return h + '<p class="us-read">No baseline for ' + esc(S.name) + ' in this span.</p></div></section>';
    h += '<div class="us-nums"><div><span class="k">With ' + esc(lastName(D.name)) + ' guarding</span><span class="x">' + f1(c.r) + '</span><span class="s">per 100 · ' + poss(c.n) + ' poss.</span></div>' +
      '<div><span class="k">Against every other defender</span><span class="x">' + f1(c.br) + '</span><span class="s">per 100 · ' + poss(c.b.poss) + ' poss.</span></div>' +
      '<div><span class="k">Gap</span><span class="x">' + (c.ok ? gapChip(c) : '<span class="limited">Limited sample</span>') + '</span><span class="s">points per 100</span></div></div>';
    if (!c.ok) {
      return h + '<p class="us-read">Only <b>' + poss(c.n) + '</b> matchup possessions ' + esc(spanLabel(s)) + '. Under ' + MIN +
        ', a scoring rate swings too much by chance to compare with his usual one, so no gap is shown.</p></div></section>';
    }
    const w = Math.min(50, Math.abs(c.g) / 40 * 50), cls = c.g < 0 ? 'lo' : 'hi';
    h += '<div class="us-bar" role="img" aria-label="Gap ' + sgn(c.g) + ' points per 100"><i class="' + cls + '" style="' + (c.g < 0 ? 'right:50%' : 'left:50%') + ';width:' + w.toFixed(1) + '%"></i></div>' +
      '<div class="us-scale"><span>scored less (defense side)</span><span>his usual</span><span>scored more (offense side)</span></div>';
    const r = '<b>' + f1(c.r) + '</b>', b = '<b>' + f1(c.br) + '</b>', gap = '<b>' + f1(Math.abs(c.g)) + '</b>', sp = esc(spanLabel(s));
    const sN = esc(S.name), dN = esc(D.name), sL = esc(lastName(S.name)), dL = esc(lastName(D.name));
    let t;
    if (Math.abs(c.z) < 1) {
      t = pick([
        sN + ' scored ' + r + ' points per 100 matchup possessions with ' + dN + ' on him ' + sp + ', close to the ' + b + ' he managed against everyone else.',
        'With ' + dN + ' guarding him, ' + sN + ' put up ' + r + ' per 100 matchup possessions ' + sp + '. Against every other defender it was ' + b + ', so this one looks like any other night.',
      ], k);
    } else if (c.g < 0) {
      t = pick([
        sN + ' scored ' + r + ' points per 100 matchup possessions with ' + dN + ' as his primary defender ' + sp + ', ' + gap + ' under the ' + b + ' he scored against everyone else.',
        'Against ' + dN + ', ' + sL + ' dropped to ' + r + ' per 100 matchup possessions ' + sp + '. Every other defender gave up ' + b + ' to him, a gap of ' + gap + '.',
        dL + ' kept ' + sN + ' to ' + r + ' per 100 matchup possessions ' + sp + '. ' + sL + '’s rate against the rest of the league in the same span: ' + b + '.',
      ], k);
    } else {
      t = pick([
        sN + ' scored ' + r + ' points per 100 matchup possessions with ' + dN + ' guarding him ' + sp + ', ' + gap + ' above the ' + b + ' he scored against everyone else.',
        'With ' + dN + ' on him, ' + sL + ' climbed to ' + r + ' per 100 matchup possessions ' + sp + ', against ' + b + ' versus every other defender.',
        sL + ' has found more room against ' + dN + ': ' + r + ' per 100 matchup possessions ' + sp + ', compared with ' + b + ' against the rest.',
      ], k);
    }
    return h + '<p class="us-read">' + t + ' The gap is ' + strength(c.z) + ' (' + poss(c.n) + ' possessions).</p></div></section>';
  }

  function seasonTable(d) {
    const ss = Object.keys(d.bySeason || {}).filter(s => (d.bySeason[s].poss || 0) > 0).sort().reverse();
    if (!ss.length) return '';
    const rows = ss.map(s => {
      const x = d.bySeason[s];
      return '<tr><td>' + esc(s) + '</td><td>' + int(x.games) + '</td><td>' + poss(x.poss) + '</td><td>' + int(x.pts) + '</td><td>' + f1(rate(x)) + '</td><td>' +
        int(x.fgm) + '/' + int(x.fga) + '</td><td class="hide-s">' + int(x.ftm) + '/' + int(x.fta) + '</td><td class="hide-s">' + int(x.ast) + '</td><td class="hide-s">' + int(x.tov) +
        '</td><td>' + int(x.fg3m) + '/' + int(x.fg3a) + '</td></tr>';
    }).join('');
    return '<section class="block" aria-labelledby="seasonsH"><h2 class="bh" id="seasonsH">Season by season</h2><div class="tbl"><table class="st"><thead><tr><th>Season</th><th>G</th><th>Poss</th><th>PTS</th><th>Per 100</th><th>FGM/A</th>' +
      '<th class="hide-s">FTM/A</th><th class="hide-s">AST</th><th class="hide-s">TOV</th><th>3PM/A</th></tr></thead><tbody>' + rows + '</tbody></table></div>' +
      '<p class="note">The source publishes this pair as season totals, with regular season and playoffs combined in each season. There are no game-by-game rows, so there is no game log for a matchup; this is the most detailed view the data allows.</p></section>';
  }

  function controls(st, hasPO, hasW) {
    const b = (k, v, l, on, dis) => '<button type="button" data-' + k + '="' + v + '" aria-pressed="' + (on ? 'true' : 'false') + '"' + (dis ? ' disabled' : '') + '>' + esc(l) + '</button>';
    const W = [['all', 'All seasons'], ['ytd', env.ytd], ['last3', 'Last 3'], ['last5', 'Last 5']];
    const P = [['all', 'All games'], ['RS', 'Regular season'], ['PO', 'Playoffs']];
    return '<div class="controls"><div class="toggle" role="group" aria-label="Seasons"><span class="tl">Seasons</span>' + W.map(([v, l]) => b('win', v, l, st.win === v, hasW && !hasW[v] && st.win !== v)).join('') + '</div>' +
      '<div class="toggle" role="group" aria-label="Phase"><span class="tl">Phase' + (st.win !== 'all' ? ' (season spans combine regular season and playoffs)' : '') + '</span>' +
      P.map(([v, l]) => b('ph', v, l, st.win === 'all' ? st.ph === v : v === 'all', st.win !== 'all' || (v === 'PO' && !hasPO))).join('') + '</div></div>';
  }

  // one pair, one direction as the lead: everything under the picker
  function renderPair(m, st) {
    const [main, rev] = m.dirs[0].off.slug === st.off ? m.dirs : [m.dirs[1], m.dirs[0]];
    const s = spanOf(st), x = main.s[s], S = main.off, D = main.def;
    const hasPO = m.dirs.some(d => d.s.PO && d.s.PO.poss > 0);
    const hasW = {}; ['all', 'ytd', 'last3', 'last5'].forEach(w => { hasW[w] = m.dirs.some(d => d.s[w] && d.s[w].poss > 0); });
    let h = '<div class="board"><div class="bd-top">' +
      '<div class="bd-p"><span class="bd-role">Offensive player</span>' + face(S, 88) + '<span class="bd-name">' + plink(S) + '</span></div>' +
      '<div class="bd-mid"><button type="button" class="swap" data-act="swap" aria-label="Swap roles: ' + esc(D.name) + ' on offense">⇄ Swap</button></div>' +
      '<div class="bd-p"><span class="bd-role">Defender</span>' + face(D, 88) + '<span class="bd-name">' + plink(D) + '</span></div></div>' +
      '<h2 class="dir">' + esc(S.name) + ' guarded by ' + esc(D.name) + '<small>' + esc(spanLabel(s)) + '</small></h2>' + controls(st, hasPO, hasW);
    if (!x || !(x.poss > 0)) {
      h += '<p class="empty">No tracked possessions with ' + esc(D.name) + ' guarding ' + esc(S.name) + ' ' + esc(spanLabel(s)) + '.' +
        (main.cp > 0 ? '' : ' The source lists a direction only from 10 matchup possessions.') + '</p></div>';
    } else {
      h += usualHtml(main, x, s) + cells(x) + '</div>';
    }
    // the reverse assignment, kept apart
    const y = rev.s[s];
    h += '<section class="block" aria-labelledby="revH"><h2 class="bh" id="revH">The reverse assignment: ' + esc(rev.off.name) + ' guarded by ' + esc(rev.def.name) + '</h2><div class="box pad rev"><p class="t">';
    if (y && y.poss > 0) {
      const c = compare(rev.off.id, y, s, rev.cp);
      h += esc(rev.off.name) + ' scored <b>' + f1(c.r) + '</b> points per 100 matchup possessions (' + int(y.pts) + ' points on ' + poss(y.poss) + ' poss., ' + int(y.fgm) + '/' + int(y.fga) + ' FG) with ' + esc(rev.def.name) + ' guarding him ' + esc(spanLabel(s)) + '. ' +
        (c.ok ? 'Against everyone else: <b>' + f1(c.br) + '</b> (' + gapChip(c) + ').' : c.br != null ? 'Limited sample: under ' + MIN + ' possessions, so no comparison.' : '');
    } else {
      h += 'No tracked possessions with ' + esc(rev.def.name) + ' guarding ' + esc(rev.off.name) + ' ' + esc(spanLabel(s)) + (rev.cp > 0 ? '' : ' (or fewer than 10, which the source does not list)') + '.';
    }
    h += '</p>' + (y && y.poss > 0 ? '<a class="btn ghost" href="' + pairHref(rev.off, rev.def, st) + '" data-act="swap">Lead with this one</a>' : '') + '</div></section>';
    h += main.bySeason ? seasonTable(main) : '<p class="note">Season-by-season splits are published only for pairs with their own matchup page.</p>';
    h += shareHtml();
    h += methodHtml(S, s);
    return h;
  }
  MU.renderPair = renderPair;

  function shareHtml() {
    return '<section class="block" aria-labelledby="shareH"><h2 class="bh" id="shareH">Share this matchup</h2><div class="share">' +
      '<button type="button" class="btn" data-act="card">Make image card</button><button type="button" class="btn ghost" data-act="copy">Copy link</button></div>' +
      '<div data-card-out></div></section>';
  }

  function methodHtml(S, s) {
    const cov = env.base && env.base.cov ? env.base.cov[String(S.id)] : null;
    return '<section class="block" aria-labelledby="howH"><h2 class="bh" id="howH">How to read this</h2><div class="box pad"><p class="note" style="margin:0">' +
      'A matchup possession is NBA tracking’s share of a possession in which one player was the primary defender on the other. ' +
      'Defenders switch during a possession, so each one is credited with the fraction of it he spent on the scorer; that is why possession totals have decimals. ' +
      'Points per 100 = points scored on those possessions × 100 ÷ matchup possessions. ' +
      '“His usual” is the scorer’s rate against every other defender over the same span, from the same data: his totals minus this pair, then the rate. ' +
      'Below ' + MIN + ' matchup possessions no gap is shown; above it, the color gets stronger as the gap grows against the swing chance alone would produce (about 100 ÷ √possessions points per 100). ' +
      (s === 'RS' || s === 'PO' ? 'The source splits regular season and playoffs only for defenders with 10+ possessions on him' + (cov ? ' (' + Math.round(cov * 100) + '% of his tracked possessions)' : '') + ', so this baseline counts those defenders. ' : '') +
      'Field goals and free throws are those credited to the matchup; the source does not say which team each player was on.</p></div></section>';
  }

  /* ---------- player view ---------- */
  function playerHead(p) {
    const meta = [POS[p.pos] || '', p.country || ''].filter(Boolean).join(' · ');
    return { title: esc(p.name), sub: esc(meta) };
  }
  MU.playerHead = playerHead;

  function playerRows(p, st) {
    const s = spanOf(st), list = st.view === 'def' ? p.asDef || [] : p.asOff || [];
    const me = { id: p.playerId, slug: p.slug, name: p.name };
    const q = String(st.q || '').normalize('NFKD').replace(/[̀-ͯ]/g, '').toLowerCase();
    let rows = [];
    for (const r of list) {
      const x = rowSlice(r, s);
      if (!x || !(x.poss > 0)) continue;
      const o = { id: r.id, slug: r.slug, name: r.name, pos: r.pos };
      const scorer = st.view === 'def' ? o : me;
      const c = compare(scorer.id, x, s, (r.career || {}).poss || 0);
      rows.push({ o, x, c, off: scorer, def: st.view === 'def' ? me : o });
    }
    const total = rows.length;
    if (q) rows = rows.filter(e => String(e.o.name).normalize('NFKD').replace(/[̀-ͯ]/g, '').toLowerCase().includes(q));
    const floor = st.browse === 'drop' || st.browse === 'jump' ? Math.max(st.min, MIN) : st.min;
    rows = rows.filter(e => e.x.poss >= floor);
    const by = (f, d) => (a, b) => { const va = f(a), vb = f(b); if (va == null && vb == null) return a.o.name < b.o.name ? -1 : 1; if (va == null) return 1; if (vb == null) return -1; return va === vb ? (a.o.name < b.o.name ? -1 : 1) : d * (va - vb); };
    if (st.browse === 'freq') rows = rows.sort(by(e => e.x.poss, -1)).slice(0, 25);
    else if (st.browse === 'drop') rows = rows.filter(e => e.c.ok && e.c.g < 0).sort(by(e => e.c.score, 1));
    else if (st.browse === 'jump') rows = rows.filter(e => e.c.ok && e.c.g > 0).sort(by(e => e.c.score, -1));
    else {
      const K = { poss: e => e.x.poss, r: e => e.c.r, g: e => (e.c.ok ? e.c.g : null), name: null };
      if (st.sort === 'name') rows.sort((a, b) => (st.desc ? -1 : 1) * (a.o.name < b.o.name ? -1 : a.o.name > b.o.name ? 1 : 0));
      else rows.sort(by(K[st.sort] || K.r, st.desc ? -1 : 1));
    }
    return { rows, total, s };
  }

  function playerTiles(p, st, rows) {
    const s = spanOf(st), car = p.career || {};
    let t = st.view === 'def' ? (s === 'all' ? car.asDef : (car.asDefByWindow || {})[s]) : (s === 'all' ? car.asOff : (car.asOffByWindow || {})[s]);
    const listed = (st.view === 'def' ? p.asDef : p.asOff) || [];
    if (s === 'RS' || s === 'PO') t = listed.reduce((a, r) => add(a, rowSlice(r, s)), null);
    t = t || ZERO;
    const c = (l, v, n) => '<div class="cell"><span class="l">' + l + '</span><span class="v">' + v + '</span>' + (n ? '<span class="n">' + n + '</span>' : '') + '</div>';
    let exp = 0, act = 0, np = 0;
    for (const e of rows) if (e.c.b) { exp += e.c.br * e.x.poss / 100; act += e.x.pts; np += e.x.poss; }
    const g = np > 0 ? 100 * (act - exp) / np : null;
    const lab = st.view === 'def' ? 'Scorers vs. their usual' : 'Gap vs. his usual, defenders listed';
    return '<div class="tiles">' +
      c(st.view === 'def' ? 'Possessions guarding' : 'Matchup possessions', poss(t.poss), (s === 'RS' || s === 'PO') ? 'listed opponents' : 'every opponent') +
      c(st.view === 'def' ? 'Points allowed per 100' : 'Points per 100', f1(rate(t)), 'on ' + poss(t.poss) + ' poss.') +
      c('FGM/FGA', int(t.fgm) + '/' + int(t.fga), pct(t.fgm, t.fga)) +
      c(lab, g == null ? '—' : sgn(g), np > 0 ? 'per 100 · ' + poss(np) + ' poss. shown' : '') + '</div>';
  }

  function oppList(p, st) {
    const { rows, total, s } = playerRows(p, st);
    const def = st.view === 'def';
    const head = (k, l) => st.browse === 'all' ? '<button type="button" data-sort="' + k + '" aria-pressed="' + (st.sort === k) + '"' + (st.sort === k ? ' class="on"' : '') + '>' + l + (st.sort === k ? '<span class="vh">, sorted ' + (st.desc ? 'high to low' : 'low to high') + '</span>' : '') + '</button>' : l;
    let h = playerTiles(p, st, rows);
    if (!rows.length) {
      return h + '<div class="tbl"><p class="empty">' + (total ? 'No opponent matches this filter.' : 'No opponent with tracked possessions ' + esc(spanLabel(s)) + '.') +
        (st.browse === 'drop' || st.browse === 'jump' ? ' Drops and jumps need ' + MIN + '+ matchup possessions.' : '') + '</p></div>';
    }
    h += '<div class="tbl ol" role="list"><div class="ol-head"><span>' + head('name', def ? 'Scorer' : 'Defender') + '</span><span>' + head('r', 'Per 100') +
      '</span><span>' + head('g', 'vs usual') + '</span><span>' + head('poss', 'Poss') + '</span>' +
      '<span class="extra">G</span><span class="extra">PTS</span><span class="extra">FGM/A</span><span class="extra">FG%</span><span class="extra">FTM/A</span><span class="extra">AST</span><span class="extra">TOV</span><span class="extra">3PM/A</span><span class="extra">3P%</span></div>';
    for (const e of rows) {
      const x = e.x;
      h += '<details role="listitem"><summary><span class="who">' + face(e.o, 28) + '<span class="nm">' + esc(e.o.name) + '</span></span><span>' + f1(e.c.r) + '</span><span>' + gapChip(e.c) +
        '</span><span>' + poss(x.poss) + '</span><span class="extra">' + int(x.games) + '</span><span class="extra">' + int(x.pts) + '</span><span class="extra">' + int(x.fgm) + '/' + int(x.fga) +
        '</span><span class="extra">' + pct(x.fgm, x.fga) + '</span><span class="extra">' + int(x.ftm) + '/' + int(x.fta) + '</span><span class="extra">' + int(x.ast) + '</span><span class="extra">' + int(x.tov) +
        '</span><span class="extra">' + int(x.fg3m) + '/' + int(x.fg3a) + '</span><span class="extra">' + pct(x.fg3m, x.fg3a) + '</span></summary><div class="full"><dl>' +
        '<dt>Games</dt><dd>' + int(x.games) + '</dd><dt>Points</dt><dd>' + int(x.pts) + '</dd><dt>FGM/FGA</dt><dd>' + int(x.fgm) + '/' + int(x.fga) + ' (' + pct(x.fgm, x.fga) + ')</dd>' +
        '<dt>FTM/FTA</dt><dd>' + int(x.ftm) + '/' + int(x.fta) + '</dd><dt>Assists</dt><dd>' + int(x.ast) + '</dd><dt>Turnovers</dt><dd>' + int(x.tov) + '</dd>' +
        '<dt>3PM/3PA</dt><dd>' + int(x.fg3m) + '/' + int(x.fg3a) + ' (' + pct(x.fg3m, x.fg3a) + ')</dd><dt>' + (def ? 'Scorer\u2019s usual' : 'His usual') + '</dt><dd>' + (e.c.br == null ? '—' : f1(e.c.br) + ' per 100') + '</dd></dl>' +
        '<div class="links"><a href="' + pairHref(e.off, e.def, st) + '">' + esc(e.off.name) + ' guarded by ' + esc(e.def.name) + '</a>' +
        (hasPage(e.o) ? '<a href="' + env.root + 'p/' + esc(e.o.slug) + '.html">' + esc(e.o.name) + '’s page</a>' : '') + '</div></div></details>';
    }
    h += '</div><p class="note">' + rows.length + ' of ' + total + ' ' + (def ? 'scorers' : 'defenders') + ' ' + esc(spanLabel(s)) + '. ' +
      (def ? '“vs usual” compares each scorer with his own rate against every other defender; blue means he scored less than usual with this player guarding him.'
        : '“vs usual” compares his rate against this defender with his rate against every other defender; blue means he scored less than usual.') +
      ' Tap a row for the full line. The source lists an opponent from 10 career matchup possessions.</p>';
    return h;
  }
  MU.oppList = oppList;

  /* ---------- homepage ---------- */
  function who(r) { return { id: r[0], slug: r[1], name: r[2] }; }
  function cardSentence(m) {
    const e = m.e, S = who(e.o), D = who(e.d), n = poss(e.poss), r = f1(rate(e)), k = S.slug + D.slug + m.kind;
    const br = e.b ? f1(100 * e.b[1] / e.b[0]) : null, sp = esc(spanLabel(e.w));
    const sN = esc(S.name), dN = esc(D.name), sL = esc(lastName(S.name)), dL = esc(lastName(D.name));
    if (m.kind === 'frequent') return pick([
      'No assignment has come up more ' + sp + ': <b>' + n + '</b> matchup possessions of ' + dN + ' on ' + sN + ', with ' + sL + ' scoring <b>' + r + '</b> per 100.',
      dN + ' has drawn ' + sN + ' for <b>' + n + '</b> matchup possessions ' + sp + ', the most of any pairing. ' + sL + ': <b>' + r + '</b> per 100.',
    ], k);
    if (m.kind === 'drop') return pick([
      sN + ' scores <b>' + r + '</b> per 100 matchup possessions against ' + dN + ' ' + sp + ', <b>' + f1(Math.abs(e.gap)) + '</b> under his <b>' + br + '</b> against everyone else (' + n + ' poss.).',
      'Few defenders slow ' + sL + ' like ' + dL + ': <b>' + r + '</b> per 100 ' + sp + ' against a usual <b>' + br + '</b>, over ' + n + ' possessions.',
    ], k);
    if (m.kind === 'jump') return pick([
      sN + ' scores <b>' + r + '</b> per 100 matchup possessions against ' + dN + ' ' + sp + ', <b>' + f1(e.gap) + '</b> above his <b>' + br + '</b> against everyone else (' + n + ' poss.).',
      dL + ' has been a tough draw against ' + sL + ': <b>' + r + '</b> per 100 ' + sp + ', up from his usual <b>' + br + '</b> (' + n + ' poss.).',
    ], k);
    return sN + ' guarded by ' + dN + ' ' + sp + ': <b>' + r + '</b> per 100 over <b>' + n + '</b> possessions' + (br ? ', against his usual <b>' + br + '</b>.' : '.');
  }
  const KIND = { frequent: 'Most frequent assignment', drop: 'Biggest scoring drop', jump: 'Biggest scoring jump', rivalry: 'Rivalry' };
  function entryHref(e) {
    const st = { win: ['ytd', 'last3', 'last5'].includes(e.w) ? e.w : 'all', ph: ['RS', 'PO'].includes(e.w) ? e.w : 'all' };
    if (/^\d{4}-\d{2}$/.test(e.w) && e.page) return env.root + 'm/' + e.page + '.html?off=' + encodeURIComponent(e.o[1]) + '#seasonsH';
    return pairHref(who(e.o), who(e.d), st);
  }
  function rowsList(list, valFn) {
    return '<ol class="rows">' + list.map((e, i) => '<li><a href="' + entryHref(e) + '"><span class="rk">' + (i + 1) + '</span>' + face(who(e.o), 32) +
      '<span class="nm">' + esc(e.o[2]) + '<small>guarded by ' + esc(e.d[2]) + '</small></span><span class="num">' + valFn(e) + '</span></a></li>').join('') + '</ol>';
  }
  function renderHome(H) {
    const sw = H.swingWindow, swLab = spanLabel(sw);
    let h = '<section class="block" aria-labelledby="marqH"><h2 class="bh" id="marqH">Matchups to know</h2><div class="grid g4">' +
      (H.marquee || []).map(m => '<a class="mcard" href="' + entryHref(m.e) + '"><span class="mc-k">' + KIND[m.kind] + ' · ' + esc(spanLabel(m.e.w)) + '</span><span class="mc-heads">' +
        face(who(m.e.o), 40) + face(who(m.e.d), 40) + '<span>' + esc(m.e.o[2]) + ' guarded by ' + esc(m.e.d[2]) + '</span></span><span class="mc-t">' + cardSentence(m) + '</span></a>').join('') + '</div></section>';
    const F = H.featured;
    if (F) {
      const P = who(F.p), e = F.e;
      h += '<section class="block" aria-labelledby="featH"><h2 class="bh" id="featH">Player finding</h2><div class="box pad feat">' + face(P, 72) + '<div class="t"><h3><a href="' + env.root + 'p/' + esc(P.slug) + '.html">' + esc(P.name) + '</a></h3><p>' +
        cardSentence({ kind: F.kind, e }) + ' <a href="' + entryHref(e) + '">See the matchup</a> or <a href="' + env.root + 'p/' + esc(P.slug) + '.html">every defender he has faced</a>.</p></div></div></section>';
    }
    h += '<div class="two"><section class="block" aria-labelledby="freqH"><h2 class="bh" id="freqH">Most frequent assignments, ' + esc(H.ytdLabel) + '</h2>' +
      rowsList(H.frequent || [], e => poss(e.poss) + '<small>poss. · ' + f1(rate(e)) + ' per 100</small>') + '</section>';
    h += '<section class="block" aria-labelledby="swH"><h2 class="bh" id="swH">Biggest scoring drops against a defender</h2>' +
      rowsList(H.drops || [], e => '<span class="gap lo" style="background:rgba(31,95,191,.28)">' + sgn(e.gap) + '</span><small>' + poss(e.poss) + ' poss.</small>') +
      '<h2 class="bh" style="margin-top:1rem">Biggest scoring jumps against a defender</h2>' +
      rowsList(H.jumps || [], e => '<span class="gap hi" style="background:rgba(180,83,9,.28)">' + sgn(e.gap) + '</span><small>' + poss(e.poss) + ' poss.</small>') +
      '<p class="note">Points per 100 matchup possessions against that defender minus the scorer’s rate against everyone else, ' + esc(swLab) + ', ' + H.minPoss + '+ possessions. ' +
      (sw !== 'ytd' ? 'This season only ' + ((H.swingCount || {}).ytd || 0) + ' pairs have reached ' + H.minPoss + ' possessions so far, so these use the last three seasons. ' : '') +
      'Ranked with the sample in mind, so a short streak does not outrank a long pattern.</p></section></div>';
    const R = H.ranking || {}, keys = [H.ytdLabel].concat((H.seasons || []).filter(s => s !== H.ytdLabel)).concat(['all']).filter(k => R[k]);
    h += '<section class="block" aria-labelledby="rankH"><h2 class="bh" id="rankH">Most frequent matchups</h2><div class="toggle" role="group" aria-label="Season">' +
      keys.map((k, i) => '<button type="button" data-rank="' + esc(k) + '" aria-pressed="' + (i === 0 ? 'true' : 'false') + '">' + (k === 'all' ? 'All seasons' : esc(k)) + '</button>').join('') + '</div>' +
      keys.map((k, i) => '<div data-rank-list="' + esc(k) + '"' + (i ? ' hidden' : '') + '>' + rowsList(R[k], e => poss(e.poss) + '<small>poss. · ' + int(e.games) + ' G</small>') + '</div>').join('') +
      '<p class="note">One direction per row: the scorer, then the defender. Earlier seasons rank the pairs that have their own matchup page; this season and all seasons rank every pair.</p></section>';
    return h;
  }
  MU.renderHome = renderHome;

  function toModel(m) {
    env.ytd = m.ytdLabel || env.ytd; env.seasons = m.seasons_loaded || env.seasons;
    const P = q => ({ id: String(q.id), slug: q.slug, name: q.name, pos: q.pos });
    const A = P(m.playerA), B = P(m.playerB);
    const d1 = dirFromSide(A, B, m.aGuardedByB, env.seasons), d2 = dirFromSide(B, A, m.bGuardedByA, env.seasons);
    const dirs = [d1, d2].sort((a, b) => (b.cp - a.cp) || (a.off.slug < b.off.slug ? -1 : 1));
    return { A, B, dirs };
  }
  MU.toModel = toModel;
  MU.modelFromRows = (pO, pD) => {
    const A = { id: String(pO.playerId), slug: pO.slug, name: pO.name, pos: pO.pos }, B = { id: String(pD.playerId), slug: pD.slug, name: pD.name, pos: pD.pos };
    const r1 = (pO.asOff || []).find(o => String(o.id) === B.id), r2 = (pD.asOff || []).find(o => String(o.id) === A.id);
    return { A, B, dirs: [dirFromRow(A, B, r1), dirFromRow(B, A, r2)] };
  };

  function chipsHtml(H) {
    return '<span class="lbl">Common pairs</span>' + (H.chips || []).map(c => '<a class="chip" href="' + pairHref(who(c.o), who(c.d), {}) + '">' + esc(lastName(c.o[2])) + ' · ' + esc(lastName(c.d[2])) + '</a>').join('');
  }
  MU.chipsHtml = chipsHtml;

  /* ---------- browser ---------- */
  if (typeof document === 'undefined') return;

  const cache = {};
  const getJson = rel => cache[rel] || (cache[rel] = fetch(env.root + rel).then(r => { if (!r.ok) throw new Error(rel + ' ' + r.status); return r.json(); }));
  async function loadHeads() { if (!env.heads) { try { env.heads = await getJson('data/headshots/face-fill.json'); } catch (e) { env.heads = {}; } } }
  async function loadBase() {
    if (!env.base) {
      env.base = await getJson('data/x/base.json');
      env.pages = new Set(env.base.m || []);
      env.ytd = env.base.ytdLabel; env.seasons = env.base.seasons || [];
    }
  }
  async function loadIndex() {
    if (!env.idx) {
      env.idx = await getJson('data/player_index.json');
      env.index = new Set(env.idx.map(p => p.slug));
      env.byId = new Map(env.idx.map(p => [String(p.playerId), p]));
      env.bySlug = new Map(env.idx.map(p => [p.slug, p]));
    }
  }
  const norm = s => String(s || '').normalize('NFKD').replace(/[̀-ͯ]/g, '').toLowerCase().replace(/[^a-z0-9 ]/g, '');
  const toP = q => ({ id: String(q.playerId), slug: q.slug, name: q.name, pos: q.pos });

  /* the search, used by the pair picker and the player directory */
  function wireSearch(input, list, onPick) {
    let opts = [], cur = -1;
    const draw = () => {
      list.innerHTML = opts.length ? opts.map((p, i) => '<li role="option" id="' + input.id + '-o' + i + '" aria-selected="' + (i === cur) + '" data-i="' + i + '">' + face(toP(p), 28) +
        '<span>' + esc(p.name) + '</span><small>' + esc(POS[p.pos] || '') + '</small></li>').join('') : (input.value.trim().length > 1 ? '<li class="none">No player with tracked matchups by that name.</li>' : '');
      input.setAttribute('aria-expanded', opts.length ? 'true' : 'false');
      if (cur >= 0) input.setAttribute('aria-activedescendant', input.id + '-o' + cur); else input.removeAttribute('aria-activedescendant');
    };
    input.setAttribute('role', 'combobox'); input.setAttribute('aria-autocomplete', 'list'); input.setAttribute('aria-expanded', 'false');
    input.addEventListener('input', async () => {
      delete input.dataset.slug;
      const q = norm(input.value).trim();
      if (q.length < 2) { opts = []; cur = -1; draw(); return; }
      await Promise.all([loadIndex(), loadHeads()]);
      const words = q.split(' ');
      opts = env.idx.filter(p => { const n = norm(p.name); return words.every(w => n.includes(w)); })
        .sort((a, b) => (norm(b.name).startsWith(q) - norm(a.name).startsWith(q)) || (b.totalPoss - a.totalPoss)).slice(0, 8);
      cur = opts.length ? 0 : -1; draw();
    });
    input.addEventListener('keydown', e => {
      if (!opts.length) return;
      if (e.key === 'ArrowDown') { cur = (cur + 1) % opts.length; draw(); e.preventDefault(); }
      else if (e.key === 'ArrowUp') { cur = (cur - 1 + opts.length) % opts.length; draw(); e.preventDefault(); }
      else if (e.key === 'Enter' && cur >= 0) { e.preventDefault(); choose(opts[cur]); }
      else if (e.key === 'Escape') { opts = []; cur = -1; draw(); }
    });
    list.addEventListener('click', e => { const li = e.target.closest('li[data-i]'); if (li) choose(opts[+li.dataset.i]); });
    function choose(p) { input.value = p.name; input.dataset.slug = p.slug; opts = []; cur = -1; draw(); onPick(p); }
  }
  MU.wireSearch = wireSearch;

  function wirePicker(form) {
    const [iO, iD] = [form.querySelector('#pkOff'), form.querySelector('#pkDef')];
    const [lO, lD] = form.querySelectorAll('.sugg');
    const msg = form.querySelector('.pk-msg');
    wireSearch(iO, lO, () => iD.dataset.slug ? null : iD.focus());
    wireSearch(iD, lD, () => {});
    form.querySelector('[data-swap]').addEventListener('click', () => {
      const v = iO.value, s = iO.dataset.slug;
      iO.value = iD.value; if (iD.dataset.slug) iO.dataset.slug = iD.dataset.slug; else delete iO.dataset.slug;
      iD.value = v; if (s) iD.dataset.slug = s; else delete iD.dataset.slug;
    });
    form.addEventListener('submit', async e => {
      e.preventDefault();
      await Promise.all([loadIndex(), loadBase()]);
      const res = i => i.dataset.slug ? env.bySlug.get(i.dataset.slug) : env.idx.find(p => norm(p.name) === norm(i.value));
      const o = res(iO), d = res(iD);
      if (!o || !d) { msg.textContent = !o && !d ? 'Pick an offensive player and a defender from the list.' : !o ? 'Pick the offensive player from the list.' : 'Pick the defender from the list.'; return; }
      if (o.slug === d.slug) { msg.textContent = 'Pick two different players.'; return; }
      location.href = pairHref(toP(o), toP(d), {});
    });
  }

  function readState(def) {
    const u = new URLSearchParams(location.search);
    const win = ['all', 'ytd', 'last3', 'last5'].includes(u.get('season')) ? u.get('season') : 'all';
    const ph = win === 'all' && ['RS', 'PO'].includes(u.get('phase')) ? u.get('phase') : 'all';
    return Object.assign({}, def, { win, ph, off: u.get('off') || def.off });
  }
  function writeUrl(st, extra) {
    const u = new URL(location.href);
    for (const k of ['season', 'phase', 'off', 'def', 'view', 'browse']) u.searchParams.delete(k);
    if (extra) for (const [k, v] of Object.entries(extra)) if (v) u.searchParams.set(k, v);
    if (st.win !== 'all') u.searchParams.set('season', st.win);
    if (st.win === 'all' && st.ph !== 'all') u.searchParams.set('phase', st.ph);
    history.replaceState(null, '', u.pathname + (u.search ? u.search : '') + u.hash);
  }
  function setRobots() {
    let m = document.querySelector('meta[name=robots]');
    if (!m) { m = document.createElement('meta'); m.name = 'robots'; document.head.appendChild(m); }
    m.content = 'noindex, follow';
    document.querySelectorAll('link[rel=canonical],meta[property="og:url"]').forEach(x => x.remove());
  }

  /* share: an image card drawn in the page, shown inline with a download link */
  function card(m, st, out) {
    const [d] = m.dirs[0].off.slug === st.off ? m.dirs : [m.dirs[1]];
    const s = spanOf(st), x = d.s[s];
    if (!x || !(x.poss > 0)) { out.innerHTML = '<p class="note">No possessions in this span to put on a card.</p>'; return; }
    const c = compare(d.off.id, x, s, d.cp);
    const W = 1200, H = 630, cv = document.createElement('canvas'); cv.width = W; cv.height = H;
    const g = cv.getContext('2d');
    const img = p => new Promise(res => { const f = env.heads && env.heads[String(p.id)]; if (!f) return res(null); const i = new Image(); i.crossOrigin = 'anonymous'; i.onload = () => res(i); i.onerror = () => res(null); i.src = HS + 'face-fill-320/' + f; });
    Promise.all([img(d.off), img(d.def), document.fonts ? document.fonts.ready : null]).then(([a, b]) => {
      g.fillStyle = '#f5f5f7'; g.fillRect(0, 0, W, H);
      g.fillStyle = '#fff'; g.strokeStyle = '#d1d1d6'; g.lineWidth = 2; g.beginPath(); g.roundRect ? g.roundRect(40, 40, W - 80, H - 80, 24) : g.rect(40, 40, W - 80, H - 80); g.fill(); g.stroke();
      const disc = (im, cx, lbl, name) => {
        g.save(); g.beginPath(); g.arc(cx, 190, 90, 0, Math.PI * 2); g.fillStyle = '#f0f0f2'; g.fill(); g.clip(); if (im) g.drawImage(im, cx - 90, 100, 180, 180); g.restore();
        g.fillStyle = '#6e6e73'; g.font = '600 22px "JetBrains Mono", monospace'; g.textAlign = 'center'; g.fillText(lbl, cx, 320);
        g.fillStyle = '#1d1d1f'; g.font = '700 32px "DM Sans", sans-serif'; g.fillText(name, cx, 360);
      };
      disc(a, 250, 'OFFENSIVE PLAYER', d.off.name); disc(b, W - 250, 'DEFENDER', d.def.name);
      g.textAlign = 'center'; g.fillStyle = '#1d1d1f'; g.font = '700 30px "DM Sans", sans-serif';
      g.fillText(lastName(d.off.name) + ' guarded by ' + lastName(d.def.name), W / 2, 150);
      g.font = '700 96px "JetBrains Mono", monospace'; g.fillText(f1(c.r), W / 2, 260);
      g.font = '500 24px "JetBrains Mono", monospace'; g.fillStyle = '#6e6e73'; g.fillText('points per 100 matchup poss.', W / 2, 300);
      g.fillStyle = '#1d1d1f'; g.font = '600 28px "DM Sans", sans-serif';
      g.fillText(c.ok ? 'His usual vs. everyone else: ' + f1(c.br) + ' (' + sgn(c.g) + ')' : c.br != null ? 'Limited sample: no comparison under ' + MIN + ' poss.' : '', W / 2, 440);
      g.font = '500 24px "JetBrains Mono", monospace'; g.fillStyle = '#6e6e73';
      g.fillText(poss(x.poss) + ' matchup possessions · ' + int(x.games) + ' games · ' + spanLabel(s), W / 2, 490);
      g.fillText('NBA tracking · hoopsmatic.com/matchups', W / 2, 545);
      const url = cv.toDataURL('image/png');
      out.innerHTML = '<img src="' + url + '" alt="' + esc(d.off.name + ' guarded by ' + d.def.name + ': ' + f1(c.r) + ' points per 100 matchup possessions, ' + poss(x.poss) + ' possessions') + '" width="600" height="315">' +
        '<p class="share"><a class="btn" download="' + esc(d.off.slug + '-guarded-by-' + d.def.slug) + '.png" href="' + url + '">Download image</a></p>';
    }).catch(() => { out.innerHTML = '<p class="note">The image could not be made in this browser.</p>'; });
  }

  async function bootPair(cfg) {
    const pk = document.getElementById('picker'), content = document.getElementById('content');
    let model = null;
    const st = readState({ off: cfg.defaultOff || '', win: 'all', ph: 'all' });
    const baked = content && content.dataset.prerendered === '1' && content.dataset.off === st.off && st.win === 'all' && st.ph === 'all';
    const load = async () => {
      if (model) return model;
      const [m] = await Promise.all([cfg.model ? Promise.resolve(null) : getJson('data/m/' + cfg.slug + '.json'), loadBase(), loadHeads(), loadIndex().catch(() => null)]);
      model = cfg.model || toModel(m);
      if (!model.dirs.some(d => d.off.slug === st.off)) st.off = model.dirs[0].off.slug;
      return model;
    };
    const draw = async () => {
      await load();
      content.innerHTML = renderPair(model, st);
      content.dataset.off = st.off;
      setTitleFor();
    };
    const setTitleFor = () => {
      const [main] = model.dirs[0].off.slug === st.off ? model.dirs : [model.dirs[1]];
      if (pk && pk.querySelector('#pkOff')) { const a = pk.querySelector('#pkOff'), b = pk.querySelector('#pkDef'); a.value = main.off.name; a.dataset.slug = main.off.slug; b.value = main.def.name; b.dataset.slug = main.def.slug; }
    };
    if (!baked) await draw();
    if (pk) { if (!pk.querySelector('form')) pk.innerHTML = pickerHtml({}); wirePicker(pk.querySelector('form')); }
    content.addEventListener('click', async e => {
      const t = e.target.closest('[data-act],[data-win],[data-ph]');
      if (!t || t.disabled) return;
      e.preventDefault();
      await load();
      if (t.dataset.act === 'swap') { const o = model.dirs.find(d => d.off.slug !== st.off); if (o) st.off = o.off.slug; }
      else if (t.dataset.win) { st.win = t.dataset.win; if (st.win !== 'all') st.ph = 'all'; }
      else if (t.dataset.ph) st.ph = t.dataset.ph;
      else if (t.dataset.act === 'copy') {
        const u = SITE + location.pathname.replace(/^.*?\/(m\/[^/]+\.html)$/, '$1').replace(/^\/(matchups\/)?/, '') + location.search;
        try { await navigator.clipboard.writeText(cfg.model ? location.href : u); t.textContent = 'Link copied'; } catch (_) { t.textContent = 'Copy failed'; }
        return;
      } else if (t.dataset.act === 'card') { card(model, st, content.querySelector('[data-card-out]')); return; }
      writeUrl(st, cfg.model ? { off: st.off, def: model.dirs.find(d => d.off.slug === st.off).def.slug } : { off: st.off === cfg.defaultOff ? '' : st.off });
      await draw();
    });
  }


  async function bootPlayer(cfg) {
    const box = document.getElementById('oppContainer');
    const st = { view: 'off', win: 'all', ph: 'all', browse: 'all', min: cfg.minPoss, q: '', sort: 'poss', desc: true };
    const u = new URLSearchParams(location.search);
    if (u.get('view') === 'def') st.view = 'def';
    if (['freq', 'drop', 'jump'].includes(u.get('browse'))) st.browse = u.get('browse');
    Object.assign(st, readState({}), { off: undefined });
    const baked = box.dataset.prerendered === '1' && st.view === 'off' && st.browse === 'all' && st.win === 'all' && st.ph === 'all';
    let data = null;
    const load = async () => { if (!data) { [data] = await Promise.all([getJson('data/p/' + cfg.slug + '.json'), loadBase(), loadHeads(), loadIndex().catch(() => null)]); } return data; };
    const sync = () => {
      document.querySelectorAll('[data-view]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.view === st.view)));
      document.querySelectorAll('[data-browse]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.browse === st.browse)));
      document.querySelectorAll('#playerControls [data-win]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.win === st.win)));
      document.querySelectorAll('#playerControls [data-ph]').forEach(b => { b.setAttribute('aria-pressed', String(st.win === 'all' ? b.dataset.ph === st.ph : b.dataset.ph === 'all')); b.disabled = st.win !== 'all'; });
      document.querySelectorAll('.pill[data-minposs]').forEach(b => b.classList.toggle('on', +b.dataset.minposs === st.min));
    };
    const draw = async () => { await load(); box.innerHTML = oppList(data, st); sync(); };
    const pk = document.getElementById('picker');
    if (!baked) {
      await draw();
      const t = document.getElementById('title'), sub = document.getElementById('subtitle'), h = playerHead(data);
      if (t && t.dataset.prerendered !== '1') { t.innerHTML = '<h1>' + h.title + '</h1>'; if (sub) sub.innerHTML = h.sub; }
      if (pk && !pk.querySelector('form')) pk.innerHTML = pickerHtml({ off: { id: String(data.playerId), slug: data.slug, name: data.name } });
    } else sync();
    if (pk && pk.querySelector('form')) wirePicker(pk.querySelector('form'));
    document.getElementById('playerControls').addEventListener('click', async e => {
      const t = e.target.closest('button');
      if (!t || t.disabled) return;
      if (t.dataset.view) st.view = t.dataset.view;
      else if (t.dataset.browse) st.browse = t.dataset.browse;
      else if (t.dataset.win) { st.win = t.dataset.win; if (st.win !== 'all') st.ph = 'all'; }
      else if (t.dataset.ph) st.ph = t.dataset.ph;
      else if (t.dataset.minposs != null) st.min = +t.dataset.minposs;
      else return;
      writeUrl(st, { view: st.view === 'def' ? 'def' : '', browse: st.browse === 'all' ? '' : st.browse });
      await draw();
    });
    box.addEventListener('click', async e => {
      const t = e.target.closest('[data-sort]');
      if (!t) return;
      const k = t.dataset.sort;
      st.desc = st.sort === k ? !st.desc : k !== 'name';
      st.sort = k; await draw();
    });
    const q = document.getElementById('oppSearch');
    if (q) q.addEventListener('input', async () => { st.q = q.value; await draw(); });
  }

  async function bootHome() {
    const main = document.getElementById('homeMain'), pv = document.getElementById('pairview');
    const u = new URLSearchParams(location.search);
    const pkBox = document.getElementById('picker');
    if (u.get('off') && u.get('def')) {
      // a pair without its own page (or one picked by id from Head to Head): drawn here, not indexed
      setRobots();
      await Promise.all([loadIndex(), loadBase(), loadHeads()]);
      const find = v => env.bySlug.get(v) || env.byId.get(String(v));
      const o = find(u.get('off')), d = find(u.get('def'));
      if (o && d) {
        const stem = stemOf(o.slug, d.slug);
        if (env.pages.has(stem)) { const q = new URLSearchParams(location.search); q.delete('def'); q.set('off', o.slug); location.replace(env.root + 'm/' + stem + '.html?' + q.toString()); return; }
        const [pO, pD] = await Promise.all([getJson('data/p/' + o.slug + '.json'), getJson('data/p/' + d.slug + '.json')]);
        const model = MU.modelFromRows(pO, pD);
        main.hidden = true; pv.hidden = false;
        document.querySelector('.mu-hdr h1').textContent = o.name + ' vs. ' + d.name + ' tracked matchups';
        document.title = o.name + ' vs ' + d.name + ' — NBA Matchup Stats | HoopsMatic';
        const any = model.dirs.some(x => x.cp > 0);
        document.getElementById('hdrMeasure').innerHTML = measureHtml(toP(o), toP(d));
        if (!any) {
          pv.innerHTML = '<div class="box pad nopair"><p>No tracked matchup between ' + plink(toP(o)) + ' and ' + plink(toP(d)) + ' since 2017-18. Neither one was the primary defender on the other for 10 or more possessions, and smaller pairs are not published. ' +
            '<a href="' + h2hHref(toP(o), toP(d)) + '">Their full game head to head</a> covers every game they played against each other.</p></div>';
        } else {
          pv.innerHTML = '<div id="content"></div>';
          const off = model.dirs[0].off.slug === o.slug || !(model.dirs[1].cp > 0) ? model.dirs[0].off.slug : model.dirs[1].off.slug;
          const first = model.dirs.find(x => x.off.slug === off);
          if (!(first.cp > 0)) model.dirs.reverse();
          await bootPair({ model, defaultOff: model.dirs.find(x => x.cp > 0).off.slug });
        }
        if (pkBox) { pkBox.innerHTML = pickerHtml({ off: toP(o), def: toP(d) }); wirePicker(pkBox.querySelector('form')); }
        return;
      }
      pv.hidden = false; pv.innerHTML = '<p class="empty">One of those players has no tracked matchups.</p>';
    }
    if (pkBox) wirePicker(pkBox.querySelector('form'));
    const dir = document.getElementById('dirSearch');
    if (dir) wireSearch(dir, document.getElementById('dirSugg'), p => { location.href = env.root + 'p/' + p.slug + '.html'; });
    if (main && main.dataset.prerendered !== '1') {
      try {
        const [H] = await Promise.all([getJson('data/x/home.json'), loadBase(), loadHeads(), loadIndex().catch(() => null)]);
        env.ytd = H.ytdLabel; env.seasons = H.seasons;
        main.innerHTML = renderHome(H);
        const chips = document.getElementById('chips');
        if (chips) chips.innerHTML = chipsHtml(H);
      } catch (e) { main.innerHTML = '<p class="empty">The matchup lists did not load. Try again in a moment.</p>'; }
    }
    main.addEventListener('click', e => {
      const t = e.target.closest('[data-rank]');
      if (!t) return;
      main.querySelectorAll('[data-rank]').forEach(b => b.setAttribute('aria-pressed', String(b === t)));
      main.querySelectorAll('[data-rank-list]').forEach(l => { l.hidden = l.dataset.rankList !== t.dataset.rank; });
    });
  }

  MU.boot = function (cfg) {
    env.root = cfg.root || env.root;
    const go = () => (cfg.kind === 'm' ? bootPair(cfg) : cfg.kind === 'p' ? bootPlayer(cfg) : bootHome()).catch(e => console.warn('matchups:', e));
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', go); else go();
  };
})(typeof window !== 'undefined' ? window : globalThis);
