#!/usr/bin/env python3
"""Daily check of the PC's matchup refresh (.github/workflows/refresh-watchdog.yml).

Reads build/refresh-status.json (written and pushed by build/daily_refresh.py
on the PC) and opens a GitHub issue in this repo, which emails the owner, when:

  missing   no run today (UTC): the PC was off all day, the task did not run,
            or the status could not be pushed
  failed    the run stopped; the issue quotes its [X] reason
  no-games  NBA.com's schedule had regular-season games yesterday (US Eastern)
            but the newest game in the data is older than yesterday

The issue @-mentions the owner: nobody watches this repo, so without that GitHub
emails no one. The run that opens an issue also fails (exit 1), which sends a
second email under the workflow's "DOWN: " name.

One open issue per kind: a repeat adds a comment instead of a new issue, and its
run stays green. When
a later run is healthy, the open issues are closed with a comment. Before the
PC has switched to daily runs (no status file yet), nothing is reported until
NO_STATUS_ALERT_FROM.

    python build/refresh_watchdog.py                    # check, act on GitHub
    python build/refresh_watchdog.py --simulate failed  # test issue, marked as such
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


FOOTER = ("\n\nOpened by the daily watchdog (.github/workflows/refresh-watchdog.yml), which reads "
          "build/refresh-status.json pushed by the PC's refresh. PC log: "
          "%LOCALAPPDATA%\\HoopsMatic\\weekly-refresh.log. It closes by itself after a healthy run.")


def act(gh: GitHub, found: list, simulated: bool, today: str) -> int:
    """Returns how many issues it opened."""
    opened = 0
    prefix, label = (SIM, SIM_LABEL) if simulated else (TITLE, LABEL)
    issues = gh.open_issues()
    for kind, details in found:
        title = prefix + KINDS[kind]
        same = [i for i in issues if {label, KIND_LABEL + kind} <= labels(i)]
        if same:
            print("  %s: already open as #%d, adding a comment" % (kind, same[0]["number"]))
            gh.call("POST", "/issues/%d/comments" % same[0]["number"], {"body": "%s: %s" % (today, details)})
        else:
            body = "@%s " % gh.repo.split("/")[0] + details + (("\n\nThis is a simulated failure to test the alert; nothing is wrong."
                               if simulated else "") + FOOTER)
            made = gh.call("POST", "/issues", {"title": title, "body": body, "labels": [label, KIND_LABEL + kind]})
            print("  %s: opened #%s" % (kind, made.get("number")))
            opened += 1
    if not found and not simulated:
        for i in issues:
            if LABEL in labels(i):
                print("  healthy: closing #%d" % i["number"])
                gh.call("POST", "/issues/%d/comments" % i["number"], {"body": "%s: today's refresh is healthy. Closing." % today})
                gh.call("PATCH", "/issues/%d" % i["number"], {"state": "closed"})
    return opened


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--simulate", choices=sorted(KINDS), default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--today", default=None, help="YYYY-MM-DD (tests)")
    args = ap.parse_args()
    today = args.today or datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    try:
        status = json.loads(STATUS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        status = None
    if args.simulate:
        found = [(args.simulate, "Simulated %s, requested by hand (workflow_dispatch)." % args.simulate)]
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
