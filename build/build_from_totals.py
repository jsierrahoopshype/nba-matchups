#!/usr/bin/env python3
"""The daily build: data/totals/ (stored totals per pair) -> data/p, data/m and the shared files.

    python build/build_from_totals.py --export ../streaks/exports/matchups [--catch-up] [--dry-run]

1. Checks the new export from Ball Don't Lie (repo nba-stat-streaks, exports/matchups/). A
   missing, broken, shorter or older one is refused and the last good copy in data/totals/bdl/
   stays in use.
2. Puts the season in progress together, every finished game exactly once:
     games up to the cutoff   the frozen NBA.com base, until Ball Don't Lie has caught up
                              with NBA.com's December 2026 rewrite, then Ball Don't Lie
     games after it           Ball Don't Lie
     a game it lacks          NBA.com, that game only, when the PC has supplied it
3. Adds the finished seasons from their stored totals and rebuilds the data files with the same
   functions as the PC's refresh (fetch_matchup_data.py), so every rule and formula is shared.
4. Writes data/sources.json: the source of every season and of every game of this season.

Nothing is written when the result would have fewer games, or an older last game, than what is
published. --catch-up also compares the base with Ball Don't Lie's numbers for the same games
and changes over when they agree (CATCH_UP_PCT).

Off until data/totals/live.json says {"live": true}. Exit: 0 fine, 1 failed (nothing written),
4 not live yet.
"""

import argparse
import datetime
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_matchup_data as f   # noqa: E402
import totals as t               # noqa: E402

REPO = t.REPO
SOURCES = REPO / "data" / "sources.json"
BDL, NBA = "Ball Don't Lie", "NBA.com"
PARTS = ("until", "after", "po")
CATCH_UP_PCT = 99.0
WAIT_DAYS = 3


class Refused(Exception):
    """The new export cannot be used; the reason is fit for a log."""


# ---------------------------------------------------------------- the export
def load_export(folder: Path) -> dict:
    """{"manifest", "until", "after", "po", "players"} or Refused."""
    m = t.load_json(folder / "manifest.json")
    if not isinstance(m, dict) or not m.get("games") or not m.get("files"):
        raise Refused("no readable manifest")
    out = {"manifest": m, "text": {}}
    for name, meta in m["files"].items():
        if name not in ("until.csv", "after.csv", "po.csv", "players.json"):
            raise Refused("unexpected file name in the manifest")
        try:
            raw = (folder / name).read_bytes()
        except OSError:
            raise Refused("%s is missing" % name) from None
        if hashlib.sha256(raw).hexdigest() != meta.get("sha256"):
            raise Refused("%s does not match its checksum" % name)
        out["text"][name] = raw.decode("utf-8")
    try:
        for part in PARTS:
            out[part] = t.parse(out["text"][part + ".csv"])
        out["players"] = json.loads(out["text"]["players.json"])
    except (KeyError, ValueError) as exc:
        raise Refused("cannot be read (%s)" % exc) from None
    ids = [g["id"] for g in m["games"]]
    if len(ids) != len(set(ids)) or len(ids) != m.get("games_counted"):
        raise Refused("its game list does not add up")
    for part in PARTS:
        # one row per pair and game went in, so the pairs' game counts must give them back
        rows = sum(g["rows"] for g in m["games"] if g["part"] == part)
        if sum(c["games"] for c in out[part].values()) != rows:
            raise Refused("%s.csv does not add up to its games" % part)
        for pair, c in out[part].items():
            if min(c.values()) < 0 or c["fgm"] > c["fga"] or c["fg3m"] > c["fg3a"] or c["ftm"] > c["fta"]:
                raise Refused("impossible numbers in %s.csv" % part)
            if pair[0] not in out["players"] or pair[1] not in out["players"]:
                raise Refused("a player in %s.csv has no name" % part)
    return out


