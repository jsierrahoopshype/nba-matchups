#!/usr/bin/env python3
"""Stage 1 of the pipeline: stats.nba.com -> data/.

Rebuilds data/m/*.json and data/p/*.json from the NBA's season-matchup
endpoint, adds data/p/ pages for players who newly qualify, and keeps
player_index.json, sitemap.xml and meta.json in step with them.

RUN THIS ON YOUR OWN MACHINE
----------------------------
stats.nba.com blocks datacenter IPs, so this will not work from a cloud
sandbox or a GitHub Action. Run it locally - double-click
build/refresh-matchup-data.bat on Windows, which does everything including
the generator and the build/ scripts afterwards. build/weekly-refresh.bat is
the same without pauses, plus commit and push; install-weekly-refresh.bat
schedules it for every Monday.

WHAT IS PROVEN AND WHAT IS NOT
------------------------------
Read this before trusting the first run.

PROVEN against the committed data in this repo:
  * Every derived field. fg_pct = round(fgm/fga, 3), fg3_pct and efg_pct the
    same way, and pts/ast/tov_per_100 = round(100 * x / poss, 1). Checked
    over 99,876 stat blocks, zero mismatches.
  * career == sum(byPhase) == sum(bySeason). Checked over 600 blocks.
  * byWindow ytd/last3/last5 == the sum of the last 1/3/5 seasons. Checked
    over 400 pairs x 3 windows.
  * An m/ pair file's aGuardedByB.career is exactly the matching opponent row
    in p/<A>.json asOff. Checked over 200 pairs. Both views come from the
    same (off, def, season, phase) rows.
  * Opponents are listed when their career poss >= 10. Checked over 476,218
    opponent rows; none below 10.
  * A player has a p/ page when max(career asOff poss, career asDef poss)
    >= 100, and player_index.json's totalPoss is that max rounded to a whole
    number (54133.1 -> 54133.0 for Jokic). 1,224 of 1,224 entries; every
    player seen without a page peaks below 50.
  * The slug rule below reproduces all 1,224 committed slugs exactly.
  * COUNTRY_ISO below is lifted from data/player_index.json - 57 countries,
    no conflicts.
  * poss is fractional and always lands on one decimal, which is the
    PARTIAL_POSS fingerprint.
  * Coverage starts exactly at 2017-18, the first season of NBA matchup
    tracking, and splits RS/PO.

PLAYOFFS COME FROM A DIFFERENT SOURCE
-------------------------------------
leagueseasonmatchups serves the regular season only. Probed from a
residential connection, SeasonType=Playoffs returned a valid but empty table
in every variant, and the committed data stores playoffs only in aggregate
(no season x phase cell exists), so it cannot stand in either. Playoffs are
rebuilt game by game in playoff_games.py - leaguegamelog for the game IDs,
boxscorematchupsv3 per game - and aggregated into rows of exactly the season
endpoint's shape. See that file's docstring. The verification proves it:
fetched regular season + aggregated playoffs must equal the committed
bySeason cell for every completed season.

NOT PROVEN - written to spec, never executed against the live API:
  * The endpoint URL and its parameter names and casing.
  * That an unfiltered league-wide query is allowed, rather than the API
    requiring OffPlayerID or a team filter. If it refuses, --by-team walks
    the 30 teams per season instead.
  * The exact resultSets/headers shape of the response.
  * The source of name/country/position. PLAYER_INDEX_URL is the best
    candidate; the matchup rows themselves carry only IDs and names.
  * Which pairs get an m/ page. 1,319 of the 1,321 committed pages are
    exactly the distinct pairs in pairs_top.json; the remaining two
    (grayson-allen-vs-jordan-clarkson, ivica-zubac-vs-jaxson-hayes) are not,
    so the rule is not fully recovered. Existing m/ pair files are
    refreshed in place and no new pair set is invented (new p/ pages are
    added; new m/ pages are not).

hero_matchups.json is hand-written editorial copy ("MVP centers, conference
rivals"). It is never touched.

VERIFY BEFORE YOU WRITE
-----------------------
Because the endpoint is a guess, nothing should overwrite 2,545 pages until
the guess is confirmed. Two gates:

  build/verify-matchup-fetch.bat   read-only. Fetches one player, transforms
                                   it in memory, diffs against the committed
                                   data/p/nikola-jokic.json, prints PASS or
                                   FAIL plus the diff. Writes nothing in the
                                   repo; its cache goes to %TEMP%. On PASS it
                                   records a marker keyed to this file's
                                   SHA-256.

  build/refresh-matchup-data.bat   refuses to start unless that marker exists
                                   and still matches this file, then re-runs
                                   the same check live before touching
                                   anything. Editing this file invalidates the
                                   marker, because an old PASS proves nothing
                                   about new code.

USAGE
-----
    python build/fetch_matchup_data.py                 # fetch (cached) + transform
    python build/fetch_matchup_data.py --fetch-only    # just fill the cache
    python build/fetch_matchup_data.py --transform-only
    python build/fetch_matchup_data.py --self-test     # transform unit test, no network
    python build/fetch_matchup_data.py --probe-boxscore  # one playoff game: fields + params
    python build/fetch_matchup_data.py --verify-slug nikola-jokic
    python build/fetch_matchup_data.py --seasons 2025-26 --refresh
    python build/fetch_matchup_data.py --current-max-age-hours 0   # refetch the season in progress now
    python build/fetch_matchup_data.py --cache-dir TMPDIR --verify-slug SLUG

Resumable: each (season, season type) response is cached under
build/.cache/matchups/. A run that dies part-way picks up where it left off.
Incremental: a finished season's cache is reused for ever (once it was
written after the season ended); only the season in progress, its playoff
list and the player index are re-requested, once older than
--current-max-age-hours. --refresh re-requests everything.
"""

import argparse
import collections
import datetime
import itertools
import json
import os
import random
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import playoff_games as pg  # noqa: E402  - playoffs come from per-game data
# The noindex rule lives with the page head it decides: one definition.
from generate_matchup_pages import page_has_opponents  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
DEFAULT_CACHE = Path(__file__).resolve().parent / ".cache" / "matchups"

# ---------------------------------------------------------------------------
# Endpoint (UNVERIFIED - see the module docstring)
# ---------------------------------------------------------------------------

MATCHUPS_URL = "https://stats.nba.com/stats/leagueseasonmatchups"
PLAYER_INDEX_URL = "https://stats.nba.com/stats/playerindex"

# stats.nba.com rejects anything that does not look like a browser. Referer
# and User-Agent are the two it actually enforces; the x-nba-stats-* pair is
# what nba.com's own front end sends.
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"),
    "Referer": "https://www.nba.com/",
    "Origin": "https://www.nba.com",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Connection": "keep-alive",
    "x-nba-stats-origin": "stats",
    "x-nba-stats-token": "true",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-site",
}

# The season list is worked out from today's date, not hard-coded: it runs
# from 2017-18 (the first season of NBA matchup tracking) through the season
# in progress, and a new season joins on October 1 (training camps open in
# late September, games tip off in late October). So on 2026-11-05 it ends at
# 2026-27, and 2027-28 is added by itself on 2027-10-01. Before a new
# season's first game the API has no rows for it; main() then builds without
# it rather than failing (see CURRENT_SEASON below).
FIRST_SEASON_START = 2017
SEASON_ROLLOVER_MONTH = 10


def season_label(start_year: int) -> str:
    """2026 -> '2026-27'."""
    return "%d-%02d" % (start_year, (start_year + 1) % 100)


def current_season(today=None) -> str:
    """The season in progress (or about to start) on `today` (UTC)."""
    today = today or datetime.datetime.now(datetime.timezone.utc).date()
    start = today.year if today.month >= SEASON_ROLLOVER_MONTH else today.year - 1
    return season_label(start)


def seasons_through(today=None) -> list:
    """Every season from 2017-18 through current_season(today), oldest first."""
    last = int(current_season(today)[:4])
    return [season_label(y) for y in range(FIRST_SEASON_START, last + 1)]


SEASONS = seasons_through()
# The only season whose data can still change. Its regular-season response,
# its playoff game list and the player index are re-requested on every run
# once the cached copy is older than --current-max-age-hours; every earlier
# season is finished, so its cache is reused for ever (incremental refresh).
CURRENT_SEASON = SEASONS[-1]
SEASON_TYPES = {"RS": "Regular Season", "PO": "Playoffs"}

# Stat fields on a matchup row, mapped to the names used in data/.
# MATCHUP_BLK and SFL are returned by the API but are not carried into data/.
FIELD_MAP = {
    "GP": "games",
    "PARTIAL_POSS": "poss",
    "PLAYER_PTS": "pts",
    "MATCHUP_FGM": "fgm",
    "MATCHUP_FGA": "fga",
    "MATCHUP_FG3M": "fg3m",
    "MATCHUP_FG3A": "fg3a",
    "MATCHUP_FTM": "ftm",
    "MATCHUP_FTA": "fta",
    "MATCHUP_AST": "ast",
    "MATCHUP_TOV": "tov",
}
RAW_KEYS = ("games", "poss", "pts", "fgm", "fga", "fg3m", "fg3a",
            "ftm", "fta", "ast", "tov")

# PROVEN from the committed data: every counting stat is a JSON int and poss is
# the only float. The API returns some of these as floats (GP came back as
# 3032.0), so they are coerced on the way in - "3032.0" != 3692 is a type
# mismatch on top of a value mismatch and both have to go.
INT_KEYS = tuple(k for k in RAW_KEYS if k != "poss")

MIN_OPP_POSS = 10        # PROVEN: opponents are listed at poss >= 10
# PROVEN: a player has a p/ page when max(career asOff poss, career asDef
# poss) >= 100, and player_index.json's totalPoss is that max rounded to a
# whole number (1,224 of 1,224 committed entries; every player missing a page
# peaks below 50). main() uses it to give newly qualifying players, rookies
# included, their page.
QUALIFY_MIN_POSS = 100


def qualifying_poss(payload: dict) -> float:
    """The number the page threshold and totalPoss are taken from."""
    career = payload.get("career") or {}
    return max((career.get("asOff") or {}).get("poss") or 0,
               (career.get("asDef") or {}).get("poss") or 0)

# The committed data stores G / F / C. playerindex returns the POSITION column
# in one of two shapes depending on the endpoint version - the spelled-out word
# ("Guard", "Guard-Forward") or the abbreviation ("G", "G-F"). The first
# version of this only handled words, so every abbreviation fell through to ""
# and pos came back empty for everyone. Both are accepted now, and only the
# first component of a hyphenated value is used.
POS_FROM_WORD = {"Guard": "G", "Forward": "F", "Center": "C",
                 "G": "G", "F": "F", "C": "C",
                 "GUARD": "G", "FORWARD": "F", "CENTER": "C"}


def normalise_pos(raw) -> str:
    """'Guard-Forward' -> 'G'; 'G-F' -> 'G'; 'Center' -> 'C'; junk -> ''."""
    token = (raw or "").replace("/", "-").split("-")[0].strip()
    if not token:
        return ""
    return POS_FROM_WORD.get(token, POS_FROM_WORD.get(token.title(), ""))

# Lifted verbatim from data/player_index.json: 57 countries, no conflicts.
COUNTRY_ISO = {
    "Angola":              "ao",
    "Argentina":           "ar",
    "Australia":           "au",
    "Austria":             "at",
    "Bahamas":             "bs",
    "Belgium":             "be",
    "Bosnia":              "ba",
    "Brazil":              "br",
    "Bulgaria":            "bg",
    "Cameroon":            "cm",
    "Canada":              "ca",
    "China":               "cn",
    "Croatia":             "hr",
    "Czech Republic":      "cz",
    "DR Congo":            "cd",
    "Dominican Republic":  "do",
    "Egypt":               "eg",
    "Finland":             "fi",
    "France":              "fr",
    "Gabon":               "ga",
    "Germany":             "de",
    "Ghana":               "gh",
    "Great Britain":       "gb",
    "Greece":              "gr",
    "Guinea":              "gn",
    "Haiti":               "ht",
    "Indonesia":           "id",
    "Israel":              "il",
    "Italy":               "it",
    "Jamaica":             "jm",
    "Japan":               "jp",
    "Latvia":              "lv",
    "Lebanon":             "lb",
    "Lithuania":           "lt",
    "Mali":                "ml",
    "Mexico":              "mx",
    "Montenegro":          "me",
    "Netherlands":         "nl",
    "New Zealand":         "nz",
    "Nigeria":             "ng",
    "Philippines":         "ph",
    "Poland":              "pl",
    "Portugal":            "pt",
    "Puerto Rico":         "pr",
    "Republic of Georgia": "ge",
    "Russia":              "ru",
    "Senegal":             "sn",
    "Serbia":              "rs",
    "Slovenia":            "si",
    "South Sudan":         "ss",
    "Spain":               "es",
    "Sweden":              "se",
    "Switzerland":         "ch",
    "Tunisia":             "tn",
    "Turkey":              "tr",
    "Ukraine":             "ua",
    "United States":       "us",
}


def slugify(name: str) -> str:
    """PROVEN: reproduces all 1,224 committed slugs exactly."""
    s = unicodedata.normalize("NFD", name or "")
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = s.lower()
    s = re.sub(r"[.'’]", "", s)
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------

class FetchError(RuntimeError):
    """A request that did not return JSON. `server` is True when the NBA's
    side failed (5xx, 429, timeout, dropped connection) after every retry:
    nothing about the request was wrong, so a later run can succeed. False
    for a 4xx, which will not fix itself."""

    def __init__(self, msg: str, server: bool = False):
        super().__init__(msg)
        self.server = server


class EmptyResponse(RuntimeError):
    """The API accepted the request and returned a table with no rows.

    That is different from an HTTP failure: the parameters are wrong rather
    than the service being unavailable, so retrying the same query for ever
    will not help. Nothing is cached, and the caller runs the probe.
    """

    def __init__(self, label: str, params: dict):
        super().__init__("%s: the API returned an empty table" % label)
        self.label = label
        self.params = params


