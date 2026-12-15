"""Upload validation, filename neutralisation and content-addressed storage.

Nothing in this module trusts the client. The filename is treated as display text
only, the stored name is regenerated from a content hash plus a sanitised stem, and the
declared extension is checked against the file's own magic bytes -- a file called
``judgment.pdf`` that is really a ZIP or an executable is rejected rather than stored
and later "extracted" into garbage.

Confidentiality: files stored here become ``Document`` rows whose
``is_confidential=True`` / ``external_upload_allowed=False`` flags (set by
``legalresearch.services.documents``) gate whether their text may ever be sent to an
external LLM. Storage is therefore local and content-addressed; this module performs no
network I/O.

Limitations stated plainly: only ``.pdf``, ``.docx``, ``.txt``, ``.csv``, ``.ris`` and
``.bib`` are accepted (the allowlist comes from settings, not from this file), legacy
binary ``.doc``/``.rtf``/``.odt`` are refused with a clear reason, and no OCR is
attempted -- a scanned PDF is flagged, not converted.
"""
from __future__ import annotations

import hashlib
import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from legalresearch.config import get_settings
from legalresearch.extraction.ris import decode_bytes

PDF_MAGIC = b"%PDF-"
ZIP_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")

EXTENSION_MIME = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".ris": "application/x-research-info-systems",
    ".bib": "application/x-bibtex",
}
MEDIA_CLASS = {
    ".pdf": "PDF",
    ".docx": "DOCX",
    ".txt": "TEXT",
    ".csv": "CSV",
    ".ris": "RIS",
    ".bib": "BIBTEX",
}
TEXT_EXTENSIONS = (".txt", ".csv", ".ris", ".bib")
CANONICAL_EXT = {"pdf": ".pdf", "docx": ".docx", "zip": ".docx", "text": None}

MAX_SAFE_NAME = 140
_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL", "CLOCK$",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
# A .docx is a zip; these thresholds catch the classic "2 kB file, 2 GB of text" trick
# without rejecting an ordinary Word document (real docx ratios sit far below this).
ZIP_RATIO_LIMIT = 120.0
ZIP_UNCOMPRESSED_LIMIT = 5 * 1024 * 1024
ZIP_ENTRY_LIMIT = 4000


class UploadRejected(Exception):
    """Raised by :func:`store_upload` when a file fails validation.

    Carries the :class:`ValidatedFile` so a caller can show *why* without re-running the
    checks. This is the only exception this module raises on purpose.
    """

    def __init__(self, message: str, validated: "ValidatedFile | None" = None):
        super().__init__(message)
        self.message = message
        self.validated = validated


@dataclass
class ValidatedFile:
    """Outcome of validating one candidate upload."""

    ok: bool = True
    code: str = ""
    reason: str = ""
    original_filename: str = ""
    safe_name: str = ""
    extension: str = ""
    declared_extension: str = ""
    mime_type: str = ""
    media_class: str = "OTHER"
    size_bytes: int = 0
    sha256: str = ""
    sniffed_kind: str = ""
    encoding: str = ""
    encrypted_suspected: bool = False
    filename_was_mangled: bool = False
    warnings: list[str] = field(default_factory=list)

    @property
    def rejected(self) -> bool:
        return not self.ok

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "code": self.code,
            "reason": self.reason,
            "original_filename": self.original_filename,
            "safe_name": self.safe_name,
            "extension": self.extension,
            "mime_type": self.mime_type,
            "media_class": self.media_class,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "sniffed_kind": self.sniffed_kind,
            "encoding": self.encoding,
            "encrypted_suspected": self.encrypted_suspected,
            "warnings": list(self.warnings),
        }


@dataclass
class StoredFile:
    """Where a validated upload actually went, plus its content identity."""

    path: Path
    stored_path: str
    relative_path: str
    project_dir: Path
    sha256: str
    sha16: str
    size_bytes: int
    safe_name: str
    extension: str
    mime_type: str
    media_class: str
    project_token: str
    validated: ValidatedFile | None = None
    already_existed: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "stored_path": self.stored_path,
            "relative_path": self.relative_path,
            "sha256": self.sha256,
            "sha16": self.sha16,
            "size_bytes": self.size_bytes,
            "safe_name": self.safe_name,
            "extension": self.extension,
            "mime_type": self.mime_type,
            "media_class": self.media_class,
            "project_token": self.project_token,
            "already_existed": self.already_existed,
        }