def check_not_shorter(new: dict, old) -> None:
    """Same season: every game the last good export had must still be there."""
    if not old:
        return
    a, b = old["manifest"], new["manifest"]
    if b["season"] < a["season"]:
        raise Refused("it is for %s, an earlier season" % b["season"])
    if b["season"] == a["season"]:
        # A game now known not to count (a play-in game, a Cup final) may leave.
        lost = {g["id"] for g in a["games"]} - {g["id"] for g in b["games"] + b["left_out"]}
        if lost:
            raise Refused("%d game(s) of the last good export are gone" % len(lost))
        if b["cutoff"] != a["cutoff"]:
            raise Refused("its cutoff moved")


# ---------------------------------------------------------------- the season in progress
def game_key(g) -> tuple:
    return (g["date"], g.get("nba_id") or g["id"])


def load_fills(season: str) -> dict:
    """{NBA game id: file} for this season's single games from the PC."""
    out, code = {}, season[2:4]
    for path in sorted((t.TOTALS / "nba-games").glob("*.json")):
        g = t.load_json(path)
        if g and g["game_id"][3:5] == code:
            if g["columns"] != list(t.HEADER) or not g["rows"]:
                raise SystemExit("%s is not readable" % path.name)
            out[g["game_id"]] = g
    return out


def compose(export: dict, base, base_source: str, fills: dict) -> dict:
    """Every finished game once. Returns {"RS", "PO", "games", "waiting", "names"}."""
    m = export["manifest"]
    games, waiting, rs, po, names = [], [], [], [export["po"]], {}
    use_base = base is not None and base_source == NBA
    if use_base:
        rs.append(base["cells"])
        have = {g["nba_id"]: g for g in m["games"] + m["waiting"] + m["left_out"] if g.get("nba_id")}
        games += [{"nba_id": gid, "date": d, "game": (have.get(gid) or {}).get("game", ""), "phase": "RS", "source": NBA}
                  for gid, d in base["info"]["games"].items()]
    else:
        rs.append(export["until"])
    rs.append(export["after"])
    in_base = {g["nba_id"] for g in games}
    for g in m["games"]:
        if g["part"] == "until" and use_base:
            if g["nba_id"] not in in_base:
                raise SystemExit("%s %s is up to the cutoff but not in the frozen base" % (g["date"], g["game"]))
            continue
        if g["nba_id"] in in_base:
            raise SystemExit("%s %s would count twice" % (g["date"], g["game"]))
        games.append({"nba_id": g["nba_id"], "bdl_id": g["id"], "date": g["date"], "game": g["game"], "phase": g["phase"],
                      "source": BDL})
    for g in m["waiting"]:
        if g["nba_id"] in in_base:
            continue
        fill = fills.get(g["nba_id"])
        if fill and fill["date"] == g["date"] and fill["phase"] == g["phase"]:
            cells = {(str(r[0]), str(r[1])): dict(zip(t.KEYS, r[2:])) for r in fill["rows"]}
            (po if g["phase"] == "PO" else rs).append(cells)
            names.update(fill["names"])
            games.append({"nba_id": g["nba_id"], "bdl_id": g["id"], "date": g["date"], "game": g["game"], "phase": g["phase"],
                          "source": NBA + " (this game only)"})
        else:
            waiting.append({k: g[k] for k in ("nba_id", "date", "game", "phase", "why")})
    # Ball Don't Lie down for days: games it does not list at all, from the PC. Not on a date
    # where it has a game without an NBA.com id, which could be the same one.
    listed = m["games"] + m["waiting"] + m["left_out"]
    known = {g["nba_id"] for g in listed} | in_base
    unclear = {g["date"] for g in listed if not g["nba_id"]}
    extra = 0
    for gid, fill in fills.items():
        if gid not in known and fill["date"] not in unclear:
            cells = {(str(r[0]), str(r[1])): dict(zip(t.KEYS, r[2:])) for r in fill["rows"]}
            (po if fill["phase"] == "PO" else rs).append(cells)
            names.update(fill["names"])
            games.append({"nba_id": gid, "date": fill["date"], "game": fill.get("game", ""), "phase": fill["phase"],
                          "source": NBA + " (this game only)"})
            extra += 1
    ids = [g.get("nba_id") or g["bdl_id"] for g in games]
    if len(ids) != len(set(ids)):
        raise SystemExit("a game would count twice")
    finished = len(m["games"]) + len(m["waiting"]) + extra
    if len(games) + len(waiting) != finished:
        raise SystemExit("%d games counted + %d waiting, but %d finished" % (len(games), len(waiting), finished))
    games.sort(key=game_key)
    return {"RS": t.add(*rs), "PO": t.add(*po), "games": games, "waiting": waiting, "names": names}


