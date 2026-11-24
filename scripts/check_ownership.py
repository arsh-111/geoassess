"""Check that every changed file belongs to exactly one owner, and optionally to a given agent.

    python scripts/check_ownership.py                       # changes since the baseline
    python scripts/check_ownership.py --agent backend-engineer
    python scripts/check_ownership.py --since <git-ref>
    python scripts/check_ownership.py --since INDEX       # changes not yet staged in git

The integrator stages its own setup in the git index before agents start, so `--since INDEX`
shows only what the agents changed afterwards.

Reports files that no one owns, files claimed by two owners (a bad ownership map), and, with
--agent, files that agent changed outside its area. Exit code 1 on any violation.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OWNERSHIP = ROOT / "coordination" / "ownership.json"


def owners_of(path: str, table: dict[str, list[str]]) -> list[str]:
    return [owner for owner, globs in table.items() if not owner.startswith("_")
            and any(fnmatch(path, g) for g in globs)]


def changed_files(since: str) -> list[str]:
    def git(*args: str) -> list[str]:
        out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                             check=True).stdout
        return [line.strip() for line in out.splitlines() if line.strip()]

    tracked = git("diff", "--name-only") if since == "INDEX" else git("diff", "--name-only",
                                                                      since)
    untracked = git("ls-files", "--others", "--exclude-standard")
    return sorted(set(tracked) | set(untracked))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", default="HEAD", help="git ref to diff against")
    parser.add_argument("--agent", help="report files this agent changed outside its area")
    args = parser.parse_args()

    table = json.loads(OWNERSHIP.read_text(encoding="utf-8"))
    files = changed_files(args.since)
    orphans, double, outside = [], [], []
    for f in files:
        owners = owners_of(f, table)
        if not owners:
            orphans.append(f)
        elif len(owners) > 1:
            double.append(f"{f} -> {owners}")
        elif args.agent and owners[0] not in (args.agent, "shared"):
            outside.append(f"{f} (owned by {owners[0]})")

    for title, items in (("Unowned files", orphans), ("Claimed by several owners", double),
                         (f"Changed outside {args.agent}'s area", outside)):
        if items:
            print(f"{title}:")
            print("\n".join(f"  {i}" for i in items))
    if not (orphans or double or outside):
        print(f"OK: {len(files)} changed file(s), all within ownership rules.")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