def http_json(url: str, params: dict, timeout: int, tries: int, delay: float) -> dict:
    """GET with browser headers, retrying with exponential backoff and jitter."""
    full = "%s?%s" % (url, urllib.parse.urlencode(params))
    last = None
    for attempt in range(1, tries + 1):
        try:
            req = urllib.request.Request(full, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last = "HTTP %s" % exc.code
            # 4xx other than 429 will not fix themselves; stop early.
            if exc.code not in (429, 500, 502, 503, 504):
                raise FetchError("%s for %s" % (last, full), server=False) from exc
        except Exception as exc:                      # noqa: BLE001 - retried
            last = "%s: %s" % (type(exc).__name__, exc)
        if attempt < tries:
            back = delay * (2 ** (attempt - 1)) + random.uniform(0, 1)
            print("    retry %d/%d in %.1fs (%s)" % (attempt, tries, back, last))
            time.sleep(back)
    raise FetchError("gave up after %d attempts: %s (%s)" % (tries, last, full), server=True)


# The 30 NBA team IDs, contiguous. Used only if the probe finds that playoff
# matchups are served per-team rather than league-wide.
TEAM_IDS = [str(1610612737 + i) for i in range(30)]

PO_STRATEGY_FILE = "po_strategy.json"


def count_rows(payload: dict) -> int:
    sets = payload.get("resultSets") or payload.get("resultSet") or []
    if isinstance(sets, dict):
        sets = [sets]
    return sum(len(rs.get("rowSet") or []) for rs in sets if isinstance(rs, dict))


def cache_path(cache: Path, season: str, phase: str, team_id: str = "") -> Path:
    name = "%s_%s%s.json" % (season, phase, ("_t%s" % team_id) if team_id else "")
    return cache / name


def po_strategy(cache: Path) -> dict:
    """How to ask for playoffs. Written by --probe-playoffs once it finds a
    combination that actually returns rows. Absent = the documented default."""
    path = cache / PO_STRATEGY_FILE
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:                             # noqa: BLE001
            pass
    return {"params": {"SeasonType": "Playoffs"}, "fanout": "none"}


def matchup_params(season: str, phase: str, cache: Path, team_id: str = "") -> dict:
    """The query for one (season, season type). Regular season and playoffs
    differ ONLY by SeasonType unless a probe has recorded otherwise."""
    params = {
        "LeagueID": "00",
        "PerMode": "Totals",
        "Season": season,
        "SeasonType": SEASON_TYPES[phase],
        "OffPlayerID": "",
        "DefPlayerID": "",
        "OffTeamID": team_id,
        "DefTeamID": "",
    }
    if phase == "PO":
        params.update(po_strategy(cache).get("params") or {})
        if team_id:
            params["OffTeamID"] = team_id
    return params


def current_cache_stale(path: Path, season: str, args) -> bool:
    """Should this cached response be requested again?

    The season in progress: yes, once the copy is older than
    --current-max-age-hours. The window is there so the live verification
    and the fetch straight after it (same cache) do not download it twice.

    A finished season: only if the copy was written before that season
    ended (July 1 of its end year), e.g. a 2025-26 response cached during
    the 2026 Finals. It is fetched once more and then frozen for ever."""
    if season != CURRENT_SEASON:
        return not pg.fetched_after_season_end(path, season)
    try:
        age = time.time() - path.stat().st_mtime
    except OSError:
        return False
    return age > float(getattr(args, "current_max_age_hours", 12)) * 3600


def fetch_matchups(season: str, phase: str, args, team_id: str = "") -> dict:
    """One (season, season type[, team]) response, cached on disk.

    A response with no rows is never cached. The nine empty playoff files
    from the previous run are therefore treated as cache misses and
    re-requested, while the regular-season cache - which is correct and took
    minutes to download - is reused untouched.
    """
    cache = Path(args.cache_dir)
    path = cache_path(cache, season, phase, team_id)
    if path.exists() and not args.refresh and current_cache_stale(path, season, args):
        print("  %s %s: %s - refetching"
              % (season, phase, ("cached copy is older than %sh and the season is still"
                                 " being played" % args.current_max_age_hours)
                 if season == CURRENT_SEASON else "cached before the season ended"))
    elif path.exists() and not args.refresh:
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
        except Exception:                             # noqa: BLE001
            cached = None
        if cached is not None:
            if count_rows(cached) > 0:
                return cached
            print("  %s %s: cached response has 0 rows - discarding and refetching"
                  % (season, phase))
            try:
                path.unlink()
            except OSError:
                pass

    params = matchup_params(season, phase, cache, team_id)
    label = "%s %s%s" % (season, phase, (" team %s" % team_id) if team_id else "")

    for attempt in range(1, args.empty_retries + 1):
        print("  fetching %s" % label)
        payload = http_json(MATCHUPS_URL, params, args.timeout, args.retries, args.retry_delay)
        n = count_rows(payload)
        time.sleep(args.delay)
        if n > 0:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload), encoding="utf-8", newline="\n")
            print("    %d row(s)" % n)
            return payload
        print("    0 rows - treating as a failed request (attempt %d/%d), not caching"
              % (attempt, args.empty_retries))
        if attempt < args.empty_retries:
            time.sleep(args.retry_delay * attempt)

    raise EmptyResponse(label, params)


def fetch_player_index(args) -> dict:
    """Name / country / position, merged across seasons.

    UNVERIFIED: the endpoint, its parameters and the COUNTRY / POSITION
    column names. Historical=1 is what should pull retired players in, which
    matters because the committed data spans nine seasons. Later seasons win
    on conflict. If this cannot be fetched the pages still build, just
    without the flag and position.
    """
    cache = Path(args.cache_dir)
    path = cache / "playerindex.json"
    # Re-requested on the same schedule as the season in progress, so a
    # rookie gets a country and position the week they first appear.
    if (path.exists() and not args.refresh
            and not current_cache_stale(path, CURRENT_SEASON, args)):
        return json.loads(path.read_text(encoding="utf-8"))

    merged: dict = {}
    for season in args.seasons:
        params = {
            "LeagueID": "00",
            "Season": season,
            "SeasonType": "Regular Season",
            "Historical": "1",
            "Active": "",
            "College": "", "Country": "", "DraftPick": "", "DraftRound": "",
            "DraftYear": "", "Height": "", "TeamID": "0", "Weight": "",
        }
        print("  fetching player index %s" % season)
        payload = http_json(PLAYER_INDEX_URL, params, args.timeout,
                            args.retries, args.retry_delay)
        for row in result_rows(payload):
            pid = str(row.get("PERSON_ID") or "")
            if pid:
                merged[pid] = row
        time.sleep(args.delay)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"_merged": merged}), encoding="utf-8", newline="\n")
    return {"_merged": merged}


def player_index_rows(payload: dict):
    """Yield rows from either the merged cache or a raw resultSets payload."""
    if isinstance(payload, dict) and "_merged" in payload:
        for row in payload["_merged"].values():
            yield row
    else:
        for row in result_rows(payload):
            yield row


def apply_player_index(players: dict, payload: dict) -> int:
    n = 0
    for row in player_index_rows(payload):
        pid = str(row.get("PERSON_ID") or "")
        if pid not in players:
            continue
        country = row.get("COUNTRY") or ""
        players[pid]["country"] = country
        players[pid]["iso"] = COUNTRY_ISO.get(country, "")
        players[pid]["pos"] = normalise_pos(row.get("POSITION"))
        n += 1
    return n


# NBA SEASON_ID convention: the leading digit is the season type.
#   1 pre-season, 2 regular season, 4 playoffs, 5 play-in, 6 NBA Cup final
# Trusting this rather than "whichever request the row arrived in" means a
# response that carries both phases is still split correctly, and it surfaces
# the case where a Playoffs request silently returns regular-season rows.
SEASON_ID_PHASE = {"2": "RS", "4": "PO"}


def phase_from_row(row: dict, requested: str):
    """(phase, note). note is set when the row could not be classified."""
    sid = str(row.get("SEASON_ID") or "").strip()
    if sid and sid[0] in SEASON_ID_PHASE:
        return SEASON_ID_PHASE[sid[0]], None
    if sid:
        return None, "SEASON_ID=%s" % sid[0]
    return requested, "no SEASON_ID column"


def validate_headers(headers, where: str) -> list:
    """Fail loudly on a response that is missing the columns we read.

    Silently summing absent columns is how you end up with numbers that look
    plausible and are wrong, which is exactly what the verification gate
    exists to stop.
    """
    if not headers:
        return ["%s: response carries no headers" % where]
    missing = [h for h in list(FIELD_MAP) + ["OFF_PLAYER_ID", "DEF_PLAYER_ID"]
               if h not in headers]
    return ["%s: missing column(s): %s" % (where, ", ".join(missing))] if missing else []


def result_rows(payload: dict):
    """Yield dicts from a stats.nba.com resultSets payload.

    UNVERIFIED shape: {"resultSets":[{"headers":[...],"rowSet":[[...]]}]}.
    Accepts "resultSet" as well, which some endpoints use.
    """
    sets = payload.get("resultSets") or payload.get("resultSet") or []
    if isinstance(sets, dict):
        sets = [sets]
    for rs in sets:
        headers = rs.get("headers") or []
        for row in rs.get("rowSet") or []:
            yield dict(zip(headers, row))


# ---------------------------------------------------------------------------
# Transform  (the rules below are the PROVEN ones)
# ---------------------------------------------------------------------------

def blank():
    return {k: 0 for k in RAW_KEYS}


def _num(v):
    return 0 if v is None else v


def accumulate(acc: dict, row: dict) -> dict:
    for api_key, our_key in FIELD_MAP.items():
        acc[our_key] = acc.get(our_key, 0) + _num(row.get(api_key))
    return acc


def derive(s: dict) -> dict:
    """PROVEN over 99,876 committed stat blocks.

    A zero denominator yields null, never 0.0. That distinction is real: the
    page JS renders null as an em dash and 0.0 as "0.0%", and it holds in
    every one of the 725,000+ zero-denominator cases in the committed data.
    """
    out = {k: (round(s[k], 1) if k == "poss" else int(round(s[k]))) for k in RAW_KEYS}
    out["fg_pct"] = round(out["fgm"] / out["fga"], 3) if out["fga"] else None
    out["fg3_pct"] = round(out["fg3m"] / out["fg3a"], 3) if out["fg3a"] else None
    out["efg_pct"] = (round((out["fgm"] + 0.5 * out["fg3m"]) / out["fga"], 3)
                      if out["fga"] else None)
    if out["poss"]:
        out["pts_per_100"] = round(100 * out["pts"] / out["poss"], 1)
        out["ast_per_100"] = round(100 * out["ast"] / out["poss"], 1)
        out["tov_per_100"] = round(100 * out["tov"] / out["poss"], 1)
    else:
        out["pts_per_100"] = out["ast_per_100"] = out["tov_per_100"] = None
    return out


def total(cells: dict, keys=None) -> dict:
    """Sum a {(season, phase): raw} map, optionally restricted to some keys."""
    acc = blank()
    for key, cell in cells.items():
        if keys is not None and key not in keys:
            continue
        for k in RAW_KEYS:
            acc[k] += cell.get(k, 0)
    return acc


def windows(cells: dict, seasons: list) -> dict:
    """PROVEN: ytd / last3 / last5 are the sums of the last 1 / 3 / 5 seasons."""
    out = {}
    for name, n in (("ytd", 1), ("last3", 3), ("last5", 5)):
        wanted = set(seasons[-n:])
        out[name] = derive(total(cells, {k for k in cells if k[0] in wanted}))
    return out


def by_phase(cells: dict) -> dict:
    out = {}
    for phase in ("RS", "PO"):
        keys = {k for k in cells if k[1] == phase}
        if keys:
            out[phase] = derive(total(cells, keys))
    return out


def by_season(cells: dict) -> dict:
    out = {}
    for season in sorted({k[0] for k in cells}):
        out[season] = derive(total(cells, {k for k in cells if k[0] == season}))
    return out


def build_dataset(rows, players: dict, seasons: list):
    """rows -> {(off_id, def_id): {(season, phase): raw}} plus per-player totals."""
    pairs = {}
    for row in rows:
        off = str(row.get("OFF_PLAYER_ID") or "")
        dfn = str(row.get("DEF_PLAYER_ID") or "")
        if not off or not dfn:
            continue
        season = row.get("_SEASON")
        phase = row.get("_PHASE")
        cell = pairs.setdefault((off, dfn), {}).setdefault((season, phase), blank())
        accumulate(cell, row)
        for pid, key in ((off, "OFF_PLAYER_NAME"), (dfn, "DEF_PLAYER_NAME")):
            if pid not in players and row.get(key):
                players[pid] = {"name": row[key]}
    return pairs


def player_payload(pid: str, pairs: dict, players: dict, seasons: list) -> dict:
    """One data/p/<slug>.json."""
    info = players.get(pid, {})
    name = info.get("name", "")

    def side(as_off: bool):
        listed, all_cells = [], {}
        for (off, dfn), cells in pairs.items():
            me, other = (off, dfn) if as_off else (dfn, off)
            if me != pid:
                continue
            for k, v in cells.items():
                acc = all_cells.setdefault(k, blank())
                for key in RAW_KEYS:
                    acc[key] += v.get(key, 0)
            career = derive(total(cells))
            if career["poss"] < MIN_OPP_POSS:      # PROVEN cut
                continue
            oi = players.get(other, {})
            listed.append({
                "id": other,
                "name": oi.get("name", ""),
                "slug": slugify(oi.get("name", "")),
                "country": oi.get("country", ""),
                "iso": oi.get("iso", ""),
                "pos": oi.get("pos", ""),
                "career": career,
                "byPhase": by_phase(cells),
                "byWindow": windows(cells, seasons),
            })
        listed.sort(key=lambda o: o["career"]["poss"], reverse=True)
        return listed, all_cells

    as_off, off_cells = side(True)
    as_def, def_cells = side(False)
    return {
        "playerId": pid,
        "name": name,
        "slug": slugify(name),
        "country": info.get("country", ""),
        "iso": info.get("iso", ""),
        "pos": info.get("pos", ""),
        "ytdLabel": seasons[-1],
        "career": {
            "asOff": derive(total(off_cells)),
            "asDef": derive(total(def_cells)),
            "asOffByWindow": windows(off_cells, seasons),
            "asDefByWindow": windows(def_cells, seasons),
        },
        "asOff": as_off,
        "asDef": as_def,
    }


def pair_payload(a_id: str, b_id: str, pairs: dict, players: dict, seasons: list) -> dict:
    """One data/m/<slugA>-vs-<slugB>.json."""
    def meta(pid):
        i = players.get(pid, {})
        return {"id": pid, "name": i.get("name", ""), "slug": slugify(i.get("name", "")),
                "country": i.get("country", ""), "iso": i.get("iso", ""),
                "pos": i.get("pos", "")}

    def direction(off, dfn):
        cells = pairs.get((off, dfn), {})
        return {"career": derive(total(cells)),
                "byPhase": by_phase(cells),
                "bySeason": by_season(cells)}

    return {
        "playerA": meta(a_id),
        "playerB": meta(b_id),
        "ytdLabel": seasons[-1],
        "seasons_loaded": list(reversed(seasons)),
        "aGuardedByB": direction(a_id, b_id),
        "bGuardedByA": direction(b_id, a_id),
    }


# ---------------------------------------------------------------------------
# Self-test: exercises the transform without touching the network
# ---------------------------------------------------------------------------

def self_test() -> int:
    """Feed synthetic rows through the transform and check the invariants that
    were proven against the committed data. This does NOT prove the data
    matches the NBA's - only that the transform obeys the rules."""
    seasons = SEASONS
    rows = []
    rnd = random.Random(1)
    for season in seasons:
        for phase in ("RS", "PO"):
            if phase == "PO" and rnd.random() < 0.4:
                continue
            rows.append({
                "_SEASON": season, "_PHASE": phase,
                "OFF_PLAYER_ID": "1", "OFF_PLAYER_NAME": "Nikola Jokić",
                "DEF_PLAYER_ID": "2", "DEF_PLAYER_NAME": "Joel Embiid",
                "GP": rnd.randint(1, 5), "PARTIAL_POSS": round(rnd.uniform(20, 300), 1),
                "PLAYER_PTS": rnd.randint(0, 90), "MATCHUP_FGM": rnd.randint(0, 30),
                "MATCHUP_FGA": rnd.randint(31, 70), "MATCHUP_FG3M": rnd.randint(0, 9),
                "MATCHUP_FG3A": rnd.randint(10, 25), "MATCHUP_FTM": rnd.randint(0, 9),
                "MATCHUP_FTA": rnd.randint(10, 15), "MATCHUP_AST": rnd.randint(0, 20),
                "MATCHUP_TOV": rnd.randint(0, 12),
            })
    players = {}
    pairs = build_dataset(rows, players, seasons)
    players["1"].update(country="Serbia", iso="rs", pos="C")
    players["2"].update(country="USA", iso="us", pos="C")

    pair = pair_payload("1", "2", pairs, players, seasons)
    d = pair["aGuardedByB"]
    fails = []

    if pair["playerA"]["slug"] != "nikola-jokic":
        fails.append("slugify: %r" % pair["playerA"]["slug"])

    c = d["career"]
    for name, group in (("byPhase", d["byPhase"]), ("bySeason", d["bySeason"])):
        for k in RAW_KEYS:
            s = round(sum(v[k] for v in group.values()), 4)
            if abs(s - round(c[k], 4)) > 1e-4:
                fails.append("career != sum(%s) for %s: %s vs %s" % (name, k, s, c[k]))

    if c["fga"] and c["fg_pct"] != round(c["fgm"] / c["fga"], 3):
        fails.append("fg_pct")
    if c["poss"] and c["pts_per_100"] != round(100 * c["pts"] / c["poss"], 1):
        fails.append("pts_per_100")

    pl = player_payload("1", pairs, players, seasons)
    bw = pl["asOff"][0]["byWindow"]
    for name, n in (("ytd", 1), ("last3", 3), ("last5", 5)):
        want = blank()
        for s in seasons[-n:]:
            if s in d["bySeason"]:
                for k in RAW_KEYS:
                    want[k] += d["bySeason"][s][k]
        for k in RAW_KEYS:
            if abs(round(want[k], 4) - round(bw[name][k], 4)) > 1e-4:
                fails.append("byWindow %s %s: %s vs %s" % (name, k, want[k], bw[name][k]))

    have = set(pair_payload("1", "2", pairs, players, seasons).keys())
    want = {"playerA", "playerB", "ytdLabel", "seasons_loaded", "aGuardedByB", "bGuardedByA"}
    if have != want:
        fails.append("m/ top-level keys: %s" % (have ^ want))
    have = set(pl.keys())
    want = {"playerId", "name", "slug", "country", "iso", "pos", "ytdLabel",
            "career", "asOff", "asDef"}
    if have != want:
        fails.append("p/ top-level keys: %s" % (have ^ want))

    if fails:
        print("SELF-TEST FAILED:")
        for f in fails:
            print("  ! %s" % f)
        return 1
    print("SELF-TEST OK: slug rule, derived fields, career==sum(byPhase)==sum(bySeason),")
    print("  byWindow==last-N seasons, and both payload shapes all hold.")
    print("  (Self-consistency only - it does not prove the numbers match the NBA's.)")
    return 0


