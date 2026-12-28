#!/usr/bin/env python3
"""What only the PC can supply (stats.nba.com blocks GitHub's computers). Two uses:

1. export_once(): called at the end of a normal refresh (fetch_matchup_data.py). Writes
   every finished season in full from the PC's cache, pairs under 10 possessions included,
   and the frozen NBA.com base of the season in progress: every regular-season game up to
   CUTOFF, fetched one by one, so the list of games in it is exact. Does nothing once the
   files exist. A problem here never stops the refresh; the next run carries on from its cache.

2. fetch_games(): single games that Ball Don't Lie lacks (daily_refresh.py).
"""

import time

import playoff_games as pg
import totals as t

# NBA.com rewrote its 2026-27 numbers on December 21-22, 2026; Ball Don't Lie still has the
# old version of the games before it. Up to this date the site keeps NBA.com's numbers.
CUTOFF = {"2026-27": "2026-12-21"}
BASE_SUBDIR = "rs_games_corrected"      # not rs_games/: that may hold answers from before the rewrite
MAX_MINUTES = 90
COL = {"games": "GP", "poss": "PARTIAL_POSS", "pts": "PLAYER_PTS", "fgm": "MATCHUP_FGM", "fga": "MATCHUP_FGA",
       "fg3m": "MATCHUP_FG3M", "fg3a": "MATCHUP_FG3A", "ftm": "MATCHUP_FTM", "fta": "MATCHUP_FTA",
       "ast": "MATCHUP_AST", "tov": "MATCHUP_TOV"}


def cells_from_games(season, games, orientation) -> dict:
    """[(game id, payload)] -> {(off, def): cell}, added up by playoff_games.aggregate."""
    return {(str(r["OFF_PLAYER_ID"]), str(r["DEF_PLAYER_ID"])): {k: r[c] or 0 for k, c in COL.items()}
            for r in pg.aggregate({season: games}, orientation)}


def names_from_games(games) -> dict:
    out = {}
    for _, payload in games:
        for r in pg.parse_game(payload):
            out.setdefault(r["outer_id"], r["outer_name"])
            out.setdefault(r["inner_id"], r["inner_name"])
    return out


def orientation(cache):
    s = pg.strategy(cache)
    return s.get("orientation") if s.get("orientation_source") == "verified" else None


def export_seasons(pairs, players, seasons) -> int:
    """Every finished season, full rows, from the pairs the refresh just built."""
    wrote = 0
    for season in seasons:
        for phase in ("RS", "PO"):
            path = t.TOTALS / ("%s-%s.csv.gz" % (season, phase))
            if path.exists():
                continue
            cells = {k: c[(season, phase)] for k, c in pairs.items() if (season, phase) in c}
            wrote += t.write_text(path, t.dump(cells))
    info = {pid: [i.get("name", ""), i.get("country", ""), i.get("iso", ""), i.get("pos", "")]
            for pid, i in players.items()}
    t.write_json(t.TOTALS / "players.json", dict(sorted(info.items(), key=lambda kv: int(kv[0]))), indent=0)
    return wrote


