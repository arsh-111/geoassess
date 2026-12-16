"""Publish the API contract: contracts/openapi.json and contracts/API.md.

    python scripts/export_contract.py          # write both files
    python scripts/export_contract.py --check  # exit 1 if they are out of date (CI)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sensorsense.contracts.endpoints import API_PREFIX, ENDPOINTS, build_contract_app  # noqa: E402

OUT = ROOT / "contracts"


def render_markdown() -> str:
    lines = ["# SensorSense API v1 (generated - do not edit)", "",
             "Generated from `src/sensorsense/contracts/` by `scripts/export_contract.py`. "
             "Errors are RFC 7807 `application/problem+json`.", "",
             "| service | method | path | response | status | errors |",
             "|---|---|---|---|---|---|"]
    for e in ENDPOINTS:
        if e.response is None:
            resp = "-"
        elif isinstance(e.response, type):
            resp = e.response.__name__
        else:  # generic alias such as list[Sensor]
            resp = re.sub(r"sensorsense\.contracts\.schemas\.(\w+\.)?", "", str(e.response))
        lines.append(f"| {e.service} | {e.method} | `{API_PREFIX}{e.path}` | {resp} | "
                     f"{e.status_code} | {', '.join(map(str, e.errors)) or '-'} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    files = {OUT / "openapi.json": json.dumps(build_contract_app().openapi(), indent=2) + "\n",
             OUT / "API.md": render_markdown()}
    if args.check:
        stale = [p.name for p, text in files.items()
                 if not p.exists() or p.read_text(encoding="utf-8") != text]
        if stale:
            print(f"Contract files out of date: {stale}. Run scripts/export_contract.py")
            return 1
        print("Contract files up to date.")
        return 0
    OUT.mkdir(exist_ok=True)
    for path, text in files.items():
        path.write_text(text, encoding="utf-8")
        print(f"wrote {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