# ---------------------------------------------------------------------------
# Verification against a committed file
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Verification marker
#
# refresh-matchup-data.bat refuses to run unless a PASS marker exists that was
# written for the CURRENT contents of this file. Editing the fetcher
# invalidates the marker, because an old PASS no longer proves anything about
# new code. Kept here rather than as a one-liner inside the .bat, where
# quoting makes it easy to write a check that silently always succeeds.
# ---------------------------------------------------------------------------

MARKER_OK, MARKER_MISSING, MARKER_STALE = 0, 3, 4


# Every file whose logic the verification vouches for. Editing any of them
# invalidates the marker - including playoff_games.py, which would otherwise be
# a way to change the fetch without re-verifying it.
MARKER_FILES = ("fetch_matchup_data.py", "playoff_games.py")


def _self_hash() -> str:
    import hashlib
    h = hashlib.sha256()
    here = Path(__file__).resolve().parent
    for name in MARKER_FILES:
        h.update(name.encode("utf-8") + b"\0")
        h.update((here / name).read_bytes())
    return h.hexdigest()


def marker_write(path: str, slug: str) -> int:
    import datetime
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("PASS\n%s\n%s\n%s\n" % (
        datetime.datetime.now().isoformat(timespec="seconds"), slug, _self_hash()),
        encoding="utf-8", newline="\n")
    print("verification recorded: %s" % p)
    return 0


def marker_check(path: str) -> int:
    p = Path(path)
    if not p.exists():
        return MARKER_MISSING
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return MARKER_MISSING
    if len(lines) < 4 or lines[0].strip() != "PASS":
        return MARKER_STALE
    if lines[3].strip() != _self_hash():
        return MARKER_STALE
    return MARKER_OK


# Candidate playoff queries, tried in order until one returns rows.
#
# The current code already sends SeasonType="Playoffs" - that was the first
# suspect and it is not the bug, because the league-wide playoff query returns
# a valid, empty SeasonMatchups table. So the question is which OTHER knob the
# endpoint wants, and rather than guess again this asks the API directly. Each
# entry is (label, extra params, fanout).
PO_CANDIDATES = [
    ("SeasonType=Playoffs (current)",      {"SeasonType": "Playoffs"},        "none"),
    ("SeasonType=Playoffs, no PerMode",    {"SeasonType": "Playoffs",
                                            "PerMode": None},                 "none"),
    ("SeasonType=Playoffs, PerMode=PerGame", {"SeasonType": "Playoffs",
                                              "PerMode": "PerGame"},          "none"),
    ("SeasonType=Playoffs, empty params dropped", {"SeasonType": "Playoffs",
                                                   "OffPlayerID": None,
                                                   "DefPlayerID": None,
                                                   "OffTeamID": None,
                                                   "DefTeamID": None},        "none"),
    ("SeasonType=Post Season",             {"SeasonType": "Post Season"},     "none"),
    ("SeasonType=Playoff",                 {"SeasonType": "Playoff"},         "none"),
    ("SeasonType=Playoffs + OffTeamID",    {"SeasonType": "Playoffs",
                                            "OffTeamID": "1610612743"},       "team"),
    ("SeasonType=Playoffs + DefTeamID",    {"SeasonType": "Playoffs",
                                            "DefTeamID": "1610612743"},       "team"),
    ("SeasonType=Playoffs + OffPlayerID",  {"SeasonType": "Playoffs",
                                            "OffPlayerID": "203999"},         "player"),
    ("SeasonType=Playoffs + DefPlayerID",  {"SeasonType": "Playoffs",
                                            "DefPlayerID": "203999"},         "player"),
]

PROBE_SEASON = "2023-24"


