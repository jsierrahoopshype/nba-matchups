#!/usr/bin/env python3
"""The PC's daily run once the site is built from Ball Don't Lie (daily_refresh.py calls this
instead of weekly-refresh.bat when data/totals/live.json says so). It never builds or
publishes pages or numbers of its own. It asks NBA.com for:

  every day    the season's list of games. A game the site lacks is fetched, that game only,
               into data/totals/nba-games/ when it is in wanted.json (3 days without matchups
               at Ball Don't Lie), or when 5 or more games are missing since before yesterday
               (Ball Don't Lie is down).
  once a week  NBA.com's own season totals, to compare with the site's numbers:
               data/totals/nba-compare.json gets the counts, never the numbers.

Only those files are committed. The push starts the daily build on GitHub, which decides what
to do with them. If the PC is off, nothing on the site changes.
"""

import argparse
import datetime
import subprocess

import build_from_totals as b
import fetch_matchup_data as f
import pc_export
import playoff_games as pg
import totals as t

DOWN_GAMES = 5
COMPARE_DAYS = 7
COMPARE = t.TOTALS / "nba-compare.json"


def net_args():
    return argparse.Namespace(refresh=False, delay=3.0, retries=5, retry_delay=2.0, timeout=60, empty_retries=2,
                              cache_dir=str(f.DEFAULT_CACHE), current_max_age_hours=12.0, by_team=False,
                              no_auto_probe=True, transform_only=False)


def nba_games(season, cache, args) -> dict:
    """{game id: (date, "AAA @ BBB")} of the season's regular-season and playoff games."""
    out = {}
    for kind, sub, prefix in (("Regular Season", "rs_lists", pg.REGULAR_SEASON_GAME_PREFIX),
                              ("Playoffs", "po_lists", pg.PLAYOFF_GAME_PREFIX)):
        for r in pg.fetch_game_list(season, True, cache, args, f.http_json, season_type=kind, subdir=sub, allow_empty=True):
            gid = pg.norm_game_id(r.get("GAME_ID"))
            if gid.startswith(prefix):
                m = str(r.get("MATCHUP") or "")
                if gid not in out or " @ " in m:
                    out[gid] = (str(r.get("GAME_DATE") or "")[:10], m)
    return out


def to_fetch(games: dict, sources: dict, wanted: dict, yesterday: str) -> dict:
    """{game id: date} to ask NBA.com for."""
    have = {g["nba_id"] for g in sources.get("games", [])}
    missing = {g: d for g, (d, _) in games.items() if d and d <= yesterday and g not in have}
    if sum(d < yesterday for d in missing.values()) >= DOWN_GAMES:
        return missing
    return {g: d for g, d in missing.items() if g in wanted}


def compare_week(season, sources, cache, args, today: str) -> bool:
    last = (t.load_json(COMPARE) or {}).get("date") or "2000-01-01"
    if (datetime.date.fromisoformat(today) - datetime.date.fromisoformat(last)).days < COMPARE_DAYS:
        return False
    payload = f.fetch_matchups(season, "RS", args)
    rows = [dict(r, _SEASON=season, _PHASE="RS") for r in f.result_rows(payload)]
    nba = {k: c[(season, "RS")] for k, c in f.build_dataset(rows, {}, [season]).items()}
    export = b.load_export(t.TOTALS / "bdl")
    site = b.compose(export, b.load_base(season), (sources.get("base") or {}).get("source", b.BDL), b.load_fills(season))["RS"]
    # NBA.com's totals can lag its games by a night or two: only pairs with the same games count.
    same = [k for k in nba if k in site and nba[k]["games"] == site[k]["games"]]
    c = t.compare({k: nba[k] for k in same}, {k: site[k] for k in same})
    return t.write_json(COMPARE, {"date": today, "season": season, "pairs_with_the_same_games": c["pairs"],
                                  "identical": c["identical"], "pct": c["pct"], "pairs_with_other_games": len(set(nba) | set(site)) - len(same)})


def git(*args):
    return subprocess.run(["git", *args], cwd=t.REPO, capture_output=True, text=True)


