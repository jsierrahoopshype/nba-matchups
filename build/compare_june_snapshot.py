#!/usr/bin/env python3
"""Count how the published matchup cells differ from the June 3, 2026 snapshot.

Compares every directed per-season cell of the m/ pair files (bySeason, both
directions; counting stats only) at the June 3 snapshot commit with the same
cells at a later commit, read straight from git. Prints, per season: cells
changed (split into games added, games removed, same games with other
numbers), cells that disappeared and cells that are new. Read-only.

    python build/compare_june_snapshot.py            # June 3 vs HEAD
    python build/compare_june_snapshot.py --to <rev> [--list SEASON]

Needs enough history for the June commit (git fetch --depth=400 on a shallow
clone). Player pages are not compared: they store rolling windows (ytd, last
3 seasons...), not per-season cells.
"""

import argparse
import collections
import io
import json
import subprocess
import tarfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
JUNE = "fff07d01"   # v1.9, 2026-06-03 23:46 +02:00: the June 3 snapshot
FIELDS = ["games", "poss", "pts", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "ast", "tov"]


def cells(rev: str):
    raw = subprocess.run(["git", "archive", rev, "data/m"], cwd=REPO, capture_output=True, check=True).stdout
    out, names = {}, {}
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        for m in tar.getmembers():
            if not m.name.endswith(".json"):
                continue
            d = json.load(tar.extractfile(m))
            a, b = d["playerA"], d["playerB"]
            names[a["id"]], names[b["id"]] = a["name"], b["name"]
            for side, (off, dfn) in (("aGuardedByB", (a["id"], b["id"])), ("bGuardedByA", (b["id"], a["id"]))):
                for season, c in ((d.get(side) or {}).get("bySeason") or {}).items():
                    out[(off, dfn, season)] = {k: c.get(k) for k in FIELDS}
    return out, names


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", default="HEAD")
    ap.add_argument("--list", default=None, help="print every changed cell of this season")
    args = ap.parse_args()
    june, n1 = cells(JUNE)
    now, n2 = cells(args.to)
    names = {**n1, **n2}
    kinds = collections.defaultdict(collections.Counter)
    gone = collections.Counter(k[2] for k in june if k not in now)
    new = collections.Counter(k[2] for k in now if k not in june)
    for k, v in june.items():
        w = now.get(k)
        if w is None or w == v:
            continue
        g0, g1 = v["games"] or 0, w["games"] or 0
        kinds[k[2]]["games added" if g1 > g0 else "games removed" if g1 < g0 else "same games, numbers differ"] += 1
        if args.list == k[2]:
            print("  %s guarded by %s: %s" % (names[k[0]], names[k[1]],
                  {f: (v[f], w[f]) for f in FIELDS if v[f] != w[f]}))
    print("June 3 snapshot (%s) vs %s, m/ pair cells per season" % (JUNE, args.to))
    for s in sorted(set(kinds) | set(gone) | set(new)):
        print("  %s  changed %4d %s  gone %d  new %d"
              % (s, sum(kinds[s].values()), dict(kinds[s]), gone[s], new[s]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