def probe_playoffs(args) -> int:
    """Ask the API which playoff query actually returns rows.

    Roughly ten rate-limited requests against one season that definitely had
    playoffs. On a hit the winning combination is written to the cache as
    po_strategy.json and every later playoff request uses it.
    """
    cache = Path(args.cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    season = args.probe_season

    print("=" * 70)
    print(" PROBE  which playoff query returns rows?   season %s" % season)
    print("=" * 70)
    print(" Note: SeasonType=\"Playoffs\" is what the fetcher already sends. It is")
    print(" included below as the baseline, to confirm it really does come back")
    print(" empty rather than being mis-sent.")
    print()

    # A regular-season call first, so a total failure is distinguishable from
    # a playoff-specific one.
    base = {"LeagueID": "00", "PerMode": "Totals", "Season": season,
            "SeasonType": "Regular Season", "OffPlayerID": "", "DefPlayerID": "",
            "OffTeamID": "", "DefTeamID": ""}
    try:
        n = count_rows(http_json(MATCHUPS_URL, base, args.timeout, args.retries,
                                 args.retry_delay))
        print("  %-44s %8s rows   %s" % ("SeasonType=Regular Season (control)", n,
                                         "ok" if n else "!! control is empty too"))
    except FetchError as exc:
        print("  control request failed: %s" % exc)
        return 2
    time.sleep(args.delay)

    winner = None
    for label, extra, fanout in PO_CANDIDATES:
        params = dict(base)
        for k, v in extra.items():
            if v is None:
                params.pop(k, None)
            else:
                params[k] = v
        try:
            n = count_rows(http_json(MATCHUPS_URL, params, args.timeout,
                                     args.retries, args.retry_delay))
        except FetchError as exc:
            print("  %-44s   ERROR  %s" % (label, exc))
            time.sleep(args.delay)
            continue
        print("  %-44s %8d rows%s" % (label, n, "   <-- WORKS" if n else ""))
        if n and winner is None:
            winner = (label, extra, fanout)
        time.sleep(args.delay)

    print("-" * 70)
    if not winner:
        print(" No candidate returned playoff rows.")
        print(" That points at the endpoint not serving playoff matchups at all,")
        print(" rather than at a parameter. Send this output to Claude.")
        return 1

    label, extra, fanout = winner
    strategy = {"params": {k: v for k, v in extra.items() if v is not None},
                "drop": [k for k, v in extra.items() if v is None],
                "fanout": fanout, "found_via": label, "probe_season": season}
    (cache / PO_STRATEGY_FILE).write_text(json.dumps(strategy, indent=1), encoding="utf-8", newline="\n")
    print(" WORKS: %s" % label)
    print(" Saved to %s" % (cache / PO_STRATEGY_FILE))
    if fanout in ("team", "player"):
        print()
        print(" NOTE: this needs a %s filter, so playoffs cannot be pulled in one" % fanout)
        print(" request per season. Send this output to Claude before re-running;")
        print(" the fan-out has to be written and it changes the request count.")
        return 3
    print(" Re-run the verification: playoff requests will now use it.")
    return 0


def diagnose(cache: Path, seasons: list) -> int:
    """Describe what is actually in the cache: which requests returned rows,
    what the result sets and columns are called, and one sample row.

    This is what to run when the verification fails in a way the diff does not
    explain. It is read-only and makes no requests.
    """
    print("=" * 70)
    print(" DIAGNOSE  cache: %s" % cache)
    print("=" * 70)
    if not cache.exists():
        print("  the cache directory does not exist")
        return 2

    sample_printed = False
    for season in seasons:
        for phase in SEASON_TYPES:
            path = cache_path(cache, season, phase)
            if not path.exists():
                print("  %-9s %-3s  (no cache file)" % (season, phase))
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except Exception as exc:                  # noqa: BLE001
                print("  %-9s %-3s  UNREADABLE: %s" % (season, phase, exc))
                continue

            sets = payload.get("resultSets") or payload.get("resultSet") or []
            if isinstance(sets, dict):
                sets = [sets]
            if not sets:
                keys = ", ".join(sorted(payload)[:6]) if isinstance(payload, dict) else "?"
                print("  %-9s %-3s  NO resultSets  (top-level keys: %s)"
                      % (season, phase, keys))
                continue

            for rs in sets:
                rows = rs.get("rowSet") or []
                headers = rs.get("headers") or []
                sids = collections.Counter()
                for row in rows[:4000]:
                    d = dict(zip(headers, row))
                    sid = str(d.get("SEASON_ID") or "")
                    sids[sid[0] if sid else "-"] += 1
                print("  %-9s %-3s  set=%-16s rows=%-7d SEASON_ID prefixes=%s"
                      % (season, phase, rs.get("name", "?"), len(rows), dict(sids)))
                missing = validate_headers(headers, "cols")
                if missing:
                    print("        %s" % missing[0])
                if rows and not sample_printed:
                    sample_printed = True
                    print("\n    --- columns returned ---")
                    print("    %s" % ", ".join(headers))
                    print("    --- first row ---")
                    for k, v in list(zip(headers, rows[0])):
                        print("      %-22s %r" % (k, v))
                    print()

    # ---- playoffs: per-game cache --------------------------------------
    print("\n  playoffs come from per-game data (the season endpoint returns none)")
    strat = pg.strategy(cache)
    print("    strategy: %s" % (json.dumps(strat) if strat else "none yet - the probe has not passed"))
    total_games = cached_games = 0
    for season in seasons:
        rows = pg.cached_game_list(season, cache)
        if rows is None:
            print("    %-9s game list not cached" % season)
            continue
        games = pg.games_in_list(rows)
        have = sum(1 for g in games if pg.game_path(cache, g).exists())
        total_games += len(games); cached_games += have
        print("    %-9s %3d playoff games listed, %3d cached, %d play-in excluded"
              % (season, len(games), have, pg.playin_count(rows)))
    print("    total: %d of %d listed games cached" % (cached_games, total_games))

    bio = cache / "playerindex.json"
    print("\n  player index cache: %s" % ("present" if bio.exists() else "MISSING"))
    if bio.exists():
        payload = json.loads(bio.read_text(encoding="utf-8"))
        rows = list(player_index_rows(payload))
        print("    entries: %d" % len(rows))
        if rows:
            r = rows[0]
            print("    columns: %s" % ", ".join(sorted(r)[:24]))
            for key in ("PERSON_ID", "COUNTRY", "POSITION"):
                print("    %-10s %r  -> normalise_pos=%r"
                      % (key, r.get(key), normalise_pos(r.get(key)) if key == "POSITION" else ""))
            pos_vals = collections.Counter(str(r.get("POSITION")) for r in rows[:4000])
            print("    POSITION values seen: %s" % dict(pos_vals.most_common(8)))
    print("\n  Send this output to Claude.")
    return 0


def _norm(obj):
    """Canonical form for comparison: sorted keys, stable float formatting."""
    return json.dumps(obj, sort_keys=True, indent=1, ensure_ascii=False).splitlines()


def reference_seasons(seasons: list):
    """(completed, in_progress) as of the reference build.

    The reference build is the one that wrote data/: meta.json's ytd_label
    names the season in progress at that time (2025-26 for the first build,
    2026-06-03; each refresh moves it). Seasons before it were finished and
    are frozen for ever; the in-progress one has gained games since, so a
    correct fetcher today MUST differ on it. Comparing it would make the gate
    permanently unpassable, so it is reported as drift instead.
    """
    in_progress = None
    meta_path = REPO / "data" / "meta.json"
    if meta_path.exists():
        try:
            in_progress = json.loads(meta_path.read_text(encoding="utf-8")).get("ytd_label")
        except Exception:                             # noqa: BLE001
            in_progress = None
    in_progress = in_progress or seasons[-1]
    return [x for x in seasons if x < in_progress], in_progress


def _pair_files_for(slug: str):
    """The m/ pair files that involve this player slug."""
    out = []
    for path in sorted((REPO / "data" / "m").glob("*.json")):
        a, _, b = path.stem.partition("-vs-")
        if slug in (a, b):
            out.append(path)
    return out


def _compare_seasons(committed_dir: dict, built_dir: dict, wanted: list):
    """Compare bySeason cells for the named seasons. Returns (checked, diffs)."""
    cs = committed_dir.get("bySeason") or {}
    bs = built_dir.get("bySeason") or {}
    checked, diffs = 0, []
    for season in wanted:
        if season not in cs and season not in bs:
            continue
        checked += 1
        if _norm(cs.get(season)) != _norm(bs.get(season)):
            diffs.append(season)
    return checked, diffs


def _rounding_only(committed_cell, built_cell) -> bool:
    """Every count matches and poss is off by at most 0.1 - the signature of
    summing one-decimal per-game values and rounding again, not of wrong data."""
    if not committed_cell or not built_cell:
        return False
    if any(committed_cell.get(k) != built_cell.get(k) for k in INT_KEYS):
        return False
    return abs((committed_cell.get("poss") or 0) - (built_cell.get("poss") or 0)) <= 0.15


def strict_check(slug: str, pairs, players, seasons) -> dict:
    """The strict gate: per season, completed seasons only, on m/ pair files."""
    completed, in_progress = reference_seasons(seasons)
    ids = {slugify(i.get("name", "")): q for q, i in players.items()}
    p_path = REPO / "data" / "p" / ("%s.json" % slug)
    m_path = REPO / "data" / "m" / ("%s.json" % slug)
    targets = _pair_files_for(slug) if p_path.exists() else ([m_path] if m_path.exists() else [])

    res = {"pairs": 0, "cells": 0, "bad": [], "bad_cells": 0, "rounding": 0,
           "drift": 0, "po_cells": 0, "po_ok": 0, "poss_total": 0.0,
           "po_by_season": {}}
    for path in targets:
        a_slug, _, b_slug = path.stem.partition("-vs-")
        if a_slug not in ids or b_slug not in ids:
            continue
        a_id, b_id = ids[a_slug], ids[b_slug]
        committed = json.loads(path.read_text(encoding="utf-8"))
        built = pair_payload(a_id, b_id, pairs, players, seasons)
        res["pairs"] += 1
        pair_bad = []
        for direction, key in (("aGuardedByB", (a_id, b_id)), ("bGuardedByA", (b_id, a_id))):
            cs = committed[direction].get("bySeason") or {}
            bs = built[direction].get("bySeason") or {}
            cells = pairs.get(key, {})
            for season in completed:
                if season not in cs and season not in bs:
                    continue
                res["cells"] += 1
                res["poss_total"] += (cs.get(season) or {}).get("poss") or 0
                ok = _norm(cs.get(season)) == _norm(bs.get(season))
                if (season, "PO") in cells:
                    res["po_cells"] += 1
                    res["po_ok"] += ok
                    tally = res["po_by_season"].setdefault(season, [0, 0])
                    tally[0] += 1
                    tally[1] += ok
                if not ok:
                    pair_bad.append("%s %s" % (direction, season))
                    res["bad_cells"] += 1
                    res["rounding"] += _rounding_only(cs.get(season), bs.get(season))
            _, drift = _compare_seasons(committed[direction], built[direction], [in_progress])
            if drift:
                res["drift"] += 1
        if pair_bad:
            res["bad"].append((path.stem, pair_bad, committed, built))
    return res


def choose_orientation(results: dict, n_games: int, verified):
    """Pick the reading of the per-game data that reproduces the committed
    data. Returns (orientation, note)."""
    a, b = pg.ORIENTATIONS
    bad = {o: len(results[o][2]["bad"]) for o in pg.ORIENTATIONS}
    fallback = verified or pg.DEFAULT_ORIENTATION
    label = {"outer_is_offense": "outer player = offence",
             "outer_is_defense": "outer player = defence"}
    if n_games == 0:
        return fallback, "no playoff games in scope - not tested"
    if bad[a] == 0 and bad[b] > 0:
        return a, "%s  (verified: 0 mismatches, %d read the other way)" % (label[a], bad[b])
    if bad[b] == 0 and bad[a] > 0:
        return b, "%s  (verified: 0 mismatches, %d read the other way)" % (label[b], bad[a])
    if bad[a] == 0 and bad[b] == 0:
        return fallback, "%s  (both readings match - no playoff cell tells them apart)" % label[fallback]
    # Neither is exact. Pair counts saturate once the NBA's regular-season
    # revisions touch most pairs, so decide on what orientation actually
    # changes: the playoff cells. Fewer differing cells breaks a tie.
    po = {o: results[o][2]["po_ok"] for o in pg.ORIENTATIONS}
    cells = {o: results[o][2]["bad_cells"] for o in pg.ORIENTATIONS}
    best = max(pg.ORIENTATIONS, key=lambda o: (po[o], -cells[o]))
    return best, ("NEITHER reading reproduces the committed data (%d vs %d pair mismatches);"
                  " using %s: playoff cells matching June %d vs %d"
                  % (bad[a], bad[b], label[best], po[best], po[a if best == b else b]))


def verify_slug(slug: str, pairs, players, seasons, max_diff: int = 40,
                strict=None, orientation_note=None, n_games=None, revision=None) -> int:
    """Compare fetched data against the committed files, scoped to the seasons
    that were complete when data/ was built.

    The strict gate runs on m/ pair files, because they are the only committed
    files with a per-season breakdown - a p/ page only stores career, byPhase
    and byWindow totals, all of which mix the in-progress season in and would
    drift for ever. Identity and metadata on the p/ page are compared strictly
    too, since neither drifts.
    """
    completed, in_progress = reference_seasons(seasons)
    ids = {slugify(i.get("name", "")): q for q, i in players.items()}

    print("=" * 70)
    print(" VERIFY  %s" % slug)
    print("=" * 70)
    print(" Reference build      %s (data/meta.json)" % snapshot_cutoff())
    print(" STRICT  seasons      %s .. %s" % (completed[0], completed[-1]) if completed
          else " STRICT  seasons      none")
    print(" DRIFT   season       %s  (in progress at build time - reported, never fails)"
          % in_progress)
    print("-" * 70)

    p_path = REPO / "data" / "p" / ("%s.json" % slug)
    m_path = REPO / "data" / "m" / ("%s.json" % slug)
    failures = []

    # ---- identity + metadata, when the target is a player page ----------
    if p_path.exists():
        pid = ids.get(slug)
        if pid is None:
            print("  ! the fetched rows contain no player whose slug is %r." % slug)
            print("    Either the fetch returned nothing, or OFF_PLAYER_NAME /")
            print("    DEF_PLAYER_NAME are not the column names. Try --diagnose.")
            return 2
        committed = json.loads(p_path.read_text(encoding="utf-8"))
        built = player_payload(pid, pairs, players, seasons)
        for label, keys in (("identity", ("playerId", "name", "slug", "ytdLabel")),
                            ("metadata", ("country", "iso", "pos"))):
            want = {k: committed.get(k) for k in keys}
            got = {k: built.get(k) for k in keys}
            # A new season starting is not a mismatch: the season list comes
            # from the date, so the first run after October 1 labels ytd with
            # the new season while the committed page still names the old one.
            rolled = (label == "identity" and want.get("ytdLabel") != got.get("ytdLabel")
                      and got.get("ytdLabel") == seasons[-1]
                      and str(want.get("ytdLabel") or "") < seasons[-1])
            if rolled:
                want["ytdLabel"] = got["ytdLabel"]
            ok = _norm(want) == _norm(got)
            print("  %-22s %s%s" % (label, "PASS" if ok else "FAIL",
                                    ("  (ytd season rolled over: %s -> %s)"
                                     % (committed.get("ytdLabel"), seasons[-1])) if rolled else ""))
            if not ok:
                failures.append((label, want, got))
        print("  opponents listed       committed asOff %d / asDef %d,"
              "  fetched asOff %d / asDef %d"
              % (len(committed.get("asOff") or []), len(committed.get("asDef") or []),
                 len(built.get("asOff") or []), len(built.get("asDef") or [])))
        print("                         (informational: the list is poss >= 10 over ALL")
        print("                          seasons, so %s moves it)" % in_progress)
    elif not m_path.exists():
        print("  ! no committed data file for %r" % slug, file=sys.stderr)
        return 2

    if strict is None:
        strict = strict_check(slug, pairs, players, seasons)
    strict_bad = strict["bad"]

    print("-" * 70)
    if orientation_note:
        print("  ORIENTATION  %s" % orientation_note)
    if n_games is not None:
        print("  PLAYOFFS     %d game(s); completed-season cells carrying playoff data %d,"
              " matching %d" % (n_games, strict["po_cells"], strict["po_ok"]))
    if revision is None or not strict_bad:
        print("  STRICT  pairs %d, season-cells %d, mismatches %d   %s"
              % (strict["pairs"], strict["cells"], len(strict_bad),
                 "PASS" if not strict_bad else "FAIL"))
    else:
        print("  STRICT  pairs %d, season-cells %d; %d cell(s) in %d pair(s) differ from"
              " the June snapshot" % (strict["pairs"], strict["cells"], strict["bad_cells"],
                                      len(strict_bad)))
    print("  DRIFT   %d pair-direction(s) differ on %s  (expected, not a failure)"
          % (strict["drift"], in_progress))

    if strict["pairs"] == 0:
        print("-" * 70)
        print(" RESULT: INCONCLUSIVE - no committed pair file matched the fetched rows.")
        return 2

    if revision is not None and strict_bad:
        print("-" * 70)
        print_revision_report(revision)

    print("-" * 70)
    if not failures and strict_bad and revision is not None and revision["pass"]:
        print(" RESULT: PASS (%d cells revised by the NBA)" % len(revision["revised"]))
        if revision.get("untested"):
            print("   %d cell(s) not tested, retried: the NBA's server failed every retry for"
                  " a game they need. Nothing was cached for them; the next run asks again."
                  % len(revision["untested"]))
        if revision["po_single"]:
            print("   %d of them with a playoff part revised (single source), all in seasons"
                  % len(revision["po_single"]))
            print("   whose regular season the NBA demonstrably revised.")
        print("   Every completed-season cell either matches the June snapshot exactly")
        print("   or differs only where the NBA's own current sources agree on the new")
        print("   figures (listed above), within both caps.")
        return 0
    if not failures and not strict_bad:
        print(" RESULT: PASS")
        print("   Every completed season matches the committed data exactly -")
        print("   regular season from the season endpoint, playoffs rebuilt game by")
        print("   game. Endpoints, parameters, response shapes and the transform are")
        print("   confirmed against real data.")
        return 0

    print(" RESULT: FAIL")
    print("   Do NOT run refresh-matchup-data.bat. Send this output to Claude.")
    if strict["bad_cells"]:
        print("   %d season-cell(s) differ; %d of them differ ONLY in poss, by 0.1 or"
              % (strict["bad_cells"], strict["rounding"]))
        print("   less, with every count matching - that pattern is per-game rounding,")
        print("   not wrong data.")
    import difflib
    for label, want, got in failures:
        print("\n--- %s: committed vs fetched ---" % label)
        for line in list(difflib.unified_diff(_norm(want), _norm(got),
                                              "committed", "fetched", lineterm="", n=1))[:max_diff]:
            print("  " + line[:200])
    for stem, bad, committed, built in strict_bad[:2]:
        print("\n--- %s: completed seasons that differ ---" % stem)
        print("    %s" % ", ".join(bad[:8]))
        direction = bad[0].split()[0]
        season = bad[0].split()[1]
        lines = list(difflib.unified_diff(
            _norm((committed[direction].get("bySeason") or {}).get(season)),
            _norm((built[direction].get("bySeason") or {}).get(season)),
            "committed", "fetched", lineterm="", n=1))
        for line in lines[:max_diff]:
            print("  " + line[:200])
    if len(strict_bad) > 2:
        print("\n  ... and %d more pair(s) with differing completed seasons"
              % (len(strict_bad) - 2))
    return 1


# ---------------------------------------------------------------------------
# Investigation: why do completed seasons still differ?
#
# Two hypotheses for a cell where the season endpoint disagrees with the
# June snapshot:
#   (a) the NBA revised its tracking data after 2026-06-03, so today's figures
#       legitimately differ from the snapshot;
#   (b) the original generator built everything - regular season included -
#       from per-game boxscorematchupsv3 data, and per-game sums differ from
#       the season endpoint's totals.
# The test: rebuild the differing cells from per-game data and see which side
# it lands on. Per-game == snapshot while the season endpoint differs -> (b).
# Per-game == season endpoint while the snapshot differs -> (a): both of the
# NBA's current sources agree with each other and not with June. Control
# cells that already match everywhere prove the per-game path first, so a
# verdict is only drawn from a path shown to work.
# ---------------------------------------------------------------------------

NAMED_CELLS = (("al-horford-vs-nikola-jokic", "2024-25"),
               ("alperen-sengun-vs-nikola-jokic", "2024-25"))


def _dv(c, b, k):
    return (b or {}).get(k, 0) - (c or {}).get(k, 0)


def _gap_bucket(c, b) -> str:
    if c is None:
        return "not in snapshot"
    if b is None:
        return "not fetched"
    if _dv(c, b, "games"):
        return "games differ"
    counts = sum(abs(_dv(c, b, k)) for k in INT_KEYS if k != "games")
    dposs = abs(round(b["poss"] - c["poss"], 1))
    if counts == 0 and dposs <= 0.15:
        return "poss rounding"
    if counts == 0:
        return "poss only"
    if dposs <= 2 and counts <= 3:
        return "small"
    if dposs <= 10 and counts <= 12:
        return "medium"
    return "large"


def _cell_line(tag, d):
    if not d:
        return "      %-12s (no data)" % tag
    return ("      %-12s GP %2d  poss %6.1f  pts %3d  fgm %2d fga %2d  fg3m %2d fg3a %2d"
            "  ftm %2d fta %2d  ast %2d tov %2d"
            % (tag, d["games"], d["poss"], d["pts"], d["fgm"], d["fga"], d["fg3m"],
               d["fg3a"], d["ftm"], d["fta"], d["ast"], d["tov"]))


def _add_raw(*cells):
    acc = blank()
    for c in cells:
        if c:
            for k in RAW_KEYS:
                acc[k] += c.get(k, 0)
    return acc


def _control_cells(slug, pairs, players, seasons, want=2):
    """Regular-season-only cells that already match the snapshot exactly."""
    completed, _ = reference_seasons(seasons)
    ids = {slugify(i.get("name", "")): q for q, i in players.items()}
    out = []
    for path in _pair_files_for(slug):
        a_slug, _, b_slug = path.stem.partition("-vs-")
        if a_slug not in ids or b_slug not in ids:
            continue
        committed = json.loads(path.read_text(encoding="utf-8"))
        built = pair_payload(ids[a_slug], ids[b_slug], pairs, players, seasons)
        for direction, key in (("aGuardedByB", (ids[a_slug], ids[b_slug])),
                               ("bGuardedByA", (ids[b_slug], ids[a_slug]))):
            for season in reversed(completed):
                c = (committed[direction].get("bySeason") or {}).get(season)
                b = (built[direction].get("bySeason") or {}).get(season)
                cells = pairs.get(key, {})
                if (c and b and (season, "PO") not in cells and c["games"] >= 1
                        and _norm(c) == _norm(b)):
                    out.append({"stem": path.stem, "dir": direction, "season": season,
                                "key": key, "c": c, "b": b, "po": None, "control": True})
                    break
        if len(out) >= want:
            break
    return out[:want]


def investigate_gap(slug, results, chosen, players, seasons, cache, args) -> int:
    completed, in_progress = reference_seasons(seasons)
    ids = {slugify(i.get("name", "")): q for q, i in players.items()}
    pairs, _, strict = results[chosen]
    other = [o for o in pg.ORIENTATIONS if o != chosen][0]
    budget = args.investigate_budget

    print("=" * 78)
    print(" INVESTIGATE  why completed seasons differ from the 2026-06-03 snapshot")
    print("=" * 78)
    print(" Orientation used for the season-level build: %s  (%d pair mismatches;"
          " %d read the other way)" % (chosen, len(strict["bad"]), len(results[other][2]["bad"])))

    # ---- 1. every differing cell, classified ----------------------------
    cells = []
    for stem, bad, committed, built in strict["bad"]:
        a_slug, _, b_slug = stem.partition("-vs-")
        for label in bad:
            direction, season = label.split()
            key = ((ids[a_slug], ids[b_slug]) if direction == "aGuardedByB"
                   else (ids[b_slug], ids[a_slug]))
            pc = pairs.get(key, {})
            cells.append({"stem": stem, "dir": direction, "season": season, "key": key,
                          "c": (committed[direction].get("bySeason") or {}).get(season),
                          "b": (built[direction].get("bySeason") or {}).get(season),
                          "po": pc.get((season, "PO")), "control": False})
    for x in cells:
        x["kind"] = "RS+PO" if x["po"] else "RS only"
        x["bucket"] = _gap_bucket(x["c"], x["b"])
        x["dposs"] = round(((x["b"] or {}).get("poss", 0)) - ((x["c"] or {}).get("poss", 0)), 1)

    print("\n 1. ALL %d DIFFERING SEASON-CELLS   (A-off = first-named player on offence)"
          % len(cells))
    print("   %-3s %-36s %-5s %-7s %-7s %-14s %4s %6s %4s %4s %4s %4s %7s %7s"
          % ("#", "pair", "dir", "season", "kind", "size", "dGP", "dPOSS", "dPTS",
             "dFGA", "dAST", "dTOV", "snap", "now"))
    order = sorted(cells, key=lambda x: (x["kind"] != "RS only", -abs(x["dposs"])))
    for i, x in enumerate(order, 1):
        c, b = x["c"], x["b"]
        print("   %-3d %-36s %-5s %-7s %-7s %-14s %+4d %+6.1f %+4d %+4d %+4d %+4d %7s %7s"
              % (i, x["stem"][:36], "A-off" if x["dir"] == "aGuardedByB" else "B-off",
                 x["season"], x["kind"], x["bucket"], _dv(c, b, "games"), x["dposs"],
                 _dv(c, b, "pts"), _dv(c, b, "fga"), _dv(c, b, "ast"), _dv(c, b, "tov"),
                 "%.1f" % c["poss"] if c else "-", "%.1f" % b["poss"] if b else "-"))

    tally = collections.Counter((x["kind"], x["bucket"]) for x in cells)
    buckets = ["poss rounding", "poss only", "small", "medium", "large",
               "games differ", "not in snapshot", "not fetched"]
    print("\n   by kind and size:")
    print("   %-9s" % "" + "".join("%-15s" % b for b in buckets if any(t[1] == b for t in tally)))
    for kind in ("RS only", "RS+PO"):
        row = "   %-9s" % kind
        for b in buckets:
            if any(t[1] == b for t in tally):
                row += "%-15s" % tally.get((kind, b), 0)
        print(row + "  total %d" % sum(v for (k, _), v in tally.items() if k == kind))
    by_season = collections.Counter((x["season"], x["kind"]) for x in cells)
    print("   by season: " + ", ".join(
        "%s %d RS/%d RS+PO" % (s, by_season.get((s, "RS only"), 0), by_season.get((s, "RS+PO"), 0))
        for s in completed if by_season.get((s, "RS only")) or by_season.get((s, "RS+PO"))))
    hi = sum(1 for x in cells if x["dposs"] > 0)
    lo = sum(1 for x in cells if x["dposs"] < 0)
    print("   poss direction: fetched higher in %d, lower in %d, equal in %d"
          % (hi, lo, len(cells) - hi - lo))

    # ---- 2. the hypothesis test -----------------------------------------
    print("\n 2. HYPOTHESIS TEST   per-game boxscorematchupsv3 vs snapshot vs season endpoint")
    print("    (a) NBA revised after June: per-game == season endpoint now, snapshot differs")
    print("    (b) snapshot was built per game: per-game == snapshot, season endpoint differs")
    named = [x for x in cells if (x["stem"], x["season"]) in NAMED_CELLS]
    controls = _control_cells(slug, pairs, players, seasons)
    rest = [x for x in order if x not in named]
    queue = named + controls + [x for x in rest if x["kind"] == "RS only"] \
        + [x for x in rest if x["kind"] != "RS only"]

    lists, fetched, tested, skipped = {}, set(), [], []
    for x in queue:
        season = x["season"]
        if season not in lists:
            try:
                rows = pg.fetch_game_list(season, season == seasons[-1], cache, args, http_json,
                                          season_type="Regular Season", subdir="rs_lists")
            except (pg.EmptyGameData, FetchError) as exc:
                print("    ! %s regular-season game list failed: %s" % (season, exc))
                lists[season] = {}
                continue
            lists[season] = pg.games_in_list(rows, prefix=pg.REGULAR_SEASON_GAME_PREFIX)
        off, dfn = x["key"]
        gids = sorted(g for g, v in lists[season].items()
                      if off in v["players"] and dfn in v["players"])
        new = [g for g in gids if g not in fetched]
        must = x in named or x.get("control")
        if not gids:
            x["games_found"] = []
            tested.append(x)
            continue
        if not must and len(fetched) + len(new) > budget:
            skipped.append(x)
            continue
        ok = True
        for g in new:
            try:
                pg.fetch_game(g, cache, args, http_json, subdir="rs_games")
                fetched.add(g)
            except (pg.EmptyGameData, FetchError) as exc:
                print("    ! game %s failed: %s" % (g, exc))
                ok = False
                break
        if ok:
            x["games_found"] = gids
            tested.append(x)

    def pergame_total(x, orientation):
        gids = x.get("games_found") or []
        payloads = []
        for g in gids:
            payload = pg._load(pg.game_path(cache, g, "rs_games"))
            if payload is not None:
                payloads.append((g, payload))
        rs_raw = None
        for row in pg.aggregate({x["season"]: payloads}, orientation):
            if (row["OFF_PLAYER_ID"], row["DEF_PLAYER_ID"]) == x["key"]:
                rs_raw = accumulate(blank(), row)
                rs_raw["games"] = row["GP"]
        if rs_raw is None and not x["po"]:
            return None
        return derive(_add_raw(rs_raw, x["po"]))

    def verdict(x, pgt):
        if pgt is None:
            return "NO PER-GAME ROW"
        mc, mb = _norm(pgt) == _norm(x["c"]), _norm(pgt) == _norm(x["b"])
        if mc and mb:
            return "ALL AGREE"
        if mc:
            return "= SNAPSHOT (b)"
        if mb:
            return "= SEASON NOW (a)"
        if _rounding_only(x["c"], pgt):
            return "~ SNAPSHOT (b, poss rounding)"
        if _rounding_only(x["b"], pgt):
            return "~ SEASON NOW (a, poss rounding)"
        return "NEITHER"

    for x in tested:
        x["v"] = {o: verdict(x, pergame_total(x, o)) for o in pg.ORIENTATIONS}
        x["pgt"] = {o: pergame_total(x, o) for o in pg.ORIENTATIONS}

    # Orientation for the per-game path is settled by the control cells.
    ctl = [x for x in tested if x.get("control")]
    good = [o for o in pg.ORIENTATIONS if ctl and all(x["v"][o] == "ALL AGREE" for x in ctl)]
    use = good[0] if len(good) == 1 else chosen
    print("\n    per-game requests: %d regular-season boxscores (budget %d), %d game list(s)"
          % (len(fetched), budget, len(lists)))
    print("    control cells (already match): %s"
          % (", ".join("%s %s %s" % (x["stem"], x["dir"][:1], x["season"]) for x in ctl) or "none found"))
    if len(good) == 1:
        print("    per-game path PROVEN on the controls with orientation %s" % use)
    elif not good:
        print("    ! per-game path does NOT reproduce the control cells in either orientation -")
        print("      the verdicts below cannot be trusted. Send this output to Claude.")
    else:
        print("    controls agree in both orientations (cannot tell them apart); using %s" % use)

    for x in tested:
        tag = "CONTROL" if x.get("control") else ("NAMED" if x in named else "")
        print("\n    %-7s %s  %s  %s  (%s)  games: %s"
              % (tag, x["stem"], "A-off" if x["dir"] == "aGuardedByB" else "B-off",
                 x["season"], x.get("kind", "RS only"),
                 ", ".join(x.get("games_found") or []) or "NONE with both players"))
        print(_cell_line("snapshot", x["c"]))
        print(_cell_line("season now", x["b"]))
        print(_cell_line("per-game", x["pgt"][use]))
        print("      verdict: %s   [other orientation: %s]"
              % (x["v"][use], x["v"][[o for o in pg.ORIENTATIONS if o != use][0]]))

    if skipped:
        print("\n    not tested (over the %d-game budget): %d cell(s); raise it with"
              " --investigate-budget" % (budget, len(skipped)))

    # ---- 3. supporting signal: what the snapshot's row count implies ------
    rs_rows = [len(pg.parse_game(pg._load(pg.game_path(cache, g, "rs_games")) or {}))
               for g in fetched]
    po_files = list((cache / "po_games").glob("*.json"))
    po_rows = [len(pg.parse_game(pg._load(f) or {})) for f in po_files]
    print("\n 3. SUPPORTING SIGNAL (weak): matchup rows per game")
    if rs_rows:
        avg_rs = sum(rs_rows) / len(rs_rows)
        avg_po = (sum(po_rows) / len(po_rows)) if po_rows else avg_rs
        est = avg_rs * 10749 + avg_po * 760
        print("    per-game rows: regular season avg %.0f over %d games; playoffs avg %.0f over %d games"
              % (avg_rs, len(rs_rows), avg_po, len(po_rows)))
        print("    a per-game archive of all 9 seasons would hold ~%s rows (~10,749 RS + ~760 PO games)"
              % format(int(est), ","))
        print("    meta.json archive_rows_seen = 1,253,508; season-level RS rows today = 1,225,797")
        ratio = est / 1253508
        print("    per-game estimate / archive_rows_seen = %.2f -> the snapshot's row count %s"
              % (ratio, "looks PER-GAME-level" if 0.8 <= ratio <= 1.25
                 else "looks SEASON-level (season RS rows + ~27,711 season PO rows)"))
        print("    (weak: a generator can fetch per game and still count season rows)")
    else:
        print("    no regular-season games fetched; skipped")

    # ---- 4. conclusion ---------------------------------------------------
    judged = [x for x in tested if not x.get("control") and x.get("games_found")]
    tally = collections.Counter(x["v"][use].split(" (")[0].replace("~ ", "= ") for x in judged)
    print("\n 4. CONCLUSION   (%d differing cell(s) tested, orientation %s)" % (len(judged), use))
    for k, v in tally.most_common():
        print("    %-22s %d" % (k, v))
    a = tally.get("= SEASON NOW", 0)
    b = tally.get("= SNAPSHOT", 0)
    n = len(judged)
    if not good:
        print("    -> INCONCLUSIVE: the per-game path is not proven on the controls.")
    elif n and b >= 0.8 * n:
        print("    -> (b): per-game data reproduces the June snapshot where the season")
        print("       endpoint does not. The snapshot was built per game; building the")
        print("       regular season per game too should make an exact match possible.")
    elif n and a >= 0.8 * n:
        print("    -> (a): the NBA's two current sources agree with each other and not with")
        print("       June. The snapshot cannot be reproduced from anything served today.")
    else:
        print("    -> MIXED or unclear - send this output to Claude.")
    return 0


# ---------------------------------------------------------------------------
# The revision gate
#
# The investigation settled it: the NBA revised its tracking data after
# 2026-06-03, so an exact match with the June snapshot is impossible. The bar
# (approved by Jorge, rule 1 amended) replaces "identical" with "identical
# except where the NBA's own current figures prove a revision":
#
#   1. A cell may differ from June only if the per-game boxscores summed
#      equal today's season endpoint EXACTLY - two current NBA sources agree.
#      That includes the game count: GP may differ only where both sources
#      agree on the new count, and those cells are reported separately with
#      the game IDs added or removed. Every 2019-20 game added must be one of
#      the Orlando bubble seeding games; anything else fails.
#   2. The control cells (already equal to June) must reproduce exactly
#      through the per-game path, and the playoff orientation must be the
#      one that matches more playoff cells.
#   3. Caps: revised cells <= 20% of strict cells, and the summed possession
#      shift <= 5% of the strict cells' June possessions. (First set at 1%,
#      before the size of the NBA's revision was known; the cap is there to
#      catch gross breakage, and the one real bug so far - missing playoffs -
#      shifted ~14%.)
#   4. Every revised cell is listed. The result reads
#      "PASS (N cells revised by the NBA)", never a plain PASS.
#
# Every differing cell is tested - no budget. The one exception is a cell
# whose games the NBA's server would not serve after every retry: it is
# reported as "not tested, retried" rather than failing, at most 10% of the
# differing cells (MAX_UNTESTED_PCT), and controls are never excused.
# ---------------------------------------------------------------------------

REVISED_CELLS_CAP_PCT = 20.0
# A differing cell whose games the NBA's server would not serve (5xx/timeout
# after every retry) is marked NOT_TESTED_SERVER instead of failing the gate,
# up to this share of the differing cells. Controls are never excused.
NOT_TESTED_SERVER = "NOT TESTED (NBA server error, retried)"
MAX_UNTESTED_PCT = 10.0
POSS_SHIFT_CAP_PCT = 5.0      # was 1%; the missing-playoffs bug shifted ~14%
BUBBLE_SEASON = "2019-20"
BUBBLE_DATES = ("2020-07-30", "2020-08-14")     # seeding games, Orlando
BUBBLE_IDS = ("0021901231", "0021901318")       # the 88 seeding games
MAX_COMBOS = 5000


def _differing_cells(strict, pairs, ids):
    cells = []
    for stem, bad, committed, built in strict["bad"]:
        a_slug, _, b_slug = stem.partition("-vs-")
        for label in bad:
            direction, season = label.split()
            key = ((ids[a_slug], ids[b_slug]) if direction == "aGuardedByB"
                   else (ids[b_slug], ids[a_slug]))
            po = pairs.get(key, {}).get((season, "PO"))
            cells.append({"stem": stem, "dir": direction, "season": season, "key": key,
                          "c": (committed[direction].get("bySeason") or {}).get(season),
                          "b": (built[direction].get("bySeason") or {}).get(season),
                          "po": po, "kind": "RS+PO" if po else "RS only", "control": False,
                          "june_po": (committed[direction].get("byPhase") or {}).get("PO")})
    return cells


class _RSGames:
    """Regular-season game lists and boxscores for the per-game proof.
    Same caches as --investigate (rs_lists/, rs_games/)."""

    def __init__(self, cache, args, seasons):
        self.cache, self.args, self.seasons = cache, args, seasons
        self.lists, self.errors, self.used = {}, [], set()
        # NBA server errors (5xx / timeouts after every retry). Not failures:
        # the cells that needed them are reported as not tested, nothing is
        # cached for them, and the next run requests them again.
        self.server_errors, self.last_server_error = [], False
        # --transform-only never makes a request: cache or nothing.
        self.offline = bool(getattr(args, "transform_only", False))

    def _cached(self, path, label):
        payload = pg._load(path) if path.exists() else None
        if payload is None:
            raise FetchError("%s is not cached (--transform-only makes no requests)"
                             % label)
        return payload

    def games(self, season):
        if season not in self.lists:
            try:
                if self.offline:
                    rows = pg.table_rows(self._cached(
                        pg.list_path(self.cache, season, "rs_lists"),
                        "%s regular-season game list" % season))
                else:
                    rows = pg.fetch_game_list(season, season == self.seasons[-1], self.cache,
                                              self.args, http_json,
                                              season_type="Regular Season", subdir="rs_lists")
                self.lists[season] = pg.games_in_list(rows, prefix=pg.REGULAR_SEASON_GAME_PREFIX)
            except (pg.EmptyGameData, FetchError) as exc:
                msg = "%s regular-season game list: %s" % (season, exc)
                (self.server_errors if getattr(exc, "server", False) else self.errors).append(msg)
                self.lists[season] = None
                self.list_server_error = getattr(self, "list_server_error", set())
                if getattr(exc, "server", False):
                    self.list_server_error.add(season)
        return self.lists[season]

    def date(self, season, gid):
        return str(((self.games(season) or {}).get(gid) or {}).get("date") or "")[:10]

    def payloads(self, season, key):
        """[(gid, payload)] for every game both players appeared in, or None."""
        self.last_server_error = False
        games = self.games(season)
        if games is None:
            self.last_server_error = season in getattr(self, "list_server_error", set())
            return None
        off, dfn = key
        out = []
        for gid in sorted(g for g, v in games.items()
                          if off in v["players"] and dfn in v["players"]):
            try:
                if self.offline:
                    out.append((gid, self._cached(pg.game_path(self.cache, gid, "rs_games"),
                                                  "game %s" % gid)))
                else:
                    out.append((gid, pg.fetch_game(gid, self.cache, self.args, http_json,
                                                   subdir="rs_games")))
            except (pg.EmptyGameData, FetchError) as exc:
                if getattr(exc, "server", False):
                    self.server_errors.append("game %s: %s" % (gid, exc))
                    self.last_server_error = True
                else:
                    self.errors.append("game %s: %s" % (gid, exc))
                return None
            self.used.add(gid)
        return out


def _pergame_cell(x, payloads, orientation):
    """Per-game regular season for the cell's pair, plus its playoff part."""
    rs_raw = None
    for row in pg.aggregate({x["season"]: payloads}, orientation):
        if (row["OFF_PLAYER_ID"], row["DEF_PLAYER_ID"]) == x["key"]:
            rs_raw = accumulate(blank(), row)
            rs_raw["games"] = row["GP"]
    if rs_raw is None and not x["po"]:
        return None
    return derive(_add_raw(rs_raw, x["po"]))


def _pair_has_row(x, gid, payload, orientation):
    return any((r["OFF_PLAYER_ID"], r["DEF_PLAYER_ID"]) == x["key"]
               for r in pg.aggregate({x["season"]: [(gid, payload)]}, orientation))


def _gp(cell):
    return (cell or {}).get("games", 0)


def _bubble(gid, date):
    """(by date, by game ID) - both must agree for the label."""
    return (bool(date) and BUBBLE_DATES[0] <= date <= BUBBLE_DATES[1],
            BUBBLE_IDS[0] <= gid <= BUBBLE_IDS[1])


def _identify_games(x, orientation, rs):
    """Which games explain a changed game count. Returns (ids or None, how)."""
    d = _gp(x["b"]) - _gp(x["c"])
    with_row = [g for g, p in x["payloads"] if _pair_has_row(x, g, p, orientation)]
    if d > 0:
        exact = []
        for i, combo in enumerate(itertools.combinations(with_row, d)):
            if i >= MAX_COMBOS:
                break
            keep = [(g, p) for g, p in x["payloads"] if g not in combo]
            if _norm(_pergame_cell(x, keep, orientation)) == _norm(x["c"]):
                exact.append(list(combo))
        if len(exact) == 1:
            return exact[0], "exact: without it the per-game sum is June's figure"
        if x["season"] == BUBBLE_SEASON:
            seeding = [g for g in with_row if _bubble(g, rs.date(x["season"], g))[0]]
            if len(seeding) == d:
                return seeding, ("by date: the pair's only seeding game(s); the other"
                                 " games carry a stat revision as well")
        if len(exact) > 1:
            return None, "ambiguous: %d different sets of games reproduce June" % len(exact)
        return None, "no set of %d game(s) reproduces June" % d
    # Fewer games now: a game June counted has no row for the pair today.
    candidates = [g for g, _ in x["payloads"] if g not in with_row]
    if len(candidates) == -d:
        return candidates, ("inferred: both players played, the pair no longer has a row")
    return None, ("%d game(s) removed, %d candidate(s) where both played without a row"
                  % (-d, len(candidates)))


def snapshot_cutoff() -> str:
    """Games dated before this day were played when data/ was generated
    (meta.json generated_at; for the first build 2026-06-03 21:45 UTC, when
    that day's games had not tipped off. Each refresh moves it)."""
    try:
        ts = json.loads((REPO / "data" / "meta.json").read_text(encoding="utf-8"))["generated_at"]
        return time.strftime("%Y-%m-%d", time.gmtime(int(ts)))
    except Exception:                                 # noqa: BLE001
        return "2026-06-03"


def _june_po(x):
    """June's all-season playoff total for the cell's pair and direction:
    byPhase.PO in the committed m/ pair file."""
    return x.get("june_po")


def revision_gate(slug, results, chosen, players, seasons, cache, args, po_june=None) -> dict:
    completed, _ = reference_seasons(seasons)
    ids = {slugify(i.get("name", "")): q for q, i in players.items()}
    pairs, _, strict = results[chosen]
    other = [o for o in pg.ORIENTATIONS if o != chosen][0]
    cells = _differing_cells(strict, pairs, ids)
    controls = _control_cells(slug, pairs, players, seasons)
    rs = _RSGames(cache, args, seasons)
    rep = {"cells": cells, "controls": controls, "chosen": chosen, "other": other,
           "strict": strict, "problems": [], "rs": rs,
           "po_ok": (strict["po_ok"], results[other][2]["po_ok"], strict["po_cells"])}

    print("  revision check: per-game proof for %d differing cell(s) and %d control(s)"
          % (len(cells), len(controls)))
    for x in controls + cells:
        x["payloads"] = rs.payloads(x["season"], x["key"])
        x["server_error"] = x["payloads"] is None and rs.last_server_error
        x["pgt"] = (_pergame_cell(x, x["payloads"], chosen)
                    if x["payloads"] is not None else None)

    # controls: the per-game path must reproduce June exactly
    rep["controls_ok"] = sum(1 for x in controls if x["pgt"] is not None
                             and _norm(x["pgt"]) == _norm(x["c"]) == _norm(x["b"]))
    if not controls or rep["controls_ok"] < len(controls):
        rep["problems"].append("control cells: %d of %d reproduce June through the per-game"
                               " path" % (rep["controls_ok"], len(controls)))
    # playoff orientation: decided by playoff cells, which the season endpoint
    # cannot cross-check (it serves no playoffs)
    ok_c, ok_o, n_po = rep["po_ok"]
    rep["orientation_ok"] = n_po == 0 or ok_c > ok_o
    if not rep["orientation_ok"]:
        rep["problems"].append("orientation: %s matches %d playoff cells, %s %d - not"
                               " decided" % (chosen, ok_c, other, ok_o))

    for x in cells:
        if x["payloads"] is None and x["server_error"]:
            # The NBA's server failed every retry for a game this cell needs.
            # Not a mismatch: the cell is left out of the proof, the caps
            # below still count it, and the next run requests it again.
            x["status"] = NOT_TESTED_SERVER
        elif x["payloads"] is None:
            x["status"] = "NOT TESTED (fetch failed)"
        elif x["pgt"] is None and x["b"] is None:
            x["status"] = "REVISED"            # both sources: the pair has no row now
        elif x["pgt"] is None:
            x["status"] = "NO PER-GAME ROW"
        elif _norm(x["pgt"]) == _norm(x["b"]):
            x["status"] = "REVISED"
        elif _norm(x["pgt"]) == _norm(x["c"]):
            x["status"] = "PER-GAME = JUNE, season endpoint differs"
        elif _rounding_only(x["b"], x["pgt"]):
            x["status"] = "SOURCES DIFFER BY POSS ROUNDING ONLY"
        else:
            x["status"] = "CURRENT SOURCES DISAGREE"
        x["games_changed"] = _gp(x["c"]) != _gp(x["b"])
        x["game_ids"], x["how"], x["labels"] = None, "", {}
        if x["status"] == "REVISED" and x["games_changed"]:
            x["game_ids"], x["how"] = _identify_games(x, chosen, rs)
            for g in x["game_ids"] or []:
                date = rs.date(x["season"], g)
                by_date, by_id = _bubble(g, date)
                if by_date and by_id:
                    x["labels"][g] = "bubble seeding game, %s" % date
                elif by_date or by_id:
                    x["labels"][g] = ("CHECK: seeding by %s only (%s)"
                                      % ("date" if by_date else "game ID", date or "no date"))
                else:
                    x["labels"][g] = date or "no date"
        x["bubble_ok"] = bool(x["games_changed"] and x["game_ids"]
                              and _gp(x["b"]) > _gp(x["c"])
                              and all(v.startswith("bubble seeding")
                                      for v in x["labels"].values()))
        bad = x["status"] not in ("REVISED", NOT_TESTED_SERVER)
        if x["status"] == NOT_TESTED_SERVER:
            pass
        elif not bad and x["games_changed"]:
            if x["game_ids"] is None:
                bad, why = True, "game IDs not identified - %s" % x["how"]
            elif x["season"] == BUBBLE_SEASON and not x["bubble_ok"]:
                bad, why = True, "2019-20 game change that is not a bubble seeding game"
        else:
            why = x["status"]
        if bad:
            rep["problems"].append("%s %s %s: %s" % (x["stem"], x["dir"], x["season"], why))
            x["bad"] = why
    # The playoff part of an RS+PO cell has one current source only (the
    # season endpoint serves no playoffs), so a change there cannot be proven
    # on its own. Season-scoped rule (approved by Jorge):
    #   - the playoff part may differ from June only in a season with a
    #     regular-season revision proven by both sources, and only if every
    #     playoff cell in every OTHER season reproduces June exactly;
    #   - any playoff difference in a season with no proven regular-season
    #     revision fails.
    # "Differs" is measured on the pair's all-season playoff total: its playoff
    # games before the snapshot against byPhase.PO in the m/ pair file.
    rep["po_checked"], rep["po_same"] = 0, 0
    for x in cells:
        x["po_same"] = None
        if not x["po"] or x.get("bad"):
            continue
        rep["po_checked"] += 1
        built = by_phase((po_june or {}).get(x["key"], {})).get("PO")
        june = _june_po(x)
        x["po_same"] = june is not None and _norm(built) == _norm(june)
        x["po_ref_missing"] = june is None
        rep["po_same"] += x["po_same"]

    # Seasons whose regular season the NBA demonstrably revised: a proven cell
    # whose difference is known to be regular-season - an RS-only cell, a
    # changed count of (regular-season) games, or an RS+PO cell whose playoff
    # part is unchanged.
    proven_rs = {}
    for x in cells:
        if x["status"] != "REVISED" or x.get("bad"):
            continue
        if x["games_changed"] and x["game_ids"]:
            proven_rs.setdefault(x["season"], set()).add(
                "bubble games" if x["bubble_ok"] else "game count")
        elif x["kind"] == "RS only" or x["po_same"]:
            proven_rs.setdefault(x["season"], set()).add("stats")
    rep["proven_rs"] = proven_rs
    # Every playoff cell outside those seasons must reproduce June exactly.
    others = {season: t for season, t in strict["po_by_season"].items()
              if season not in proven_rs}
    rep["po_other"] = (sum(t[1] for t in others.values()), sum(t[0] for t in others.values()))
    rep["po_other_bad"] = sorted(season for season, t in others.items() if t[1] < t[0])
    for season in rep["po_other_bad"]:
        t = others[season]
        rep["problems"].append("playoff path: %s has no proven regular-season revision, and"
                               " %d of its %d playoff cells differ from June"
                               % (season, t[0] - t[1], t[0]))
    rep["po_single"] = []
    for x in cells:
        if x["po_same"] is not False:
            continue
        if x.get("po_ref_missing"):
            why = "playoff part: the m/ file has no June playoff total to check against"
        elif x["season"] not in proven_rs:
            why = ("playoff part differs from June in %s, a season with no proven"
                   " regular-season revision" % x["season"])
        elif rep["po_other_bad"]:
            why = ("playoff part differs from June, and the playoff path does not reproduce"
                   " June in the seasons without a proven revision (%s)"
                   % ", ".join(rep["po_other_bad"]))
        else:
            rep["po_single"].append(x)
            continue
        rep["problems"].append("%s %s %s: %s" % (x["stem"], x["dir"], x["season"], why))
        x["bad"] = why
    rep["revised"] = [x for x in cells if x["status"] == "REVISED" and not x.get("bad")]

    shift = sum(abs(round((x["b"] or {}).get("poss", 0) - (x["c"] or {}).get("poss", 0), 1))
                for x in cells)
    # Per season: possessions in the bubble games added, and everything else.
    by_season = {}
    for x in cells:
        d = (x["b"] or {}).get("poss", 0) - (x["c"] or {}).get("poss", 0)
        bubble = 0.0
        if x.get("bubble_ok") and x["payloads"]:
            added = [(g, p) for g, p in x["payloads"] if g in x["game_ids"]]
            bubble = sum(r["PARTIAL_POSS"] for r in pg.aggregate({x["season"]: added}, chosen)
                         if (r["OFF_PLAYER_ID"], r["DEF_PLAYER_ID"]) == x["key"])
        t = by_season.setdefault(x["season"], [0, 0.0, 0.0, 0.0])
        t[0] += 1
        t[1] += abs(d)
        t[2] += bubble
        t[3] += abs(d - bubble)
    rep["shift_by_season"] = by_season
    rep["pct_cells"] = 100.0 * len(cells) / strict["cells"] if strict["cells"] else 0.0
    rep["shift"] = shift
    rep["pct_shift"] = 100.0 * shift / strict["poss_total"] if strict["poss_total"] else 0.0
    if rep["pct_cells"] > REVISED_CELLS_CAP_PCT:
        rep["problems"].append("cap: %.1f%% of strict cells differ (max %.0f%%)"
                               % (rep["pct_cells"], REVISED_CELLS_CAP_PCT))
    if rep["pct_shift"] > POSS_SHIFT_CAP_PCT:
        rep["problems"].append("cap: possession shift %.2f%% (max %.0f%%)"
                               % (rep["pct_shift"], POSS_SHIFT_CAP_PCT))
    for e in rs.errors:
        rep["problems"].append("fetch: %s" % e)
    rep["untested"] = [x for x in cells if x["status"] == NOT_TESTED_SERVER]
    if cells and 100.0 * len(rep["untested"]) / len(cells) > MAX_UNTESTED_PCT:
        rep["problems"].append("%d of %d differing cells not tested because of NBA server"
                               " errors (max %.0f%%) - too few to prove anything; run again"
                               " later" % (len(rep["untested"]), len(cells), MAX_UNTESTED_PCT))
    rep["pass"] = not rep["problems"]
    return rep


def _rev_line(x):
    c, b = x["c"] or blank(), x["b"] or blank()
    return ("    %-36s %-5s %-7s %-7s GP %2d->%-2d poss %6.1f->%-6.1f dPTS %+3d dFGA %+3d"
            " dAST %+3d dTOV %+3d"
            % (x["stem"][:36], "A-off" if x["dir"] == "aGuardedByB" else "B-off",
               x["season"], x["kind"], c["games"], b["games"], c["poss"], b["poss"],
               _dv(c, b, "pts"), _dv(c, b, "fga"), _dv(c, b, "ast"), _dv(c, b, "tov")))


def print_revision_report(rep):
    ok = lambda b: "PASS" if b else "FAIL"               # noqa: E731
    cells, strict = rep["cells"], rep["strict"]
    proven = [x for x in cells if x["status"] == "REVISED"]
    games = [x for x in proven if x["games_changed"]]
    stats = [x for x in proven if not x["games_changed"]]
    ok_c, ok_o, n_po = rep["po_ok"]
    bub = [x for x in games if x["season"] == BUBBLE_SEASON]
    bub_ok = [x for x in bub if x["bubble_ok"]]
    print("  REVISION CHECK  a cell may differ from June only where two current NBA")
    print("                  sources - per-game boxscores and the season endpoint - agree")
    print("    controls reproduce June through the per-game path   %d/%d   %s"
          % (rep["controls_ok"], len(rep["controls"]),
             ok(rep["controls"] and rep["controls_ok"] == len(rep["controls"]))))
    print("    playoff orientation (playoff cells matching June)   %s %d vs %d   %s"
          % (rep["chosen"], ok_c, ok_o, ok(rep["orientation_ok"])))
    untested = rep.get("untested") or []
    print("    differing cells proven by both current sources      %d/%d   %s"
          % (len(proven), len(cells) - len(untested),
             ok(len(proven) + len(untested) == len(cells))))
    if untested:
        print("    not tested, retried (NBA server error)              %d/%d   %s  (max %.0f%%)"
              % (len(untested), len(cells),
                 ok(100.0 * len(untested) / len(cells) <= MAX_UNTESTED_PCT), MAX_UNTESTED_PCT))
        for e in rep["rs"].server_errors[:5]:
            print("      %s" % e)
    print("      stats only %d, game count changed %d;  %d regular-season boxscores used"
          % (len(stats), len(games), len(rep["rs"].used)))
    print("    game-count changes with game IDs identified          %d/%d   %s"
          % (sum(1 for x in games if x["game_ids"] is not None), len(games),
             ok(all(x["game_ids"] is not None for x in games))))
    print("    2019-20 added games all bubble seeding games         %d/%d   %s"
          % (len(bub_ok), len(bub), ok(len(bub_ok) == len(bub))))
    print("    cap  revised cells     %d / %d = %.1f%%  (max %.0f%%)   %s"
          % (len(cells), strict["cells"], rep["pct_cells"], REVISED_CELLS_CAP_PCT,
             ok(rep["pct_cells"] <= REVISED_CELLS_CAP_PCT)))
    print("    cap  possession shift  %s / %s = %.2f%%  (max %.0f%%)   %s"
          % (format(round(rep["shift"], 1), ",.1f"), format(round(strict["poss_total"], 1), ",.1f"),
             rep["pct_shift"], POSS_SHIFT_CAP_PCT, ok(rep["pct_shift"] <= POSS_SHIFT_CAP_PCT)))
    for season in sorted(rep["shift_by_season"]):
        n, tot, bubble, other = rep["shift_by_season"][season]
        print("         %s  %3d cell(s)  shift %7.1f  = bubble games added %6.1f"
              " + stat revisions %6.1f" % (season, n, tot, bubble, other))
    print("    seasons with a regular-season revision proven by both sources: %s"
          % (", ".join("%s (%s)" % (k, ", ".join(sorted(v)))
                       for k, v in sorted(rep["proven_rs"].items())) or "none"))
    po_ok_n, po_n = rep["po_other"]
    print("    playoff cells in all other seasons reproduce June     %d/%d   %s"
          % (po_ok_n, po_n, ok(not rep["po_other_bad"])))
    n_single_bad = sum(1 for x in cells if x["po_same"] is False and x.get("bad"))
    print("    playoff parts that differ, all in proven seasons      %d/%d   %s"
          % (len(rep["po_single"]), len(rep["po_single"]) + n_single_bad,
             ok(n_single_bad == 0)))
    print("      (the season endpoint serves no playoffs, so a playoff part that differs")
    print("       has one current source; it is accepted only inside a season the NBA")
    print("       demonstrably revised. Measured on the pair's playoff games before")
    print("       %s against byPhase.PO in the committed m/ file.)" % snapshot_cutoff())

    single = rep["po_single"]
    print("\n  PLAYOFF PART REVISED (SINGLE SOURCE) (%d)" % len(single))
    for x in sorted(single, key=lambda x: (x["season"], x["stem"], x["dir"])):
        print(_rev_line(x))
    print("\n  REGULAR SEASON PROVEN BY BOTH CURRENT SOURCES - stats only (%d)" % len(stats))
    for x in sorted(stats, key=lambda x: (x["season"], x["stem"], x["dir"])):
        print(_rev_line(x))
        if x in single:
            print("        playoff part revised (single source)")
        if x.get("bad"):
            print("        FAIL: %s" % x["bad"])
    print("\n  REGULAR SEASON PROVEN BY BOTH CURRENT SOURCES - game count changed (%d)"
          % len(games))
    for x in sorted(games, key=lambda x: (x["season"], x["stem"], x["dir"])):
        print(_rev_line(x))
        verb = "added" if _gp(x["b"]) > _gp(x["c"]) else "removed"
        if x["game_ids"] is None:
            print("        %s: NOT IDENTIFIED - %s" % (verb, x["how"]))
        for g in x["game_ids"] or []:
            print("        %s %s  (%s)" % (verb, g, x["labels"].get(g, "")))
        if x["game_ids"]:
            print("        identified %s" % x["how"])
        if x in single:
            print("        playoff part revised (single source)")
        if x.get("bad"):
            print("        FAIL: %s" % x["bad"])
    if rep["problems"]:
        print("\n  PROBLEMS (%d) - each one fails the check" % len(rep["problems"]))
        for p in rep["problems"]:
            print("    - " + p)
    print()


def target_player_ids(slug: str) -> set:
    """Player IDs whose playoff games a verification of `slug` needs."""
    p = REPO / "data" / "p" / ("%s.json" % slug)
    m = REPO / "data" / "m" / ("%s.json" % slug)
    if p.exists():
        return {str(json.loads(p.read_text(encoding="utf-8"))["playerId"])}
    if m.exists():
        d = json.loads(m.read_text(encoding="utf-8"))
        return {str(d["playerA"]["id"]), str(d["playerB"]["id"])}
    return set()


def playoff_scope(lists: dict, target_ids) -> dict:
    """{season: [game_id, ...]} - every playoff game, or only the target's."""
    scope = {}
    for season, rows in lists.items():
        games = pg.games_in_list(rows)
        scope[season] = sorted(g for g, v in games.items()
                               if target_ids is None or (v["players"] & target_ids))
    return scope


def drop_unstarted_season(seasons: list, cache: Path) -> list:
    """Leave the season in progress out of this run when its regular season
    has no cached rows: before its first game the API has nothing for it,
    and building with an empty season would make it the ytd window."""
    if seasons and seasons[-1] == CURRENT_SEASON:
        path = cache_path(cache, CURRENT_SEASON, "RS")
        payload = None
        if path.exists():
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except Exception:                         # noqa: BLE001
                payload = None
        if payload is None or count_rows(payload) == 0:
            print("  %s not started (no regular-season rows): building %s .. %s"
                  % (CURRENT_SEASON, seasons[0], seasons[-2] if len(seasons) > 1 else "-"))
            return seasons[:-1]
    return seasons


def fetch_playoffs(seasons: list, cache: Path, args, target_ids) -> int:
    """Game lists, then every game in scope. All must succeed.

    The first time a cache is used, the one-game probe runs before anything
    relies on per-game data: it confirms a known playoff game carries every
    field needed and records which parameters work. Later runs reuse that.
    """
    if not pg.strategy(cache).get("boxscore_params"):
        print("  first use of this cache: probing one playoff game before relying on it")
        rc = pg.probe(args, http_json)
        if rc != 0:
            print("\n  ! The per-game probe did not pass, so no playoff data will be",
                  file=sys.stderr)
            print("    fetched. Send the probe output above to Claude.", file=sys.stderr)
            return 1
    lists = {}
    for season in seasons:
        try:
            # The season in progress has an empty playoff list until April;
            # that is not a failed request.
            lists[season] = pg.fetch_game_list(season, season == seasons[-1],
                                               cache, args, http_json,
                                               allow_empty=(season == CURRENT_SEASON))
        except (pg.EmptyGameData, FetchError) as exc:
            print("  ! %s" % exc, file=sys.stderr)
            print("    Nothing was cached for it; re-run to resume.", file=sys.stderr)
            return 1
    scope = playoff_scope(lists, target_ids)
    todo = [(season, gid) for season in seasons for gid in scope[season]]
    have = sum(1 for _, gid in todo if pg.game_path(cache, gid).exists())
    print("  playoffs: %d game(s) in scope%s, %d cached, %d to fetch"
          % (len(todo), " (the verified player's)" if target_ids else "",
             have, len(todo) - have))
    for i, (season, gid) in enumerate(todo, 1):
        try:
            pg.fetch_game(gid, cache, args, http_json)
        except (pg.EmptyGameData, FetchError) as exc:
            print("  ! %s" % exc, file=sys.stderr)
            print("    %d of %d games are cached; re-run to resume from here."
                  % (i - 1, len(todo)), file=sys.stderr)
            return 1
        if i % 25 == 0 or i == len(todo):
            print("  playoffs: %d/%d games" % (i, len(todo)))
    return 0


def player_poss_totals(pairs: dict) -> dict:
    """{player_id: (asOff poss, asDef poss)} over every season and phase, in
    one pass, so the threshold can be checked without building every page."""
    off: collections.Counter = collections.Counter()
    dfn: collections.Counter = collections.Counter()
    for (o, d), cells in pairs.items():
        poss = sum(v.get("poss", 0) for v in cells.values())
        off[o] += poss
        dfn[d] += poss
    return {pid: (off[pid], dfn[pid]) for pid in set(off) | set(dfn)}


PAGE_ID = re.compile(r'"playerId":\s*"([^"]*)",\s*"name":\s*"((?:[^"\\]|\\.)*)"')


def existing_pages(p_dir: Path) -> dict:
    """{playerId: [(slug, name), ...]} for every committed data/p/ file, read
    from the first bytes of each file (playerId and name come first)."""
    out: dict = {}
    for path in sorted(p_dir.glob("*.json")):
        with open(path, encoding="utf-8") as fh:
            head = fh.read(400)
        m = PAGE_ID.search(head)
        if m:
            out.setdefault(m.group(1), []).append((path.stem, json.loads('"%s"' % m.group(2))))
    return out


def pin_existing_names(players: dict, p_dir: Path) -> int:
    """A player who already has a page keeps that page's name, and so its
    slug, everywhere: their own page, every opponent row and every pair page.

    The NBA renames players now and then ("Bobby Portis" became "Bobby
    Portis Jr.", "Nene Hilario" "Nene", "Hansen Yang" "Yang Hansen"). Matched
    by slug, the renamed player's page was left stale and a second page was
    created under the new slug (the 2026-11-05 run made five such
    duplicates). Matched by playerId, the URL stays the one already
    published. Returns how many names were pinned."""
    pinned = 0
    for pid, pages in existing_pages(p_dir).items():
        if pid not in players:
            continue
        if len(pages) > 1:
            print("  ! player %s has %d pages (%s) - keeping %s"
                  % (pid, len(pages), ", ".join(s for s, _ in pages), pages[0][0]),
                  file=sys.stderr)
        slug, name = pages[0]
        if slugify(name) != slug:
            continue                      # the slug rule would not give this URL back
        if players[pid].get("name") != name:
            players[pid]["name"] = name
            pinned += 1
    return pinned


def page_is_meaningful(payload: dict) -> bool:
    """A new page needs at least one opponent listed (poss >= MIN_OPP_POSS)
    in each view, offense and defense. A player over the 100-possession line
    can still have every opponent below 10 possessions; that page
    would open on an empty table (Kevin Hervey: no opponent on offense; Baba
    Miller: none on defense)."""
    return bool(payload.get("asOff")) and bool(payload.get("asDef"))


def add_new_player_pages(players: dict, pairs: dict, seasons: list, p_dir: Path,
                         dry_run: bool) -> list:
    """Write data/p/<slug>.json for every player who clears QUALIFY_MIN_POSS,
    has an opponent in both views, and has no page yet (by playerId, so a
    renamed player never gets a second page). Returns the new slugs. A slug
    already taken by a different player is skipped with a warning, never
    overwritten."""
    existing = {path.stem for path in p_dir.glob("*.json")}
    existing_ids = set(existing_pages(p_dir))
    slug_owner: dict = {}
    for pid, info in players.items():
        slug_owner.setdefault(slugify(info.get("name", "")), []).append(pid)
    totals = player_poss_totals(pairs)
    new = []
    for pid, (o, d) in sorted(totals.items()):
        # Cheap pre-filter; the real test below uses the page's own numbers.
        if max(o, d) < QUALIFY_MIN_POSS - 1:
            continue
        slug = slugify(players.get(pid, {}).get("name", ""))
        if not slug or slug in existing or pid in existing_ids:
            continue
        if len(slug_owner.get(slug, [])) > 1:
            print("  ! %s: %d players share this slug - no page added"
                  % (slug, len(slug_owner[slug])), file=sys.stderr)
            continue
        payload = player_payload(pid, pairs, players, seasons)
        if qualifying_poss(payload) < QUALIFY_MIN_POSS or not page_is_meaningful(payload):
            continue
        if not dry_run:
            (p_dir / ("%s.json" % slug)).write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8", newline="\n")
        new.append(slug)
    return sorted(new)


def update_player_index(players: dict, pairs: dict, seasons: list, p_dir: Path) -> int:
    """data/player_index.json: one entry per p/ page, largest totalPoss first.

    Existing entries keep every field except totalPoss, which is recomputed
    with the PROVEN rule (round(max(asOff, asDef))) so the season in progress
    counts; a player the fetch did not return keeps the old number. New pages
    get a new entry with the same seven keys. Ties keep their old order."""
    path = REPO / "data" / "player_index.json"
    index = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    # An entry whose page is gone is dropped (a page is only ever removed by
    # hand, e.g. the 2026-11-05 duplicates), so search never links to a 404.
    on_disk = {page.stem for page in p_dir.glob("*.json")}
    index = [e for e in index if e.get("slug") in on_disk]
    by_slug = {e.get("slug"): e for e in index}
    ids = {slugify(i.get("name", "")): q for q, i in players.items()}
    order = {e.get("slug"): n for n, e in enumerate(index)}
    for page in sorted(p_dir.glob("*.json")):
        slug = page.stem
        pid = ids.get(slug)
        if slug in by_slug:
            if pid is not None:
                data = json.loads(page.read_text(encoding="utf-8"))
                by_slug[slug]["totalPoss"] = float(round(qualifying_poss(data)))
            continue
        data = json.loads(page.read_text(encoding="utf-8"))
        by_slug[slug] = {
            "slug": slug, "name": data.get("name", ""), "playerId": data.get("playerId", ""),
            "country": data.get("country", ""), "iso": data.get("iso", ""),
            "pos": data.get("pos", ""), "totalPoss": float(round(qualifying_poss(data))),
        }
    out = sorted(by_slug.values(),
                 key=lambda e: (-e["totalPoss"], order.get(e["slug"], len(order)), e["slug"]))
    # Same compact form as the committed file, so an unchanged index is
    # byte-identical (the sitemap hash of the index page depends on it).
    path.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")),
                    encoding="utf-8", newline="\n")
    return len(out)