def catch_up(export: dict, base) -> dict:
    """Has Ball Don't Lie taken in NBA.com's rewrite of the games up to the cutoff?"""
    cmp = t.compare(base["cells"], export["until"], tol=0.2)
    have = {g["nba_id"] for g in export["manifest"]["games"] if g["part"] == "until"}
    missing = sorted(set(base["info"]["games"]) - have)
    extra = sorted(str(x) for x in have - set(base["info"]["games"]))
    ready = cmp["pct"] >= CATCH_UP_PCT and not missing and not extra
    return {"pairs": cmp["pairs"], "identical": cmp["identical"], "pct": cmp["pct"], "missing_games": missing, "ready": ready}


# ---------------------------------------------------------------- building the site's files
def past_seasons(before: str) -> list:
    out = sorted({p.name[:7] for p in t.TOTALS.glob("20??-??-RS.csv.gz")} - {before})
    out = [s for s in out if s < before]
    if not out or out[0] != "2017-18" or [f.season_label(int(out[0][:4]) + i) for i in range(len(out))] != out \
            or f.season_label(int(out[-1][:4]) + 1) != before:
        raise SystemExit("stored seasons have a gap: %s, then %s" % (", ".join(out) or "none", before))
    return out


def build_pairs(current: dict, season: str) -> tuple:
    """({(off, def): {(season, phase): cell}}, seasons): regular seasons first, then playoffs, the
    order the PC's refresh adds them up in."""
    past, pairs = past_seasons(season), {}
    for phase in ("RS", "PO"):
        for s in past + [season]:
            path = t.TOTALS / ("%s-%s.csv.gz" % (s, phase))
            cells = current[phase] if s == season else t.read(path)
            for pair, c in cells.items():
                pairs.setdefault(pair, {})[(s, phase)] = c
    return pairs, past + [season]


def build_players(pairs: dict, export_players: dict, extra_names: dict) -> dict:
    """{id: {"name", "country", "iso", "pos"}}. What the PC stored from NBA.com comes first."""
    stored = t.load_json(t.TOTALS / "players.json") or {}
    out = {}
    for pid in {x for pair in pairs for x in pair}:
        if pid in stored:
            name, country, iso, pos = stored[pid]
        else:
            name, country, pos = export_players.get(pid) or [extra_names.get(pid, ""), "", ""]
            iso, pos = f.COUNTRY_ISO.get(country, ""), f.normalise_pos(pos)
        if not name:
            raise SystemExit("player %s has no name" % pid)
        out[pid] = {"name": name, "country": country, "iso": iso, "pos": pos}
    return out


