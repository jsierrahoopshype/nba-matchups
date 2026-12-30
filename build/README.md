# build/

These scripts re-apply everything this repo adds on top of the generated
pages. `m/` and `p/` are produced by a generator that lives **outside** this
repo, so every regeneration overwrites the pages and wipes all of it: the
`ROOT` path fix, the colour legends, the footer removal, the hoopsmatic.com
canonicals, and the pre-rendered tables and headers.

## Where the numbers come from

`data/totals/live.json` decides. While it says `false`, the site is built on the PC from
NBA.com, as described in the rest of this file. Once it says `true`, it is built on GitHub every
day, and the PC only stands by:

| games | source |
|---|---|
| 2017-18 | NBA.com (Ball Don't Lie does not have it) |
| 2018-19 to 2025-26 | Ball Don't Lie: in every season at least 99.9% of pair totals identical to NBA.com's and every player matched |
| 2026-27 up to December 21, 2026 | a frozen NBA.com base, because NBA.com rewrote those numbers on December 21-22 and Ball Don't Lie still had the old ones; Ball Don't Lie from the day it agrees |
| 2026-27 after that date | Ball Don't Lie |
| a game Ball Don't Lie still lacks after 3 days | NBA.com, that game only |

The chain, all automatic:

1. **nba-stat-streaks**, `matchups-bdl.yml` (10:07, 15:37 and 19:37 UTC, Mondays 11:37 for the
   whole season): asks Ball Don't Lie and writes `exports/matchups/<season>/`: season totals per pair in
   NBA.com ids, plus a manifest with every finished game, counted, waiting or left out (the Cup
   final and the play-in never count). The key is a secret of that repo; this one has none.
2. **here**, `daily-build.yml` (10:52, 16:22 and 20:22 UTC, Mondays 12:22): `daily_build.sh` runs
   `build_from_totals.py`, then the steps below, and commits only if something changed. It refuses
   an export that is missing, broken, shorter or older and keeps the last good copy
   (`data/totals/bdl/`); it never publishes fewer games or an older last game. It shares its
   concurrency group with "Apply build/ fixes", so the two never run together, and if `main` moves
   meanwhile it starts again instead of merging. If the export, the stored totals and the code are
   the same as at the last build (`made_from` in `sources.json`), it stops at once.
3. **the PC** (09:41 UTC, `pc_backup.py`): publishes no numbers. It supplies single games asked for
   in `data/totals/wanted.json`, all missing games when Ball Don't Lie has been down for days, and
   a weekly comparison (`nba-compare.json`). If it is off, nothing changes on the site.
4. **the watchdog** (20:53 UTC, `refresh_watchdog.py`): looks at the site's data, not at the PC.
   A night's games count as late only a day after they ended.

Ball Don't Lie has a night's matchups in the afternoon (UTC) of the next day, so the 16:22 build
publishes them and the 20:22 one is the backup. The morning build brings late corrections. The date
and the number of games only count games whose numbers are in; `meta.json` lists the finished games
still waiting, and the homepage says so in one line.

The finished seasons are stored once in `data/totals/` and not downloaded again.
**nba-stat-streaks**, `matchups-past.yml`, asks Ball Don't Lie for one of them again every Wednesday;
if its totals changed the run fails and reports it, and nothing is applied until it is reviewed.

These 14 regular-season games have no matchups at Ball Don't Lie, and NBA.com's season totals don't
have them either, so no number on the site includes them:

- 2018-10-18 CHI @ PHI
- 2018-11-16 UTA @ PHI
- 2018-12-13 CHI @ ORL
- 2018-12-15 UTA @ ORL
- 2019-01-17 NYK @ WAS
- 2019-01-19 OKC @ PHI
- 2019-02-27 HOU @ CHA
- 2019-12-12 DAL @ DET
- 2019-12-14 SAS @ PHX
- 2020-01-24 MIL @ CHA
- 2020-02-09 MIA @ POR
- 2021-11-05 CHA @ SAC
- 2023-12-07 NOP @ LAL
- 2023-12-22 DEN @ BKN

`data/sources.json` lists the source of every season and of every game of the season in progress,
and the games still waiting. On Mondays `build_from_totals.py --catch-up` compares Ball Don't Lie
with the frozen base; at 99% of pairs identical (possessions within 0.2) with no game missing, those
games change over by themselves and the watchdog opens an issue that closes itself.

The frozen base (`data/totals/base-2026-27.csv.gz`) is added up game by game, so the list of games
in it (`base-2026-27.json`) is exact. The finished seasons in `data/totals/` hold every pair,
including those under the 10-possession listing line, so career totals stay the sum of the seasons.

To go back to the PC: set `live.json` to `false`. Its next daily run publishes from NBA.com again.

HoopsMatic is not affiliated with the NBA, NBA.com or Ball Don't Lie, and none of them endorses it.

## The pipeline

Three stages. Only the first needs the internet (stage 3's headshot list
step uses it when it can, and keeps the committed list when it can't).

| stage | script | network | where it runs |
|---|---|---|---|
| 1. fetch | `fetch_matchup_data.py` | **yes** — stats.nba.com | your machine only |
| 2. generate | `generate_matchup_pages.py` | no | anywhere |
| 3. fix | the ten scripts below | optional (headshot list) | automatic, on every push to `main` |

**Stage 1 cannot run in CI.** stats.nba.com blocks datacenter IPs, so the
fetch fails from a GitHub Action or any cloud sandbox (re-tested 2026-11-05
from a GitHub Actions runner: playerindex, leagueseasonmatchups and
leaguegamelog all timed out after 45 s). Run it locally — on Windows,
double-click `build/refresh-matchup-data.bat`, which does all three stages
and then tells you what to commit.

**Daily, unattended (December 2026).** The weekly task below switches itself
to daily: the first refresh that runs with `build/refresh_schedule.py` present
(`fetch_matchup_data.py --verify-slug` calls it right after the run's git
pull) changes the same scheduled task in place to run `build/daily-refresh.bat`
every day at 09:41 UTC (10:41 Madrid in winter, 11:41 in summer; a missed time
runs as soon as the PC is available). `daily-refresh.bat` only starts
`build/daily_refresh.py`, which pulls, runs `weekly-refresh.bat` unchanged,
then pushes `build/refresh-status.json` (when it ran, ok or the `[X]` reason,
the newest game included, games added, and how many regular-season games
NBA.com's schedule had the day before). Edit `weekly-refresh.bat`
only when no refresh is running: cmd reads a running .bat by position.
(`daily_refresh.py` pulls before it starts the .bat, so a merged change is safe.) The GitHub-hosted watchdog (`.github/workflows/refresh-watchdog.yml`,
20:53 UTC, built-in token) reads the status file and opens an issue (emailed)
when a run failed, did not happen, or added no games after a day with games,
and closes it after a healthy run; "Run workflow" with `simulate` opens a
marked test issue. The fetch records the newest regular-season game in
`data/meta.json` (`latest_game_date`, `games_ytd`), shown on the homepage as
"Updated <Mon D, YYYY>". Tests: `python build/test_daily_refresh.py`.

**Weekly, unattended.** Double-click `build/install-weekly-refresh.bat` once.
It registers a Windows scheduled task, "HoopsMatic matchups weekly refresh",
that runs `build/weekly-refresh.bat` every Monday at 09:00 local time (or at
the next log-in if the PC was off). That script is `refresh-matchup-data.bat`
without the pauses and the backup (git is the backup): it checks the folder
is on a clean `main`, pulls, re-runs the live check on Jokić and stops if it
fails, fetches, regenerates, runs the build scripts, then commits and pushes
`data/`, `m/`, `p/`, `sitemap.xml` and `build/sitemap-hashes.json` to `main`.
Every run is logged to `%LOCALAPPDATA%\HoopsMatic\weekly-refresh.log`.
Remove it with `schtasks /Delete /TN "HoopsMatic matchups weekly refresh" /F`.

**Same steps as the Action.** `weekly-refresh.bat` runs the generator and
then `build/run_build_steps.py`, which reads the step list from
`.github/workflows/apply-build-fixes.yml` (every `python build/...` line, in
order) instead of keeping its own copy. After `apply_ui_tweaks.py` it checks
every page has the heat legend. `python build/run_build_steps.py --list`
prints the steps.

**Line endings: LF on every OS.** The pages are committed with LF. On
Windows a Python text-mode write turns `\n` into CRLF, and
`add_related_matchups.py`, which reads bytes, then found no heat legend on
any page (the 2026-11-05 weekly run). Every writer in `build/` now passes
`newline="\n"`, and the three byte readers (`add_related_matchups.py`,
`prerender_page_titles.py`, `update_sitemap_lastmod.py`) read a CRLF page
(a Git-for-Windows `core.autocrlf` checkout) as LF, so its sitemap hash
and date do not move. `apply_ui_tweaks.py` reporting every page as
"skipped (already done)" right after a regeneration is correct: the
templates already carry the legend and footer change.

**UTF-8.** Every `.bat` sets `chcp 65001`, `PYTHONUTF8=1` and
`PYTHONIOENCODING=utf-8`, so names with accents print and log on any
Windows code page.

**NBA server errors in the live check.** A request that still fails after
every retry with a 5xx, 429 or timeout is a server error, not a wrong
request. In the revision check, a differing cell whose boxscores the server
would not serve is reported as "NOT TESTED (NBA server error, retried)"
instead of failing the gate. Nothing is cached for it, so the next run asks
again. At most 10% of the differing cells may be excused this way, and the
control cells never are. A 4xx is still a failure. The full fetch still
stops on a playoff game it cannot get, because pages are never built from a
partial set of games; the weekly run then retries the next Monday.

Tests: `python build/test_build_fixes.py` and
`python build/test_weekly_refresh.py` (both offline).

**Seasons come from the date.** `SEASONS` runs from 2017-18 through the
season in progress, and a new season joins on October 1, so 2027-28 is added
by itself on 2027-10-01. Before a new season's first game it has no rows and
the run builds without it.

**Incremental.** Only the season in progress is downloaded again: its
regular-season response, its playoff game list and the player index are
re-requested once the cached copy is older than `--current-max-age-hours`
(12). A finished season's cache is frozen for ever, provided it was written
after that season ended (July 1 of its end year); a copy saved earlier, e.g.
a 2025-26 response cached during the 2026 Finals, is fetched once more and
then frozen. Finished playoff games are cached for good, so a week's run is a
handful of requests.

**New player pages.** A player gets a `p/` page once
max(career asOff poss, career asDef poss) >= 100 (`QUALIFY_MIN_POSS`; the
rule reproduces all 1,224 committed pages). Each run adds
`data/p/<slug>.json` for players who newly clear it, rookies included,
adds them to `player_index.json` (whose `totalPoss` is that max, rounded,
recomputed for every player each run), adds a `<url>` on
`https://hoopsmatic.com/matchups/p/<slug>.html` to `sitemap.xml`, and updates
`meta.json` (`ytd_label`, `seasons_loaded`, the counts). The generator and
`fix_canonical_urls.py` then give the page its hoopsmatic.com canonical and
og:url like every other. **New pair (`m/`) pages are not added**: the rule
for which pairs earn one is not fully recovered, so the existing 1,321 are
refreshed in place and none is invented. `pairs_top.json`,
`pairs_recent.json` and `hero_matchups.json` are not touched.

Three rules added after the 2026-11-05 run:

- **A new page needs an opponent in both views.** Clearing 100 possessions
  is not enough on its own: a player can have every opponent under the
  10-possession listing line, and the page then opens on an empty table
  (Kevin Hervey had none on offense, Baba Miller none on defense; both
  pages were removed).
- **Pages are matched by playerId, not by name.** When the NBA renames a
  player ("Bobby Portis" to "Bobby Portis Jr.", "Nene Hilario" to "Nene",
  "Hansen Yang" to "Yang Hansen", "Brandon Boston" to "Brandon Boston Jr.",
  "Ruben" to "RJ Nembhard Jr."), the player keeps the published name and
  URL on their own page, in every opponent row and on pair pages. Matching
  by slug had left those five pages stale and created a duplicate for each;
  the duplicates were removed and their fresh data moved onto the
  published pages.
- **Every page on disk gets a sitemap `<url>`**, not only the pages created
  in that run. A failed run had left 37 new data files behind, the next run
  treated them as existing, and none of them got a sitemap entry.

**Pages with no opponent at all: noindex, out of the sitemap.** A player
page with no opponent listed on either side (every matchup under the
10-possession line) shows an empty table in every view. Its URL keeps
working, but the generator puts `<meta name="robots" content="noindex,
follow">` in its head and `fetch_matchup_data.py` keeps it out of
`sitemap.xml` (`sync_sitemap`). The first weekly run in which the player
has an opponent on either side, the tag goes and the page is added back.
`update_sitemap_lastmod.py` dropped its stored hash when it left, so it is
dated the day it returns, and no other URL's date moves. Ten pages on
2026-11-06: armel-traore, dereon-seabron, emanuel-miller, harrison-ingram,
jackson-rowe, javonte-cooke, jazian-gortman, jordan-hall, nick-collison,
ruben-nembhard-jr.

**The opening filter.** A player page opens on offense, all time, with a
50+ possession minimum per opponent. A player with no opponent that large
(most rookies, and about a third of the committed pages) used to open on
"No matchups for this filter" with a zeroed summary card.
`generate_matchup_pages.py` now opens such a page on 20+, or All when
nothing reaches 20 (`default_min_poss`). `prerender_matchup_tables.py`
bakes the table with the page's own default. A page that shows an opponent
at 50+ is byte-identical to before. Tests: `python build/test_player_pages.py`.

**Stage 2 emits "raw" pages.** The generator writes each page from its
template with the GitHub Pages canonical, the footer credit still in place,
relative paths, no colour legend and no pre-rendered tables. Stage 3 is what
finishes them. Keeping the two apart means the generator stays a faithful
reconstruction of the original rather than absorbing five later fixes.

So the only meaningful way to check stage 2 is end to end:

```
generate  ->  the ten build steps below, in order  ->  diff against HEAD
```

which is exactly how it was verified: delete all 2,545 pages, regenerate from
`data/`, run the fixes, and zero files differ from what is committed.

**Stage 3 is automatic** and is described in the next section.

## This runs automatically

`.github/workflows/apply-build-fixes.yml` runs all ten steps on every push
to `main` and commits the result back as
`Auto: re-apply build/ fixes after regeneration`. Push regenerated pages and
the fixes come back on their own; if nothing needs fixing the run exits without
committing. A script that errors fails the run loudly instead of pushing a
half-applied tree.

The workflow runs on `main` pushes only — never on pull requests, never on
other branches. It cannot loop: GitHub does not trigger workflows for pushes
made with the built-in `GITHUB_TOKEN`, and the job additionally skips itself
when the head commit is its own. (It is also naturally loop-safe: a second pass
over an already-fixed tree changes nothing, so there is no commit to make.)

## Order matters

Run them in this order — the workflow does:

| # | script | why here |
|---|---|---|
| 1 | `fix_matchup_paths.py` | **Must be first.** It rewrites the page JS to build paths from `${ROOT}`, including the opponent links that step 5 bakes. Bake before this and the baked hrefs will not match what the JS produces. |
| 2 | `apply_ui_tweaks.py` | Footer removal and the heat legend. Independent of 1 and 3; before 5 so the page structure is final. |
| 3 | `fix_canonical_urls.py` | Canonical / OG / JSON-LD / sitemap / robots URLs. Touches `<head>`, `sitemap.xml` and `robots.txt` only, so it is independent of the others. |
| 4 | `build_derived.py` | Independent of the pages. Writes `data/x/base.json` and `data/x/home.json` (baselines and homepage lists); before 5, which reads them. |
| 5 | `prerender_matchup_tables.py` | **After 1, 2 and 4.** Bakes the opening view with the shared renderer (`build/bake.mjs`). |
| 6 | `add_related_matchups.py` | **After 2 and 4.** The "More matchups" block is anchored on the heat legend from step 2, and on `p/` pages it skips matchups already linked in the opponent table that step 5 bakes. |
| 7 | `prerender_page_titles.py` | Independent. Writes each page's JS title into its static `<title>`, `og:title` and `twitter:title`. |
| 8 | `update_headshot_list.py` | Independent. Writes `data/headshots/*.json`, the list of available headshot files the pages read (see below). The only step that uses the network; offline it keeps the committed lists and passes. |
| 9 | `self_host_assets.py` | **After 5.** Moves fonts, flags and headshots to hoopsmatic.com and swaps the GitHub API headshot lookup for the committed list. Fails if any page still loads from Google Fonts, flagcdn, github.io or api.github.com. |
| 10 | `update_sitemap_lastmod.py` | **Must be last.** It hashes each page's final content to decide whether its `<lastmod>` moves, so every script that can change a page has to have run first. |

The hard dependencies are 1, 2 and 4 → 5, then 5 → 6 and 5 → 9, and everything → 10; 2 and 3 can go anywhere before 5, and 7 and 8 anywhere before 10.

`generate_matchup_pages.py` does **not** call these itself. It deliberately
emits raw pages (see stage 2 above), and `build/refresh-matchup-data.bat` runs
all ten steps after it, in this order (through `run_build_steps.py`).

## Running them by hand

From the repo root, after a regeneration:

```
python build/fix_matchup_paths.py
python build/apply_ui_tweaks.py
python build/fix_canonical_urls.py
python build/prerender_matchup_tables.py
python build/add_related_matchups.py
python build/prerender_page_titles.py
python build/update_headshot_list.py
python build/self_host_assets.py
python build/update_sitemap_lastmod.py
```

About 25 seconds for the full set over all 2,547 pages, whether or not
anything needs changing. Every script is idempotent and supports `--dry-run`,
so running them again — or running them when you are not sure whether the
workflow already has — is safe and cheap.

## fetch_matchup_data.py

Stage 1: rebuilds `data/m/*.json` and `data/p/*.json` from the NBA's
season-matchup endpoint. **Run it on your own machine** — see the pipeline
table above.

Polite by default: 3s between requests, browser headers (stats.nba.com
enforces `Referer` and `User-Agent`), five retries with exponential backoff
and jitter, and every `(season, season type)` response cached under
`build/.cache/matchups/`. A run that dies part-way resumes from the cache
instead of starting over; `--refresh` forces a re-request.

Read the module docstring before the first run. It separates what is **proven
against the committed data** (every derived-field formula, the
`career == sum(byPhase) == sum(bySeason)` identity, the `byWindow` windows,
the `poss >= 10` opponent cut, the slug rule, the country→ISO map) from what
is **written to spec and never executed against the live API** (the endpoint
URL and parameter names, the response shape, the source of
name/country/position). `--self-test` exercises the transform offline;
`--verify-slug <slug>` transforms one page from fetched rows and diffs it
against the committed file, which is the real proof once you can reach the
API.

`hero_matchups.json` is hand-written editorial copy and is never touched.

### Verify before you refresh

The endpoint is an informed guess, so nothing overwrites 2,545 pages until it
is confirmed against real data. Two gates, both double-clickable:

| file | what it does | writes |
|---|---|---|
| `build/verify-matchup-fetch.bat` | Fetches one player, transforms in memory, diffs against the committed `data/p/nikola-jokic.json`, prints PASS/FAIL and the diff | **nothing in the repo** — its cache goes to `%TEMP%` |
| `build/refresh-matchup-data.bat` | The full rebuild | `data/`, `m/`, `p/` — but only after both gates pass |

`refresh` refuses to start unless `verify` has passed **for the current
contents of `fetch_matchup_data.py`** — the marker records the file's
SHA-256, so editing the fetcher invalidates it. It then re-runs the same
check live, against the cache the real run will use, so the requests are not
wasted. A mismatch aborts before the backup, the fetch or any write.

`refresh` also copies `data/` to `..\nba-matchups-data-backup\data-<timestamp>`
(outside the repo) before writing, and aborts if that copy fails. `data/` is
tracked in git too, so `git checkout -- data m p` undoes a bad run.

The fetch cache lives in `build/.cache/`, which is git-ignored along with
`__pycache__/`. Without that, the `git add -A` that `refresh` suggests at the
end would commit hundreds of MB of raw API responses.

If the verification fails in a way the diff does not explain, run
`build/diagnose-matchup-fetch.bat`. It is read-only and makes no requests — it
just describes what the cached responses actually contain (result set names,
columns, row counts, `SEASON_ID` prefixes, one sample row) and writes the
output to a file to send on.

### One-click check rounds

While the fetcher is being fixed, its changes land on the `fetcher-dev`
branch, not on `main`. `build/run-matchup-check.bat` (on `main`) runs a round:

1. downloads every file listed in `build/fetcher-files.txt` from
   `fetcher-dev` into `build\` (all or nothing; it never replaces itself),
   and prints which ones are new, updated or unchanged;
2. runs `build/check_runner.py`, which runs `verify-matchup-fetch.bat`
   and, if that fails, `fetch_matchup_data.py --verify-slug nikola-jokic
   --investigate` against the same `%TEMP%` cache;
3. writes all of it to `build\last-check.txt` and opens it in Notepad.

No keypress prompts: `verify-matchup-fetch.bat` skips its `pause` when
`HOOPSMATIC_NONINTERACTIVE` is set. Nothing under `data\`, `m\` or `p\` is
read for writing. `last-check.txt` is git-ignored.

The downloaded files show up in `git status` as local changes. Before pulling
`main` after `fetcher-dev` is merged, discard them with `git checkout -- build`.

### Investigating differences from the June snapshot

`--investigate` (with `--verify-slug`) is read-only and explains a failing
strict gate instead of just counting it:

1. **Every differing cell, classified**: regular-season only vs containing
   playoffs, and by size (`poss rounding`, `poss only`, `small`, `medium`,
   `large`, `games differ`), with tallies by season and the direction of the
   poss difference.
2. **The hypothesis test.** For the named cells (Horford and Sengun vs Jokić,
   2024-25), two control cells that already match, and then the other
   differing cells up to `--investigate-budget` boxscores (default 40), it
   fetches the regular-season game list (`leaguegamelog`,
   `SeasonType=Regular Season`) and `boxscorematchupsv3` for every game both
   players appeared in, sums them and compares with the snapshot and today's
   season endpoint:
   - per-game = snapshot, season endpoint differs → **(b)**, the snapshot was
     built from per-game data;
   - per-game = season endpoint, snapshot differs → **(a)**, the NBA revised
     its numbers after June 3;
   - neither → something else.
   The controls must reproduce exactly first. Otherwise the per-game path is
   not proven and no verdict is drawn.
3. A weak supporting signal from row counts.
4. A conclusion: a verdict needs 80% of the tested cells on one side.

Regular-season games are cached under `rs_lists/` and `rs_games/` in the
verify cache. A second run makes no new boxscore requests.

### Where playoffs come from

**Not from `leagueseasonmatchups`.** Probed from a residential connection,
its regular-season control returned 137,763 rows while `SeasonType=Playoffs`
returned a valid, empty table in every variant — `PerGame`, blank ID params
dropped, and filtered by `OffTeamID`, `DefTeamID`, `OffPlayerID` and
`DefPlayerID`. `Post Season` and `Playoff` were rejected with HTTP 400, so
`Playoffs` is a recognised value with nothing behind it.

**Not from the committed data either.** It stores playoffs only in aggregate:
`byPhase.PO` across all seasons, and `bySeason` with the two phases mixed. No
season × phase cell exists anywhere. Per-season playoff numbers can be
recovered exactly only for the 1,321 `m/` pairs (`bySeason` minus the fetched
regular season) — 5.9% of the 51,062 opponent rows that carry playoff data.

So `playoff_games.py` rebuilds them game by game: `leaguegamelog`
(`SeasonType=Playoffs`) for each season's game IDs, `boxscorematchupsv3` for
each game, then aggregation into rows of exactly the season endpoint's shape,
so nothing downstream changes. Play-in games (IDs `005…`) are excluded; the
committed data has only RS and PO.

- **Finished games are cached for good**, and `--refresh` does not touch
  them. Completed seasons' game lists too; only the latest season's list is
  re-requested each run.
- **Empty responses are never cached** — a played game always has matchups —
  and a cached empty entry is discarded and refetched.
- **A one-game probe runs before the per-game data is relied on**, the first
  time a cache is used (`--probe-boxscore` runs it by hand). It fetches one
  known playoff game, checks every field the aggregation needs is present,
  reports how many decimals `partialPossessions` carries, and records the
  request parameters that worked. A failing probe records nothing, so it is
  retried next run.
- **Orientation is proven, not assumed.** In the nested V3 shape it is not
  certain whether the outer player is the scorer or the defender. The probe
  gives a hint from one game's points; the verification then aggregates both
  ways and keeps whichever reproduces the committed data exactly. A full
  build refuses to run until a verification has recorded one.

### The NBA revised its data after June 3: the revision check

The investigation found that every differing cell it tested (46, with
controls reproducing exactly) matches **today's** NBA figures from two
independent sources, not the June snapshot. The NBA revised its tracking
data after the snapshot, so an exact match with June is impossible. The
strict gate therefore allows a difference only where the NBA's own current
figures prove it. This bar was approved by Jorge, with rule 1 amended:

1. A cell may differ from June only if the per-game boxscores, summed, equal
   today's season endpoint **exactly**, i.e. two current NBA sources agree.
   Every differing cell is tested; there is no budget.
2. The game count may differ only where both sources agree on the new count.
   Those cells are listed separately, with the game IDs added or removed:
   - **found exactly:** the per-game sum without that game equals June;
   - **by date (2019-20 only):** the pair's only seeding games;
   - **inferred (removals):** both players played, but the pair has no row.
   Every 2019-20 game added must be an Orlando bubble seeding game, both by
   date (2020-07-30 to 2020-08-14) and by game ID (0021901231 to
   0021901318). Anything else, or a game ID that can't be identified, fails.
3. The control cells reproduce June exactly through the per-game path, and
   the playoff orientation is the one that matches more playoff cells.
4. **Playoff parts are season-scoped.** The season endpoint serves no
   playoffs, so a changed playoff part has only one current source. It is
   accepted only in a season whose regular season the NBA demonstrably
   revised. That means a proven cell whose difference is known to be in the
   regular season: an RS-only cell, a changed count of regular-season
   games, or an RS+PO cell whose playoff part is unchanged. Every playoff
   cell in every other season must also reproduce June exactly. A playoff
   difference in a season with no proven regular-season revision fails.
   Accepted cells are listed as **"playoff part revised (single source)"**.
   "Differs" is measured on the pair's playoff games before the snapshot
   against the all-season `byPhase.PO` in the m/ file.
5. Caps: differing cells at most **20%** of the strict cells, and the summed
   possession shift at most **5%** of the strict cells' June possessions.
   The shift cap was 1% until the size of the NBA's revision was known. It
   exists to catch gross breakage: the one real bug so far, missing
   playoffs, shifted about 14%. The shift is also printed per season, split
   into bubble games added and stat revisions.
6. Every revised cell is listed. The result reads
   `RESULT: PASS (N cells revised by the NBA)`, never a plain `PASS`.

`--exact-only` restores the old bar, where every cell must equal June.

A refresh after this passes writes the NBA's **current** figures to the
site, so those cells will change from what went live in June.

### Accepted: every change from June 3 as of December 2, 2026

Counted with `python build/compare_june_snapshot.py` (June 3 snapshot
`fff07d01` against main after the weekly refreshes of Nov 5 to Nov 30; m/
pair cells, both directions, per season):

| season | changed | of which | gone | new |
|---|---|---|---|---|
| 2018-19 | 14 | 13 same games, numbers differ; 1 game added | 0 | 0 |
| 2019-20 | 389 | 382 games added (bubble); 7 numbers differ | 0 | 28 |
| 2021-22 | 2 | 2 possessions only | 0 | 0 |
| 2023-24 | 6 | 6 games added (Bridges vs Harris, Lowry, Maxey) | 0 | 0 |
| 2024-25 | 2,013 | 2,005 numbers differ; 5 games added, 3 removed | 3 | 4 |
| 2025-26 | 1,599 | 1,526 numbers differ; 71 games added, 2 removed | 2 | 1 |
| 2026-27 | - | new season | - | 625 |

The 2019-20 bubble games and the 2024-25 revisions were pre-approved. The
rest (2025-26: playoff games after June 3 and the NBA's revisions; 2018-19,
2021-22, 2023-24: 22 cells) was accepted by Jorge on December 2, 2026 as
they are: the NBA's current figures, kept on every refresh. The revision
check above (on the verified player, every run) is unchanged.

### What PASS looks like

Know this before running it, so a plausible-but-wrong result cannot pass for
success. On `nikola-jokic` a correct run prints:

```
loaded 1,225,797 matchup rows from cache
  rows by phase (from SEASON_ID): {'RS': 1225797}
  playoffs: ~94-115 game(s) in scope (the verified player's), ...
  playoff rows: ..., aggregated from ~94-115 game(s)
...
  identity               PASS
  metadata               PASS
  ORIENTATION  outer player = ...  (verified: 0 mismatches, 18 read the other way)
  PLAYOFFS     ~94-115 game(s); completed-season cells carrying playoff data N, matching N
  STRICT  pairs 40, season-cells 528, mismatches 0   PASS
  DRIFT   ... pair-direction(s) differ on 2025-26  (expected, not a failure)
 RESULT: PASS
```

| line | expected | why |
|---|---|---|
| regular-season rows | **1,225,797** | your own count from the last run; the cache is reused |
| playoff games | **94**, plus Denver's 2025-26 games | Denver 2018-19 → 2024-25: 14 + 19 + 10 + 5 + 20 + 12 + 14 |
| `ORIENTATION` | **0** mismatches, and **18** the other way | read backwards, every one of the 18 Jokić pairs with playoff data breaks |
| `PLAYOFFS … matching` | equal to the cells count | every completed-season cell carrying playoff data reproduces exactly |
| `pairs` / `season-cells` | **40** / **528** | unchanged from before |
| `mismatches` | **0** | anything above 0 fails |
| `DRIFT` | small, possibly **0** | see below — never fails either way |

**If it fails:** `mismatches 18` means playoffs are still missing entirely.
`NEITHER reading reproduces the committed data` means the per-game numbers
disagree with the committed ones whichever way they are read — send the output.
A failure where the output says the differing cells differ **only in poss, by
0.1 or less, with every count matching** is per-game rounding, not wrong data;
the probe's `partialPossessions decimals seen` line says whether that is
possible.

`metadata` covers `pos` too: `G`/`G-F` → `G`, `F`/`F-C`/`F-G` → `F`,
`C`/`C-F` → `C`, and the literal string `None` → `''` — the committed data's
own vocabulary (`G`, `F`, `C`, `''`).

### Requests and runtime

At the default 3-second spacing, a request costs roughly 3.5–4.5 s in total.

| run | requests | time |
|---|---|---|
| **verify**, first run on your existing cache | 9 game lists + 3 probe + ~94–115 games; **0** regular season | ~8 min |
| **verify**, again | 1 (the latest season's game list) | seconds, plus local processing |
| **refresh**, first run — the backfill | seeded from the verify cache, then ~650–750 games | **~40–60 min**, resumable |
| **refresh**, afterwards | 1 game list + games new since last time — 0 in the offseason | a minute or two, plus several minutes of local processing |

Playoffs run 60–105 games a season by format and have been about 80–90 in
practice, so all nine seasons come to roughly 720–810 games; the verify has
already fetched Jokić's ~100 of them and `refresh` copies those, and the
regular-season cache, across from the verify cache instead of downloading them
again. The exact counts print as it runs.

**Season rollover:** handled, see "Seasons come from the date" and
"Incremental" above. The live check accepts a p/ page whose `ytdLabel` is
the previous season while the fetch labels the new one (the first run after
October 1, before anything has been rewritten).

### What the strict gate compares, and why not everything

`data/` was first generated on **2026-06-03** (each refresh now moves
`meta.json`'s `generated_at` and `ytd_label` to the run that wrote it; the
seasons before `ytd_label` are the strict set). The 2025-26 regular season had ended
in April, but its playoffs were still being played. So:

- **2017-18 … 2024-25** were finished and are frozen. These are compared
  strictly, per season, and any difference is a failure.
- **2025-26** can legitimately differ wherever playoff games were played after
  the build, so it is reported as **drift**, never as a failure. Only pairs
  that met in those late playoff games can drift, so expect a small number —
  possibly zero. If it does come back zero, 2025-26 could later be promoted
  into the strict set; it is not here.

The strict comparison runs on `m/` pair files, because they are the only
committed files with a per-season breakdown. A `p/` page stores only career,
`byPhase` and `byWindow` totals, every one of which mixes the in-progress
season in. Identity and metadata on the `p/` page are still compared strictly,
since neither drifts.

The **opponent-list counts are informational, not a gate**. Membership is
`poss >= 10` measured over all seasons. With playoffs now included they should
match or come very close; late 2025-26 playoff games can still move a player
across the threshold.

## generate_matchup_pages.py

Stage 2: `data/` → the HTML in `m/` and `p/`. The original generator was lost;
this is a reconstruction from its output. Each page is its template with
exactly two lines replaced — the placeholder `<title>` and
`<meta name="description">` — by a per-page head block. Everything else,
CSS and JavaScript included, comes from the template verbatim.

One quirk is reproduced on purpose: the templates carry their own
`<meta property="og:type">` and the injected block emits one too, so every
page has the tag twice. That is what the committed pages contain, and
byte-identical beats tidier.

`index.html` is hand-maintained and is **not** regenerated.

```
python build/generate_matchup_pages.py            # write in place
python build/generate_matchup_pages.py --out /tmp/x   # write elsewhere, for diffing
```

## fix_matchup_paths.py

Rewrites relative internal paths in the generated pages under `m/` and `p/`
(templates included) so the site works on both hosts:

- GitHub Pages: `https://jsierrahoopshype.github.io/nba-matchups/`
- hoopsmatic.com: `https://hoopsmatic.com/matchups/` (Cloudflare Worker proxy
  that injects `<base href="/matchups/">` into every page)

Under the injected `<base>`, paths like `../data/m/x.json` resolve to the site
root (`https://hoopsmatic.com/data/m/x.json`) and 404, which makes every
matchup page show "No head-to-head data for this matchup."

The script inserts at the top of each page's inline script:

```js
const ROOT = location.pathname.replace(/\/(m|p)\/[^/]*$/, "/");
```

and builds every internal path from it (`${ROOT}data/...`, `${ROOT}m/...`,
`${ROOT}p/...`). Absolute paths are not affected by `<base>`, so this works on
both hosts. The static back link (`<a class="back">`) becomes `href="#"` in the
HTML and is pointed at `${ROOT}index.html` by that same script on load, since
no relative href can be right on both hosts.

It does not touch `index.html`, `data/`, `sitemap.xml`, `robots.txt`, the
canonical/og meta tags, or the headshot, flagcdn and fonts URLs.

### When to run it

Run it after every regeneration of `m/` and/or `p/` (any time the generator
rewrites pages from `m/template.html` or `p/template.html`), before committing:

```
python build/fix_matchup_paths.py
```

It is idempotent: files that already contain the `ROOT` marker are skipped, so
re-running it on an already-fixed tree is a no-op. Use `--dry-run` to see how
many files would change without writing anything.

## apply_ui_tweaks.py

Two UI tweaks for the generated pages under `m/` and `p/` (templates included),
plus `index.html`:

1. Removes the `<div class="foot">HoopsMatic</div>` credit block. The `.foot`
   CSS rule is left in place.
2. Adds a compact heat-color legend (gradient swatch with `worse`/`better`
   labels, plus one line of text) directly below the last color-coded stat
   table, and the small `.heat-legend` CSS rule it needs. On `m/` and `p/` that
   is exactly where the footer used to be.

The legend wording differs per directory because the pages color different
things:

- `m/` — summary cards use `absHeatStyle()` (fixed league-wide ranges: FG%
  35-55%, 3P% 20-45%, eFG% 40-62%, PTS/100 0-130, AST/100 0-12, TOV/100 0-15);
  season rows use `heatStyle()`, relative to the other seasons in that table,
  falling back to the fixed ranges when a table has only one season.
- `p/` — the summary card uses the local `ah()` helper with those same fixed
  ranges, flipped in the "as defender" view; opponent rows use `heatStyle()`,
  relative to the other opponents shown, with `goodHigh` flipped in the
  defender view.
- `index.html` — the featured-player mini table colors only FG%, 3P% and
  PTS/100, with its own pair of functions: relative to the other opponents
  listed, falling back to fixed ranges only when the range is degenerate. No
  TOV column and no direction flip, so it gets its own wording.

On `index.html` the legend is injected into the JS template literal that builds
the mini table (right after `</table>` in `renderFeatured`), not into the static
HTML, so it exists only when the table does — `#featuredBlock` is filled by JS
and stays empty if the fetch fails. The "Most frequent matchups" section is
left alone on purpose: nothing in it is color-coded.

It does not touch the `ROOT` line or any `${ROOT}` path from
`fix_matchup_paths.py`, the JSON-LD blocks, `data/`, `sitemap.xml` or
`robots.txt`.

### When to run it

After every regeneration of `m/` and/or `p/`, alongside `fix_matchup_paths.py`:

```
python build/apply_ui_tweaks.py
```

It is idempotent: each edit is guarded on its own (the `data-legend="heat"`
marker for the legend, the presence of the footer block for the footer), so
re-running on an already-patched tree is a no-op. Use `--dry-run` to count
what would change without writing anything.

## fix_canonical_urls.py

Points every self-referencing URL at the public host. The generator writes
them against GitHub Pages:

```
https://jsierrahoopshype.github.io/nba-matchups/
```

but the section is served at `https://hoopsmatic.com/matchups/`, so search
engines were being told to index the GitHub copy. The script rewrites that
prefix in:

- `<link rel="canonical" href="...">`
- `<meta property="og:url" content="...">`
- `<meta name="twitter:url" content="...">` (none today; covered in case the
  generator starts emitting it)
- JSON-LD `"url"` and `"@id"` values
- `<loc>` entries in `sitemap.xml`
- the `Sitemap:` line in `robots.txt`

across `m/*.html`, `p/*.html`, `index.html`, `sitemap.xml` and `robots.txt`.
The two templates carry no absolute URLs, so they are untouched.

The headshot assets under
`https://jsierrahoopshype.github.io/nba-headshots/...` are a different repo
path and stay on GitHub Pages. Every pattern is anchored on the
`/nba-matchups/` prefix, so they are never matched, and the script counts them
before and after and fails if the total moved.

The rewrite is attribute-scoped rather than a blind prefix swap, so a future
link that genuinely wants to point at the GitHub copy would not be caught by
accident. After rewriting, the script re-checks each file and reports any
remaining occurrence of the old prefix that its patterns did not cover — which
is how the stale `index.html` canonical was caught after the first manual pass
fixed `m/`, `p/`, `sitemap.xml` and `robots.txt` but missed the homepage.

### When to run it

After every regeneration of `m/`, `p/`, `sitemap.xml` or `robots.txt`:

```
python build/fix_canonical_urls.py
```

It is idempotent: once a URL is on the new prefix there is nothing left to
match, so re-running is a no-op. Use `--dry-run` for the counts without
writing. It does not touch the `ROOT` / `${ROOT}` logic from
`fix_matchup_paths.py`, the heat legends from `apply_ui_tweaks.py`, the
sitemap's `<lastmod>` dates, or `data/`.

## build_derived.py (December 2026 redesign)

Writes the two files the redesigned pages read on top of `data/m/` and `data/p/`:

- `data/x/base.json`: for every player, his total tracked possessions and points as the
  scorer in each span (all seasons, regular season, playoffs, this season, last 3, last 5),
  plus the share of his possessions that the listed opponents cover. The pages subtract one
  pair from these totals to get **his usual scoring rate**: the scorer's points per 100
  matchup possessions against every other defender over the same span, from the same data.
- `data/x/home.json`: the homepage lists (matchups to know, the player finding, the most
  frequent assignments this season, the biggest drops and jumps, the "Most frequent
  matchups" ranking per season). Every entry carries the exact pair, direction and span.

`python build/build_derived.py --check` builds both in memory and says whether the committed
files are current. Runs in about 15 seconds.

### What the data can and cannot say (verified December 8, 2026)

- Coverage: 2017-18 on, regular season and playoffs. A pair is listed when one player was the
  primary defender on the other for **10 or more** matchup possessions; smaller pairs are not
  in the source.
- There are **no game-level rows**. The finest grain is a season total per pair, with regular
  season and playoffs combined inside each season (the all-seasons totals are also split by
  phase). So the pages show a season breakdown, and say so, instead of a game log.
- The source does not say which team each player was on in a matchup.
- Matchup possessions are fractional: defenders switch during a possession, so each is
  credited with the share of it he spent on the scorer.
- Checked over all 2,642 published directions: last 1/3/5 seasons equal the sums of the
  latest season rows, regular season + playoffs equal the career line, and every pair page's
  career line equals the matching row on both player pages. One direction on a pair page is
  under the 10-possession listing floor (Donovan Mitchell guarded by Victor Wembanyama).
- Regular-season and playoff baselines are summed over listed opponents only (the source has
  no per-phase career total); listed opponents cover a median 86% of a player's possessions.
  All-season and season-window baselines are exact (career totals minus the pair).

### Sample threshold

A scoring rate over n matchup possessions swings by about **100 / sqrt(n)** points per 100
from chance alone (measured on the data: the gap's variance times n stays near 10,000 up to
about 300 possessions). So:

- Under **100 matchup possessions** (about +/-10 points per 100 of noise) the page shows
  "Limited sample" and no gap, and the pair stays out of the drop/jump rankings there.
- The homepage's drops and jumps for this season use the highest minimum of 100, 75 and 50
  possessions that leaves at least 100 pairs with 2 or more games together, and the note under
  them states it. When not even 50 does (early in a season), they use the last three seasons
  at 100. Each player appears at most once per list, as scorer or defender, and so do the
  players of "Matchups to know" and of the quick picks. Tests: `python build/test_derived.py`.
- At 100 or more, the gap is colored by how large it is against that noise: within one noise
  unit it is grey ("within what chance alone produces"), one to two is a moderate tint, two or
  more a strong one. Blue = the scorer scored less (good for the defense), orange = more.
- Rankings (biggest drops / jumps) sort by a shrunk gap, gap x n / (n + 600), so a 400-
  possession swing outranks a slightly bigger 110-possession one.
- The pages never name a winner; they report counts first, then the rate with its
  denominator.

## prerender_matchup_tables.py

Bakes the view each page opens on into its HTML, so the content is in the source instead of
appearing only after the script runs. Since the December 2026 redesign there is one renderer,
`assets/mu.js` (with `assets/mu.css`), shared by the homepage, the pair pages and the player
pages; this step runs that same file in Node through `build/bake.mjs`, so the baked markup is
what the browser draws. There is no second implementation to keep in step.

| page | containers baked |
|---|---|
| `m/` | `#hdrMeasure`, `#picker`, `#content` (lead direction, all seasons, all games) |
| `p/` | `#title`, `#subtitle`, `#picker`, `#oppContainer` (offense, full table, the page's minimum, sorted by possessions) |
| `index.html` | `#homeMain`, `#chips`, **only in the GitHub Action** (`GITHUB_ACTIONS=true`) or with `--index` |

Each container ends with a `<!--/id-->` comment and carries `data-prerendered="1"`. On load
the script leaves a baked default view alone and draws any other state (a season, a phase,
the swapped direction, a browse mode) from the JSON.

The homepage is baked only by the Action because the PC refresh commits `data m p
sitemap.xml build\sitemap-hashes.json` and refuses to start on a dirty tree: it must never
change `index.html`.

**Without Node** (the owner's PC may not have it) the step passes. Pages whose data file did
not change since the last commit get their committed baked blocks back, byte for byte, so the
refresh commit does not touch them; pages with new data stay unbaked (the script draws them)
until the Action bakes them minutes after the push.

`update_sitemap_lastmod.py` empties the baked blocks and drops the renderer's `?v=` before
hashing (see `BAKED` there): a page's `<lastmod>` moves when its own data file or its markup
changes, not when the shared renderer gets a new version, and a baked and an unbaked copy of
the same page hash the same.

`node build/bake.mjs --shells` regenerates `m/template.html`, `p/template.html` and the body of
`index.html` from `bake.mjs` (the homepage head is kept as is). The shells keep every anchor
the other steps look for (the `ROOT` line, the legend block and CSS, `setTitle`, the
`minPoss` line and pills, the `matchup-hdr` line, `#updatedLine`).

```
python build/prerender_matchup_tables.py [--dry-run] [--only SLUG ...] [--index]
```

Idempotent: a page whose baked content is current is left byte for byte.

## add_related_matchups.py

Adds a pre-rendered **"More matchups"** block to the bottom of every `m/` and
`p/` page, so visitors keep clicking through. The links are plain static
`<a href>` (crawlable), inside

```
<section class="related-matchups" data-prerendered="related"> ... </section>
```

placed in `.container`, directly after the heat legend. Its CSS is a `<style>`
inside the section, using the page's own variables and fonts (`--surface`,
`--border`, `--accent`, DM Sans, JetBrains Mono). Nothing outside the section
changes: stripping it from any page gives back the page byte for byte. The
grid is 2 columns on desktop and 1 below 760px, and every card is a full-width
link at least 44px tall. No third-party scripts, fonts or tracking.

### What it links to

Only `m/` pages that exist; never the page itself; never the same page twice.

| page | links |
|---|---|
| `m/A-vs-B` | Up to 4 of A's other matchups and up to 4 of B's, each ranked by the pair's total possessions (both directions, career, from `data/m/*.json`). If that is fewer than 4 matchup links, topped up to 4 (below, using both A's and B's most frequent opponents and skipping pairs that involve A or B). Then A's and B's `p/` pages. |
| `p/X` | Up to 8 of X's matchups, ranked the same way, skipping any already linked higher on the page (the opponent table baked by step 4). If fewer than 8 remain, topped up to 8. |

**Top-up**, in order, always skipping anything already on the page:

1. The other matchups of the player's **3 most frequent opponents**. "Most
   frequent" means the most possessions against the player, both directions,
   career, from `data/p/<player>.json`. Their matchups are pooled and ranked
   by possessions, and any pair that involves the player is skipped.
2. Then `data/pairs_top.json`, in its order.

Ties are broken by name (the other player's, or the card's label), then by
page slug, so rebuilds don't reshuffle the links. With the current data every
`m/` page has at least 4 matchup links, and every `p/` page has 8. Cards read "Player X vs Player Y" (in the page's own
order) plus the pair's possessions.

### Link paths

The hrefs are baked for the canonical host, `/matchups/m/<slug>.html`. That is
the same form as the opponent links step 4 bakes, and it resolves the same with
or without the Worker's `<base href="/matchups/">`. On any other host (GitHub
Pages serves the site under `/nba-matchups/`), a small script inside the section
points the links at the page's own root, using the same formula as the page's
`ROOT`. On hoopsmatic.com it does nothing. The page's `ROOT` logic is not
touched. `--root` bakes a different prefix.

### When to run it

As step 5, after every regeneration of `m/` and/or `p/`, and after
`prerender_matchup_tables.py`:

```
python build/add_related_matchups.py
```

Idempotent: an existing section is replaced, never duplicated, so a second run
changes 0 files. `--dry-run` counts without writing; `--check` exits 1 if any
page would change; `--only` limits it to named pages. `m/template.html` and
`p/template.html` are skipped. It prints pages updated, average links per page
and pages with fewer than 4 links.

**Re-run it after regenerating data.** The possession counts and rankings are a
snapshot of `data/`.

Page weight: about 3.2 KB per page (1.7–3.6 KB); roughly 0.6 KB gzipped. `m/`
goes from 40.2 MB to 44.5 MB and `p/` from 76.6 MB to 80.3 MB.

## prerender_page_titles.py

Each page's JS sets a per-page title once its data loads:

```
m/  `${playerA.name} vs ${playerB.name} — NBA Head-to-Head Stats | HoopsMatic`
p/  `${name} — NBA Matchup Stats | HoopsMatic`
```

but the static `<title>`, `og:title` and `twitter:title` said something else
(`… Stats Since 2017-18 | HoopsMatic`, and on `p/` pages
`Name (Position, Country) — …`). So a crawler that skips the JS, and every
social preview, saw a different title from the visitor's tab. This script
writes the JS's exact string into all three.

It reads the `document.title` template from each page's own `<script>`, and
fills it from the same data file the page fetches, so the two can't drift
apart. A page with no `document.title`, or with a placeholder it doesn't
recognise, is an error, not a guess. The H1, tables, legend, "More matchups",
meta descriptions, canonicals and scripts are untouched, and `index.html` is
left alone. All 2,545 titles are distinct.

Idempotent: a second run changes 0 files. `--dry-run`, `--check`, `--only`.

## update_headshot_list.py and self_host_assets.py: nothing loads from third parties

A visitor's browser loads only from hoopsmatic.com (plus the Cloudflare
beacon). The hoopsmatic.com Worker serves fonts at `/fonts/css2?...`, flags at
`/img/flagcdn/<size>/<code>.png` and the nba-headshots repo at
`/img/nba-headshots/...` (same file names), and `self_host_assets.py` points
every page at those.

The pages used to ask `api.github.com` for the whole nba-headshots file tree
on each visit to learn which players have a photo (and the exact file name,
e.g. Jokić is `203999-nikola-joki.webp`). `update_headshot_list.py` does that
once at build time from a blob-less `git clone --depth 1` (file names only)
and commits the answer as `data/headshots/face-fill.json` (index) and
`data/headshots/face-fill-320.json` (`m/` pages), `{"playerId": "file"}`.
The pages fetch that file from their own site instead. A player missing from
the list shows initials, as before; if the list itself fails to load, the page
falls back to `<id>-<slug>.webp`, as before.

The list refreshes on every Action run and every weekly refresh, so a new
photo in nba-headshots shows up after the next push to `main`.
`python build/update_headshot_list.py --from-dir <checkout>` reads a local
nba-headshots checkout instead of cloning.

## update_sitemap_lastmod.py

Gives every `sitemap.xml` URL an accurate `<lastmod>`: the date its content
last changed, never the date of the last build.

For each `<loc>` it hashes what a visitor to that URL gets:

| URL | hashed |
|---|---|
| `/matchups/` | `index.html` + the data it loads on start (`player_index`, `hero_matchups`, `pairs_recent`) |
| `/matchups/m/<slug>.html` | the page + `data/m/<slug>.json` |
| `/matchups/p/<slug>.html` | the page + `data/p/<slug>.json` |

The JSON counts because the page's JS renders every view other than the
baked default from it. Each hash is compared with the one stored for that URL
in **`build/sitemap-hashes.json`** (committed):

- **Same hash:** the stored date is kept.
- **New or changed hash:** the date becomes today (UTC), and the new hash is
  stored.

So a build with no content change leaves every `<lastmod>` exactly as it was.
The first run, with an empty store, dated every URL 2026-09-29: every page
changed with #14 and with the title fix.

**Volatile content:** none. The pages and their data change only when the
content does, with no build timestamps or random ids. `data/meta.json`, which
carries the fetch time, is deliberately left out of every hash. If something
volatile is ever added to the pages, strip it via `VOLATILE` in the script.

Only `<lastmod>` is written; `<loc>`, `<changefreq>` and `<priority>` are
untouched. Every `<loc>` must be on `https://hoopsmatic.com/matchups/` and map
to a file in the repo, or the run fails.

It runs **last** (step 7), in the Action and in `refresh-matchup-data.bat`.
The Action commits `build/sitemap-hashes.json` along with the pages and the
sitemap. Without the store, the next run would see every URL as new.

```
python build/update_sitemap_lastmod.py [--dry-run] [--check] [--today YYYY-MM-DD]
```