SITEMAP_PREFIX = "https://hoopsmatic.com/matchups/"


def add_sitemap_urls(rel_paths: list) -> int:
    """Add a <url> for each new page to sitemap.xml, on hoopsmatic.com (never
    github.io), in the same alphabetical position and with the same
    changefreq/priority as its neighbours. <lastmod> is left out:
    update_sitemap_lastmod.py adds it from the page's content hash."""
    path = REPO / "sitemap.xml"
    if not rel_paths or not path.exists():
        return 0
    xml = path.read_text(encoding="utf-8")
    blocks = re.findall(r"  <url>\n.*?  </url>\n", xml, flags=re.S)
    have = {re.search(r"<loc>(.*?)</loc>", b).group(1) for b in blocks}
    added = 0
    for rel in rel_paths:
        loc = SITEMAP_PREFIX + rel
        if loc in have:
            continue
        kind = rel.split("/", 1)[0] + "/"
        same = [b for b in blocks if SITEMAP_PREFIX + kind in b]
        prio = re.search(r"<priority>(.*?)</priority>", same[0]).group(1) if same else "0.7"
        block = ("  <url>\n    <loc>%s</loc>\n    <changefreq>weekly</changefreq>\n"
                 "    <priority>%s</priority>\n  </url>\n" % (loc, prio))
        # Insert before the first same-kind URL that sorts after it, else
        # after the last same-kind URL, else before </urlset>.
        after = [b for b in same if re.search(r"<loc>(.*?)</loc>", b).group(1) > loc]
        if after:
            i = blocks.index(after[0])
        elif same:
            i = blocks.index(same[-1]) + 1
        else:
            i = len(blocks)
        blocks.insert(i, block)
        have.add(loc)
        added += 1
    if added:
        head = xml[:xml.index("  <url>")]
        tail = xml[xml.rindex("  </url>\n") + len("  </url>\n"):]
        path.write_text(head + "".join(blocks) + tail, encoding="utf-8", newline="\n")
    return added


