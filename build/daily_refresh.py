#!/usr/bin/env python3
"""The daily matchup refresh on the PC (build/daily-refresh.bat runs this).

Since the switch to Ball Don't Lie (data/totals/live.json is true) it only stands by:
it pulls and runs build/pc_backup.py, which publishes no numbers. Before it, or if live.json
is set back to false:

    1. git pull, so build/weekly-refresh.bat is already up to date when it
       starts (cmd reads a .bat by position; pulling a new copy of the script
       while it runs would scramble it)
    2. runs build/weekly-refresh.bat: the same checked refresh as before (live
       check on one player, fetch from stats.nba.com, regenerate, build steps,
       commit and push data/, m/, p/ and the sitemap)
    3. writes build/refresh-status.json and pushes it on its own commit
       ([skip ci]): when it ran, whether it worked and the [X] reason if not,
       the newest game included and how many games the run added, and how many
       regular-season games NBA.com's schedule had yesterday (US Eastern).

The GitHub-hosted watchdog (.github/workflows/refresh-watchdog.yml) reads that
file every day and opens an issue when a run failed, did not happen, or added
no games after a day with games. The status file holds no paths or names from
the PC: the [X] lines of weekly-refresh.bat are fixed sentences.

Log: %LOCALAPPDATA%\\HoopsMatic\\daily-refresh.log (plus weekly-refresh.bat's own).
"""

import datetime
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))

STATUS = REPO / "build" / "refresh-status.json"
META = REPO / "data" / "meta.json"
SCHEDULE_URL = "https://cdn.nba.com/static/json/staticData/scheduleLeagueV2.json"
RS_PREFIX = "002"


def log_dir() -> Path:
    d = Path(os.environ.get("LOCALAPPDATA") or (REPO / "build")) / "HoopsMatic"
    d.mkdir(parents=True, exist_ok=True)
    return d


def say(msg: str) -> None:
    line = "%s %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), msg)
    print(line)
    try:
        with open(log_dir() / "daily-refresh.log", "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def git(*args, check=False):
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, check=check)


def read_meta() -> dict:
    try:
        return json.loads(META.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def et_yesterday(now=None) -> str:
    """Yesterday's date in US Eastern time (the NBA's game dates). Fixed
    offsets: EST from the first Sunday of November, EDT from the second Sunday
    of March, which is all a morning run needs."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    y = now.year

    def nth_sunday(month, n):
        d = datetime.date(y, month, 1)
        d += datetime.timedelta(days=(6 - d.weekday()) % 7)
        return d + datetime.timedelta(weeks=n - 1)

    dst = nth_sunday(3, 2) <= now.date() < nth_sunday(11, 1)
    et = now - datetime.timedelta(hours=4 if dst else 5)
    return (et.date() - datetime.timedelta(days=1)).isoformat()


def scheduled_rs_games(day: str, payload=None):
    """Regular-season games NBA.com's schedule lists on that date (US Eastern),
    or None if the schedule cannot be read."""
    if payload is None:
        try:
            req = urllib.request.Request(SCHEDULE_URL, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                payload = json.loads(r.read().decode("utf-8"))
        except Exception as exc:                      # noqa: BLE001
            say("schedule unavailable (%s)" % exc)
            return None
    n = 0
    for gd in (payload.get("leagueSchedule") or {}).get("gameDates") or []:
        for g in gd.get("games") or []:
            date = str(g.get("gameDateEst") or "")[:10]
            if date == day and str(g.get("gameId") or "").startswith(RS_PREFIX):
                n += 1
    return n


def parse_weekly_log(text: str) -> dict:
    """What build/weekly-refresh.bat said: its [X] reason, or whether it
    published / had nothing to publish."""
    out = {"reason": "", "published": False, "unchanged": False}
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[X] "):
            out["reason"] = line[4:].strip()
        elif line.startswith("Published as commit"):
            out["published"] = True
        elif line.startswith("Nothing changed"):
            out["unchanged"] = True
    return out


def build_status(rc: int, weekly: dict, before: dict, after: dict, yesterday: str,
                 scheduled, next_run: str, now=None) -> dict:
    now = now or datetime.datetime.now(datetime.timezone.utc)
    added = None
    if isinstance(after.get("games_ytd"), int) and isinstance(before.get("games_ytd"), int):
        added = after["games_ytd"] - before["games_ytd"]
    return {
        "schedule": "daily",
        "ran_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ok": rc == 0 and not weekly["reason"],
        "reason": weekly["reason"] or ("" if rc == 0 else "weekly-refresh.bat exited with code %d" % rc),
        "published": weekly["published"],
        "latest_game_date": after.get("latest_game_date"),
        "games_ytd": after.get("games_ytd"),
        "games_added": added,
        "yesterday_et": yesterday,
        "yesterday_scheduled_rs_games": scheduled,
        "next_run_utc": next_run,
    }


def push_status(status: dict) -> bool:
    STATUS.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8", newline="\n")
    git("add", "build/refresh-status.json")
    if git("diff", "--cached", "--quiet").returncode == 0:
        return True
    if git("commit", "-q", "-m", "[skip ci] Matchup refresh status %s" % status["ran_at"][:10]).returncode:
        return False
    # Nothing from this PC goes on top once the site has changed over, however late in the run
    # that happened: an unpushed refresh commit would go along with this one.
    import totals
    if totals.head_is_live():
        return False
    if git("push", "-q").returncode == 0:
        return True
    if git("pull", "-q", "--rebase").returncode:
        git("rebase", "--abort")
        return False
    if totals.head_is_live():
        return False
    return git("push", "-q").returncode == 0


def site_is_live() -> bool:
    import totals
    return totals.site_is_live()


def main() -> int:
    say("daily refresh: start")
    pull = git("pull", "--ff-only", "-q")
    if pull.returncode:
        # weekly-refresh.bat checks the folder and pulls itself; it names the problem
        say("git pull before the refresh failed; weekly-refresh.bat reports why")
    if site_is_live():
        # The site is built on GitHub from Ball Don't Lie. The PC only stands by.
        import pc_backup
        rc = pc_backup.run(say, et_yesterday(), datetime.datetime.now(datetime.timezone.utc).date().isoformat())
        say("daily refresh: backup run done (%d)" % rc)
        return rc
    before = read_meta()
    rc = subprocess.call(["cmd", "/c", str(REPO / "build" / "weekly-refresh.bat")], cwd=REPO)
    try:
        text = (log_dir() / "weekly-refresh-last.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    weekly = parse_weekly_log(text)
    after = read_meta()
    yesterday = et_yesterday()
    import refresh_schedule
    status = build_status(rc, weekly, before, after, yesterday, scheduled_rs_games(yesterday),
                          refresh_schedule.next_run())
    say("daily refresh: ok=%s %s latest game %s, %s game(s) added"
        % (status["ok"], status["reason"], status["latest_game_date"], status["games_added"]))
    if not push_status(status):
        say("could not push build/refresh-status.json; the watchdog will report a missing run")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