def push(say) -> bool:
    for rel in ("data/totals/nba-games", "data/totals/nba-compare.json"):
        if (t.REPO / rel).exists():
            git("add", "-A", "--", rel)
    if git("diff", "--cached", "--quiet").returncode == 0:
        if git("rev-list", "--count", "@{u}..HEAD").stdout.strip() in ("", "0"):
            say("backup: nothing to send")
            return True
    elif git("commit", "-q", "-m", "Matchups: games and weekly check from NBA.com (PC)").returncode:
        return False
    for _ in range(3):
        if git("push", "-q").returncode == 0:
            return True
        # only files no other job writes are in this commit, so it always replays cleanly
        if git("pull", "-q", "--rebase").returncode:
            git("rebase", "--abort")
    return False


GENERATED = ("data/", "m/", "p/", "sitemap.xml", "build/sitemap-hashes.json", "build/refresh-status.json")
MINE = ("data/totals/nba-games/", "data/totals/nba-compare.json")


def line_up(say, today: str) -> bool:
    """This folder exactly at GitHub's main, whatever an earlier refresh left behind. Unpushed
    commits go to a local branch and generated files to the stash, so nothing is lost; a file
    that no refresh writes means someone is working here, and then nothing is touched."""
    for kind in ("rebase-merge", "rebase-apply"):       # a refresh's own, on main; never someone else's
        head = t.REPO / git("rev-parse", "--git-path", kind + "/head-name").stdout.strip()
        if head.is_file() and head.read_text(encoding="utf-8").strip() == "refs/heads/main":
            git("rebase", "--abort")
    dirty = [x[3:].strip('"') for x in git("status", "--porcelain", "--untracked-files=no").stdout.splitlines()]
    if git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip() != "main" or any(not p.startswith(GENERATED) for p in dirty):
        return False
    if git("fetch", "-q", "origin", "main").returncode:
        return False
    if dirty and git("stash", "push", "-q", "-m", "left by a refresh, %s" % today).returncode:
        return False
    # Files here that git does not know and that GitHub's main brings: keep this copy in the stash.
    incoming = set(git("-c", "core.quotepath=off", "ls-tree", "-r", "--name-only", "origin/main").stdout.splitlines())
    clash = sorted(incoming & set(git("-c", "core.quotepath=off", "ls-files", "--others").stdout.splitlines()))
    if any(not p.startswith(GENERATED) for p in clash):
        return False
    if clash and git("stash", "push", "-q", "-a", "-m", "in the way of GitHub's, %s" % today, "--", *clash).returncode:
        return False
    if git("rev-list", "--count", "origin/main..HEAD").stdout.strip() != "0":
        ahead = git("diff", "--name-only", "origin/main...HEAD").stdout.split("\n")
        if all(not p or p.startswith(MINE) for p in ahead):
            if git("rebase", "-q", "origin/main").returncode == 0:
                return True                    # only fills an earlier run could not push
            git("rebase", "--abort")
        name = "unpushed-" + git("rev-parse", "--short", "HEAD").stdout.strip()
        git("branch", "-f", name)
        say("backup: commits of an earlier refresh were never pushed; kept in the local branch %s" % name)
    return git("reset", "-q", "--hard", "origin/main").returncode == 0


def run(say, yesterday: str, today: str) -> int:
    if not line_up(say, today):
        say("backup: this folder is not a clean main; nothing touched")
        return 1
    sources = t.load_json(b.SOURCES)
    if not sources:
        say("backup: no data/sources.json yet, nothing to do")
        return 0
    args, cache = net_args(), f.DEFAULT_CACHE
    season, rc = sources["season"], 0
    try:
        games = nba_games(season, cache, args)
        ask = to_fetch(games, sources, pc_export.wanted(), yesterday)
        got = pc_export.fetch_games(ask, cache, args, f.http_json, {g: m for g, (_, m) in games.items()})
        say("backup: %d game(s) on NBA.com's list; %d asked for, %d fetched" % (len(games), len(ask), len(got)))
    except Exception as exc:                          # noqa: BLE001 - the backup never raises
        say("backup: games not checked (%s)" % type(exc).__name__)
        rc = 1
    try:
        if compare_week(season, sources, cache, args, today):
            say("backup: weekly comparison written")
    except Exception as exc:                          # noqa: BLE001
        say("backup: weekly comparison not done (%s)" % type(exc).__name__)
        rc = 1
    if not push(say):
        say("backup: could not push; the next run tries again")
        rc = 1
    return rc