def noindex_player_pages() -> set:
    """"p/<slug>.html" for every player page that carries the robots noindex
    tag: no opponent listed on either side (page_has_opponents)."""
    out = set()
    for data in sorted((REPO / "data" / "p").glob("*.json")):
        if not page_has_opponents(json.loads(data.read_text(encoding="utf-8"))):
            out.add("p/%s.html" % data.stem)
    return out


def _sitemap_rels() -> set:
    path = REPO / "sitemap.xml"
    xml = path.read_text(encoding="utf-8") if path.exists() else ""
    return set(re.findall(r"<loc>%s([^<]*)</loc>" % re.escape(SITEMAP_PREFIX), xml))


def pages_missing_from_sitemap(noindex=None) -> list:
    """Every indexable p/ and m/ data file whose page has no <url> in
    sitemap.xml, as "p/<slug>.html". Checked against what is on disk, not
    against what this run created: on 2026-11-05 a failed run left its 37
    new data/p files behind, the next run saw them as existing pages, and
    none of them got a sitemap entry. A noindex player page is left out, and
    comes back here the first run its player has an opponent."""
    noindex = noindex_player_pages() if noindex is None else noindex
    have = _sitemap_rels()
    out = []
    for kind in ("p", "m"):
        for data in sorted((REPO / "data" / kind).glob("*.json")):
            rel = "%s/%s.html" % (kind, data.stem)
            # The page itself may not exist yet: the generator, which runs
            # next, writes one for every data file.
            if rel not in have and rel not in noindex:
                out.append(rel)
    return out


