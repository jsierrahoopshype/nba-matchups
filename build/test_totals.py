#!/usr/bin/env python3
"""Offline tests for the daily build from data/totals/ (build_from_totals.py), the PC's one-time
export and backup (pc_export.py, pc_backup.py) and the watchdog on the site's data. Made-up
numbers in a temporary folder; no network, nothing in the repo is touched.

    python build/test_totals.py
"""

import argparse
import contextlib
import copy
import gzip
import hashlib
import io
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_from_totals as b    # noqa: E402
import fetch_matchup_data as f   # noqa: E402
import pc_backup as pb           # noqa: E402
import pc_export as px           # noqa: E402
import playoff_games as pg       # noqa: E402
import refresh_watchdog as wd    # noqa: E402
import totals as t               # noqa: E402

fails, passes = [], 0


def check(name, cond, detail=""):
    global passes
    if cond:
        passes += 1
    else:
        fails.append("%s %s" % (name, detail))


def refused(fn, exc=(b.Refused, SystemExit)) -> str:
    try:
        fn()
    except exc as why:
        return str(why)
    return ""


tmp = Path(tempfile.mkdtemp())
REPO, TOTALS, EXPORT = tmp / "repo", tmp / "repo" / "data" / "totals", tmp / "export"
for d in ("data/p", "data/m", "data/totals"):
    (REPO / d).mkdir(parents=True)
t.REPO = b.REPO = f.REPO = REPO
t.TOTALS = TOTALS
b.SOURCES = REPO / "data" / "sources.json"
pb.COMPARE = TOTALS / "nba-compare.json"

NAMES = {"1": "Al One", "2": "Bo Two", "3": "Cy Three", "4": "New Four"}


def cell(poss, pts, games=1):
    return {"games": games, "poss": float(poss), "pts": pts, "fgm": pts // 2, "fga": pts, "fg3m": 0, "fg3a": 1,
            "ftm": 0, "fta": 0, "ast": 1, "tov": 0}


def past(season, phase, cells):
    t.write_text(TOTALS / ("%s-%s.csv.gz" % (season, phase)), t.dump(cells))


SEASONS = [f.season_label(y) for y in range(2017, 2026)]
for i, s in enumerate(SEASONS):
    past(s, "RS", {("1", "2"): cell(20.5 + i, 10), ("2", "1"): cell(15.1, 6), ("3", "1"): cell(3.3, 2)})
    past(s, "PO", {("1", "2"): cell(5.2, 4)})
t.write_json(TOTALS / "players.json", {"1": ["Al One", "Spain", "es", "G"], "2": ["Bo Two", "USA", "us", "F"],
                                       "3": ["Cy Three", "USA", "us", "C"]}, indent=0)
t.write_json(TOTALS / "live.json", {"live": True})

# Every game has the same three pairs. Game n gives n points, so a lost or doubled game shows.
GAMES = {"a": ("0022600001", "2026-12-20", 1), "b": ("0022600002", "2026-12-21", 2), "c": ("0022600003", "2026-12-22", 4),
         "d": ("0022600004", "2026-12-23", 8), "e": ("0022600005", "2026-12-28", 16)}
PAIRS = [("1", "2"), ("2", "1"), ("3", "4")]


def total(ids, bump=0):
    return t.add(*[{p: cell(4.1, GAMES[g][2] + bump) for p in PAIRS} for g in ids])


