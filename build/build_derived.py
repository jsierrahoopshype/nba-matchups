#!/usr/bin/env python3
"""Derived data for the redesigned pages: scorer baselines and the homepage's picks.

Reads only data/ (meta.json, player_index.json, hero_matchups.json, data/p/*.json,
data/m/*.json) and writes two files under data/x/. Nothing in data/m, data/p or
the other shared files is changed, so everything that reads them (the Studio's
Matchup template, the digest's matchup idea, Head to Head's sync) is unaffected.

data/x/base.json  every player's tracked totals ON OFFENSE, per slice:
    {"v": 1, "slices": ["all","RS","PO","ytd","last3","last5"],
     "m": [every pair-page stem, so links go to the page when there is one],
     "off": {"<playerId>": [[poss, pts], ... one per slice]},
     "cov": {"<playerId>": share of his possessions in the listed opponents}}

  all, ytd, last3, last5  his whole tracked total (career.asOff and
                          career.asOffByWindow): every defender, exact.
  RS, PO                  the source splits phases only per listed opponent
                          (career 10+ possessions on him), so these are the
                          sums over his listed opponents. "cov" says how much of
                          his total that covers; the pages say so when it is low.

  A page compares a scorer with one defender against "his usual rate" =
  (his slice total - this pair's slice) / (his slice poss - this pair's slice
  poss): counts are added up first, the rate is taken last. For RS/PO the pair
  is subtracted only when it is listed (career poss >= 10), because only then
  is it inside the sum.

data/x/home.json  the homepage's picks, recomputed every run (structured
  numbers only; the page writes the sentences):
    frequent   this season's most frequent assignments (scorer, defender)
    drops/jumps biggest gaps vs the scorer's usual rate, each player at most once
               per list. This season, at the highest of SWING_MINS that leaves
               SWING_MIN_COUNT pairs with SWING_GAMES games; when none does (early
               in a season), the last three seasons at MIN_POSS. swingWindow and
               swingMin name the span and the minimum in use
    marquee    four cards, each with the number that earns its spot
    featured   one player and one finding about him
    ranking    most frequent assignments per season (filterable on the page)
    chips      common pairs, one tap away in the picker
  marquee and chips: each player at most once in each, too.

Sample rules (documented in build/README.md, "Sample threshold"):
  MIN_POSS = 100   below it a comparison is "Limited sample" and no gap is shown.
  Rankings of gaps use gap * poss / (poss + SHRINK) so a 100-possession fluke
  cannot outrank a 600-possession pattern; the page still shows the raw gap.

    python build/build_derived.py [--check]

Idempotent and deterministic for the same data/ (the featured player rotates
with meta.json's latest_game_date, not the clock). --check exits 1 when a file
would change.
"""

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DATA = REPO / "data"
OUT = DATA / "x"

SLICES = ["all", "RS", "PO", "ytd", "last3", "last5"]
WINDOWS = {"ytd": 1, "last3": 3, "last5": 5}
MIN_POSS = 100          # a gap is shown only from here (see README "Sample threshold")
SHRINK = 600            # possessions at which half of an observed gap is trusted
LISTED = 9.95           # the source lists an opponent from 10.0 career possessions
SWING_MINS = (100, 75, 50)     # this season's drops and jumps: the highest that leaves...
SWING_MIN_COUNT = 100          # ...this many pairs
SWING_GAMES = 2
TOP_FREQ = 12
TOP_SWING = 8
RANK_ROWS = 30

FEATURED_POOL = [
    "joel-embiid", "nikola-jokic", "lebron-james", "kevin-durant",
    "stephen-curry", "jayson-tatum", "luka-doncic", "shai-gilgeous-alexander",
    "anthony-edwards", "giannis-antetokounmpo", "victor-wembanyama",
    "jaylen-brown", "donovan-mitchell", "devin-booker", "damian-lillard",
    "ja-morant", "kawhi-leonard", "trae-young", "tyrese-haliburton",
    "karl-anthony-towns", "bam-adebayo", "paolo-banchero", "chet-holmgren",
    "deaaron-fox", "domantas-sabonis", "scottie-barnes", "cade-cunningham",
    "jalen-brunson", "tyrese-maxey", "de-aaron-fox",
]


def pc(x):
    """(poss, pts) of a stat dict, poss to one decimal."""
    x = x or {}
    return [round(float(x.get("poss") or 0), 1), int(x.get("pts") or 0)]


