import re
from datetime import datetime, timedelta, timezone

TAG_RE = re.compile(r"<[^>]+>")


def normalize(value: str) -> str:
    """Minúsculas, sem tags HTML e com espaços colapsados."""
    text = TAG_RE.sub(" ", value or "")
    return re.sub(r"\s+", " ", text.lower()).strip()


def compile_keywords(keywords: list[str]) -> list[re.Pattern]:
    """Cada palavra-chave vira busca por palavra inteira."""
    patterns = []
    for word in keywords:
        word = normalize(word)
        if word:
            patterns.append(re.compile(rf"(?<!\w){re.escape(word)}(?!\w)"))
    return patterns


def searchable_text(item: dict, search_in: list[str]) -> str:
    parts = []
    for field in search_in:
        value = item.get(field, "")
        if isinstance(value, list):
            value = " ".join(value)
        parts.append(normalize(str(value)))
    return " ".join(parts)


def filter_news(items: list[dict], config: dict) -> list[dict]:
    patterns = compile_keywords(config.get("keywords", []))
    search_in = config.get("search_in", ["title", "tags"])
    sources_cfg = config.get("sources", {})

    cutoff = ""
    max_age = config.get("max_age_days")
    if max_age:
        limit = datetime.now(timezone.utc) - timedelta(days=int(max_age))
        cutoff = limit.strftime("%Y-%m-%dT%H:%M:%SZ")

    selected = []
    for item in items:
        source_cfg = sources_cfg.get(item.get("source_key"), {})
        if not isinstance(source_cfg, dict):
            source_cfg = {}

        if item.get("score", 0) < source_cfg.get("min_score", 0):
            continue

        created = item.get("created_at", "")
        if cutoff and created and created < cutoff:
            continue

        if patterns and source_cfg.get("filter_keywords", True):
            text = searchable_text(item, search_in)
            if not any(p.search(text) for p in patterns):
                continue

        selected.append(item)

    if config.get("sort_by", "date") == "score":
        selected.sort(key=lambda i: i.get("score", 0), reverse=True)
    else:
        selected.sort(key=lambda i: i.get("created_at", ""), reverse=True)

    max_items = config.get("max_items")
    return selected[:int(max_items)] if max_items else selected
