#!/usr/bin/env python3
"""The homepage's lists (build/build_derived.py) on made-up seasons.   python build/test_derived.py"""
import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_derived as d    # noqa: E402

fails, passes = [], 0


def check(name, cond, detail=""):
    global passes
    if cond:
        passes += 1
    else:
        fails.append("%s %s" % (name, detail))


def e(o, x, poss=60.0, games=2):
    return {"o": ["", o, o], "d": ["", x, x], "poss": poss, "games": games}


# ---- the minimum: the highest of 100, 75, 50 that leaves 100 pairs with 2 games -----
def many(n100, n75, n50, games=2):
    return [e("a", "b", p, games) for p, n in ((100, n100), (75, n75), (50, n50)) for _ in range(n)]


check("100 when 100 pairs reach it", d.swing_min(many(100, 5, 5)) == 100)
check("75 when 99 do", d.swing_min(many(99, 1, 0)) == 75)
check("50 when 75 leaves 99", d.swing_min(many(9, 90, 1)) == 50)
check("none when 50 leaves 99", d.swing_min(many(9, 90, 0)) is None)
check("a pair with one game does not count", d.swing_min(many(200, 0, 0, games=1)) is None)

# ---- each player once -------------------------------------------------------------
got = d.once_each([e("a", "b"), e("b", "c"), e("c", "a"), e("d", "a"), e("d", "e"), e("f", "g")], 2)
check("once as scorer or defender", [(x["o"][1], x["d"][1]) for x in got] == [("a", "b"), ("d", "e")], got)


# ---- a whole build --------------------------------------------------------------------
def build(rows, career=1):
    """rows: (scorer, defender, games, poss, pts) this season. Everybody scores 100 per 100 on
    2000 possessions against others. Returns home.json."""
    tmp = Path(tempfile.mkdtemp())
    names = sorted({x for r in rows for x in r[:2]})
    pid = {n: str(i + 1) for i, n in enumerate(names)}
    for x in ("p", "m"):
        (tmp / "data" / x).mkdir(parents=True)
    for n in names:
        off = []
        for o, x, g, poss, pts in rows:
            if o == n:
                s = {"games": g, "poss": poss, "pts": pts}
                c = {"games": g, "poss": poss * career, "pts": pts * career}
                off.append({"id": pid[x], "slug": x, "name": x, "career": c, "byPhase": {},
                            "byWindow": {"ytd": s, "last3": c, "last5": c}})
        tot = {"poss": 2000 + sum(r["career"]["poss"] for r in off), "pts": 2000 + sum(r["career"]["pts"] for r in off)}
        (tmp / "data/p" / (n + ".json")).write_text(json.dumps({"playerId": pid[n], "slug": n, "name": n, "asOff": off, "asDef": [],
            "career": {"asOff": tot, "asOffByWindow": {"ytd": tot, "last3": tot, "last5": tot}}}))
    (tmp / "data/meta.json").write_text(json.dumps({"seasons_loaded": ["2026-27", "2025-26"], "ytd_label": "2026-27", "latest_game_date": "2026-12-28"}))
    (tmp / "data/player_index.json").write_text(json.dumps([{"playerId": pid[n], "slug": n, "name": n} for n in names]))
    (tmp / "data/hero_matchups.json").write_text("{}")
    with mock.patch.object(d, "DATA", tmp / "data"), mock.patch.object(d, "OUT", tmp / "data/x"), \
            mock.patch.object(sys, "argv", ["x"]), contextlib.redirect_stdout(io.StringIO()):
        d.main()
    out = json.loads((tmp / "data/x/home.json").read_text())
    shutil.rmtree(tmp)
    return out


def players(entries):
    return [x[1] for y in entries for x in (y["o"], y["d"])]


# 60 pairs of different players under his usual rate and 60 over it, 2 games and 60 possessions.
season = [("lo%02d" % i, "dl%02d" % i, 2, 60.0, 10 + i % 40) for i in range(60)] + \
         [("hi%02d" % i, "dh%02d" % i, 2, 60.0, 70 + i % 40) for i in range(60)]
extra = [("star", "one-game", 1, 90.0, 0), ("star", "under", 3, 49.9, 0),        # one game; under the minimum
         ("star", "stopper", 3, 99.0, 0), ("other", "stopper", 3, 79.0, 1), ("star", "third", 3, 78.0, 2)]
h = build(season + extra)
check("this season at 50", (h["swingWindow"], h["swingMin"], h["swingGames"], h["minPoss"]) == ("ytd", 50, 2, 100))
check("both lists have 8", (len(h["drops"]), len(h["jumps"])) == (8, 8))
for k in ("drops", "jumps"):
    check(k + ": each player once", len(set(players(h[k]))) == 16, players(h[k]))
    check(k + ": 50+ possessions and 2+ games", all(x["poss"] >= 50 and x["games"] >= 2 for x in h[k]))
first = h["drops"][0]
check("the biggest drop leads and takes both players", (first["o"][1], first["d"][1]) == ("star", "stopper"))
check("the formula: gap x n / (n + 600)", all(abs(x["score"] - x["gap"] * x["poss"] / (x["poss"] + 600)) < 0.02 for x in h["drops"] + h["jumps"]), first)
check("one game or 49.9 possessions stay out", not {"one-game", "under"} & set(players(h["drops"] + h["jumps"])))
check("matchups to know: each player once", len(set(players([m["e"] for m in h["marquee"]]))) == 2 * len(h["marquee"]) >= 6)
check("quick picks: 8, each player once", len(h["chips"]) == 8 and len(set(players(h["chips"]))) == 16)
check("most frequent still repeats players", [x["o"][1] for x in h["frequent"][:3]] == ["star", "star", "other"])

early = build(season[:20] + season[60:80], career=3)
check("early in a season: the last three seasons at 100", (early["swingWindow"], early["swingMin"], early["swingGames"]) == ("last3", 100, 1))
check("and 8 in each", len(early["drops"]) == len(early["jumps"]) == 8)

# ---- the note on the page ------------------------------------------------------------
if shutil.which("node"):
    js = ("const fs=require('fs'),vm=require('vm'),c={console};c.globalThis=c;vm.createContext(c);"      # as in bake.mjs
          "vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),c);Object.assign(c.MU.env,{root:'/',ytd:'2026-27',"
          "seasons:['2026-27'],pages:new Set(),index:new Set(),heads:{}});"
          "process.stdout.write(c.MU.renderHome(JSON.parse(fs.readFileSync(0,'utf8'))))")
    r = lambda x: subprocess.run(["node", "-e", js, str(HERE.parent / "assets/mu.js")], input=json.dumps(x), capture_output=True, text=True)
    a, b = r(h), r(early)
    check("the note states the minimum in use", "Minimum: 50 possessions and 2 games." in a.stdout, a.stderr[-300:])
    check("and the other one", "Minimum: 100 possessions. " in b.stdout and "use the last three seasons" in b.stdout, b.stderr[-300:])
    block = a.stdout[a.stdout.index('id="swH"'):a.stdout.index('id="rankH"')]
    check("possessions on every row", block.count(" poss.</small>") == 16, block.count(" poss.</small>"))

if fails:
    print("FAIL %d of %d" % (len(fails), passes + len(fails)))
    for x in fails:
        print("  - " + x)
    sys.exit(1)
print("all %d checks passed" % passes)
