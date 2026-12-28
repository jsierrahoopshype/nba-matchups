#!/usr/bin/env python3
"""The stored numbers the site is built from (data/totals/), and how to read and write them.

One row per pair (offensive player, defender), NBA.com ids, for one season and phase:

    data/totals/<season>-RS.csv.gz, <season>-PO.csv.gz   a finished season, every pair,
                                      also those under the 10-possession listing line
    data/totals/players.json          NBA.com id -> [name, country, iso, position]

    the season in progress (build/build_from_totals.py puts the pieces together):
    data/totals/bdl/                  the last good export from Ball Don't Lie
    data/totals/base-<season>.csv.gz  the frozen NBA.com base (+ .json: its games, its proof)
    data/totals/nba-games/<id>.json   one game from NBA.com that Ball Don't Lie lacks
    data/totals/wanted.json           the games the PC is asked for

data/sources.json says which source every season, and every game of this season, comes from.
"""

import csv
import gzip
import io
import json
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOTALS = REPO / "data" / "totals"
KEYS = ("games", "poss", "pts", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "ast", "tov")
HEADER = ("off", "def") + KEYS


def number(v):
    """'12' -> 12, '12.3' -> 12.3: whole numbers stay whole."""
    f = float(v)
    return int(f) if f == int(f) else f


def dump(cells: dict) -> str:
    """{(off, def): {key: number}} -> CSV text, sorted, one row per pair."""
    out = [",".join(HEADER)]
    for (o, d) in sorted(cells, key=lambda k: (int(k[0]), int(k[1]))):
        c = cells[(o, d)]
        out.append(",".join([o, d] + [str(number(c[k])) for k in KEYS]))
    return "\n".join(out) + "\n"


def parse(text: str) -> dict:
    rows = csv.reader(io.StringIO(text))
    head = next(rows, None)
    if head is None or set(head) != set(HEADER):
        raise ValueError("unexpected columns: %s" % head)
    at = [head.index(k) for k in KEYS]
    o, d = head.index("off"), head.index("def")
    out = {}
    for r in rows:
        if len(r) != len(head):
            raise ValueError("cut-off row: %s" % r)
        if (r[o], r[d]) in out:
            raise ValueError("pair listed twice: %s, %s" % (r[o], r[d]))
        c = {k: number(r[i]) for k, i in zip(KEYS, at)}
        c["poss"] = float(c["poss"])          # possessions are always 12.0, never 12, in data/
        out[(r[o], r[d])] = c
    return out


def read(path: Path) -> dict:
    data = Path(path).read_bytes()
    if str(path).endswith(".gz"):
        data = gzip.decompress(data)
    return parse(data.decode("utf-8"))


def write_text(path: Path, text: str) -> bool:
    """Write (gzipped for .gz) only when the content differs: a compressed file can differ
    byte for byte between two computers with the same content. True when written."""
    path, new = Path(path), text.encode("utf-8")
    zipped = str(path).endswith(".gz")
    if path.exists():
        old = path.read_bytes()
        try:
            if (gzip.decompress(old) if zipped else old) == new:
                return False
        except (OSError, EOFError):
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(gzip.compress(new, 9, mtime=0) if zipped else new)
    tmp.replace(path)
    return True


def write_json(path: Path, obj, indent=1) -> bool:
    return write_text(path, json.dumps(obj, ensure_ascii=False, indent=indent) + "\n")


def load_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def site_is_live(fetch: bool = True) -> bool:
    """data/totals/live.json as it is on GitHub: true = the site is built from data/totals/, not
    on the PC. The local copy only counts when GitHub cannot be asked, because a PC that could
    not pull still has the old one."""
    def git(*a):
        return subprocess.run(["git", *a], cwd=REPO, capture_output=True, text=True, encoding="utf-8")
    try:
        if fetch:
            git("fetch", "-q", "origin", "main")
        got = git("show", "origin/main:data/totals/live.json")
        if got.returncode == 0:
            return bool(json.loads(got.stdout).get("live"))
    except (OSError, ValueError):
        pass
    return bool((load_json(TOTALS / "live.json") or {}).get("live"))


def head_is_live() -> bool:
    """live.json in the commit this folder is about to push. Checked right before a push: if the
    site changes over after this, GitHub refuses the push, because main has moved."""
    got = subprocess.run(["git", "show", "HEAD:data/totals/live.json"], cwd=REPO, capture_output=True, text=True,
                         encoding="utf-8")
    try:
        return got.returncode == 0 and bool(json.loads(got.stdout).get("live"))
    except ValueError:
        return False


def add(*parts) -> dict:
    """Sum {(off, def): cell} maps. Possessions are kept to one decimal, as the sources give them."""
    out = {}
    for cells in parts:
        for pair, c in cells.items():
            t = out.get(pair)
            if t is None:
                out[pair] = dict(c)
            else:
                for k in KEYS:
                    t[k] += c[k]
    for t in out.values():
        t["poss"] = round(float(t["poss"]), 1)
    return out


def compare(a: dict, b: dict, tol: float = 0.2) -> dict:
    """How many pairs of a and b are identical (possessions within tol)."""
    same, diff = 0, []
    for pair in a.keys() | b.keys():
        x, y = a.get(pair), b.get(pair)
        if x and y and abs(x["poss"] - y["poss"]) <= tol + 1e-6 and all(x[k] == y[k] for k in KEYS if k != "poss"):
            same += 1
        else:
            diff.append(pair)
    n = same + len(diff)
    return {"pairs": n, "identical": same, "pct": round(100.0 * same / n, 3) if n else 100.0, "diff": sorted(diff)}


if __name__ == "__main__":
    import sys
    # weekly-refresh.bat: python build/totals.py --may-publish (exit 1 = the PC must not push)
    if sys.argv[1:] != ["--may-publish"]:
        raise SystemExit("usage: totals.py --may-publish")
    if head_is_live():
        print("The site is built from Ball Don't Lie now (data/totals/live.json); this refresh is not pushed.")
        raise SystemExit(1)
