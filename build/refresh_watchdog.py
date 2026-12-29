#!/usr/bin/env python3
"""Daily check of the data on the site (.github/workflows/refresh-watchdog.yml).

Once the site is built from Ball Don't Lie (data/totals/live.json) it looks at the site's
data, not at the PC, and opens a GitHub issue in this repo, which emails the owner, when:

  late      a night with finished games (ESPN's public scoreboard) has none of them in the data,
            a day or more after they ended. Ball Don't Lie needs hours, so newer games are not late
  game      a finished game is still not in the data 4 days later: Ball Don't Lie does not have
            it and the PC has not supplied it either (it is asked for after 3 days)

and, without a "DOWN" title and without failing the run, when:

  differs   NBA.com's own totals no longer agree with the site's (the PC's weekly comparison)
  caught-up the games before the December 2026 rewrite have gone over to Ball Don't Lie

Before the switch (live.json false) it checks the PC's refresh, as it used to
(build/refresh-status.json): missing, failed, no-games.

The issue @-mentions the owner: nobody watches this repo, so without that GitHub emails no
one. The run that opens a DOWN issue also fails (exit 1), which sends a second email under
the workflow's "DOWN: " name.

One open issue per kind: a repeat adds a comment instead of a new issue, and its run stays
green. An issue closes itself, with a comment, on the first run without its problem.

    python build/refresh_watchdog.py                    # check, act on GitHub
    python build/refresh_watchdog.py --simulate late    # test issue, marked as such
    python build/refresh_watchdog.py --simulate-late-day # as if the last two nights' games were not in
    python build/refresh_watchdog.py --dry-run          # print, touch nothing

Needs GITHUB_TOKEN (the workflow's built-in token, issues: write) and
GITHUB_REPOSITORY; nothing else.
"""

import argparse
import datetime
import json
import os
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

REPO = Path(__file__).resolve().parent.parent
STATUS = REPO / "build" / "refresh-status.json"
# Titles are for the owner (his mail filter catches "DOWN"). Labels are how an open
# issue is found again: one for the alert (or for simulated tests), one per kind.
TITLE = "DOWN: Matchups data: "
LABEL, SIM_LABEL = "hm-down", "simulated-alert"
KIND_LABEL = "refresh-"
SIM = "[TEST] DOWN: Matchups data: "
# The PC switches to daily on its first refresh with this code (Monday Dec 7,
# 2026). From the day after, a missing status file is itself a problem.
NO_STATUS_ALERT_FROM = "2026-12-08"
KINDS = {
    "late": "a night's games are not in",
    "game": "a finished game is missing",
    "differs": "NBA.com's totals no longer agree with the site",
    "caught-up": "Ball Don't Lie caught up with NBA.com",
    "missing": "no refresh ran today",
    "failed": "the refresh failed",
    "no-games": "no new games added after a game day",
}


def problems(status, today: str) -> list:
    """[(kind, details)] for the status file as read (None = no file)."""
    if status is None:
        if today >= NO_STATUS_ALERT_FROM:
            return [("missing", "build/refresh-status.json does not exist: the PC has never "
                                "completed a daily run. Check the scheduled task on the PC.")]
        return []
    out = []
    ran = str(status.get("ran_at") or "")[:10]
    if ran < today:
        out.append(("missing", "The last run recorded is %s. Expected one today (%s) at 09:41 UTC: "
                               "the PC was off or asleep, the task did not start, or its status "
                               "could not be pushed." % (status.get("ran_at") or "none", today)))
        return out
    if not status.get("ok"):
        out.append(("failed", "Run at %s stopped: %s" % (status.get("ran_at"), status.get("reason") or "no reason recorded")))
        return out
    y, n, latest = status.get("yesterday_et"), status.get("yesterday_scheduled_rs_games"), status.get("latest_game_date")
    if isinstance(n, int) and n > 0 and (not latest or latest < y):
        out.append(("no-games", "NBA.com's schedule had %d regular-season game(s) on %s, but the newest "
                                "game in the data is %s (%s game(s) added this run)."
                                % (n, y, latest or "unknown", status.get("games_added"))))
    return out