def write_site(pairs: dict, players: dict, seasons: list, latest: str, n_games: int, waiting=()) -> dict:
    """data/p, data/m, player_index.json, sitemap.xml, meta.json. latest and n_games are of the games
    in the numbers; finished games still waiting are listed apart, for the line on the homepage."""
    f.pin_existing_names(players, REPO / "data" / "p")
    by_off, by_def = {}, {}
    for (o, d), cells in pairs.items():
        by_off.setdefault(o, {})[d] = cells
        by_def.setdefault(d, {})[o] = cells
    done = {"p": 0, "m": 0}

    def ordered(got: dict, before: list) -> list:
        """Opponents in the order the page already lists them, then by id: two opponents with
        the same possessions never swap places from one build to the next."""
        rank = {r["id"]: i for i, r in enumerate(before)}
        return sorted(got, key=lambda i: (rank.get(i, len(rank)), int(i)))

    for path in sorted((REPO / "data" / "p").glob("*.json")):
        old = path.read_text(encoding="utf-8")
        page = json.loads(old)
        pid = str(page["playerId"])
        if pid not in players:
            continue
        sub = {(pid, o): by_off[pid][o] for o in ordered(by_off.get(pid, {}), page["asOff"])}
        sub.update({(o, pid): by_def[pid][o] for o in ordered(by_def.get(pid, {}), page["asDef"])})
        new = json.dumps(f.player_payload(pid, sub, players, seasons), ensure_ascii=False)
        if new != old:
            path.write_text(new, encoding="utf-8", newline="\n")
            done["p"] += 1
    done["new"] = f.add_new_player_pages(players, dict(sorted(pairs.items())), seasons, REPO / "data" / "p", False)
    for path in sorted((REPO / "data" / "m").glob("*.json")):
        old = path.read_text(encoding="utf-8")
        page = json.loads(old)
        a, b = str(page["playerA"]["id"]), str(page["playerB"]["id"])
        if a not in players or b not in players:
            continue
        sub = {k: pairs[k] for k in ((a, b), (b, a)) if k in pairs}
        new = json.dumps(f.pair_payload(a, b, sub, players, seasons), ensure_ascii=False)
        if new != old:
            path.write_text(new, encoding="utf-8", newline="\n")
            done["m"] += 1
    n_index = f.update_player_index(players, pairs, seasons, REPO / "data" / "p")
    f.sync_sitemap()
    meta_path = REPO / "data" / "meta.json"
    before = t.load_json(meta_path) or {}
    f.update_meta(seasons, n_index, len(list((REPO / "data" / "p").glob("*.json"))), latest, n_games)
    after = t.load_json(meta_path)
    if waiting:
        after["waiting"] = [{"date": g["date"], "game": g["game"]} for g in waiting]
        meta_path.write_text(json.dumps(after, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
    changed = done["p"] or done["m"] or done["new"] or {k: v for k, v in before.items() if k != "generated_at"} != \
        {k: v for k, v in after.items() if k != "generated_at"}
    if not changed:                       # nothing new: not even the build time moves
        after["generated_at"] = before.get("generated_at")
        meta_path.write_text(json.dumps(after, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
    return done


# ---------------------------------------------------------------- one run
def made_from(folder: Path) -> str:
    """One fingerprint of everything a build depends on: this export, the stored totals, the code,
    and data/meta.json, which changes whenever anybody else (the PC) publishes data."""
    here = Path(__file__).resolve().parent
    files = [("export/" + p.name, p) for p in folder.iterdir()] + \
        [("totals/" + p.relative_to(t.TOTALS).as_posix(), p) for p in t.TOTALS.rglob("*")
         if p.relative_to(t.TOTALS).parts[0] not in ("bdl", "wanted.json")] + \
        [("code/" + n, here / n) for n in ("build_from_totals.py", "totals.py", "fetch_matchup_data.py")] + \
        [("meta.json", REPO / "data" / "meta.json")]
    h = hashlib.sha256()
    for name, p in sorted(files):
        if p.is_file():
            h.update(("%s %s\n" % (name, hashlib.sha256(p.read_bytes()).hexdigest())).encode())
    return h.hexdigest()


def wanted_games(waiting: list, today: str) -> dict:
    """The waiting games that the PC should bring from NBA.com by now."""
    late = (datetime.date.fromisoformat(today) - datetime.timedelta(days=WAIT_DAYS)).isoformat()
    return dict(sorted((g["nba_id"], g["date"]) for g in waiting if g["nba_id"] and g["date"] <= late))


def freeze_finished_season(old: dict, sources: dict) -> None:
    """A new season has started: last season's final totals become a stored season."""
    s = old["manifest"]["season"]
    path = t.TOTALS / ("%s-RS.csv.gz" % s)
    if path.exists():
        return
    cur = compose(old, load_base(s), (sources.get("base") or {}).get("source", NBA), load_fills(s))
    if cur["waiting"]:
        raise SystemExit("%s still lacks %d game(s); fill them before %s starts"
                         % (s, len(cur["waiting"]), "the next season"))
    t.write_text(path, t.dump(cur["RS"]))
    t.write_text(t.TOTALS / ("%s-PO.csv.gz" % s), t.dump(cur["PO"]))
    tally = {}
    for g in cur["games"]:
        tally[g["source"]] = tally.get(g["source"], 0) + 1
    sources["seasons"][s] = {"source": BDL, "games_by_source": dict(sorted(tally.items()))}


def load_base(season: str):
    info = t.load_json(t.TOTALS / ("base-%s.json" % season))
    path = t.TOTALS / ("base-%s.csv.gz" % season)
    if not info or not path.exists():
        return None
    return {"info": info, "cells": t.read(path)}


def say(msg: str) -> None:
    print(msg, flush=True)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write("- " + msg + "\n")


def run(export_dir, check_catch_up: bool, today: str) -> int:
    if not (t.load_json(t.TOTALS / "live.json") or {}).get("live"):
        say("Not live yet (data/totals/live.json).")
        return 4
    stored = t.TOTALS / "bdl"
    old = None
    if (stored / "manifest.json").exists():
        old = load_export(stored)
    sources = t.load_json(SOURCES) or {"seasons": {}}

    folders = sorted(p for p in Path(export_dir).glob("20??-??") if (p / "manifest.json").exists()) if export_dir else []
    if folders and sources.get("made_from") and not check_catch_up and sources["made_from"] == made_from(folders[-1]) \
            and wanted_games(sources["waiting"], today) == (t.load_json(t.TOTALS / "wanted.json") or {}).get("games"):
        say("Nothing new since the last build.")
        return 0

    # 1. the export
    new = None
    try:
        if not folders:
            raise Refused("it is missing")
        new = load_export(folders[-1])
        check_not_shorter(new, old)
    except Refused as why:
        say("New export not used: %s. The last good one stays." % why)
        new = None
    if new is None and old is None:
        say("No usable export at all: nothing written.")
        return 1
    use = new or old
    if new and old and new["manifest"]["season"] > old["manifest"]["season"]:
        freeze_finished_season(old, sources)
        sources.pop("base", None)
    season = use["manifest"]["season"]

    # 2. the season in progress
    base = load_base(season)
    cutoff = use["manifest"]["cutoff"]
    if cutoff and base is None:
        say("The frozen NBA.com base is not here yet: nothing written.")
        return 1
    if base and base["info"]["cutoff"] != cutoff:
        say("The base and the export have different cutoffs: nothing written.")
        return 1
    state = sources.get("base") or ({"source": NBA, "cutoff": cutoff} if base else None)
    if base and check_catch_up and state["source"] == NBA:
        c = catch_up(use, base)
        state["last_check"] = dict({k: c[k] for k in ("pairs", "identical", "pct", "missing_games")}, date=today)
        say("Games up to %s: Ball Don't Lie agrees with NBA.com on %.2f%% of %d pairs; %d game(s) missing there."
            % (cutoff, c["pct"], c["pairs"], len(c["missing_games"])))
        if c["ready"]:
            state["source"], state["switched"] = BDL, today
            say("Ball Don't Lie has caught up: the games up to %s now come from it." % cutoff)
    cur = compose(use, base, state["source"] if state else BDL, load_fills(season))

    # 3. never backwards, against what is published: sources.json lists its games, unless the PC
    # published last (the first build, or after going back to the PC); then only meta.json knows
    # the number and the date. Games now known not to count may leave.
    meta = t.load_json(REPO / "data" / "meta.json") or {}
    if meta.get("ytd_label") != season:
        meta = {}
    latest = max(g["date"] for g in cur["games"])
    n_rs = sum(g["phase"] == "RS" for g in cur["games"])
    was_date, was_rs, was_all = meta.get("latest_game_date") or "", meta.get("games_ytd") or 0, 0
    listed = (sources.get("games") or []) if sources.get("season") == season else []
    if listed:
        out_now = {x for g in use["manifest"]["left_out"] for x in (g.get("nba_id"), g["id"]) if x}
        stay = [g for g in listed if not {g.get("nba_id"), g.get("bdl_id")} & out_now]
        was_all = len(stay)
        if (max(g["date"] for g in listed), sum(g["phase"] == "RS" for g in listed)) == (was_date, was_rs):
            was_date = max((g["date"] for g in stay), default="")
            was_rs = 0             # was_all covers it, and a game may turn out to be a playoff game
    if latest < was_date:
        say("The newest game would go back from %s to %s: nothing written." % (was_date, latest))
        return 1
    if n_rs < was_rs or len(cur["games"]) < was_all:
        say("Games would go down from %d to %d: nothing written." % (max(was_rs, was_all), len(cur["games"])))
        return 1

    # 4. write
    pairs, seasons = build_pairs(cur, season)
    players = build_players(pairs, use["players"], cur["names"])
    done = write_site(pairs, players, seasons, latest, n_rs, cur["waiting"])
    if new:
        stored.mkdir(parents=True, exist_ok=True)
        for name, text in new["text"].items():
            t.write_text(stored / name, text)
        shutil.copyfile(folders[-1] / "manifest.json", stored / "manifest.json")
    for s in seasons[:-1]:
        sources["seasons"].setdefault(s, {"source": NBA})
    tally = {}
    for g in cur["games"]:
        tally[g["source"]] = tally.get(g["source"], 0) + 1
    out = {"about": "Where the numbers on hoopsmatic.com/matchups/ come from. Written by build/build_from_totals.py.",
           "season": season, "through": latest, "finished_games": len(cur["games"]) + len(cur["waiting"]),
           "games_by_source": dict(sorted(tally.items()))}
    if state:
        out["base"] = state
    out.update({"seasons": dict(sorted(sources["seasons"].items())), "waiting": cur["waiting"], "games": cur["games"]})
    # The next run stops at once if all of this is the same.
    stamp = made_from(folders[-1]) if new else sources.get("made_from")
    if stamp:
        out["made_from"] = stamp
    t.write_text(SOURCES, json.dumps(out, ensure_ascii=False, indent=1) + "\n")
    w = t.load_json(t.TOTALS / "wanted.json") or {}
    w["games"] = wanted_games(cur["waiting"], today)
    t.write_json(t.TOTALS / "wanted.json", w)
    say("%s: %d finished games = %s%s; through %s." % (
        season, out["finished_games"], " + ".join("%d %s" % (n, s) for s, n in sorted(tally.items())),
        " + %d waiting" % len(cur["waiting"]) if cur["waiting"] else "", latest))
    say("Data files changed: %d player, %d pair; new player pages: %s" % (done["p"], done["m"], ", ".join(done["new"]) or "none"))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--export", default=None, help="folder with the export (exports/matchups of nba-stat-streaks)")
    ap.add_argument("--catch-up", action="store_true", help="also check whether the base can go over to Ball Don't Lie")
    ap.add_argument("--today", default=datetime.datetime.now(datetime.timezone.utc).date().isoformat())
    a = ap.parse_args()
    return run(a.export, a.catch_up, a.today)


if __name__ == "__main__":
    raise SystemExit(main())
