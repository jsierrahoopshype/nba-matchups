#!/usr/bin/env python3
"""Offline tests for the daily refresh: the status file the PC pushes
(daily_refresh.py), the watchdog's decisions (refresh_watchdog.py), the
latest game date in meta.json, the homepage <lastmod> following only that
date, and the launcher's shape. No network, nothing in the repo is written.

    python build/test_daily_refresh.py
"""

import datetime
import json
import shutil
import sys
import tempfile
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import daily_refresh as d          # noqa: E402
import refresh_watchdog as w       # noqa: E402
import refresh_schedule as rs      # noqa: E402
import fetch_matchup_data as f     # noqa: E402
import update_sitemap_lastmod as sm  # noqa: E402

REAL = HERE.parent
fails, passes = [], 0


def check(name, cond, detail=""):
    global passes
    if cond:
        passes += 1
    else:
        fails.append("%s %s" % (name, detail))


UTC = datetime.timezone.utc

# ---- 1. yesterday in US Eastern time --------------------------------------
check("et winter", d.et_yesterday(datetime.datetime(2026, 12, 7, 9, 41, tzinfo=UTC)) == "2026-12-06")
check("et just after UTC midnight", d.et_yesterday(datetime.datetime(2026, 12, 7, 3, 0, tzinfo=UTC)) == "2026-12-05")
check("et summer", d.et_yesterday(datetime.datetime(2027, 4, 10, 8, 41, tzinfo=UTC)) == "2027-04-09")

# ---- 2. NBA.com schedule: regular-season games on a date ------------------
sched = {"leagueSchedule": {"gameDates": [
    {"games": [{"gameId": "0022600301", "gameDateEst": "2026-12-06T00:00:00Z"},
               {"gameId": "0022600302", "gameDateEst": "2026-12-06T00:00:00Z"},
               {"gameId": "0062600001", "gameDateEst": "2026-12-06T00:00:00Z"}]},
    {"games": [{"gameId": "0022600303", "gameDateEst": "2026-12-07T00:00:00Z"}]}]}}
check("schedule counts 002 games only", d.scheduled_rs_games("2026-12-06", sched) == 2)
check("schedule empty day", d.scheduled_rs_games("2026-12-08", sched) == 0)

# ---- 3. what weekly-refresh.bat said ---------------------------------------
log = "HoopsMatic weekly matchup refresh\n[1/6] git pull\n[X] The fetch failed (no internet, VPN, or NBA rate-limiting). Nothing was published; next week retries.\nexit code 1\n"
p = d.parse_weekly_log(log)
check("weekly [X] reason", p["reason"].startswith("The fetch failed") and not p["published"])
p = d.parse_weekly_log("[6/6] Pushing to GitHub\nPublished as commit abc1234. Live on hoopsmatic.com/matchups/ in a minute or two.\nexit code 0\n")
check("weekly published", p["published"] and not p["reason"])

# ---- 4. the status file ------------------------------------------------------
now = datetime.datetime(2026, 12, 8, 9, 47, tzinfo=UTC)
ok = d.build_status(0, d.parse_weekly_log("Published as commit x"), {"games_ytd": 300, "latest_game_date": "2026-12-06"},
                    {"games_ytd": 309, "latest_game_date": "2026-12-07"}, "2026-12-07", 9, "2026-12-09T09:41Z", now)
check("status ok", ok["ok"] and ok["games_added"] == 9 and ok["ran_at"] == "2026-12-08T09:47:00Z" and ok["schedule"] == "daily")
bad = d.build_status(1, d.parse_weekly_log(log), {}, {}, "2026-12-07", None, "", now)
check("status failed keeps the reason", not bad["ok"] and bad["reason"].startswith("The fetch failed") and bad["games_added"] is None)
check("status has no PC paths", "Users" not in json.dumps(ok) + json.dumps(bad))

# ---- 5. watchdog decisions ----------------------------------------------------
P = w.problems
check("no file before the switch: quiet", P(None, "2026-12-03") == [])
check("no file after the switch: missing", [k for k, _ in P(None, "2026-12-08")] == ["missing"])
check("healthy", P(ok, "2026-12-08") == [])
check("stale: missing", [k for k, _ in P(ok, "2026-12-09")] == ["missing"])
check("failed", [k for k, _ in P(bad, "2026-12-08")] == ["failed"])
nog = dict(ok, latest_game_date="2026-12-06", games_added=0)
check("game day, no new game", [k for k, _ in P(nog, "2026-12-08")] == ["no-games"])
check("no games scheduled: fine", P(dict(nog, yesterday_scheduled_rs_games=0), "2026-12-08") == [])
check("schedule unknown: fine", P(dict(nog, yesterday_scheduled_rs_games=None), "2026-12-08") == [])


class FakeGH(w.GitHub):
    def __init__(self, issues):
        super().__init__("o/r", "t", False)
        self.issues, self.calls = issues, []

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET":
            return self.issues
        return {"number": 99}


