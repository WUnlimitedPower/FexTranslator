"""Heuristics deciding what counts as human text in structured documents.

Structured formats (JSON, YAML, XML, CSV, PO) must never translate object keys,
IDs, URLs, e-mail addresses or code-like values.  The helpers here are shared
and deterministic; they are intentionally conservative.
"""

from __future__ import annotations

import re

# Object keys whose values are never natural-language text.
SKIP_KEYS: frozenset[str] = frozenset(
    {
        "id", "ids", "uuid", "guid", "uid", "key", "keys", "slug", "hash",
        "checksum", "md5", "sha", "sha1", "sha256", "etag",
        "url", "urls", "uri", "uris", "href", "src", "source_url", "canonical",
        "link", "links", "image", "images", "image_url", "img", "icon", "icons",
        "logo", "avatar", "thumbnail", "media", "video", "audio",
        "css", "class", "classes", "classname", "style", "styles", "stylesheet",
        "html", "xml", "code", "source_code", "script", "scripts",
        "path", "file", "filename", "filepath", "dir", "directory", "folder",
        "email", "emails", "mail", "phone", "telephone", "mobile", "fax",
        "token", "tokens", "secret", "password", "passwd", "api_key", "apikey",
        "lang", "language", "languages", "locale", "timezone", "tz", "currency",
        "date", "dates", "datetime", "timestamp", "created", "created_at",
        "updated", "updated_at", "published_at", "modified", "mtime",
        "version", "versions", "mime", "mimetype", "content_type", "encoding",
        "type", "kind", "status", "state", "mode", "role", "rel", "target",
        "schema", "namespace", "xmlns", "prefix", "suffix",
        "sku", "isbn", "issn", "doi", "ean", "upc", "barcode", "price",
        "color", "colour", "hex", "rgb", "rgba", "hsl", "background",
        "font", "font_family", "font_size", "width", "height", "size",
        "length", "count", "total", "index", "order", "position", "rank",
        "author", "authors", "creator", "creators", "contributor", "contributors",
        "editor", "translator", "publisher", "owner", "user", "username",
        "copyright", "license", "licence", "rights", "isbn_10", "isbn_13",
        "checksum", "signature", "format", "ext", "extension", "protocol",
        "coordinate", "coordinates", "lat", "lng", "latitude", "longitude",
    }
)

_SKIP_KEY_SUFFIXES = (
    "_id", "_ids", "_url", "_uri", "_href", "_src", "_path", "_file",
    "_token", "_hash", "_key", "_slug", "_class", "_css", "_json", "_xml",
    "_html", "_ts", "_at", "_time", "_date", "_email", "_phone",
)

# Keys whose text is a human label even though the name may look identifier-ish.
HUMAN_KEYS: frozenset[str] = frozenset(
    {
        "title", "name", "label", "text", "content", "body", "summary",
        "description", "caption", "alt", "message", "question", "answer",
        "prompt", "note", "notes", "comment", "comments", "bio", "about",
        "headline", "subtitle", "tagline", "quote", "excerpt", "heading",
        "placeholder", "tooltip", "help", "hint", "error", "warning",
        "breadcrumb", "menu", "button", "link_text", "linktext",
    }
)

_URL_RE = re.compile(r"^(?:https?|ftp|file|mailto|tel|data|sms)://\S+$|^www\.\S+$", re.I)
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_DOMAIN_RE = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)+$", re.I)
_HEX_RE = re.compile(r"^#?[0-9a-fA-F]{3,8}$")
_PLACEHOLDER_RE = re.compile(
    r"^(?:%[sdifr]|%\([^)]+\)s|\{[A-Za-z_][\w.]*\}|\{\d+\}|\[\[[A-Z_]+\d+\]\]|"
    r"\$\{[^}]+\}|\$[A-Za-z_]\w*|:[A-Za-z_]\w*)$"
)
_CAMEL_RE = re.compile(r"[a-z][A-Z]")
_CODE_CHARS = set("{}[]()<>;=+*/\\|`~^")
_LATIN_RE = re.compile(r"[A-Za-z]")
_PERSIAN_RE = re.compile(r"[\u0600-\u06FF]")


def normalize_key(key: object) -> str:
    return str(key or "").strip().lower().replace("-", "_").replace(" ", "_")


def is_skip_key(key: object) -> bool:
    name = normalize_key(key)
    if not name:
        return False
    if name in HUMAN_KEYS:
        return False
    if name in SKIP_KEYS:
        return True
    return name.endswith(_SKIP_KEY_SUFFIXES)


def _is_code_like(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    if _URL_RE.match(stripped) or _EMAIL_RE.match(stripped):
        return True
    if _DOMAIN_RE.match(stripped):
        return True
    if _HEX_RE.match(stripped) and len(stripped) in (4, 7, 9):
        return True
    if _PLACEHOLDER_RE.match(stripped):
        return True
    # No whitespace: it is a token, not a sentence.
    if not any(ch.isspace() for ch in stripped):
        if "_" in stripped or "/" in stripped or "\\" in stripped:
            return True
        if "@" in stripped:
            return True
        if any(ch.isdigit() for ch in stripped) and any(ch.isalpha() for ch in stripped):
            # e.g. "v2", "item42", "ISO8601"
            return True
        if "." in stripped and len(stripped) > 1:
            # "example.com", "file.txt", "v1.2" — but not a sentence-ending
            # period such as "Hello." or "tail.".
            if re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+", stripped):
                return True
        if _CAMEL_RE.search(stripped):
            return True
        if any(ch in _CODE_CHARS for ch in stripped):
            return True
    else:
        # Multi-word text that is clearly source code.
        if "=>" in stripped or "==" in stripped or "!=" in stripped:
            return True
        if stripped.startswith("<") and stripped.endswith(">"):
            # A whole value wrapped in markup (e.g. "<b>Hello</b>") is code-like;
            # sentences merely containing a tag are still translated.
            return True
        if stripped.endswith(";") and "{" in stripped:
            return True
    return False


def is_human_text(value: object, key: object = None) -> bool:
    """True when ``value`` should be machine-translated as human prose."""
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not text:
        return False
    if key is not None and is_skip_key(key):
        return False
    if not _LATIN_RE.search(text):
        # No Latin letters: Persian/symbols/numbers already.
        return False
    if _PERSIAN_RE.search(text) and not re.search(r"[A-Za-z]{2,}", text):
        return False
    if _is_code_like(text):
        return False
    return True


def has_latin_letters(value: object) -> bool:
    return isinstance(value, str) and bool(_LATIN_RE.search(value))


def looks_like_url(value: object) -> bool:
    if not isinstance(value, str):
        return False
    text = value.strip()
    return bool(_URL_RE.match(text) or _EMAIL_RE.match(text))
