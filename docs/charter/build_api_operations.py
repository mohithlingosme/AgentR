"""Regenerate ``api-operations.json`` from the live OpenAPI schema.

The inventory backs the LRAI-ENG-002 "what surface exists" claim. It is generated rather than
hand-kept because a hand-kept list was found to contain ``GET /`` (outside ``/api/v1``) while
omitting the newest route, so its length matched the published ``304 operations over 268 paths``
for the wrong reason. The filter here is the same one
``tests/test_truthful_claims.py::test_readme_counts_are_pinned_to_the_code`` pins, so the file and
that test cannot drift apart again.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from legalresearch.api.app import API_PREFIX, create_app  # noqa: E402

METHODS = ("get", "post", "put", "patch", "delete")
OUT = Path(__file__).resolve().parent / "api-operations.json"


def build() -> list[dict]:
    spec = create_app().openapi()
    rows: list[dict] = []
    for path, item in spec["paths"].items():
        if not path.startswith(f"{API_PREFIX}/"):
            continue
        for method in METHODS:
            op = item.get(method)
            if op is None:
                continue
            rows.append({
                "method": method.upper(),
                "path": path,
                "op_id": op.get("operationId", ""),
                "tag": (op.get("tags") or [""])[0],
                "summary": op.get("summary", ""),
            })
    return sorted(rows, key=lambda r: (r["tag"], r["path"], r["method"]))


def main() -> int:
    rows = build()
    paths = len({r["path"] for r in rows})
    OUT.write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"api-operations.json: {len(rows)} operations over {paths} paths "
          f"(prefix-filtered, {API_PREFIX}) -> {OUT.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
