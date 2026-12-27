"""Rotating, redacted application logs.

Every line the process writes through the standard ``logging`` module lands in
``logs/lexresearch.log`` and rotates at ``LRP_LOG_MAX_BYTES`` keeping ``LRP_LOG_BACKUP_COUNT``
older files. A formatter runs the finished line — including an exception traceback — through the
same credential patterns the API uses, and additionally replaces the literal values of configured
secrets, so a key that appears without a label is still masked.

Logs are for operations, not for research content: nothing here writes manuscript text. The
diagnostic exporter includes counts and titles, never manuscript bodies.
"""
from __future__ import annotations

import logging
import os
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from legalresearch.config import Settings, get_settings

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{6,}"), "Bearer ***redacted***"),
    (re.compile(r"(?i)\b(api[_-]?key|access[_-]?key|auth[_-]?token|token|secret|password|"
                r"authorization)(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|\S+)"), r"\1\2***redacted***"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{12,}"), "sk-***redacted***"),
    (re.compile(r"(?i)([?&](?:key|token|secret|api_key|access_token|auth|password|passwd|pwd|"
                r"signature|sig|credential|client_secret)=)[^&\s]+"), r"\1***redacted***"),
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)([^/\s:@]+):([^/\s@]+)@"), r"\1***redacted***@"),
)

_HOME_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\b([A-Za-z]:\\Users\\)[^\\/\s\"']+"), r"\1<user>"),
    (re.compile(r"(?<![A-Za-z0-9])/(?:home|Users)/[^/\s\"']+"), "/<user>"),
)

_SECRET_ATTRS = (
    "api_access_key", "openai_compatible_api_key", "courtlistener_api_token",
    "consensus_api_key", "zotero_api_key", "doaj_api_key", "semantic_scholar_api_key",
    "openalex_api_key",
)


def literal_secrets(settings: Settings | None = None) -> tuple[str, ...]:
    values = []
    active = settings or get_settings()
    for name in _SECRET_ATTRS:
        value = str(getattr(active, name, "") or "")
        if len(value) >= 6:
            values.append(value)
    return tuple(values)


_literal_secrets = literal_secrets


def home_directories() -> tuple[str, ...]:
    """Absolute user-profile prefixes that should be masked wherever a path appears."""
    candidates: set[str] = set()
    try:
        candidates.add(str(Path.home()))
    except Exception:
        pass
    for key in ("USERPROFILE", "HOME"):
        value = str(os.environ.get(key, "") or "")
        if value:
            candidates.add(value)
    cleaned = {
        candidate.rstrip("\\/")
        for candidate in candidates
        if len(candidate.rstrip("\\/")) > 2 and candidate.rstrip("\\/") not in ("C:", "c:")
    }
    return tuple(sorted(cleaned, key=len, reverse=True))


def redact_text(text: str, secrets: tuple[str, ...] = (),
                homes: tuple[str, ...] | None = None) -> str:
    out = str(text)
    for home in (homes if homes is not None else home_directories()):
        out = re.sub(re.escape(home), "~", out, flags=re.IGNORECASE)
    for secret in secrets:
        out = out.replace(secret, "***redacted***")
    for pattern, replacement in _PATTERNS:
        out = pattern.sub(replacement, out)
    for pattern, replacement in _HOME_PATTERNS:
        out = pattern.sub(replacement, out)
    return out


class RedactingFormatter(logging.Formatter):
    def __init__(self, fmt: str, secrets: tuple[str, ...], homes: tuple[str, ...] | None = None):
        super().__init__(fmt)
        self._secrets = secrets
        self._homes = tuple(homes) if homes is not None else home_directories()

    def format(self, record: logging.LogRecord) -> str:
        return redact_text(super().format(record), self._secrets, self._homes)


def _level(value: str) -> int:
    return getattr(logging, str(value or "INFO").upper(), logging.INFO)


def configure_logging(settings: Settings | None = None) -> dict[str, Any]:
    """Install one rotating file handler on the root logger. Idempotent per log file."""
    settings = settings or get_settings()
    log_dir = Path(settings.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    target = (log_dir / "lexresearch.log").resolve()
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, "_lrp_ops_handler", False):
            if Path(getattr(handler, "baseFilename", "")).resolve() == target:
                return {"status": "already_configured", "path": str(target)}
            root.removeHandler(handler)
            handler.close()
    secrets = _literal_secrets(settings)
    formatter = RedactingFormatter(
        "%(asctime)s %(levelname)s %(name)s %(message)s", secrets)
    file_handler = RotatingFileHandler(
        target, maxBytes=max(64 * 1024, int(settings.log_max_bytes)),
        backupCount=max(0, int(settings.log_backup_count)), encoding="utf-8")
    file_handler.setFormatter(formatter)
    file_handler.setLevel(_level(settings.log_level))
    file_handler._lrp_ops_handler = True  # type: ignore[attr-defined]
    root.addHandler(file_handler)
    if root.level == logging.NOTSET or root.level > _level(settings.log_level):
        root.setLevel(_level(settings.log_level))
    return {
        "status": "configured",
        "path": str(target),
        "max_bytes": int(settings.log_max_bytes),
        "backup_count": int(settings.log_backup_count),
        "redaction": ("credential-shaped text and the literal values of configured secrets are "
                      "masked; manuscript bodies are never written to the log"),
    }


def rotate_now() -> dict[str, Any]:
    """Roll the file over immediately; used by the LOG_ROTATION maintenance job."""
    rolled: list[str] = []
    errors: list[str] = []
    for handler in logging.getLogger().handlers:
        if getattr(handler, "_lrp_ops_handler", False) and isinstance(handler, RotatingFileHandler):
            try:
                handler.doRollover()
                rolled.append(str(handler.baseFilename))
            except Exception as exc:
                errors.append(f"{handler.baseFilename}: {type(exc).__name__}: {exc}")
    return {"status": "rotated" if rolled else "no_handler", "rolled": rolled, "errors": errors,
            "note": "rotation keeps the configured number of older files and deletes none by hand"}


def log_files(settings: Settings | None = None) -> list[dict[str, Any]]:
    settings = settings or get_settings()
    directory = Path(settings.log_dir)
    if not directory.is_dir():
        return []
    return [{"name": p.name, "bytes": p.stat().st_size,
             "modified_at": p.stat().st_mtime}
            for p in sorted(directory.glob("lexresearch.log*")) if p.is_file()]


def tail(settings: Settings | None = None, lines: int = 200) -> dict[str, Any]:
    """The last ``lines`` lines, already redacted and each capped in length."""
    settings = settings or get_settings()
    path = Path(settings.log_dir) / "lexresearch.log"
    if not path.is_file():
        return {"status": "missing", "path": str(path), "lines": []}
    count = max(1, min(int(lines), 2000))
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        collected = handle.readlines()[-count:]
    secrets = _literal_secrets(settings)
    return {"status": "ok", "path": str(path),
            "lines": [redact_text(line.rstrip("\n"), secrets)[:2000] for line in collected],
            "redaction": "credential-shaped text is masked before it leaves this process"}