# --------------------------------------------------------------------- paths/names


def upload_root() -> Path:
    """The configured upload directory (settings are read at call time, never cached)."""
    return Path(get_settings().upload_dir)


def project_token(project_id: Any) -> str:
    """A directory name that cannot escape the upload root, whatever was passed in."""
    text = str(project_id if project_id is not None else "unassigned").strip()
    if re.fullmatch(r"-?\d+", text):
        return f"project-{int(text)}" if int(text) >= 0 else "project-invalid"
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-._")
    return (slug or "unassigned")[:64]


def sanitise_filename(filename: Any, extension: str | None = None) -> str:
    """Turn a client-supplied name into one safe path segment.

    Every directory component, drive letter, UNC prefix, control character and ``..`` is
    removed, then the remainder is restricted to ``[A-Za-z0-9._ -]``. The result is
    asserted to be a bare filename, so a caller cannot accidentally re-join a path.
    """
    raw = "" if filename is None else str(filename)
    flattened = raw.replace("\\", "/").replace("\u2028", "/").split("/")[-1]
    flattened = re.sub(r"^[A-Za-z]:", "", flattened)
    name = unicodedata.normalize("NFKC", flattened)
    name = "".join(ch for ch in name if ch.isprintable())
    name = name.replace("..", "_")
    stem = Path(name).stem
    ext = extension if extension else Path(name).suffix.lower()
    stem = re.sub(r"[^A-Za-z0-9._ -]+", "_", stem).strip(" .-_") or "upload"
    if stem.upper().split(".")[0] in _WINDOWS_RESERVED:
        stem = "_" + stem
    ext = (ext or "").lower()
    ext = ext if re.fullmatch(r"\.[a-z0-9]{1,8}", ext or "") else ""
    stem = stem[: max(1, MAX_SAFE_NAME - len(ext))]
    safe = f"{stem}{ext}"
    if Path(safe).name != safe or not safe:
        # defensive: never return something that could be joined as a path
        safe = f"upload{ext}" if ext else "upload"
    return safe


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(bytes(data or b"")).hexdigest()