def remove_sitemap_urls(rel_paths) -> int:
    """Drop the <url> of each given page from sitemap.xml. The page keeps
    working; update_sitemap_lastmod.py then drops its stored hash, so a page
    that comes back later is dated the day it comes back."""
    path = REPO / "sitemap.xml"
    if not rel_paths or not path.exists():
        return 0
    xml = path.read_text(encoding="utf-8")
    removed = 0
    for rel in sorted(rel_paths):
        loc = SITEMAP_PREFIX + rel
        xml, n = re.subn(r"  <url>\n    <loc>%s</loc>\n.*?  </url>\n" % re.escape(loc),
                         "", xml, count=1, flags=re.S)
        removed += n
    if removed:
        path.write_text(xml, encoding="utf-8", newline="\n")
    return removed


def sync_sitemap() -> tuple:
    """sitemap.xml lists every indexable page and no noindex one.
    Returns (added, removed)."""
    noindex = noindex_player_pages()
    removed = remove_sitemap_urls(noindex & _sitemap_rels())
    added = add_sitemap_urls(pages_missing_from_sitemap(noindex))
    return added, removed


def latest_game(season: str, cache: Path, args):
    """(date of the newest regular-season game in the season's league game
    log, number of regular-season games in it), from stats.nba.com like the
    rest of the fetch; (None, None) when the log cannot be read. The homepage
    shows the date as "Updated <Mon D, YYYY>" and the daily refresh's status
    file compares the count between runs."""
    try:
        rows = pg.fetch_game_list(season, True, cache, args, http_json,
                                  season_type="Regular Season", subdir="rs_lists",
                                  allow_empty=True)
    except (pg.EmptyGameData, FetchError) as exc:
        print("  ! latest game date unavailable (%s); meta.json keeps the last one" % exc,
              file=sys.stderr)
        return None, None
    games = pg.games_in_list(rows, prefix=pg.REGULAR_SEASON_GAME_PREFIX)
    dates = [str(g.get("date") or "")[:10] for g in games.values()]
    dates = [d for d in dates if d]
    return (max(dates) if dates else None), len(games)


def update_meta(seasons: list, n_index: int, n_pages: int,
                latest_date=None, games_ytd=None) -> None:
    """data/meta.json: the season list, the ytd season and the page counts.
    Every other key (archive_rows_seen, top_pairs_kept, h2h_pairs_written)
    is kept as it is. generated_at moves to now: it is the reference build
    the next verification compares against (see snapshot_cutoff).
    latest_game_date / games_ytd (latest_game) move only when known."""
    path = REPO / "data" / "meta.json"
    meta = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    meta["generated_at"] = int(time.time())
    meta["qualifying_players"] = n_index
    meta["pages_written"] = n_pages
    meta["qualify_min_poss"] = QUALIFY_MIN_POSS
    meta["ytd_label"] = seasons[-1]
    meta["seasons_loaded"] = list(reversed(seasons))
    if latest_date:
        meta["latest_game_date"] = latest_date
        meta["games_ytd"] = games_ytd
    meta.pop("waiting", None)          # build_from_totals.py puts it back when games are waiting
    path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")


def merge_pairs(base: dict, extra: dict) -> dict:
    """Regular-season pairs plus playoff cells. Keys never collide: cells are
    keyed (season, phase), and the two sources carry different phases."""
    merged = dict(base)
    for key, cells in extra.items():
        prior = base.get(key)
        merged[key] = {**prior, **cells} if prior else cells
    return merged


# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seasons", nargs="*", default=SEASONS)
    ap.add_argument("--fetch-only", action="store_true")
    ap.add_argument("--transform-only", action="store_true")
    ap.add_argument("--self-test", action="store_true",
                    help="run the transform unit test; no network, writes nothing")
    ap.add_argument("--verify-slug", default=None,
                    help="transform one page and diff it against the committed file")
    ap.add_argument("--no-auto-probe", action="store_true",
                    help="do not probe automatically when playoffs come back empty")
    ap.add_argument("--by-team", action="store_true",
                    help="walk the 30 teams per season if a league-wide query is refused")
    ap.add_argument("--refresh", action="store_true", help="re-request cached responses")
    ap.add_argument("--delay", type=float, default=3.0, help="seconds between requests")
    ap.add_argument("--retries", type=int, default=5)
    ap.add_argument("--retry-delay", type=float, default=2.0)
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--write-shared", action="store_true",
                    help="no effect beyond a note: pairs_top/pairs_recent are not "
                         "rebuilt (rule not recovered) and hero_matchups is "
                         "hand-written. meta.json, player_index.json and "
                         "sitemap.xml are updated on every write without it")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--cache-dir", default=str(DEFAULT_CACHE),
                    help="where to cache raw responses (default: %s). "
                         "verify-matchup-fetch.bat points this at a temp "
                         "folder so a verification run touches nothing in "
                         "the repo." % DEFAULT_CACHE)
    ap.add_argument("--investigate", action="store_true",
                    help="with --verify-slug: classify every differing cell and test "
                         "whether per-game data matches the snapshot or today's season "
                         "endpoint. Read-only on the repo; fetches a few boxscores.")
    ap.add_argument("--investigate-budget", type=int, default=40,
                    help="max regular-season boxscores the investigation may fetch")
    ap.add_argument("--exact-only", action="store_true",
                    help="with --verify-slug: require every completed-season cell to "
                         "equal the June snapshot, with no allowance for the NBA's "
                         "revisions (the old bar)")
    ap.add_argument("--probe-boxscore", action="store_true",
                    help="fetch ONE known playoff game and check it carries every "
                         "field needed; record the working parameters")
    ap.add_argument("--probe-po-season", default=pg.PROBE_SEASON,
                    help="season whose playoff games the boxscore probe uses "
                         "(default %s)" % pg.PROBE_SEASON)
    ap.add_argument("--probe-playoffs", action="store_true",
                    help="ask the API which playoff query returns rows, and "
                         "record the answer for later runs")
    ap.add_argument("--probe-season", default=PROBE_SEASON,
                    help="season to probe with (default %s)" % PROBE_SEASON)
    ap.add_argument("--current-max-age-hours", type=float, default=12.0,
                    help="re-request the season in progress (%s) once its cached "
                         "copy is older than this; earlier seasons are frozen "
                         "(default 12)" % CURRENT_SEASON)
    ap.add_argument("--empty-retries", type=int, default=2,
                    help="how many times to re-request a response that came "
                         "back with no rows before giving up (default 2)")
    ap.add_argument("--diagnose", action="store_true",
                    help="describe what is in the cache (result sets, columns, "
                         "row counts, a sample row). Read-only, no requests.")
    ap.add_argument("--marker-write", default=None,
                    help="record a verification PASS at this path")
    ap.add_argument("--marker-check", default=None,
                    help="exit 0 if the marker is a PASS for this exact "
                         "fetcher, 3 if missing, 4 if stale")
    ap.add_argument("--read-only", action="store_true",
                    help="hard guarantee: refuse to write anything under "
                         "data/. Implied by --verify-slug and --self-test.")
    args = ap.parse_args()

    if args.verify_slug:
        args.read_only = True
        # On the PC's scheduled refresh (Windows), this is the first Python
        # that runs after its git pull: switch the scheduled task from weekly
        # to daily once (refresh_schedule.py). Never stops the run.
        if os.name == "nt":
            try:
                import refresh_schedule
                print("scheduled task: %s" % refresh_schedule.ensure_daily(REPO))
            except Exception as exc:                  # noqa: BLE001
                print("scheduled task: not changed (%s)" % exc)
    if args.investigate and not args.verify_slug:
        # Without --verify-slug the run would fall through to a full build.
        ap.error("--investigate needs --verify-slug")

    if args.marker_check:
        return marker_check(args.marker_check)
    if args.marker_write:
        return marker_write(args.marker_write, args.verify_slug or "")

    if args.self_test:
        return self_test()

    if args.diagnose:
        return diagnose(Path(args.cache_dir), list(args.seasons))

    if args.probe_playoffs:
        return probe_playoffs(args)

    if args.probe_boxscore:
        Path(args.cache_dir).mkdir(parents=True, exist_ok=True)
        return pg.probe(args, http_json)

    # Once the site is built from data/totals/ on GitHub, a full refresh here would put NBA.com's
    # numbers back over it. Checks (--verify-slug) and dry runs are still fine.
    def switched_over() -> bool:
        import totals
        if args.verify_slug or args.dry_run or args.transform_only or not totals.site_is_live():
            return False
        print("The site is built from Ball Don't Lie now (data/totals/live.json); nothing to publish.", file=sys.stderr)
        return True

    if switched_over():
        return 1

    seasons = list(args.seasons)

    # ---- fetch -----------------------------------------------------------
    # Regular season comes from leagueseasonmatchups, one request per season.
    # Playoffs do NOT - that endpoint returns an empty table for them in every
    # variant - so they come from per-game data (playoff_games.py). In a
    # verification only the verified player's playoff games are fetched.
    cache = Path(args.cache_dir)
    target_ids = target_player_ids(args.verify_slug) if args.verify_slug else None
    if not args.transform_only:
        cache.mkdir(parents=True, exist_ok=True)
        for season in seasons:
            try:
                fetch_matchups(season, "RS", args)
            except EmptyResponse as exc:
                if season == CURRENT_SEASON == seasons[-1]:
                    # October, before tip-off: the new season has no rows yet.
                    # Build without it; the next run picks it up.
                    print("  %s has no regular-season matchups yet - building"
                          " without it this run" % season)
                    continue
                print("\n  ! %s" % exc, file=sys.stderr)
                print("    Nothing was cached for it. A regular season always has",
                      file=sys.stderr)
                print("    matchups, so the request is wrong, not the data.", file=sys.stderr)
                return 1
            except FetchError as exc:
                print("  ! %s" % exc, file=sys.stderr)
                print("  Cache kept; re-run to resume from here.", file=sys.stderr)
                return 1
        try:
            fetch_player_index(args)
        except FetchError as exc:
            # Not fatal: the stat numbers are what the verification is about.
            print("  ! player index unavailable (%s)" % exc, file=sys.stderr)
            print("    Pages will build without country/position.", file=sys.stderr)
        seasons = drop_unstarted_season(seasons, cache)
        rc = fetch_playoffs(seasons, cache, args, target_ids)
        if rc:
            return rc
        if args.fetch_only:
            print("Cache filled under %s" % cache)
            return 0

    seasons = drop_unstarted_season(seasons, cache)

    # ---- load cache ------------------------------------------------------
    rows = []
    problems: list = []
    empty: list = []
    per_request: collections.Counter = collections.Counter()
    by_phase_count: collections.Counter = collections.Counter()
    no_season_id: collections.Counter = collections.Counter()
    unclassified: collections.Counter = collections.Counter()
    for season in seasons:
        for phase in ("RS",):
            path = cache_path(cache, season, phase)
            if not path.exists():
                print("  missing cache for %s %s - run without --transform-only"
                      % (season, phase), file=sys.stderr)
                print("  (cache dir: %s)" % cache, file=sys.stderr)
                return 1
            payload = json.loads(path.read_text(encoding="utf-8"))

            for rs in (payload.get("resultSets") or payload.get("resultSet") or []):
                if isinstance(rs, dict):
                    problems.extend(validate_headers(rs.get("headers"),
                                                     "%s %s" % (season, phase)))

            n = 0
            for row in result_rows(payload):
                actual, note = phase_from_row(row, phase)
                if actual is None:
                    unclassified[note] += 1
                    continue
                if note:
                    no_season_id[note] += 1
                row["_SEASON"] = season
                row["_PHASE"] = actual
                rows.append(row)
                n += 1
                per_request[(season, phase)] += 1
                by_phase_count[actual] += 1
            if n == 0:
                empty.append("%s %s" % (season, phase))

    print("loaded %d matchup rows from cache" % len(rows))
    print("  rows by phase (from SEASON_ID): %s"
          % (dict(by_phase_count) or "none"))
    if no_season_id:
        print("  rows classified by the requesting SeasonType instead: %s"
              % dict(no_season_id))
    if unclassified:
        print("  rows with an unrecognised SEASON_ID prefix (dropped): %s"
              % dict(unclassified))
    if empty:
        print("  requests that returned no usable rows: %s"
              % ", ".join(empty[:12]) + (" ..." if len(empty) > 12 else ""))

    if problems:
        print("\n  ! the response is missing columns this script reads:", file=sys.stderr)
        for msg in problems[:8]:
            print("      %s" % msg, file=sys.stderr)
        print("    Run with --diagnose and send the output to Claude. Refusing to",
              file=sys.stderr)
        print("    continue: summing absent columns produces plausible wrong numbers.",
              file=sys.stderr)
        return 1

    # ---- playoffs, from the per-game cache -------------------------------
    lists = {}
    for season in seasons:
        rows_l = pg.cached_game_list(season, cache)
        if not rows_l and season == CURRENT_SEASON and rows_l is not None:
            rows_l = []    # the season in progress has no playoff games yet
        elif not rows_l:
            print("  missing playoff game list for %s - run without --transform-only"
                  % season, file=sys.stderr)
            print("  (cache dir: %s)" % cache, file=sys.stderr)
            return 1
        lists[season] = rows_l
    scope = playoff_scope(lists, target_ids)
    games_by_season, missing = {}, []
    for season in seasons:
        for gid in scope[season]:
            path = pg.game_path(cache, gid)
            payload = pg._load(path) if path.exists() else None
            if payload is None or not pg.parse_game(payload):
                missing.append(gid)
                continue
            games_by_season.setdefault(season, []).append((gid, payload))
    n_games = sum(len(v) for v in games_by_season.values())
    if missing:
        print("\n  ! %d playoff game(s) in scope are not cached, e.g. %s"
              % (len(missing), ", ".join(missing[:5])), file=sys.stderr)
        print("    Refusing to build from a partial set of playoff games. Run",
              file=sys.stderr)
        print("    without --transform-only to fetch them.", file=sys.stderr)
        return 1
    if n_games == 0 and target_ids is None:
        print("\n  ! NO PLAYOFF GAMES in the cached game lists.", file=sys.stderr)
        print("    Playoffs are roughly 15% of a deep-run player's possessions, so the",
              file=sys.stderr)
        print("    output would be that much short. Run --diagnose and send it over.",
              file=sys.stderr)
        return 1

    players: dict = {}
    pairs_rs = build_dataset(rows, players, seasons)

    def with_playoffs(orientation):
        po_rows = pg.aggregate(games_by_season, orientation)
        for r in po_rows:
            r["_PHASE"] = phase_from_row(r, "PO")[0]
        return (merge_pairs(pairs_rs, build_dataset(po_rows, players, seasons)),
                len(po_rows))

    strat = pg.strategy(cache)
    verified = strat.get("orientation") if strat.get("orientation_source") == "verified" else None

    if args.verify_slug:
        # Orientation is decided by the committed data, not assumed: aggregate
        # both ways and keep the one that reproduces completed seasons exactly.
        results = {}
        for o in pg.ORIENTATIONS:
            merged, n_po = with_playoffs(o)
            results[o] = (merged, n_po, strict_check(args.verify_slug, merged, players, seasons))
        chosen, note = choose_orientation(results, n_games, verified)
        if n_games and len(results[chosen][2]["bad"]) == 0:
            pg.save_strategy(cache, orientation=chosen, orientation_source="verified")
        pairs, n_po, strict = results[chosen]
    else:
        if n_games and not verified:
            print("\n  ! The playoff orientation has not been verified in this cache.",
                  file=sys.stderr)
            print("    Run the verification first (verify-matchup-fetch.bat, or", file=sys.stderr)
            print("    --verify-slug nikola-jokic against this --cache-dir). Refusing to",
                  file=sys.stderr)
            print("    write data built on an unconfirmed reading of the per-game data.",
                  file=sys.stderr)
            return 1
        pairs, n_po = with_playoffs(verified or pg.DEFAULT_ORIENTATION)
        strict, note = None, None

    print("  playoff rows: %d, aggregated from %d game(s)" % (n_po, n_games))
    print("built %d player(s), %d directed pair(s)" % (len(players), len(pairs)))

    # Name/country/position come from a second endpoint; if it is unavailable
    # the pages still build, just without the flag and position.
    bio_path = cache / "playerindex.json"
    if bio_path.exists():
        n = apply_player_index(players, json.loads(bio_path.read_text(encoding="utf-8")))
        print("applied name/country/position to %d player(s)" % n)
    else:
        print("no player index cached: country, iso and pos will be blank")
    n = pin_existing_names(players, REPO / "data" / "p")
    if n:
        print("kept the published name (and URL) of %d renamed player(s)" % n)

    if args.verify_slug and args.investigate:
        return investigate_gap(args.verify_slug, results, chosen, players, seasons, cache, args)
    if args.verify_slug:
        revision = None
        if strict["bad"] and not args.exact_only:
            # Playoff games played before the snapshot, for the playoff-part proof.
            cutoff = snapshot_cutoff()
            before = {}
            for season, games in games_by_season.items():
                dates = {g: str(v.get("date") or "")[:10]
                         for g, v in pg.games_in_list(lists.get(season) or []).items()}
                before[season] = [(g, p) for g, p in games if "" < dates.get(g, "") < cutoff]
            po_rows = pg.aggregate(before, chosen)
            for r in po_rows:
                r["_PHASE"] = "PO"
            po_june = build_dataset(po_rows, {}, seasons)
            revision = revision_gate(args.verify_slug, results, chosen, players, seasons,
                                     cache, args, po_june=po_june)
            if revision["pass"] and n_games:
                # The orientation is proven by the playoff cells inside the gate.
                pg.save_strategy(cache, orientation=chosen, orientation_source="verified")
        return verify_slug(args.verify_slug, pairs, players, seasons,
                           strict=strict, orientation_note=note, n_games=n_games,
                           revision=revision)

    # ---- write -----------------------------------------------------------
    if args.read_only:
        print("--read-only: nothing written.")
        return 0

    # Existing p/ and m/ pages are refreshed in place and none is dropped.
    # New p/ pages are added for players who now clear the PROVEN threshold
    # (QUALIFY_MIN_POSS): rookies, and anyone who crossed it this season.
    # New m/ pages are NOT added: the rule for which pairs earn one is not
    # fully recovered (see the docstring), so no pair set is invented.
    wrote = 0
    p_dir = REPO / "data" / "p"
    for path in sorted(p_dir.glob("*.json")):
        pid = next((p for p, i in players.items()
                    if slugify(i.get("name", "")) == path.stem), None)
        if pid is None:
            continue
        payload = player_payload(pid, pairs, players, seasons)
        if not args.dry_run:
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8", newline="\n")
        wrote += 1

    new_pages = add_new_player_pages(players, pairs, seasons, p_dir, args.dry_run)
    wrote += len(new_pages)

    ids = {slugify(i.get("name", "")): p for p, i in players.items()}
    for path in sorted((REPO / "data" / "m").glob("*.json")):
        try:
            a_slug, b_slug = path.stem.split("-vs-")
        except ValueError:
            continue
        if a_slug not in ids or b_slug not in ids:
            continue
        payload = pair_payload(ids[a_slug], ids[b_slug], pairs, players, seasons)
        if not args.dry_run:
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8", newline="\n")
        wrote += 1

    if args.write_shared and not args.dry_run:
        print("  (--write-shared: hero_matchups.json is never touched)")

    # Shared files every run needs to stay consistent with the pages above.
    # pairs_top.json, pairs_recent.json and hero_matchups.json are left as
    # they are (their rules are not fully recovered / hand-written).
    if not args.dry_run:
        n_index = update_player_index(players, pairs, seasons, p_dir)
        # Every indexable page on disk gets a <url>, not only this run's new
        # ones; a noindex page (no opponent on either side) loses it.
        n_urls, n_gone = sync_sitemap()
        latest_date, games_ytd = (latest_game(seasons[-1], cache, args)
                                  if not args.transform_only else (None, None))
        update_meta(seasons, n_index, len(list(p_dir.glob("*.json"))), latest_date, games_ytd)
        if latest_date:
            print("latest game included: %s (%d regular-season game(s) in %s)"
                  % (latest_date, games_ytd, seasons[-1]))
        print("player_index.json: %d player(s); sitemap.xml: %d URL(s) added, %d noindex"
              " removed; meta.json: seasons %s .. %s"
              % (n_index, n_urls, n_gone, seasons[0], seasons[-1]))
    if new_pages:
        print("%s %d new player page(s): %s%s"
              % ("would add" if args.dry_run else "added", len(new_pages),
                 ", ".join(new_pages[:12]), " ..." if len(new_pages) > 12 else ""))

    print("%s %d data file(s)" % ("would write" if args.dry_run else "wrote", wrote))
    # Once: full rows and the frozen base, for the switch to Ball Don't Lie.
    if not args.dry_run and not args.transform_only:
        try:
            import pc_export
            pc_export.export_once(pairs, players, seasons, cache, args, http_json)
        except Exception as exc:                      # noqa: BLE001 - never stops the refresh
            print("export for the Ball Don't Lie switch: not run (%s)" % type(exc).__name__)
        if switched_over():                           # changed while this ran: weekly-refresh.bat must not commit
            return 1
    print("Next: python build/generate_matchup_pages.py, then the four build/ scripts.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
