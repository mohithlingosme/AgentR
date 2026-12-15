"""Normalisation, deduplication and identifier validation for research records."""
from __future__ import annotations

import hashlib
import re
import unicodedata

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>(),;]+)", re.IGNORECASE)
ISBN_RE = re.compile(r"\b97[89][-\s]?\d[-\s]?\d{1,5}[-\s]?\d{1,7}[-\s]?\d{1,7}[-\s]?\d\b")
ARROW_RE = re.compile(r"[\u2192\u00bb>]+")

STOPWORDS = {
    "a", "an", "the", "of", "and", "or", "for", "to", "in", "on", "at", "by", "with",
    "from", "is", "are", "was", "were", "be", "been", "being", "as", "it", "its",
    "that", "this", "these", "those", "into", "about", "between", "under", "over",
}


def strip_accents(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch))


def clean_ws(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\u00a0", " ")).strip()


def normalise_title(title: str | None) -> str:
    """Case/punctuation-insensitive canonical title used for dedupe + matching."""
    text = strip_accents(clean_ws(title)).lower()
    text = re.sub(r"[^\w\s]", " ", text)
    text = ARROW_RE.sub(" ", text)
    words = [w for w in text.split() if w not in STOPWORDS]
    return " ".join(words if words else text.split())


def normalise_text(text: str | None) -> str:
    return strip_accents(clean_ws(text)).lower()


def title_tokens(title: str | None) -> set[str]:
    return set(normalise_title(title).split())


def title_similarity(a: str | None, b: str | None) -> float:
    """Dice coefficient over canonical title tokens (0.0 – 1.0)."""
    ta, tb = title_tokens(a), title_tokens(b)
    if not ta or not tb:
        return 0.0
    return 2 * len(ta & tb) / (len(ta) + len(tb))


def containment(a: str | None, b: str | None) -> float:
    """Fraction of the smaller title's tokens found in the larger one."""
    ta, tb = title_tokens(a), title_tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def jaccard(a: str | None, b: str | None) -> float:
    ta, tb = title_tokens(a), title_tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def normalise_doi(raw: str | None) -> str:
    """Return a bare, lowercase DOI or '' when no plausible DOI is present."""
    if not raw:
        return ""
    text = clean_ws(raw)
    text = re.sub(r"^https?://(dx\.)?doi\.org/", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^doi\s*[:=]\s*", "", text, flags=re.IGNORECASE)
    text = text.strip().strip("[]").rstrip(".)·,;")
    if not text:
        return ""
    match = DOI_RE.search(text)
    doi = (match.group(1) if match else text).strip()
    doi = doi.rstrip(".·,;)")
    return doi.lower()


def is_valid_doi(raw: str | None) -> bool:
    """Structural validation only (no network). 10.<suffix>/<rest>."""
    doi = normalise_doi(raw)
    if not doi or "/" not in doi:
        return False
    prefix, _sep, suffix = doi.partition("/")
    if not prefix.startswith("10."):
        return False
    registrant = prefix[3:]
    if not registrant.isdigit() or not 4 <= len(registrant) <= 9:
        return False
    return bool(suffix.strip())


def extract_doi(text: str | None) -> str:
    if not text:
        return ""
    match = DOI_RE.search(text)
    return normalise_doi(match.group(1)) if match else ""


def doi_url(doi: str | None) -> str:
    doi = normalise_doi(doi)
    return f"https://doi.org/{doi}" if doi else ""


def normalise_authors(raw: str | list | None) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        parts = re.split(r"\s*;\s*|\sand\s|,", raw)
    elif isinstance(raw, (list, tuple)):
        parts = []
        for item in raw:
            if isinstance(item, dict):
                name = item.get("name") or " ".join(
                    x for x in [item.get("given"), item.get("family")] if x
                ) or item.get("display_name") or ""
                parts.append(name)
            else:
                parts.append(str(item))
    else:
        return []
    out: list[str] = []
    for part in parts:
        name = clean_ws(strip_accents(str(part)))
        name = re.sub(r"[0-9]+$", "", name).strip(" ,;.")
        if len(name) < 2 or name.isdigit():
            continue
        if name.lower() not in [o.lower() for o in out]:
            out.append(name)
    return out


def author_key(authors: list[str] | str | None) -> str:
    names = normalise_authors(authors)
    keys = []
    for name in names:
        bits = [b for b in re.split(r"[\s\-]+", name.lower()) if b]
        if not bits:
            continue
        keys.append(bits[-1])
    return "|".join(keys)


def first_author_surname(authors: list[str] | str | None) -> str:
    names = normalise_authors(authors)
    if not names:
        return ""
    bits = [b for b in re.split(r"[\s\-]+", names[0]) if b]
    return bits[-1].title() if bits else ""


def dedupe_key(doi: str | None = None, title: str | None = None,
               arxiv_id: str | None = None, isbn: str | None = None,
               url: str | None = None) -> str:
    """Stable identity: DOI > arXiv > normalised title > canonical URL."""
    d = normalise_doi(doi)
    if is_valid_doi(d):
        return f"doi:{d}"
    if arxiv_id:
        m = re.search(r"(?:arxiv[:/]?\s*)(\d{4}\.\d{4,5}(?:v\d+)?|\w+\.\d{5}(?:v\d+)?)", str(arxiv_id), re.I)
        if m:
            return f"arxiv:{m.group(1).lower()}"
    t = normalise_title(title)
    if t:
        return f"title:{hashlib.sha256(t.encode('utf-8')).hexdigest()[:32]}"
    if isbn:
        return f"isbn:{re.sub(r'[^0-9Xx]', '', str(isbn))}"
    if url:
        return f"url:{hashlib.sha256(canonical_url(url).encode()).hexdigest()[:32]}"
    return f"blank:{hashlib.sha256((str(doi) + str(title) + str(url)).encode()).hexdigest()[:32]}"


def canonical_url(url: str | None) -> str:
    text = clean_ws(url).lower()
    if not text:
        return ""
    text = re.sub(r"^https?://", "", text)
    text = text.split("#", 1)[0]
    text = re.sub(r"[?&](utm_source|ref|spm)=[^&]*", "", text)
    return text.rstrip("/")


def fuzzy_dedupe_keys(doi: str | None, title: str | None, year: str | int | None = None) -> list[str]:
    """Keys used to catch the same work across providers."""
    keys = []
    d = normalise_doi(doi)
    if is_valid_doi(d):
        keys.append(f"doi:{d}")
    t = normalise_title(title)
    if t:
        keys.append(f"title:{hashlib.sha256(t.encode('utf-8')).hexdigest()[:32]}")
        if year:
            keys.append(f"ty:{hashlib.sha256(f'{t}:{year}'.encode()).hexdigest()[:32]}")
    return keys


def normalise_year(raw: object) -> int | None:
    if raw is None:
        return None
    text = str(raw).strip()
    m = re.search(r"(1[6-9]\d{2}|20\d{2}|21\d{2})", text)
    if not m:
        return None
    year = int(m.group(1))
    if year > 2100:
        return None
    return year


def truncate(text: str | None, limit: int = 1200) -> str:
    text = clean_ws(text)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
