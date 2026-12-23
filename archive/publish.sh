#!/usr/bin/env bash
set -euo pipefail

state=gh-pages-data
python src/notice_archive.py merge "$state/data"
render_status=0
python src/notice_archive.py render "$state/data" || render_status=$?

# Preserve recovered notices so a later run can rebuild the download after renderer failures.
git -C "$state" add -- data/notice_archive.json
if [ "$render_status" -eq 0 ]; then
  git -C "$state" add -- data/historical-notices.xlsx
fi
if ! git -C "$state" diff --cached --quiet; then
  git -C "$state" commit -m "chore(archive): update historical notices"
  git -C "$state" push origin HEAD:gh-pages
fi
exit "$render_status"