g = FakeGH([])
check("opening counts as new", w.act(g, [("failed", "x")], False, "2026-12-08") == 1)
check("the issue mentions the owner", g.calls[-1][2]["body"].startswith("@o "))
check("opens an issue", g.calls[-1][0] == "POST" and g.calls[-1][1] == "/issues" and g.calls[-1][2]["title"] == w.TITLE + w.KINDS["failed"])
g = FakeGH([{"number": 5, "title": "an older title", "labels": [{"name": w.LABEL}, {"name": "refresh-failed"}]}])
check("a repeat is not new", w.act(g, [("failed", "x")], False, "2026-12-09") == 0)
check("repeat comments instead", g.calls[-1][1] == "/issues/5/comments")
g.calls = []
w.act(g, [("missing", "x")], False, "2026-12-09")
check("another kind gets its own issue", g.calls[-1][1] == "/issues" and g.calls[-1][2]["labels"] == [w.LABEL, "refresh-missing"])
g = FakeGH([{"number": 5, "title": "an older title", "labels": [{"name": w.LABEL}, {"name": "refresh-failed"}]}, {"number": 6, "title": "x", "labels": [{"name": w.SIM_LABEL}, {"name": "refresh-failed"}]}])
w.act(g, [], False, "2026-12-10")
check("healthy closes real issues only", ("PATCH", "/issues/5", {"state": "closed"}) in g.calls
      and not any(c[1] == "/issues/6" for c in g.calls))
g = FakeGH([])
w.act(g, [("missing", "y")], True, "2026-12-08")
check("simulated issue is marked", g.calls[-1][2]["title"].startswith(w.SIM) and "simulated" in g.calls[-1][2]["body"])

# ---- 6. meta.json: latest game date -------------------------------------------
tmp = Path(tempfile.mkdtemp())
try:
    (tmp / "data").mkdir()
    (tmp / "data" / "meta.json").write_text(json.dumps({"archive_rows_seen": 5, "latest_game_date": "2026-11-29", "games_ytd": 280}))
    old = f.REPO
    f.REPO = tmp
    f.update_meta(["2025-26", "2026-27"], 10, 10)
    m = json.loads((tmp / "data" / "meta.json").read_text())
    check("meta keeps the date when unknown", m["latest_game_date"] == "2026-11-29" and m["games_ytd"] == 280 and m["archive_rows_seen"] == 5)
    f.update_meta(["2025-26", "2026-27"], 10, 10, "2026-12-07", 309)
    m = json.loads((tmp / "data" / "meta.json").read_text())
    check("meta takes the new date", m["latest_game_date"] == "2026-12-07" and m["games_ytd"] == 309)
    f.REPO = old

    # latest_game from a game log (no network: fetch_game_list stubbed)
    rows = [{"GAME_ID": "0022600301", "GAME_DATE": "2026-12-06", "PLAYER_ID": 1},
            {"GAME_ID": "0022600309", "GAME_DATE": "2026-12-07", "PLAYER_ID": 2},
            {"GAME_ID": "0062600001", "GAME_DATE": "2026-12-16", "PLAYER_ID": 3}]
    real = f.pg.fetch_game_list
    f.pg.fetch_game_list = lambda *a, **k: rows
    check("latest regular-season game", f.latest_game("2026-27", tmp, types.SimpleNamespace()) == ("2026-12-07", 2))

    def boom(*a, **k):
        raise f.FetchError("timeout", server=True)
    f.pg.fetch_game_list = boom
    check("game log down: unknown", f.latest_game("2026-27", tmp, types.SimpleNamespace()) == (None, None))
    f.pg.fetch_game_list = real

    # ---- 7. homepage <lastmod>: moves with latest_game_date only ----------------
    for rel in ["index.html"] + list(sm.INDEX_DATA):
        (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REAL / rel, tmp / rel)
    sm_old = sm.REPO
    sm.REPO = tmp
    files = sm.sources(sm.PREFIX)
    meta = tmp / "data" / "meta.json"
    meta.write_text(json.dumps({"generated_at": 1, "latest_game_date": "2026-12-07"}))
    h1 = sm.content_hash(files)
    meta.write_text(json.dumps({"generated_at": 2, "latest_game_date": "2026-12-07", "games_ytd": 1}))
    check("homepage hash ignores generated_at", sm.content_hash(files) == h1)
    meta.write_text(json.dumps({"generated_at": 2, "latest_game_date": "2026-12-08"}))
    check("homepage hash follows the date", sm.content_hash(files) != h1)
    check("m/ pages untouched by meta", sm.META_DATE not in sm.sources(sm.PREFIX + "m/a-vs-b.html"))
    sm.REPO = sm_old
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ---- 8. the launcher, the switch, the untouched weekly script ------------------
bat = (HERE / "daily-refresh.bat").read_bytes().decode()
runs = [l for l in bat.splitlines() if "daily_refresh.py" in l and not l.startswith("REM")]
check("launcher: every run line ends the script", runs and all(l.rstrip().endswith("& exit /b)") or l.rstrip().endswith("& exit /b") for l in runs), runs)
check("switch is a no-op off Windows", rs.ensure_daily(REAL).startswith("not Windows"))
check("switch targets 09:41 UTC", rs.UTC_TIME == "09:41" and "T' + $env:HM_UTC + ':00Z'" in rs.PS)
idx = (REAL / "index.html").read_text(encoding="utf-8")
check("homepage has the Updated line, no eyebrow", 'id="updatedLine"' in idx and "eyebrow" not in idx)
wf = (REAL / ".github" / "workflows" / "refresh-watchdog.yml").read_text()
import re  # noqa: E402
check("watchdog: built-in token only", not re.search(r"\$\{\{\s*secrets\.", wf) and "issues: write" in wf and "pull_request" not in wf)

print("daily refresh tests: %d passed, %d failed" % (passes, len(fails)))
for x in fails:
    print("  FAIL", x)
sys.exit(1 if fails else 0)