def sha256_file(path: str | Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


# ------------------------------------------------------------------------ sniffing


def sniff_kind(data: bytes) -> str:
    """One of ``pdf``, ``docx``, ``zip``, ``text``, ``ole``, ``empty``, ``unknown``."""
    if not data:
        return "empty"
    if data[:5] == PDF_MAGIC:
        return "pdf"
    if data[:4] in ZIP_MAGICS:
        return "docx" if _looks_like_docx(data) else "zip"
    if data[:8] == OLE_MAGIC:
        return "ole"
    if data[:2] in UTF16_BOMS:
        return "text"
    if looks_like_text(data):
        return "text"
    return "unknown"


def _looks_like_docx(data: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
    except (zipfile.BadZipFile, OSError, ValueError):
        return False
    return "[Content_Types].xml" in names and any(
        n.startswith("word/") for n in names
    )


def looks_like_text(data: bytes, sample: int = 65536) -> bool:
    if b"\x00" in data[:sample]:
        return False
    text, _enc = decode_bytes(data[:sample])
    if not text:
        return False
    allowed = set("\r\n\t ")
    printable = sum(1 for ch in text if ch.isprintable() or ch in allowed)
    return printable / max(1, len(text)) >= 0.85


def pdf_looks_encrypted(data: bytes) -> bool:
    """Cheap structural check for ``/Encrypt`` in the trailer; no PDF library needed."""
    if not data or data[:5] != PDF_MAGIC:
        return False
    tail = data[-65536:]
    return b"/Encrypt" in tail or b"/StmF /StdCF" in data[-4096:]


def zip_structure(data: bytes) -> dict[str, Any]:
    """Sizes pulled straight from the central directory (nothing is decompressed)."""
    out: dict[str, Any] = {
        "entries": 0, "uncompressed_bytes": 0, "compressed_bytes": 0,
        "ratio": 0.0, "names": [], "error": "",
    }
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            out["entries"] = len(infos)
            out["uncompressed_bytes"] = sum(int(i.file_size or 0) for i in infos)
            out["compressed_bytes"] = sum(int(i.compress_size or 0) for i in infos)
            out["names"] = [i.filename for i in infos][:40]
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        out["error"] = f"not a readable zip container: {exc}"
        return out
    denominator = out["compressed_bytes"] or max(1, len(data))
    out["ratio"] = round(out["uncompressed_bytes"] / denominator, 2)
    return out


def text_subtype_signals(data: bytes) -> dict[str, Any]:
    """Heuristics that distinguish csv/ris/bib payloads from ordinary prose."""
    text, encoding = decode_bytes(data[:200_000])
    sample = text[:200_000]
    lines = [ln for ln in re.split(r"\r\n|\r|\n", sample) if ln.strip()]
    ris_tags = sum(1 for ln in lines[:400] if re.match(r"^[A-Za-z][A-Za-z0-9][ \t]*-", ln))
    bib_entries = len(re.findall(r"(?m)^\s*@[A-Za-z]+\s*\{", sample))
    bib_fields = len(re.findall(r"(?m)^\s*[A-Za-z]+\s*=", sample))
    delimiter = ""
    for candidate in (",", ";", "\t", "|"):
        if candidate in (lines[0] if lines else ""):
            delimiter = candidate
            break
    return {
        "encoding": encoding,
        "line_count": len(lines),
        "ris_tag_lines": ris_tags,
        "bib_entry_count": bib_entries,
        "bib_field_lines": bib_fields,
        "csv_delimiter": delimiter,
        "is_rtf": sample.lstrip().startswith("{\\rtf"),
        "has_formfeed": "\x0c" in sample,
    }


_DEFAULT_ALLOW = (".pdf", ".docx", ".txt", ".csv", ".ris", ".bib")


def _allowed_extensions() -> tuple[str, ...]:
    """Normalised upload allowlist from settings (a bare ``pdf`` counts as ``.pdf``)."""
    raw = getattr(get_settings(), "allow_upload_extensions", None) or _DEFAULT_ALLOW
    out: list[str] = []
    for item in raw:
        text = str(item).strip().lower()
        if not text:
            continue
        if not text.startswith("."):
            text = f".{text}"
        if re.fullmatch(r"\.[a-z0-9]{1,8}", text) and text not in out:
            out.append(text)
    return tuple(out) or _DEFAULT_ALLOW


# ----------------------------------------------------------------------- validation


def validate_upload(filename: Any, content_bytes: Any) -> ValidatedFile:
    """Check one candidate upload. Returns a verdict; never raises on bad input.

    Enforced, in order: non-empty payload, size ceiling from ``settings.upload_max_mb``,
    extension allowlist from ``settings.allow_upload_extensions``, magic-byte sniffing,
    extension/magic agreement, DOCX zip-bomb ratio, then filename sanitisation.
    """
    settings = get_settings()
    declared = Path(str(filename or "").replace("\\", "/")).suffix.lower()
    declared = declared if re.fullmatch(r"\.[a-z0-9]{1,8}", declared or "") else ""
    validated = ValidatedFile(original_filename=str(filename or ""), declared_extension=declared)

    try:
        data = bytes(content_bytes) if content_bytes is not None else b""
    except (TypeError, ValueError):
        validated.ok = False
        validated.code = "UNREADABLE_PAYLOAD"
        validated.reason = "upload payload is not readable as bytes"
        return validated

    validated.size_bytes = len(data)
    if not data:
        validated.ok = False
        validated.code = "EMPTY_FILE"
        validated.reason = "the uploaded file is empty"
        return validated

    max_mb = float(getattr(settings, "upload_max_mb", 60) or 60)
    limit = int(max_mb * 1024 * 1024)
    if len(data) > limit:
        validated.ok = False
        validated.code = "TOO_LARGE"
        validated.reason = (
            f"file is {len(data) / 1024 / 1024:.2f} MB, above the {max_mb:g} MB upload limit"
        )
        return validated

    allow = _allowed_extensions()
    if declared and declared not in allow:
        validated.ok = False
        validated.code = "EXT_NOT_ALLOWED"
        validated.reason = f"extension {declared} is not in the allowed list {list(allow)}"
        return validated
    if not declared:
        validated.ok = False
        validated.code = "NO_EXTENSION"
        validated.reason = "the uploaded filename has no extension; the type cannot be checked"
        return validated

    kind = sniff_kind(data)
    validated.sniffed_kind = kind
    if kind == "ole":
        validated.ok = False
        validated.code = "LEGACY_FORMAT"
        validated.reason = (
            "legacy binary Word/Office (.doc) is not supported; save it as .docx and re-upload"
        )
        return validated
    if kind == "unknown":
        validated.ok = False
        validated.code = "MAGIC_MISMATCH"
        validated.reason = (
            f"content of a {declared} file is not recognisable as any supported format "
            f"(extension {declared} disagrees with the file's own bytes)"
        )
        return validated
    if kind == "zip":
        validated.ok = False
        validated.code = "MAGIC_MISMATCH"
        validated.reason = (
            "the file is a zip archive but not a Word document (no word/document.xml part)"
        )
        return validated

    if declared == ".pdf" and kind != "pdf":
        validated.ok = False
        validated.code = "MAGIC_MISMATCH"
        validated.reason = f"a .pdf file must start with %PDF; this payload looks like {kind}"
        return validated
    if declared == ".docx" and kind != "docx":
        validated.ok = False
        validated.code = "MAGIC_MISMATCH"
        validated.reason = f"a .docx file must be an Office Open XML zip; this looks like {kind}"
        return validated
    if declared in TEXT_EXTENSIONS and kind not in ("text",):
        validated.ok = False
        validated.code = "MAGIC_MISMATCH"
        validated.reason = f"a {declared} file must be plain text; this looks like {kind}"
        return validated

    extension = declared
    validated.extension = extension
    validated.media_class = MEDIA_CLASS.get(extension, "OTHER")
    validated.mime_type = EXTENSION_MIME.get(extension, "application/octet-stream")
    validated.sha256 = sha256_bytes(data)

    if extension == ".docx":
        structure = zip_structure(data)
        if structure["error"]:
            validated.ok = False
            validated.code = "CORRUPT_ARCHIVE"
            validated.reason = structure["error"]
            return validated
        if (
            structure["entries"] > ZIP_ENTRY_LIMIT
            or (
                structure["uncompressed_bytes"] > ZIP_UNCOMPRESSED_LIMIT
                and structure["ratio"] > ZIP_RATIO_LIMIT
            )
        ):
            validated.ok = False
            validated.code = "ZIP_BOMB"
            validated.reason = (
                f"suspicious zip expansion: {structure['entries']} entries, "
                f"{structure['uncompressed_bytes']} bytes declared from a {len(data)} byte file "
                f"(ratio {structure['ratio']})"
            )
            return validated
        validated.warnings.append(f"docx container: {structure['entries']} parts")

    if extension == ".pdf":
        if pdf_looks_encrypted(data):
            validated.encrypted_suspected = True
            validated.warnings.append(
                "PDF declares an /Encrypt dictionary; extraction will mark the document "
                "encrypted instead of guessing a password"
            )
        if not re.search(rb"%%EOF", data[-1024:]):
            validated.warnings.append("PDF has no %%EOF marker; the file may be truncated")

    if extension in TEXT_EXTENSIONS:
        signals = text_subtype_signals(data)
        validated.encoding = str(signals.get("encoding") or "")
        if extension == ".ris" and not signals["ris_tag_lines"]:
            validated.warnings.append("no 'XX  - value' RIS tag lines found; the file may not be RIS")
        if extension == ".bib" and not signals["bib_entry_count"]:
            validated.warnings.append("no @entry blocks found; the file may not be BibTeX")
        if extension == ".csv" and not signals["csv_delimiter"]:
            validated.warnings.append("no delimiter found on the first line; treated as plain text")
        if signals["is_rtf"]:
            validated.warnings.append(
                "RTF markup detected inside a plain-text file; control words will appear in chunks"
            )
        if signals["has_formfeed"]:
            validated.warnings.append("form-feed page breaks found; page numbers will be derived from them")

    validated.safe_name = sanitise_filename(filename, extension)
    if validated.safe_name != str(filename or ""):
        validated.filename_was_mangled = True
        validated.warnings.append(
            f"client filename {str(filename)[:60]!r} rewritten to {validated.safe_name!r}"
        )
    return validated


# -------------------------------------------------------------------------- storing


def store_upload(project_id: Any, filename: Any, data: Any,
                 *, validated: ValidatedFile | None = None) -> StoredFile:
    """Write a validated upload to ``upload_dir/<project>/<sha16>_<safe_name>``.

    The original bytes are written unchanged (never re-encoded, never repaired), because
    every later quote must be checkable against the file the researcher actually holds.
    Re-uploading identical content reuses the same path and reports ``already_existed``.
    """
    verdict = validated or validate_upload(filename, data)
    if not verdict.ok:
        raise UploadRejected(verdict.reason or "upload rejected", verdict)
    payload = bytes(data)
    digest = verdict.sha256 or sha256_bytes(payload)
    sha16 = digest[:16]
    safe_name = verdict.safe_name or sanitise_filename(filename, verdict.extension)
    root = upload_root().resolve()
    target_dir = (root / project_token(project_id)).resolve()
    if target_dir != root and root not in target_dir.parents:
        raise UploadRejected("computed storage directory escaped the upload root", verdict)
    target_dir.mkdir(parents=True, exist_ok=True)
    filename_on_disk = f"{sha16}_{safe_name}"
    target = (target_dir / filename_on_disk).resolve()
    if root not in target.parents:
        raise UploadRejected("computed storage path escaped the upload root", verdict)
    existed = target.exists()
    if not existed:
        with open(target, "wb") as handle:
            handle.write(payload)
    try:
        relative = target.relative_to(root).as_posix()
    except ValueError:  # pragma: no cover - upload_root moved mid-call
        relative = target.name
    return StoredFile(
        path=target,
        stored_path=str(target),
        relative_path=relative,
        project_dir=target_dir,
        sha256=digest,
        sha16=sha16,
        size_bytes=len(payload),
        safe_name=safe_name,
        extension=verdict.extension,
        mime_type=verdict.mime_type,
        media_class=verdict.media_class,
        project_token=project_token(project_id),
        validated=verdict,
        already_existed=existed,
    )


def describe(path: str | Path) -> dict[str, Any]:
    """Describe a stored (or any) file for listings. Never raises."""
    out: dict[str, Any] = {
        "path": str(path), "exists": False, "name": Path(str(path)).name,
        "size_bytes": 0, "sha256": "", "extension": "", "media_class": "OTHER",
        "mime_type": "", "modified_at": "", "project_token": "", "sha16_prefix": "",
        "safe_name": "", "under_upload_dir": False, "note": "",
    }
    try:
        target = Path(str(path))
        if not target.exists() or not target.is_file():
            out["note"] = "file not found"
            return out
        stat = target.stat()
        out["exists"] = True
        out["size_bytes"] = int(stat.st_size)
        out["extension"] = target.suffix.lower()
        out["media_class"] = MEDIA_CLASS.get(out["extension"], "OTHER")
        out["mime_type"] = EXTENSION_MIME.get(out["extension"], "application/octet-stream")
        out["modified_at"] = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(
            timespec="seconds"
        )
        out["sha256"] = sha256_file(target)
        name = target.name
        head, _sep, rest = name.partition("_")
        if len(head) == 16 and all(c in "0123456789abcdef" for c in head.lower()):
            out["sha16_prefix"] = head
            out["safe_name"] = rest or name
        else:
            out["safe_name"] = name
        root = upload_root().resolve()
        try:
            rel = target.resolve().relative_to(root)
            out["under_upload_dir"] = True
            if len(rel.parts) > 1:
                out["project_token"] = rel.parts[0]
        except ValueError:
            pass
    except OSError as exc:
        out["note"] = f"could not describe file: {exc}"
    return out


__all__ = [
    "EXTENSION_MIME",
    "MEDIA_CLASS",
    "StoredFile",
    "TEXT_EXTENSIONS",
    "UploadRejected",
    "ValidatedFile",
    "describe",
    "looks_like_text",
    "pdf_looks_encrypted",
    "project_token",
    "sanitise_filename",
    "sha256_bytes",
    "sha256_file",
    "sniff_kind",
    "store_upload",
    "upload_root",
    "validate_upload",
    "zip_structure",
]