# ---- once the site is built from Ball Don't Lie ------------------------------------------
SOURCES = REPO / "data" / "sources.json"
LIVE = REPO / "data" / "totals" / "live.json"
COMPARE = REPO / "data" / "totals" / "nba-compare.json"
INFO = {"differs", "caught-up"}       # news, not a breakdown: no DOWN in the title, no failed run
INFO_TITLE = "Matchups data: "
GAME_DAYS = 4
LOOK_BACK = 5
LATE_HOURS = 27                 # from tip-off: a game of about 3 hours, plus a day
DIFFERS_PCT = 99.0
ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=%s"
ESPN_ABBR = {"SA": "SAS", "GS": "GSW", "NY": "NYK", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS"}
TEAMS = set("ATL BOS CLE NOP CHI DAL DEN GSW HOU LAC LAL MIA MIL MIN BKN NYK ORL IND PHI PHX POR SAC SAS OKC "
            "TOR UTA MEM WAS DET CHA".split())


def read_url(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "matchups-watchdog/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def finished_games(day: str, read=read_url, started_by=None) -> list:
    """["AAA @ BBB", ...] that count and finished on that date (US Eastern); with started_by, only
    those that began by then (UTC). A game without a readable time counts."""
    out = []
    for e in read(ESPN % day.replace("-", "")).get("events") or []:
        c = (e.get("competitions") or [{}])[0]
        side = {x.get("homeAway"): (x.get("team") or {}).get("abbreviation") for x in c.get("competitors") or []}
        home, away = (ESPN_ABBR.get(side.get(k), side.get(k)) for k in ("home", "away"))
        note = " ".join(str(n.get("headline") or "") for n in c.get("notes") or []).lower()
        if (e.get("season") or {}).get("type") not in (2, 3, 5) or not {home, away} <= TEAMS:
            continue                                   # preseason, All-Star
        if "play-in" in note or ("cup" in note and "championship" in note):
            continue                                   # not in the regular season or the playoffs
        try:
            start = datetime.datetime.fromisoformat(str(e.get("date")).replace("Z", "+00:00"))
            if started_by and start > started_by:
                continue
        except (TypeError, ValueError):
            pass
        if ((e.get("status") or {}).get("type") or {}).get("completed"):
            out.append("%s @ %s" % (away, home))
    return out


def eastern_yesterday(now=None):
    from daily_refresh import et_yesterday
    return et_yesterday(now)


def data_problems(sources: dict, compare, today: str, yesterday: str, read=read_url, now=None) -> list:
    """[(kind, details)] for the site's data."""
    out = []
    started_by = (now or datetime.datetime.now(datetime.timezone.utc)) - datetime.timedelta(hours=LATE_HOURS)
    have = {}
    for g in sources.get("games") or []:
        have.setdefault(g["date"], []).append(g["game"])
    d0 = datetime.date.fromisoformat(yesterday)
    nights = [(d0 - datetime.timedelta(days=i)).isoformat() for i in range(LOOK_BACK)]
    empty, blind = [], 0
    for day in reversed(nights):
        try:
            played = finished_games(day, read, started_by)
        except Exception as exc:                      # noqa: BLE001 - no scoreboard is not a problem of the data
            print("  scoreboard for %s not read (%s)" % (day, type(exc).__name__))
            blind += 1
            continue
        if played and not have.get(day):
            empty.append("%s: %d finished game(s), none in the data (%s)" % (day, len(played), ", ".join(played)))
    if blind == len(nights) and (sources.get("through") or "") < nights[-1]:
        empty.append("no newer game in %d days, and the scoreboard cannot be read to see if any were played" % LOOK_BACK)
    if empty:
        out.append(("late", "The data on hoopsmatic.com/matchups/ goes up to %s. %s. Either Ball Don't Lie is late, or "
                            "one of the two daily runs failed (Matchups export in nba-stat-streaks, Daily matchups "
                            "build here)." % (sources.get("through"), "; ".join(empty))))
    limit = (datetime.date.fromisoformat(today) - datetime.timedelta(days=GAME_DAYS)).isoformat()
    old = [w for w in sources.get("waiting") or [] if w["date"] <= limit]
    if old:
        out.append(("game", "Still not in the data: %s. The PC fills such a game from NBA.com on its next automatic run."
                    % "; ".join("%s %s (%s)" % (w["date"], w["game"], w["why"]) for w in old)))
    if compare and compare.get("season") == sources.get("season") and compare.get("pct", 100) < DIFFERS_PCT:
        out.append(("differs", "In the PC's check of %s, %.2f%% of %d pairs are the same in NBA.com's totals and on the "
                               "site. NBA.com has probably corrected older games and Ball Don't Lie has not yet. Nothing "
                               "was changed." % (compare["date"], compare["pct"], compare["pairs_with_the_same_games"])))
    base = sources.get("base") or {}
    if base.get("switched") and base["switched"] >= (datetime.date.fromisoformat(today) - datetime.timedelta(days=1)).isoformat():
        c = base.get("last_check") or {}
        out.append(("caught-up", "Ball Don't Lie now agrees with NBA.com on %.2f%% of %d pairs for the games up to %s, with no "
                                 "game missing, so those games come from Ball Don't Lie since %s. Nothing to do; this issue "
                                 "closes itself." % (c.get("pct", 0), c.get("pairs", 0), base.get("cutoff"), base["switched"])))
    return out


def labels(issue) -> set:
    return {x["name"] for x in issue.get("labels") or []}


class GitHub:
    def __init__(self, repo: str, token: str, dry: bool):
        self.repo, self.token, self.dry = repo, token, dry

    def call(self, method: str, path: str, body=None):
        if self.dry and method != "GET":
            print("  (dry run) %s %s %s" % (method, path, json.dumps(body)[:200] if body else ""))
            return {}
        req = urllib.request.Request("https://api.github.com/repos/%s%s" % (self.repo, path),
                                     method=method, data=json.dumps(body).encode() if body else None,
                                     headers={"Authorization": "Bearer " + self.token,
                                              "Accept": "application/vnd.github+json",
                                              "User-Agent": "matchups-refresh-watchdog"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"{}")

    def open_issues(self) -> list:
        if self.dry and not self.token:
            return []
        return [i for i in self.call("GET", "/issues?state=open&per_page=100")
                if "pull_request" not in i and labels(i) & {LABEL, SIM_LABEL}]


FOOTER = ("\n\nOpened by the daily watchdog (.github/workflows/refresh-watchdog.yml). "
          "It closes by itself on the first healthy run.")


def act(gh: GitHub, found: list, simulated: bool, today: str) -> int:
    """Returns how many issues it opened."""
    opened = 0
    prefix, label = (SIM, SIM_LABEL) if simulated else (TITLE, LABEL)
    issues = gh.open_issues()
    if not simulated:
        still = {KIND_LABEL + kind for kind, _ in found}
        for i in issues:
            if LABEL in labels(i) and not labels(i) & still:
                print("  healthy: closing #%d" % i["number"])
                gh.call("POST", "/issues/%d/comments" % i["number"], {"body": "%s: this is no longer the case. Closing." % today})
                gh.call("PATCH", "/issues/%d" % i["number"], {"state": "closed"})
    for kind, details in found:
        title = (INFO_TITLE if kind in INFO and not simulated else prefix) + KINDS[kind]
        same = [i for i in issues if {label, KIND_LABEL + kind} <= labels(i)]
        if same:
            print("  %s: already open as #%d, adding a comment" % (kind, same[0]["number"]))
            gh.call("POST", "/issues/%d/comments" % same[0]["number"], {"body": "%s: %s" % (today, details)})
        else:
            body = "@%s " % gh.repo.split("/")[0] + details + (("\n\nThis is a simulated failure to test the alert; nothing is wrong."
                               if simulated else "") + FOOTER)
            made = gh.call("POST", "/issues", {"title": title, "body": body, "labels": [label, KIND_LABEL + kind]})
            print("  %s: opened #%s" % (kind, made.get("number")))
            opened += kind not in INFO
    return opened


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--simulate", choices=sorted(KINDS), default=None)
    ap.add_argument("--simulate-late-day", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--today", default=None, help="YYYY-MM-DD (tests)")
    args = ap.parse_args()
    today = args.today or datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    try:
        status = json.loads(STATUS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        status = None
    sources = None
    try:
        if json.loads(LIVE.read_text(encoding="utf-8")).get("live"):
            sources = json.loads(SOURCES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    if args.simulate_late_day and sources:
        # The real check on real games, as if the last two nights' were not in: last night's
        # alone are less than a day old, which is not late.
        y = (datetime.date.fromisoformat(eastern_yesterday()) - datetime.timedelta(days=1)).isoformat()
        sources["games"] = [g for g in sources["games"] if g["date"] < y]
        found = [(k, d) for k, d in data_problems(sources, None, today, eastern_yesterday()) if k == "late"]
        args.simulate = "late" if found else None
        if not found:
            print("no finished games the night before last, so there is nothing to simulate")
            return 0
    elif args.simulate:
        found = [(args.simulate, "Simulated %s, requested by hand (workflow_dispatch)." % args.simulate)]
    elif sources:
        found = data_problems(sources, json.loads(COMPARE.read_text(encoding="utf-8")) if COMPARE.exists() else None,
                              today, eastern_yesterday())
        status = {k: sources.get(k) for k in ("through", "finished_games", "games_by_source")}
    else:
        found = problems(status, today)
    print("status: %s" % (json.dumps(status) if status else "no file"))
    print("problems: %s" % (found or "none"))
    gh = GitHub(os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GITHUB_TOKEN", ""), args.dry_run)
    if not args.dry_run and not gh.token:
        print("GITHUB_TOKEN is not set", file=sys.stderr)
        return 1
    opened = act(gh, found, bool(args.simulate), today)
    if opened and not args.dry_run:
        print("::error::New problem: %s. This run fails once so GitHub emails the owner; "
              "the issue has the details." % ", ".join(k for k, _ in found))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
