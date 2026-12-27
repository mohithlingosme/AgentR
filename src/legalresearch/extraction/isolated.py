"""Run a PDF/DOCX parser in a bounded child process.

The child imports only the extraction module, receives the payload bytes over stdin and
returns one JSON document over stdout. The parent enforces a wall-clock budget and kills
the process when it expires, so a pathological file or a parser crash stays inside the
child and never takes the API process with it. Optional parser dependencies remain lazy
imports inside the child.
"""
from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

WORKER_MODULE = "legalresearch.extraction.isolated"
_MAX_NAME = 500
_KEEP_ENV = (
    "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATH", "PATHEXT",
    "TEMP", "TMP", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
)


def _src_root() -> str:
    return str(Path(__file__).resolve().parents[2])


def _worker_env() -> dict[str, str]:
    env = {key: os.environ[key] for key in _KEEP_ENV if os.environ.get(key)}
    env["PYTHONPATH"] = _src_root()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _failure(ext: str, error: str) -> dict[str, Any]:
    return {
        "status": "FAILED", "extractor": (ext.lstrip(".") or "worker")[:48],
        "text_quality": "UNKNOWN", "error": error[:1000], "warnings": [],
        "chunks": [], "full_text": "", "page_count": None, "word_count": 0,
        "ocr_recommended": False, "is_encrypted": False, "records": [],
        "meta": {"isolated_worker": True},
    }


def run_isolated(data: bytes, extension: str, name: str = "", limits: dict[str, Any] | None = None,
                 *, module: str | None = None) -> dict[str, Any]:
    """Extract in a child process; never raises, returns a wire dict or a FAILED one."""
    limits = dict(limits or {})
    ext = str(extension or "")[:16]
    header = json.dumps({
        "ext": ext, "name": str(name or "")[:_MAX_NAME], "limits": limits,
    }, ensure_ascii=False).encode("utf-8")
    payload = struct.pack(">I", len(header)) + header + bytes(data or b"")
    time_limit = max(0.05, float(limits.get("time_limit_s", 30.0) or 30.0))
    grace = max(0.0, float(limits.get("kill_grace_s", 2.0) or 0.0))
    timeout = time_limit + grace
    command = [sys.executable, "-m", module or WORKER_MODULE]
    try:
        completed = subprocess.run(
            command, input=payload, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout, env=_worker_env(),
        )
    except subprocess.TimeoutExpired:
        return _failure(
            ext,
            f"processing time limit exceeded ({time_limit:g}s budget + {grace:g}s grace); "
            "isolated parser process was terminated",
        )
    except OSError as exc:
        return _failure(ext, f"isolated parser process could not start: {type(exc).__name__}")
    if completed.returncode != 0:
        lines = (completed.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        detail = f": {lines[-1][:300]}" if lines else ""
        return _failure(
            ext,
            f"isolated parser process crashed (exit code {completed.returncode}){detail}",
        )
    try:
        wire = json.loads((completed.stdout or b"").decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return _failure(ext, f"isolated parser returned unreadable output: {type(exc).__name__}")
    if not isinstance(wire, dict):
        return _failure(ext, "isolated parser returned an unexpected payload shape")
    return wire


def _read_request() -> tuple[dict[str, Any], bytes]:
    raw_header_len = sys.stdin.buffer.read(4)
    if len(raw_header_len) != 4:
        raise ValueError("missing request header")
    header_len = struct.unpack(">I", raw_header_len)[0]
    header = json.loads(sys.stdin.buffer.read(header_len).decode("utf-8"))
    data = sys.stdin.buffer.read()
    if not isinstance(header, dict):
        raise ValueError("request header is not an object")
    return header, data


def main() -> int:
    try:
        header, data = _read_request()
        from legalresearch.extraction import text as extraction_text

        payload = extraction_text.extract_payload_local(
            data, str(header.get("ext") or ""), name=str(header.get("name") or ""),
            limits=dict(header.get("limits") or {}),
        )
        wire = extraction_text.payload_to_dict(payload)
        sys.stdout.buffer.write(
            json.dumps(wire, ensure_ascii=False, default=str).encode("utf-8"))
        sys.stdout.buffer.flush()
        return 0
    except Exception as exc:  # noqa: BLE001 - surfaced to the parent as a crash
        try:
            sys.stderr.write(f"{type(exc).__name__}: {exc}\n")
            sys.stderr.flush()
        except Exception:  # noqa: BLE001
            pass
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
