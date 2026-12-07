import html
import os
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

TAG_RE = re.compile(r"<[^>]+>")
FRACTION_RE = re.compile(r"\.(\d+)")
TRACKING_PARAMS = {"ref", "ref_src", "fbclid", "gclid", "mc_cid", "mc_eid", "igshid"}

# Ordem de exibição no digest Markdown.
CATEGORY_LABELS = {
    "noticia": "Notícias",
    "release": "Releases",
    "projeto": "Projetos (Show HN e similares)",
    "repositorio": "Repositórios em alta",
    "tutorial": "Tutoriais e artigos",
    "engenharia": "Engenharia e blogs técnicos",
    "carreira": "Carreira e mercado",
    "discussao": "Discussões",
    "pergunta": "Perguntas (Stack Overflow)",
}


def to_iso(value) -> str:
    """Converte timestamp Unix, ISO 8601 ou data RFC 822 para 'YYYY-MM-DDTHH:MM:SSZ' (UTC)."""
    if value in (None, ""):
        return ""
    try:
        if isinstance(value, (int, float)):
            dt = datetime.fromtimestamp(value, tz=timezone.utc)
        else:
            text = str(value).strip().replace("Z", "+00:00")
            # fromisoformat (3.10) só aceita 3 ou 6 dígitos de fração.
            text = FRACTION_RE.sub(lambda m: "." + m.group(1)[:6].ljust(6, "0"), text, count=1)
            try:
                dt = datetime.fromisoformat(text)
            except ValueError:
                dt = parsedate_to_datetime(str(value).strip())
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, TypeError, OSError, OverflowError):
        return ""


def strip_html(value: str) -> str:
    """Remove tags HTML, decodifica entidades e colapsa espaços."""
    text = html.unescape(TAG_RE.sub(" ", value or ""))
    return re.sub(r"\s+", " ", text).strip()


def normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").lower()).strip()


def normalize_url(url: str) -> str:
    """Forma canônica para deduplicar: https, host minúsculo sem www, sem fragmento,
    sem parâmetros de rastreio (utm_*, fbclid...) e sem barra final. Path mantém caixa."""
    url = (url or "").strip()
    if not url:
        return ""
    try:
        parts = urlsplit(url)
        if not parts.netloc:
            return url
        host = (parts.hostname or "").removeprefix("www.")
        port = f":{parts.port}" if parts.port not in (None, 80, 443) else ""
    except ValueError:
        return url
    pairs = [
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    ]
    query = urlencode(sorted(pairs))
    path = parts.path.rstrip("/")
    return f"https://{host}{port}{path}" + (f"?{query}" if query else "")


def item_key(item: dict) -> str:
    """Chave de deduplicação: URL normalizada; sem URL, o título."""
    return normalize_url(item.get("url", "")) or "title:" + normalize_text(item.get("title", ""))


def merge_also_in(target: list, extra: list) -> list:
    """União de listas also_in ({'source','url'}), sem repetir fonte."""
    merged = list(target or [])
    seen = {entry.get("source") for entry in merged}
    for entry in extra or []:
        if entry.get("source") not in seen:
            merged.append(entry)
            seen.add(entry.get("source"))
    return merged


def dedupe_items(items: list[dict]) -> list[dict]:
    """Remove duplicatas mantendo o primeiro item. Se a duplicata vem de outra fonte,
    registra o link dela em `also_in` em vez de descartar a discussão."""
    result = {}
    for item in items:
        key = item_key(item)
        current = result.get(key)
        if current is None:
            result[key] = item
            continue
        if item.get("source") != current.get("source"):
            link = item.get("discussion_url") or item.get("url", "")
            current["also_in"] = merge_also_in(
                current.get("also_in", []), [{"source": item.get("source", ""), "url": link}]
            )
        current["tags"] = list(dict.fromkeys(current.get("tags", []) + item.get("tags", [])))
        if not current.get("summary") and item.get("summary"):
            current["summary"] = item["summary"]
    return list(result.values())


@contextmanager
def atomic_open(path: Path, **kwargs):
    """Grava em arquivo temporário e troca no final: queda no meio não corrompe o destino."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        with tmp.open("w", **kwargs) as file:
            yield file
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
