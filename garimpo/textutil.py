import html
import re
import unicodedata


def strip_html(s: str) -> str:
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def norm(s: str) -> str:
    """minúsculas e sem acento: 'Inflação' -> 'inflacao'."""
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def chave_titulo(titulo: str) -> str:
    t = re.sub(r"[^\w\s]", " ", norm(titulo))
    return re.sub(r"\s+", " ", t).strip()


def truncar(s: str, n: int) -> str:
    s = s or ""
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"
