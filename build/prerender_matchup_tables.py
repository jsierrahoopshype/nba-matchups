#!/usr/bin/env python3
"""Step 4: bake the default view of every m/ and p/ page (and, in the GitHub Action, the
homepage) into its HTML, so the content is in the source instead of appearing only after
the script runs.

Since the December 2026 redesign the pages have one renderer, assets/mu.js, shared by the
homepage, the pair pages and the player pages. This step runs that same file through
build/bake.mjs (Node), so a baked page is exactly what the browser would draw: no second
implementation to keep in step. (Before the redesign this script held a line-for-line Python
port of each template's own rendering functions.)

What is baked (the state a page opens on):
  m/  the header line and views, the picker, and #content: the lead direction (the one with
      more matchup possessions), all seasons, all games
  p/  #title, #subtitle, the picker, and #oppContainer: on offense, full table, all seasons,
      all games, the page's own minimum (50+, or the generator's 20+/All fallback)
  index.html  #homeMain and the common-pair chips, ONLY when run by the GitHub Action
      (GITHUB_ACTIONS=true) or with --index. The PC refresh commits data/, m/, p/ and the
      sitemap but never index.html, and refuses to start on a dirty tree, so it must not
      change the homepage.

If Node is not installed (the owner's PC may not have it), the step says so and passes:
the pages still work (the script renders any container that is not baked), and the Action,
which runs on every push to main, bakes them minutes later.

    python build/prerender_matchup_tables.py [--dry-run] [--only SLUG ...] [--index]

Idempotent: a page whose baked content is current is left byte for byte.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


BLOCK = re.compile(r'<(div|span) id="([A-Za-z]+)"[^>]*>[\s\S]*?</(?:div|span)><!--/\2-->')


def page_min_poss(html: str) -> int:
    """The minimum-possessions filter a p/ page opens on (generator's set_min_poss)."""
    m = re.search(r"\n {2}minPoss: (\d+),", html)
    return int(m.group(1)) if m else 50


def p_visible_opps(data: dict, min_poss: int) -> list:
    """Opponents (offense view, all seasons) shown at that minimum."""
    return [o for o in data.get("asOff") or [] if (o.get("career") or {}).get("poss", 0) >= min_poss]


def _git(*args, inp=None):
    return subprocess.run(["git"] + list(args), cwd=str(REPO), input=inp, capture_output=True)


def keep_baked(dry_run: bool) -> int:
    """Without Node (the owner's PC may not have it): put the committed baked blocks back into
    pages whose data file did not change since the last commit, so the regenerated page is byte
    for byte the committed one and the refresh commit does not touch it. Pages with new data
    stay unbaked: their script draws them, and the GitHub Action bakes them after the push."""
    if _git("rev-parse", "--verify", "HEAD").returncode:
        return 0
    changed = set(_git("diff", "--name-only", "HEAD", "--", "data/m", "data/p").stdout.decode().split())
    changed |= set(_git("ls-files", "--others", "--exclude-standard", "--", "data/m", "data/p").stdout.decode().split())
    todo = []
    for kind in ("m", "p"):
        for page in sorted((REPO / kind).glob("*.html")):
            if page.stem == "template" or ("data/%s/%s.json" % (kind, page.stem)) in changed:
                continue
            text = page.read_text(encoding="utf-8").replace("\r\n", "\n")
            if 'data-prerendered="1"' not in text:
                todo.append((page, text))
    if not todo:
        return 0
    # one git process for all committed copies
    req = "".join("HEAD:%s\n" % p.relative_to(REPO).as_posix() for p, _ in todo).encode()
    out = _git("cat-file", "--batch", inp=req).stdout
    kept, pos = 0, 0
    for page, text in todo:
        nl = out.index(b"\n", pos)
        head = out[pos:nl].split()
        if len(head) < 3 or head[1] != b"blob":
            pos = nl + 1
            continue
        size = int(head[2])
        old = out[nl + 1:nl + 1 + size].decode("utf-8").replace("\r\n", "\n")
        pos = nl + 1 + size + 1
        baked = {m.group(2): m.group(0) for m in BLOCK.finditer(old) if 'data-prerendered="1"' in m.group(0)}
        if not baked:
            continue
        new = BLOCK.sub(lambda m: baked.get(m.group(2), m.group(0)), text)
        if new != text:
            kept += 1
            if not dry_run:
                page.write_text(new, encoding="utf-8", newline="\n")
    return kept


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="count, write nothing")
    ap.add_argument("--only", nargs="*", default=None, help="page slugs to bake")
    ap.add_argument("--index", action="store_true", help="also bake index.html")
    args = ap.parse_args()

    node = shutil.which("node")
    if not node:
        kept = keep_baked(args.dry_run)
        print("node not found: %d page(s) keep their last baked view (data unchanged); the rest render "
              "in the browser until the GitHub Action bakes them" % kept)
        return 0
    cmd = [node, str(REPO / "build" / "bake.mjs")]
    if args.dry_run:
        cmd.append("--check")
    if args.index or os.environ.get("GITHUB_ACTIONS") == "true":
        cmd.append("--index")
    if args.only:
        cmd += ["--only"] + args.only
    rc = subprocess.call(cmd, cwd=str(REPO))
    if args.dry_run and rc == 1:
        return 0          # --check exits 1 when something would change; a dry run is not a failure
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