def make_export(have="abce", waiting="d", season="2026-27", folder=EXPORT, until_bump=0):
    d = folder / season
    d.mkdir(parents=True, exist_ok=True)
    games = [{"id": g, "nba_id": GAMES[g][0], "date": GAMES[g][1], "game": "AAA @ BBB", "phase": "RS",
              "part": "until" if GAMES[g][1] <= "2026-12-21" else "after", "rows": 3} for g in have]
    files = {}
    texts = {"until.csv": t.dump(total([g for g in have if g in "ab"], until_bump)),
             "after.csv": t.dump(total([g for g in have if g not in "ab"])), "po.csv": t.dump({}),
             "players.json": json.dumps({k: [v, "USA", "G"] for k, v in NAMES.items()})}
    for n, x in texts.items():
        (d / n).write_text(x, encoding="utf-8", newline="\n")
        files[n] = {"sha256": hashlib.sha256(x.encode()).hexdigest()}
    m = {"season": season, "cutoff": "2026-12-21", "through": max(g["date"] for g in games), "games_counted": len(games),
         "games": games, "files": files,
         "waiting": [{"id": g, "nba_id": GAMES[g][0], "date": GAMES[g][1], "game": "AAA @ BBB", "phase": "RS", "why": "x"} for g in waiting],
         "left_out": [{"id": "z", "nba_id": "0062600001", "date": "2026-12-11", "game": "SAS @ BOS", "phase": "RS", "why": "NBA Cup Championship"}]}
    (d / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    return d


def make_base(bump=100):
    """NBA.com's corrected numbers: different points from Ball Don't Lie's."""
    t.write_text(TOTALS / "base-2026-27.csv.gz", t.dump(total("ab", bump)))
    t.write_json(TOTALS / "base-2026-27.json", {"season": "2026-27", "cutoff": "2026-12-21",
                                                "games": {GAMES[g][0]: GAMES[g][1] for g in "ab"}})


def run(catch=False, today="2026-12-29", export=EXPORT):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            rc = b.run(export, catch, today)
        except (SystemExit, b.Refused) as e:
            return "stop", str(e)
    return rc, out.getvalue()


def tree():
    return {str(p.relative_to(REPO)): p.read_bytes() for p in sorted(REPO.rglob("*")) if p.is_file()}


def sources():
    return json.loads(b.SOURCES.read_text())


def ytd(off, dfn):
    rows = json.loads((REPO / "data/p" / (f.slugify(NAMES[off]) + ".json")).read_text())["asOff"]
    return next(r for r in rows if r["id"] == dfn)["byWindow"]["ytd"]["pts"]


# Pages that exist today: two players and one pair, plus the shared files.
for name, pid in (("al-one", "1"), ("bo-two", "2")):
    (REPO / "data/p" / (name + ".json")).write_text(json.dumps({"playerId": pid, "name": NAMES[pid], "asOff": [], "asDef": []}))
(REPO / "data/m/al-one-vs-bo-two.json").write_text(json.dumps({"playerA": {"id": "1", "name": "Al One"}, "playerB": {"id": "2", "name": "Bo Two"}}))
(REPO / "data/player_index.json").write_text("[]")
(REPO / "data/meta.json").write_text(json.dumps({"generated_at": 5, "ytd_label": "2026-27", "latest_game_date": "2026-12-22", "keep": 1}))
(REPO / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n  <url>\n    <loc>https://hoopsmatic.com/matchups/</loc>\n  </url>\n</urlset>\n')

# ---- 1. nothing without the base; not live ----------------------------------
make_export()
before = tree()
rc, out = run()
check("no base yet: nothing written", rc == 1 and tree() == before, out)
t.write_json(TOTALS / "live.json", {"live": False})
check("not live: exit 4", run()[0] == 4)
t.write_json(TOTALS / "live.json", {"live": True})

# ---- 2. the season: base + Ball Don't Lie, one game waiting -------------------
make_base()
rc, out = run()
s = sources()
check("first build works", rc == 0, out)
check("each source's games", s["games_by_source"] == {"Ball Don't Lie": 2, "NBA.com": 2} and len(s["waiting"]) == 1, s["games_by_source"])
check("total equals finished games", s["finished_games"] == 5 == len(s["games"]) + len(s["waiting"]))
check("base points + BDL points, once each", ytd("1", "2") == (101 + 102) + 4 + 16, ytd("1", "2"))
check("a game missing for 3 days is asked for", list(json.loads((TOTALS / "wanted.json").read_text())["games"]) == ["0022600004"])
page = json.loads((REPO / "data/m/al-one-vs-bo-two.json").read_text())
one = json.loads((REPO / "data/p/al-one.json").read_text())
row = next(r for r in one["asOff"] if r["id"] == "2")
side = page["aGuardedByB"]
by = side["bySeason"].values() if isinstance(side["bySeason"], dict) else side["bySeason"]
check("career = sum of the seasons (pair)", side["career"]["pts"] == sum(x["pts"] for x in by) == 9 * 14 + 223)
check("career = 9 past seasons + this one", row["career"]["pts"] == 9 * 14 + 223, row["career"]["pts"])
check("under 10 possessions is not listed", not any(r["id"] == "3" and r["career"]["poss"] < 10 for r in one["asDef"]))
check("position and country from the PC's list", (one["country"], one["iso"], one["pos"]) == ("Spain", "es", "G"))
meta = json.loads((REPO / "data/meta.json").read_text())
check("meta: date and games", (meta["latest_game_date"], meta["games_ytd"], meta["keep"]) == ("2026-12-28", 4, 1), meta)
check("the waiting game is listed apart", [g["date"] for g in meta["waiting"]] == ["2026-12-23"], meta)

saved = b.SOURCES.read_bytes()
b.SOURCES.unlink()
(REPO / "data/meta.json").write_text(json.dumps(dict(meta, games_ytd=5)))
now = tree()
rc, out = run()
check("first build: never fewer games than the PC published", rc == 1 and "from 5 to 4" in out and tree() == now, out)
b.SOURCES.write_bytes(saved)
(REPO / "data/meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False))

# ---- 3. a second run changes nothing ----------------------------------------
before = tree()
rc, out = run()
check("second run changes nothing", rc == 0 and tree() == before, [k for k, v in tree().items() if before.get(k) != v])
check("and stops at once", out.strip() == "Nothing new since the last build.", out)
check("nor does a full build on the same data", run(catch=True)[1].count("Data files changed: 0 player, 0 pair") == 1
      and {k for k, v in tree().items() if before.get(k) != v} == {"data/sources.json"})      # the check's own date


def stops(today="2026-12-29"):
    return "Nothing new since" in run(today=today)[1]


def touched(path, new):
    """Does a run stop at once after this file changed? Then everything back as it was."""
    was, all_was = path.read_bytes(), tree()
    path.write_bytes(new)
    try:
        return stops()
    finally:
        path.write_bytes(was)
        for k, v in all_was.items():
            (REPO / k).write_bytes(v)


run()
check("it stops again", stops())
meta_now = json.loads((REPO / "data/meta.json").read_text())
check("not after somebody else published", not touched(REPO / "data/meta.json", json.dumps(dict(meta_now, generated_at=9)).encode()))
check("not when a past season changed", not touched(TOTALS / "base-2026-27.json", (TOTALS / "base-2026-27.json").read_bytes() + b"\n"))
m_now = EXPORT / "2026-27" / "manifest.json"
check("not with a different export", not touched(m_now, m_now.read_bytes() + b"\n"))
want_now = (TOTALS / "wanted.json").read_bytes()
t.write_json(TOTALS / "wanted.json", {"games": {}})
check("not when a waiting game must now be asked for", not stops() and (TOTALS / "wanted.json").read_bytes() == want_now)
for k, v in before.items():
    (REPO / k).write_bytes(v)

# ---- 4. a bad export keeps the good data --------------------------------------
d = make_export()
good = {p.name: p.read_bytes() for p in d.iterdir()}


def spoil(name, fn):
    make_export()
    fn()
    rc, out = run()
    check("%s: good data stays" % name, rc == 0 and "not used" in out and tree() == before, out)


spoil("missing manifest", lambda: (d / "manifest.json").unlink())
spoil("missing file", lambda: (d / "after.csv").unlink())
spoil("cut-off file", lambda: (d / "after.csv").write_bytes(good["after.csv"][:-20]))
spoil("a game gone", lambda: make_export(have="abc", waiting="d"))
spoil("an earlier season", lambda: (make_export(season="2025-26"), (d / "manifest.json").unlink()))
import shutil  # noqa: E402
shutil.rmtree(EXPORT / "2025-26")


def wrong_rows():
    m = json.loads((d / "manifest.json").read_text())
    m["games"][0]["rows"] = 99
    (d / "manifest.json").write_text(json.dumps(m))


spoil("numbers that do not add up to the games", wrong_rows)
rc, out = run(export=tmp / "nowhere")
check("no export at all: good data stays", rc == 0 and tree() == before, out)
make_export()
meta2 = dict(meta, latest_game_date="2026-12-30")
(REPO / "data/meta.json").write_text(json.dumps(meta2))
now = tree()
rc, out = run()
check("never an older last game", rc == 1 and tree() == now, out)
(REPO / "data/meta.json").write_bytes(before["data/meta.json"])

# The date and the number of games are those in the numbers, never those only known to be over.
keep_all = {p: p.read_bytes() for p in list((REPO / "data").rglob("*")) if p.is_file()}
pts = ytd("1", "2")
make_export()
m5 = json.loads((d / "manifest.json").read_text())
m5["waiting"].append(dict(m5["waiting"][0], id="999", nba_id="0022600999", date="2026-12-29"))
(d / "manifest.json").write_text(json.dumps(m5))
rc, out = run()
mt5 = json.loads((REPO / "data/meta.json").read_text())
inside = {g["date"] for g in sources()["games"]}
check("a newer game without numbers moves neither the date nor the count", rc == 0 and ytd("1", "2") == pts and
      (mt5["latest_game_date"], mt5["games_ytd"]) == (max(inside), len(sources()["games"])) == ("2026-12-28", 4), mt5)
check("it is on the waiting list", [g["date"] for g in mt5["waiting"]] == ["2026-12-23", "2026-12-29"], mt5)
for p, raw in keep_all.items():
    p.write_bytes(raw)
make_export()

# ---- 5. a missing game filled from the PC, then answered by Ball Don't Lie -----
ROW = [[p[0], p[1]] + [cell(4.1, 8)[k] for k in t.KEYS] for p in PAIRS]
FILL = {"game_id": "0022600004", "date": "2026-12-23", "phase": "RS", "names": NAMES, "columns": list(t.HEADER), "rows": ROW}
t.write_json(TOTALS / "nba-games/0022600004.json", FILL)
rc, out = run()
s = sources()
check("the fill counts once", ytd("1", "2") == 231 and s["games_by_source"].get("NBA.com (this game only)") == 1 and not s["waiting"], out)
make_export(have="abcde", waiting="")
rc, out = run()
s = sources()
check("Ball Don't Lie has it now: the fill is not added again",
      ytd("1", "2") == 231 and s["games_by_source"] == {"Ball Don't Lie": 3, "NBA.com": 2} and len(s["games"]) == 5, out)
t.write_json(TOTALS / "nba-games/0022600004.json", dict(FILL, date="2026-12-24"))
make_export()
cur = b.compose(b.load_export(d), b.load_base("2026-27"), b.NBA, b.load_fills("2026-27"))
check("a fill for another date is not used", len(cur["waiting"]) == 1)
t.write_json(TOTALS / "nba-games/0022600004.json", FILL)
# Ball Don't Lie does not list the game at all
make_export(have="abce", waiting="")
cur = b.compose(b.load_export(d), b.load_base("2026-27"), b.NBA, b.load_fills("2026-27"))
check("a game Ball Don't Lie does not list comes from the PC", len(cur["games"]) == 5 and cur["RS"][("1", "2")]["pts"] == 231)
# base and export disagree on what is before the cutoff
info = b.load_base("2026-27")
short = {"cells": info["cells"], "info": dict(info["info"], games={"0022600001": "2026-12-20"})}
check("a game the base does not have stops the build", "not in the frozen base" in refused(
    lambda: b.compose(b.load_export(d), short, b.NBA, {})))

# ---- 6. Ball Don't Lie catches up (simulated corrected data) ------------------
make_export(have="abcde", waiting="")
run()
n0 = tree()
rc, out = run(catch=True, today="2027-01-04")
check("not caught up: stays on NBA.com", sources()["base"]["source"] == b.NBA and ytd("1", "2") == 231 and "0.00%" in out, out)
make_export(have="acde", waiting="b", until_bump=100)
check("a missing game blocks the switch", not b.catch_up(b.load_export(d), b.load_base("2026-27"))["ready"])
make_export(have="abcde", waiting="", until_bump=100)
rc, out = run(catch=False, today="2027-01-10")
check("the switch waits for the weekly check", sources()["base"]["source"] == b.NBA)
rc, out = run(catch=True, today="2027-01-11")
s = sources()
check("caught up: the games change source, the numbers do not",
      s["base"]["source"] == b.BDL and s["base"]["switched"] == "2027-01-11" and ytd("1", "2") == 231
      and s["games_by_source"] == {"Ball Don't Lie": 5}, out)
before = tree()
rc, out = run(today="2027-01-12")
check("and it stays there, with nothing to commit", rc == 0 and tree() == before, out)
one_off = {("1", str(i)): cell(5, 2) for i in range(100, 200)}
almost = copy.deepcopy(one_off)
almost[("1", "100")]["poss"] += 0.2
check("possessions within 0.2 are identical", t.compare(one_off, almost)["pct"] == 100)
almost[("1", "100")]["poss"] += 0.1
almost[("1", "101")]["pts"] += 1
check("98 of 100 is not enough", t.compare(one_off, almost)["pct"] == 98.0)

# ---- 7. a new season ----------------------------------------------------------
new = tmp / "next"
GAMES["n"] = ("0022700001", "2027-10-20", 32)
nd = make_export(have="n", waiting="", season="2027-28", folder=new)
m = json.loads((nd / "manifest.json").read_text())
m["cutoff"] = None
(nd / "manifest.json").write_text(json.dumps(m))
rc, out = run(export=new, today="2027-10-21")
s = sources()
check("new season: last one is stored whole", rc == 0 and t.read(TOTALS / "2026-27-RS.csv.gz")[("1", "2")]["pts"] == 231, out)
check("new season: career still adds up", ytd("1", "2") == 32 and s["season"] == "2027-28" and "2026-27" in s["seasons"])
before = tree()
run(export=new, today="2027-10-22")
check("new season: second run changes nothing", tree() == before)

# a counted game turns out not to count (Cup final, play-in)
old = {"manifest": {"season": "2027-28", "cutoff": None, "games": [{"id": "n"}, {"id": "o"}]}}
new_m = {"season": "2027-28", "cutoff": None, "games": [{"id": "n"}], "left_out": [{"id": "o"}]}
check("a counted game may move to left out", not refused(lambda: b.check_not_shorter({"manifest": new_m}, old)))
check("but not vanish", refused(lambda: b.check_not_shorter({"manifest": dict(new_m, left_out=[])}, old)))

# ---- 7b. what is published never shrinks, whoever published it last ---------------------
g2 = {"nba_id": None, "bdl_id": "o", "date": "2027-10-22", "game": "x", "phase": "RS", "source": b.BDL}
src, mt = sources(), json.loads((REPO / "data/meta.json").read_text())
now = tree()
(REPO / "data/meta.json").write_text(json.dumps(dict(mt, games_ytd=9)))
rc, out = run(export=new, today="2027-10-22")
check("after going back to the PC, its number counts, not the old list", rc == 1 and "from 9 to 1" in out, out)
b.SOURCES.write_text(json.dumps(dict(src, games=src["games"] + [g2])))
(REPO / "data/meta.json").write_text(json.dumps(dict(mt, games_ytd=2, latest_game_date="2027-10-22")))
rc, out = run(export=new, today="2027-10-23")
check("a game that vanishes blocks", rc == 1, out)
m["left_out"] = [{"id": "o", "nba_id": "0062700001", "date": "2027-10-22", "game": "x", "phase": "RS", "why": "NBA Cup Championship"}]
(nd / "manifest.json").write_text(json.dumps(m))
rc, out = run(export=new, today="2027-10-23")
check("the newest game may leave when it does not count, even with an id it lacked", rc == 0 and len(sources()["games"]) == 1, out)

m["games"][0].update(phase="PO", part="po")
as_after, as_po = (nd / "after.csv").read_text(), (nd / "po.csv").read_text()
for n, x in (("after.csv", as_po), ("po.csv", as_after)):
    (nd / n).write_text(x, encoding="utf-8", newline="\n")
    m["files"][n] = {"sha256": hashlib.sha256(x.encode()).hexdigest()}
(nd / "manifest.json").write_text(json.dumps(m))
rc, out = run(export=new, today="2027-10-24")
check("a game relabelled from regular season to playoffs does not freeze the build", rc == 0 and ytd("1", "2") == 32, out)
s = sources()
b.SOURCES.write_text(json.dumps(dict(s, made_from="", games=s["games"] + [dict(g2, date="2027-10-19", bdl_id="q")])))
rc, out = run(export=new, today="2027-10-24")
check("fewer games in total than the list online: refused", rc == 1 and "from 2 to 1" in out, out)
b.SOURCES.write_text(json.dumps(s))

# ---- 8. files ---------------------------------------------------------------
p = tmp / "x.csv.gz"
cells = {("9", "10"): cell(12.3, 4), ("9", "2"): cell(7, 0)}
check("write, then no rewrite", t.write_text(p, t.dump(cells)) and not t.write_text(p, t.dump(cells)))
p.write_bytes(gzip.compress(t.dump(cells).encode(), 1, mtime=0))
check("same content, other compression: untouched", not t.write_text(p, t.dump(cells)))
check("read back", t.read(p) == cells)
check("a pair listed twice is refused", "twice" in refused(lambda: t.parse(t.dump(cells) + t.dump(cells).splitlines()[1] + "\n"), ValueError))

# ---- 9. the PC's one-time export ------------------------------------------------
cache = tmp / "cache"
pg.save_strategy(cache, orientation="outer_is_offense", orientation_source="verified")
T2 = tmp / "pc" / "totals"
t.TOTALS, keep = T2, t.TOTALS


def payload(gid, pts):
    st = {k: 0 for k in pg.V3_TO_SEASON}
    st.update({k: v for k, v in (("partialPossessions", 4.1), ("playerPoints", pts)) if k in st})
    side = lambda o, i: {"players": [{"personId": o, "firstName": "P", "familyName": str(o),   # noqa: E731
                                      "matchups": [{"personId": i, "firstName": "P", "familyName": str(i), "statistics": st}]}]}
    return {"boxScoreMatchups": {"gameId": gid, "homeTeam": side(1, 2), "awayTeam": side(2, 1)}}


asked = []


def http(url, params, timeout, retries, delay):
    if "leaguegamelog" in url:
        return {"resultSets": [{"name": "LeagueGameLog", "headers": ["GAME_ID", "GAME_DATE", "PLAYER_ID", "MATCHUP"],
                                "rowSet": [[g[0], g[1], 1, "AAA @ BBB"] for k, g in GAMES.items() if k != "n"]
                                + [["0062600001", "2026-12-11", 1, "SAS @ BOS"]]}]}
    asked.append(params["GameID"])
    return payload(params["GameID"], {g[0]: g[2] for g in GAMES.values()}[params["GameID"]])


args = argparse.Namespace(refresh=False, delay=0, retries=1, retry_delay=0, timeout=1, empty_retries=1)
got = pg.parse_game(payload("0022600001", 3))
check("the made-up game parses", len(got) == 2 and "playerPoints" in got[0]["stats"], got[:1])
pairs = {("1", "2"): {("2025-26", "RS"): cell(9.9, 3), ("2025-26", "PO"): cell(1.1, 0),
                      ("2026-27", "RS"): dict(cell(8.2, 3, 2), fgm=0, fga=0, fg3a=0, ast=0)},
         ("2", "1"): {("2026-27", "RS"): dict(cell(8.2, 3, 2), fgm=0, fga=0, fg3a=0, ast=0)}}
players = {"1": {"name": "Al One", "country": "Spain", "iso": "es", "pos": "G"}, "2": {"name": "Bo Two"}}
with contextlib.redirect_stdout(io.StringIO()) as o:
    px.export_once(pairs, players, ["2025-26", "2026-27"], cache, args, http)
base = b.load_base("2026-27")
check("base: every game up to the cutoff, none after, no Cup final", base and sorted(base["info"]["games"]) == ["0022600001", "0022600002"], o.getvalue())
check("base: the sum of those games", base["cells"][("1", "2")]["pts"] == 3 and base["cells"][("1", "2")]["poss"] == 8.2)
check("base: checked against NBA.com's own totals", base["info"]["check"]["identical"] == base["info"]["check"]["pairs"] == 2, base["info"]["check"])
check("past season: a pair under 10 possessions is stored", t.read(T2 / "2025-26-RS.csv.gz")[("1", "2")]["poss"] == 9.9)
check("the season in progress is not stored as a past one", not (T2 / "2026-27-RS.csv.gz").exists())
n, files = len(asked), {p: p.read_bytes() for p in T2.iterdir()}
with contextlib.redirect_stdout(io.StringIO()):
    px.export_once(pairs, players, ["2025-26", "2026-27"], cache, args, http)
check("once: the next run asks for nothing and writes nothing", len(asked) == n and files == {p: p.read_bytes() for p in T2.iterdir()})
with contextlib.redirect_stdout(io.StringIO()) as o:
    px.export_once(None, players, ["2024-25", "2025-26", "2026-27"], cache, args, http)
check("a problem in it never reaches the refresh", "stopped (" in o.getvalue(), o.getvalue())
with contextlib.redirect_stdout(io.StringIO()):
    wrote = px.fetch_games({"0022600004": "2026-12-23"}, cache, args, http, {"0022600004": "AAA @ BBB"})
fill = t.load_json(T2 / "nba-games/0022600004.json")
check("one game, that game only", wrote == ["0022600004"] and fill["game_id"] == "0022600004" and fill["date"] == "2026-12-23"
      and [r[:5] for r in fill["rows"]] == [["1", "2", 1, 4.1, 8], ["2", "1", 1, 4.1, 8]], fill)
t.TOTALS = keep

# ---- 10. what the PC's backup asks for --------------------------------------------
nba = {"00226000%02d" % i: ("2027-01-%02d" % i, "AAA @ BBB") for i in range(1, 11)}
src = {"games": [{"nba_id": g} for g in list(nba)[:7]]}
check("3 games missing, none asked for: nothing", pb.to_fetch(nba, src, {}, "2027-01-10") == {})
check("a wanted game", pb.to_fetch(nba, src, {"0022600008": "x"}, "2027-01-10") == {"0022600008": "2027-01-08"})
src = {"games": [{"nba_id": g} for g in list(nba)[:4]]}
check("5 games older than yesterday: Ball Don't Lie is down, all of them", len(pb.to_fetch(nba, src, {}, "2027-01-10")) == 6)
check("today's games are not asked for", "0022600010" not in pb.to_fetch(nba, src, {}, "2027-01-09"))

# ---- 10b. the PC's folder after the switch (real git, local folders) -------------------
import subprocess  # noqa: E402


def sh(cwd, *a):
    r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, capture_output=True, text=True)
    return r.stdout.strip()


hub, pc, gha = tmp / "hub.git", tmp / "pcrepo", tmp / "gha"
sh(tmp, "init", "-q", "--bare", "-b", "main", str(hub))
sh(tmp, "clone", "-q", str(hub), str(gha))
sh(gha, "checkout", "-q", "-b", "main")
(gha / "data/totals").mkdir(parents=True)
(gha / "data/totals/live.json").write_text('{"live": false}')
(gha / "data/x.json").write_text("1")
(gha / "tool.py").write_text("1")
sh(gha, "add", "-A"), sh(gha, "commit", "-qm", "a"), sh(gha, "push", "-q", "origin", "main")
sh(tmp, "clone", "-q", str(hub), str(pc))
for k, v in (("user.name", "t"), ("user.email", "t@t")):
    sh(pc, "config", k, v)
(pc / "data/x.json").write_text("from the PC")
sh(pc, "commit", "-qam", "data the PC could not push")
(gha / "data/totals/live.json").write_text('{"live": true}')
(gha / "data/x.json").write_text("from Ball Don't Lie")
sh(gha, "commit", "-qam", "live"), sh(gha, "push", "-q", "origin", "main")
t.REPO, t.TOTALS = pc, pc / "data/totals"
check("live is read from GitHub, not from a PC that could not pull", t.site_is_live() and '"live": false' in (pc / "data/totals/live.json").read_text())
import daily_refresh as dr  # noqa: E402
dr.REPO, dr.STATUS = pc, pc / "build/refresh-status.json"
(pc / "build").mkdir()
check("the old path does not push over it", dr.push_status({"ran_at": "2027-01-01"}) is False and sh(gha, "ls-remote", "origin", "main").split()[0] == sh(gha, "rev-parse", "HEAD"))
said = []
(pc / "data/x.json").write_text("half-written refresh")
check("the PC's folder lines up with GitHub", pb.line_up(said.append, "x") and (pc / "data/x.json").read_text() == "from Ball Don't Lie" and sh(pc, "status", "--porcelain", "-uno") == "")
check("its unpushed commits are kept", "unpushed-" in sh(pc, "branch") and "unpushed-" in "".join(said) and sh(pc, "stash", "list") != "")
(pc / "data/totals/nba-games").mkdir()
(pc / "data/totals/nba-games/1.json").write_text("1")
sh(pc, "add", "data/totals/nba-games"), sh(pc, "commit", "-qm", "fill")
check("an unpushed fill stays for the next push", pb.line_up(said.append, "x") and (pc / "data/totals/nba-games/1.json").exists())
(pc / "tool.py").write_text("someone is editing")
check("someone's own edit: nothing is touched", not pb.line_up(said.append, "x") and (pc / "tool.py").read_text() == "someone is editing")
t.REPO, t.TOTALS = REPO, keep

# ---- 10c. the switch happens in the middle of a PC run --------------------------------


def hub_main():
    return sh(gha, "ls-remote", "origin", "main").split()[0]


def fresh(name, live_first="false"):
    """(GitHub, the PC, a PC refresh commit that would replay cleanly on top of the switch)."""
    global gha
    h, c, gha = tmp / (name + ".git"), tmp / (name + "-pc"), tmp / (name + "-gha")
    sh(tmp, "init", "-q", "--bare", "-b", "main", str(h))
    sh(tmp, "clone", "-q", str(h), str(gha))
    sh(gha, "checkout", "-q", "-b", "main")
    (gha / "data/totals").mkdir(parents=True)
    (gha / "data/totals/live.json").write_text('{"live": %s}' % live_first)
    (gha / "data/x.json").write_text("1")
    (gha / "tool.py").write_text("1")
    sh(gha, "add", "-A"), sh(gha, "commit", "-qm", "a"), sh(gha, "push", "-q", "origin", "main")
    sh(tmp, "clone", "-q", str(h), str(c))
    for k, v in (("user.name", "t"), ("user.email", "t@t")):
        sh(c, "config", k, v)
    (c / "build").mkdir()
    dr.REPO, dr.STATUS = c, c / "build/refresh-status.json"
    t.REPO, t.TOTALS = c, c / "data/totals"
    return c


def flip():
    (gha / "data/totals/live.json").write_text('{"live": true}')
    sh(gha, "commit", "-qam", "live"), sh(gha, "push", "-q", "origin", "main")


HERE_B = Path(b.__file__).resolve().parent
bat = (HERE_B / "weekly-refresh.bat").read_text(encoding="ascii")
retry = next(x for x in bat.splitlines() if "git pull --rebase" in x)
check("the .bat asks between the rebase and the push", retry.index("--rebase") < retry.index("--may-publish") < retry.index("git push"))


check("after a refusal it never says to push by hand", bat.index("Nothing to do by hand") < bat.index("push it by hand with"))


def bat_push(c):
    """weekly-refresh.bat's step 6, its own line run by sh."""
    first = subprocess.run(["git", "push", "-q"], cwd=c, capture_output=True).returncode
    if first:
        line = retry.strip().replace('>> "%LOG%" 2>&1', ">/dev/null 2>&1").replace("%PY%", sys.executable).replace("build\\", "build/")
        (c / "build/totals.py").write_bytes((HERE_B / "totals.py").read_bytes())
        return subprocess.run(["sh", "-c", line], cwd=c).returncode
    return first


pc = fresh("mid")
(pc / "data/x.json").write_text("from the PC")
sh(pc, "commit", "-qam", "refresh")
flip()
now = hub_main()
check("flip before the .bat's push: nothing goes up", bat_push(pc) != 0 and hub_main() == now)
check("nor with the status right after", dr.push_status({"ran_at": "2027-01-01"}) is False and hub_main() == now)
check("the next day the folder lines up", pb.line_up([].append, "x") and (pc / "data/x.json").read_text() == "1" and hub_main() == now)
pc = fresh("same")
(pc / "data/x.json").write_text("from the PC")
sh(pc, "commit", "-qam", "refresh")
(gha / "tool.py").write_text("2")
sh(gha, "commit", "-qam", "other work"), sh(gha, "push", "-q", "origin", "main")
check("not switched: the .bat's retry still publishes", bat_push(pc) == 0 and hub_main() == sh(pc, "rev-parse", "HEAD"))
now = hub_main()
check("not switched: the status still goes up", dr.push_status({"ran_at": "2027-01-01"}) is True and hub_main() != now)

pc = fresh("start")
flip()
argv, sys.argv = sys.argv, ["fetch_matchup_data.py"]
f.http_json, web = (lambda *x, **k: (_ for _ in ()).throw(SystemExit("asked NBA.com"))), f.http_json
with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as o:
    try:
        rc = f.main()
    except BaseException as e:      # noqa: BLE001 - it must stop before asking for anything
        rc = repr(e)
sys.argv, f.http_json = argv, web
check("a refresh started after the switch stops at once", rc == 1 and "nothing to publish" in o.getvalue(), rc)
called = []
dr.say, real = (lambda m: None), (pb.run, dr.subprocess.call)
pb.run, dr.subprocess.call = (lambda *a: called.append("backup") or 0), (lambda *a, **k: called.append("bat") or 0)
dr.main()
pb.run, dr.subprocess.call = real
check("the PC's daily run only stands by", called == ["backup"])

(pc / "data/new.json").write_text("mine, not in git")
(gha / "data/new.json").write_text("GitHub's")
sh(gha, "add", "-A"), sh(gha, "commit", "-qm", "new"), sh(gha, "push", "-q", "origin", "main")
check("a file in the way is kept in the stash", pb.line_up([].append, "x") and (pc / "data/new.json").read_text() == "GitHub's"
      and sh(pc, "show", "stash@{0}^3:data/new.json") == "mine, not in git")
sh(pc, "checkout", "-q", "-b", "work")
(pc / "tool.py").write_text("work")
sh(pc, "commit", "-qam", "w")
(gha / "tool.py").write_text("3")
sh(gha, "commit", "-qam", "3"), sh(gha, "push", "-q", "origin", "main"), sh(pc, "fetch", "-q")
sh(pc, "rebase", "origin/main")
(pc / "tool.py").write_text("resolved by hand")
sh(pc, "add", "tool.py")
check("someone's own rebase is left alone", not pb.line_up([].append, "x") and (pc / "tool.py").read_text() == "resolved by hand")
t.REPO, t.TOTALS = REPO, keep

# ---- 11. the watchdog on the site's data ---------------------------------------------
BOARD = {"2026-12-27": 2, "2026-12-28": 1, "2026-12-24": 0}


def board(url):
    day = url[-8:]
    day = "%s-%s-%s" % (day[:4], day[4:6], day[6:])
    ev = {"season": {"type": 2}, "status": {"type": {"completed": True}}, "competitions": [{"competitors": [
        {"homeAway": "home", "team": {"abbreviation": "SA"}}, {"homeAway": "away", "team": {"abbreviation": "NY"}}]}]}
    cup = copy.deepcopy(ev)
    cup["competitions"][0]["notes"] = [{"headline": "NBA Cup Championship"}]
    return {"events": [ev] * BOARD.get(day, 0) + ([cup] if day == "2026-12-24" else [])}


def g(date):
    return {"date": date, "game": "NYK @ SAS", "nba_id": date}


def kinds(src, compare=None, today="2026-12-29"):
    return [k for k, _ in wd.data_problems(dict({"season": "2026-27", "through": "x"}, **src), compare, today, "2026-12-28", board)]


ok = {"games": [g("2026-12-27"), g("2026-12-28")]}
check("team names and games read", wd.finished_games("2026-12-28", board) == ["NYK @ SAS"])
check("the Cup final does not count", wd.finished_games("2026-12-24", board) == [])
check("all in: healthy", kinds(ok) == [])
check("a night's games not in: late", kinds({"games": [g("2026-12-27")]}) == ["late"])
TIP = {"2026-12-27": "2026-12-28T01:00Z", "2026-12-28": "2026-12-29T03:30Z"}


def timed(url):
    out = board(url)
    for e in out["events"]:
        e["date"] = TIP.get("%s-%s-%s" % (url[-8:-4], url[-4:-2], url[-2:]))
    return out


def at(games, now):
    now = b.datetime.datetime.fromisoformat(now + "+00:00")
    return [k for k, _ in wd.data_problems({"season": "2026-27", "through": "x", "games": games}, None, "2026-12-29", "2026-12-28", timed, now)]


check("last night's games, under a day old, are not late", at([g("2026-12-27")], "2026-12-29T17:23") == [])
check("a day after they ended they are", at([g("2026-12-27")], "2026-12-30T17:23") == ["late"])
check("the night before is late while last night's is not", at([], "2026-12-29T17:23") == ["late"])
w = [{"date": "2026-12-26", "game": "x", "why": "y"}]
check("a game missing for 3 days is not an alert yet", kinds(dict(ok, waiting=w)) == [])
check("for 4 days it is", kinds(dict(ok, waiting=w), today="2026-12-30") == ["game"])
check("NBA.com's totals differ", kinds(ok, {"season": "2026-27", "date": "x", "pct": 98.9, "pairs_with_the_same_games": 5}) == ["differs"])
sw = dict(ok, base={"switched": "2026-12-28", "cutoff": "2026-12-21", "last_check": {"pct": 99.5, "pairs": 10}})
check("the switch is announced", kinds(sw) == ["caught-up"])
check("and the notice ends by itself", kinds(sw, today="2026-12-30") == [])
with contextlib.redirect_stdout(io.StringIO()):
    blind = wd.data_problems({"through": "2026-12-20", "games": []}, None, "2026-12-29", "2026-12-28", lambda u: 1 / 0)
    fine = wd.data_problems({"through": "2026-12-28", "games": []}, None, "2026-12-29", "2026-12-28", lambda u: 1 / 0)
check("no scoreboard: alert only when the data is old", [k for k, _ in blind] == ["late"] and fine == [])


class GH:
    repo = "someone/x"

    def __init__(self, issues):
        self.issues, self.calls = issues, []

    def open_issues(self):
        return self.issues

    def call(self, *a):
        self.calls.append(a)
        return {"number": 9}


def issue(n, kind):
    return {"number": n, "labels": [{"name": wd.LABEL}, {"name": wd.KIND_LABEL + kind}]}


with contextlib.redirect_stdout(io.StringIO()):
    gh = GH([issue(1, "late"), issue(2, "game")])
    opened = wd.act(gh, [("game", "d")], False, "2026-12-29")
    check("one fixed, one still there: closes only the fixed one",
          opened == 0 and [c[1] for c in gh.calls if c[0] == "PATCH"] == ["/issues/1"], gh.calls)
    gh = GH([])
    opened = wd.act(gh, [("caught-up", "d")], False, "2026-12-29")
    check("news is not DOWN and does not fail the run", opened == 0 and "DOWN" not in gh.calls[0][2]["title"]
          and gh.calls[0][2]["body"].startswith("@someone "))
    gh = GH([])
    check("late is DOWN and fails the run once", wd.act(gh, [("late", "d")], False, "x") == 1 and gh.calls[0][2]["title"].startswith("DOWN: Matchups data"))

shutil.rmtree(tmp, ignore_errors=True)
if fails:
    print("FAIL %d of %d" % (len(fails), passes + len(fails)))
    for x in fails:
        print("  - " + x)
    sys.exit(1)
print("all %d checks passed" % passes)
