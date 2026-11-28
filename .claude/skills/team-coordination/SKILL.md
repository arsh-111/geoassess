---
name: team-coordination
description: Protocol for SensorSense agents working in parallel in one repository - file ownership, status board, change requests, and self-checks so no agent oversteps another. Load at the start of every agent task.
---

# Working in parallel without stepping on each other

## Before you start
1. Read `docs/ARCHITECTURE.md`, `coordination/ownership.json`, the newest entries of
   `coordination/STATUS.md`, and open items in `coordination/REQUESTS.md` addressed to you.
2. Append a `started` entry to `coordination/STATUS.md`.

## While working
- Edit **only** files matching your globs in `coordination/ownership.json`. Everything else is
  read-only for you, including the contracts.
- Need something from another area? Append a request to `coordination/REQUESTS.md`
  (format in that file) with a collision-free ID `R-<agent>-<n>` (e.g. `R-backend-2`), numbered
  per agent, because global numbers collide when agents file at the same time. Keep going with
  a local workaround inside your own area (e.g. a mock, an adapter, a feature flag). Never "quickly fix" another agent's file.
- When you publish something others depend on (an interface, a command, a running server),
  append an `interface-ready` entry with exact module paths / commands.
- Check `REQUESTS.md` for items addressed to you at each milestone; answer inline
  (`accepted`/`rejected` + reason, later `done`).
- Shared files (`STATUS.md`, `REQUESTS.md`) are append-only: add, never rewrite others' text.
- Do not run `git commit`, `git reset`, `git checkout -- <file>`, `git stash`, or anything that
  rewrites history or other agents' working files. Read-only git (`diff`, `status`, `log`) is fine.
- Do not install or upgrade shared Python packages in `.venv` without a request to the
  integrator; frontend packages live in `frontend/` and are yours if you own `frontend/`.
- Long-running servers: backend uses port 8000, Vite dev server 5173; do not kill processes
  you did not start.

## Before you report done
1. `python scripts/check_ownership.py --since INDEX` and verify every file listed under your
   changes is yours (the script prints the owner of anything outside an area). Fix any
   overstep by reverting your own edit to that file and filing a request instead.
2. Run your own tests and linters (see your agent definition).
3. Append a `done` entry to `STATUS.md`: what you built, how to run it, known gaps, and the
   list of files you changed.