def export_base(season, pairs, cache, args, http) -> str:
    """The frozen base: base-<season>.csv.gz and .json."""
    cutoff = CUTOFF.get(season)
    path = t.TOTALS / ("base-%s.csv.gz" % season)
    if not cutoff or path.exists():
        return "base: nothing to do"
    rows = pg.fetch_game_list(season, True, cache, args, http, season_type="Regular Season",
                              subdir="rs_lists", allow_empty=True)
    games = {g: str(v["date"] or "")[:10] for g, v in pg.games_in_list(rows, prefix=pg.REGULAR_SEASON_GAME_PREFIX).items()}
    want = sorted(g for g, d in games.items() if d and d <= cutoff)
    if not any(d > cutoff for d in games.values()):
        return "base: the season has not passed %s yet" % cutoff
    if not orientation(cache):
        return "base: orientation not verified in this cache"
    stop, got = time.monotonic() + 60 * MAX_MINUTES, []
    for i, gid in enumerate(want, 1):
        if time.monotonic() > stop:
            return "base: %d of %d games so far; the next run continues" % (len(got), len(want))
        got.append((gid, pg.fetch_game(gid, cache, args, http, subdir=BASE_SUBDIR)))
        if i % 50 == 0:
            print("  base: %d/%d games" % (i, len(want)), flush=True)
    base = cells_from_games(season, got, orientation(cache))
    # Second source: NBA.com's own season totals from this same run. A pair with the same
    # number of games in both met only in games up to the cutoff, so it must be identical.
    now = {k: c[(season, "RS")] for k, c in pairs.items() if (season, "RS") in c}
    both = [k for k in base if k in now and now[k]["games"] == base[k]["games"]]
    cmp = t.compare({k: base[k] for k in both}, {k: now[k] for k in both}, tol=0.1)
    fewer = [k for k in base if now.get(k, {"games": 0})["games"] < base[k]["games"]]
    t.write_text(t.TOTALS / ("endpoint-%s.csv.gz" % season), t.dump(now))
    t.write_text(path, t.dump(base))
    t.write_json(path.with_name("base-%s.json" % season), {
        "about": "NBA.com numbers for every regular-season game up to the cutoff, added up game by game "
                 "on the PC. Frozen: not rebuilt by later runs.",
        "season": season, "cutoff": cutoff, "frozen_at": time.strftime("%Y-%m-%d", time.gmtime()),
        "games": {g: games[g] for g in want}, "pairs": len(base),
        "check": {"what": "pairs with the same number of games in NBA.com's season totals of the same run",
                  "pairs": cmp["pairs"], "identical": cmp["identical"], "different": [list(p) for p in cmp["diff"][:200]],
                  "season_totals_have_fewer_games": len(fewer)}})
    return "base: %d games up to %s, %d pairs; %d of %d comparable pairs equal NBA.com's season totals" % (
        len(want), cutoff, len(base), cmp["identical"], cmp["pairs"])


def fetch_games(gids: dict, cache, args, http, matchups=None) -> list:
    """Single games ({id: date}, and {id: "AAA @ BBB"} when known) into data/totals/nba-games/. Returns the ids written."""
    out = []
    o = orientation(cache)
    if not o:
        print("  single games: orientation not verified in this cache")
        return out
    for gid, date in sorted(gids.items()):
        path = t.TOTALS / "nba-games" / ("%s.json" % gid)
        if path.exists():
            continue
        try:
            game = [(gid, pg.fetch_game(gid, cache, args, http, subdir=BASE_SUBDIR))]
        except Exception as exc:                      # noqa: BLE001 - one game must not stop the rest
            print("  game %s: %s" % (gid, exc))
            continue
        cells = cells_from_games("2000-01", game, o)
        t.write_json(path, {"game_id": gid, "date": date, "game": (matchups or {}).get(gid, ""), "phase": "PO" if gid.startswith("004") else "RS",
                            "source": "NBA.com, this game only", "names": names_from_games(game),
                            "columns": list(t.HEADER),
                            "rows": [list(k) + [c[x] for x in t.KEYS] for k, c in sorted(cells.items())]}, indent=None)
        out.append(gid)
    return out


def wanted() -> dict:
    return (t.load_json(t.TOTALS / "wanted.json") or {}).get("games") or {}


def export_once(pairs, players, seasons, cache, args, http) -> None:
    """Never raises: the refresh this runs in must not depend on it."""
    try:
        print("full rows: %d file(s) written" % export_seasons(pairs, players, seasons[:-1]))
        print("single games: %s" % (fetch_games(wanted(), cache, args, http) or "none new"))
        print(export_base(seasons[-1], pairs, cache, args, http))
    except Exception as exc:                          # noqa: BLE001
        print("export for the Ball Don't Lie switch: stopped (%s: %s); the next run continues"
              % (type(exc).__name__, exc))
