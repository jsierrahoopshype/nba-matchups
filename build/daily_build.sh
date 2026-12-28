#!/usr/bin/env bash
# One daily build: data/totals/ + the export -> data, pages, sitemap -> one commit.
# Run by .github/workflows/daily-build.yml.   build/daily_build.sh <export folder> [--catch-up]
#
# If someone else pushed while this was building, the result is thrown away and built again on
# top of the new main: it never overwrites or merges anything.
set -euo pipefail
EXPORT="$1"; shift
for try in 1 2 3; do
  git fetch -q --depth 1 origin main
  git reset -q --hard FETCH_HEAD
  # 4 = not live yet. Any other failure stops here, with nothing written to the repo.
  rc=0
  python build/build_from_totals.py --export "$EXPORT" "$@" || rc=$?
  if [ "$rc" = 4 ]; then exit 0; elif [ "$rc" != 0 ]; then exit "$rc"; fi
  if [ -z "$(git status --porcelain -- data)" ]; then echo "Nothing new: no commit."; exit 0; fi
  python build/run_build_steps.py --generate
  rm -rf build/__pycache__
  git add -A -- data m p index.html sitemap.xml robots.txt build/sitemap-hashes.json
  # Pages can be added but never disappear.
  gone="$(git diff --cached --name-only --diff-filter=DR -- data/p data/m m p)"
  if [ -n "$gone" ]; then echo "::error::Pages would disappear: $(echo "$gone" | head -5)"; exit 1; fi
  git commit -q -m "Matchups: daily data ($(python -c 'import json; print(json.load(open("data/sources.json"))["through"])'))"
  if git push -q origin HEAD:main; then git show --stat --format=%h HEAD | tail -1; exit 0; fi
  echo "main moved while building; starting again ($try)"
  sleep $((try * 10))
done
echo "::error::main kept moving; the next run tries again"
exit 1