def line(x):
    x = x or {}
    return {k: (round(float(x.get(k) or 0), 1) if k == "poss" else int(x.get(k) or 0))
            for k in ("games", "poss", "pts", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta")}


def slice_of(row, s):
    """A listed opponent row's stats for one slice."""
    if s == "all":
        return row.get("career") or {}
    if s in ("RS", "PO"):
        return (row.get("byPhase") or {}).get(s) or {}
    return (row.get("byWindow") or {}).get(s) or {}


def usual(base, pair, s, pair_career_poss):
    """The scorer's usual rate vs every other defender: [poss, pts] or None."""
    bp, bpts = base
    p, pts = pc(pair)
    if s not in ("RS", "PO") or pair_career_poss >= LISTED:
        bp, bpts = bp - p, bpts - pts
    if bp <= 0:
        return None
    return [round(bp, 1), bpts]


def gap(pair_poss, pair_pts, b):
    if not b or pair_poss <= 0:
        return None
    return 100.0 * pair_pts / pair_poss - 100.0 * b[1] / b[0]


def swing_min(pairs):
    """The minimum for this season's drops and jumps, or None. pairs: entries with games and poss."""
    for m in SWING_MINS:
        if sum(e["poss"] >= m and e["games"] >= SWING_GAMES for e in pairs) >= SWING_MIN_COUNT:
            return m
    return None


def once_each(entries, n, seen=None):
    """The first n entries in which no player, scorer or defender, was in an earlier one."""
    out, seen = [], set() if seen is None else seen
    for e in entries:
        two = {e["o"][1], e["d"][1]}
        if len(out) < n and not two & seen:
            seen |= two
            out.append(e)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="exit 1 if a file would change")
    args = ap.parse_args()

    meta = json.loads((DATA / "meta.json").read_text(encoding="utf-8"))
    seasons = list(meta.get("seasons_loaded") or [])       # newest first
    ytd_label = meta.get("ytd_label") or (seasons[0] if seasons else "")
    index = json.loads((DATA / "player_index.json").read_text(encoding="utf-8"))
    by_id = {str(p["playerId"]): p for p in index}
    stems = {f.stem for f in (DATA / "m").glob("*.json")}

    players = {}
    for f in sorted((DATA / "p").glob("*.json")):
        players[f.stem] = json.loads(f.read_text(encoding="utf-8"))

    # ---- base.json ------------------------------------------------------
    off, cov = {}, {}
    for slug, p in players.items():
        pid = str(p["playerId"])
        car = p.get("career") or {}
        tot = car.get("asOff") or {}
        win = car.get("asOffByWindow") or {}
        listed = {s: [0.0, 0] for s in ("RS", "PO")}
        lposs = 0.0
        for o in p.get("asOff") or []:
            lposs += float((o.get("career") or {}).get("poss") or 0)
            for s in ("RS", "PO"):
                a = pc(slice_of(o, s))
                listed[s][0] += a[0]
                listed[s][1] += a[1]
        row = []
        for s in SLICES:
            if s == "all":
                row.append(pc(tot))
            elif s in WINDOWS:
                row.append(pc(win.get(s)))
            else:
                row.append([round(listed[s][0], 1), listed[s][1]])
        off[pid] = row
        tp = float(tot.get("poss") or 0)
        cov[pid] = round(lposs / tp, 3) if tp > 0 else 0
    base = {"v": 1, "ytdLabel": ytd_label, "seasons": seasons, "slices": SLICES, "minPoss": MIN_POSS,
            "m": sorted(stems), "off": off, "cov": cov}

    # ---- every directional pair, from the scorers' player files -----------
    def ref(pid, slug=None):
        q = by_id.get(str(pid))
        if q:
            return [str(q["playerId"]), q["slug"], q["name"]]
        return [str(pid), slug or "", ""]

    def stem(a, b):
        s = "-vs-".join(sorted([a, b]))
        return s if s in stems else None

    def entry(scorer, o, s):
        x = slice_of(o, s)
        b = usual(off[str(scorer["playerId"])][SLICES.index(s)], x, s,
                  float((o.get("career") or {}).get("poss") or 0))
        e = {"o": ref(scorer["playerId"], scorer["slug"]), "d": ref(o["id"], o.get("slug")),
             "w": s, **line(x), "page": stem(scorer["slug"], o.get("slug") or "")}
        if not e["d"][2]:
            e["d"][2] = o.get("name") or ""
        e["b"] = b
        return e

    def swings(s, least):
        out = []
        for slug, p in players.items():
            for o in p.get("asOff") or []:
                x = slice_of(o, s)
                n = float(x.get("poss") or 0)
                if n < least:
                    continue
                e = entry(p, o, s)
                g = gap(e["poss"], e["pts"], e["b"])
                if g is None:
                    continue
                e["gap"] = round(g, 1)
                e["score"] = round(g * n / (n + SHRINK), 2)
                out.append(e)
        return out

    def frequent(s, n):
        rows = []
        for slug, p in players.items():
            for o in p.get("asOff") or []:
                if float(slice_of(o, s).get("poss") or 0) > 0:
                    rows.append((float(slice_of(o, s)["poss"]), slug, o))
        rows.sort(key=lambda r: (-r[0], r[1], r[2].get("slug") or ""))
        return [entry(players[slug], o, s) for _, slug, o in rows[:n]]

    ytd_swings = [e for e in swings("ytd", min(SWING_MINS)) if e["games"] >= SWING_GAMES]
    sw_min = swing_min(ytd_swings)
    sw_window = "ytd" if sw_min else "last3"
    sw = [e for e in ytd_swings if e["poss"] >= sw_min] if sw_min else swings("last3", MIN_POSS)
    sw_min = sw_min or MIN_POSS
    key = lambda e: (e["o"][1], e["d"][1])
    all_drops = sorted([e for e in sw if e["gap"] < 0], key=lambda e: (e["score"], key(e)))
    all_jumps = sorted([e for e in sw if e["gap"] > 0], key=lambda e: (-e["score"], key(e)))
    drops, jumps = once_each(all_drops, TOP_SWING), once_each(all_jumps, TOP_SWING)
    freq = frequent("ytd", TOP_FREQ)

    # ---- most frequent assignments per season (the filterable ranking) ----
    ranking = {"all": frequent("all", RANK_ROWS), ytd_label: frequent("ytd", RANK_ROWS)}
    past = {s: [] for s in seasons if s != ytd_label}
    for f in sorted((DATA / "m").glob("*.json")):
        m = json.loads(f.read_text(encoding="utf-8"))
        A, B = m.get("playerA") or {}, m.get("playerB") or {}
        for side, o, d in (("aGuardedByB", A, B), ("bGuardedByA", B, A)):
            for s, x in ((m.get(side) or {}).get("bySeason") or {}).items():
                if s in past and float(x.get("poss") or 0) > 0:
                    past[s].append({"o": ref(o.get("id"), o.get("slug")), "d": ref(d.get("id"), d.get("slug")),
                                    "w": s, **line(x), "page": f.stem})
    for s, rows in past.items():
        rows.sort(key=lambda e: (-e["poss"], e["o"][1], e["d"][1]))
        ranking[s] = rows[:RANK_ROWS]

    # ---- marquee: four pairs of eight different players, each with the number that earns it --
    used = set()

    def take(cands, kind, extra=None):
        for e in once_each(cands, 1, used):
            return dict({"kind": kind, "e": e}, **(extra or {}))
        return None

    day = int((meta.get("latest_game_date") or "2000-01-01").replace("-", ""))
    marquee = [take(freq, "frequent"), take(all_drops, "drop"), take(all_jumps, "jump")]
    heroes = json.loads((DATA / "hero_matchups.json").read_text(encoding="utf-8")).get("hero_matchups") or []
    hero_cands = []
    for i in range(len(heroes)):
        h = heroes[(day + i) % len(heroes)]
        best = None
        for a, b in ((h["a"], h["b"]), (h["b"], h["a"])):
            p = players.get(a)
            o = next((o for o in (p or {}).get("asOff") or [] if o.get("slug") == b), None)
            if o and (best is None or o["career"]["poss"] > best[1]["career"]["poss"]):
                best = (p, o)
        if best and best[1]["career"]["poss"] >= MIN_POSS:
            e = entry(best[0], best[1], "all")
            e["gap"] = None if e["b"] is None else round(gap(e["poss"], e["pts"], e["b"]), 1)
            hero_cands.append(e)
    marquee.append(take(hero_cands, "rivalry"))
    marquee = [m for m in marquee if m]

    # ---- featured player: one concrete finding ------------------------------
    pool = [s for s in dict.fromkeys(FEATURED_POOL) if s in players]
    featured = None
    for i in range(len(pool)):
        slug = pool[(day + i) % len(pool)]
        p = players[slug]
        cands = []
        for o in p.get("asOff") or []:
            if o["career"]["poss"] < MIN_POSS:
                continue
            e = entry(p, o, "all")
            g = gap(e["poss"], e["pts"], e["b"])
            if g is not None:
                e["gap"] = round(g, 1)
                e["score"] = round(g * e["poss"] / (e["poss"] + SHRINK), 2)
                cands.append(e)
        if not cands:
            continue
        want_drop = day % 2 == 0
        cands.sort(key=lambda e: (e["score"] if want_drop else -e["score"], e["d"][1]))
        featured = {"p": ref(p["playerId"], slug), "pos": p.get("pos") or "", "e": cands[0],
                    "kind": "drop" if cands[0]["gap"] < 0 else "jump"}
        break

    chips = [{"o": e["o"], "d": e["d"], "page": e["page"]} for e in once_each(freq + ranking["all"], 8)]

    home = {"v": 1, "ytdLabel": ytd_label, "seasons": seasons,
            "latest": meta.get("latest_game_date") or "",
            "minPoss": MIN_POSS, "swingWindow": sw_window, "swingMin": sw_min,
            "swingGames": SWING_GAMES if sw_window == "ytd" else 1, "swingCount": {"ytd": len(ytd_swings)},
            "frequent": freq, "drops": drops, "jumps": jumps,
            "marquee": marquee, "featured": featured, "ranking": ranking, "chips": chips}

    OUT.mkdir(exist_ok=True)
    changed = 0
    for name, obj in (("base.json", base), ("home.json", home)):
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=False) + "\n"
        path = OUT / name
        old = path.read_text(encoding="utf-8") if path.exists() else None
        if old == text:
            continue
        changed += 1
        if not args.check:
            path.write_text(text, encoding="utf-8", newline="\n")
    print("data/x: %s %d file(s); %d players, swings window %s at %d+ poss (%d pairs this season at %d+)"
          % ("would change" if args.check else "changed", changed, len(off), sw_window,
             sw_min, len(ytd_swings), min(SWING_MINS)))
    return 1 if (args.check and changed) else 0


if __name__ == "__main__":
    raise SystemExit(main())
