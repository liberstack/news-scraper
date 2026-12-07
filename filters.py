import re
from datetime import datetime, timedelta, timezone

from utils import dedupe_items, normalize_text


def normalize(value: str) -> str:
    """Minúsculas e espaços colapsados. Não remove tags: HTML é tratado na coleta."""
    return normalize_text(value)


def compile_keywords(keywords: list[str]) -> list[re.Pattern]:
    """Cada palavra-chave vira busca por palavra inteira, aceitando plural simples (api -> apis)."""
    patterns = []
    for word in keywords or []:
        word = normalize(word)
        if word:
            patterns.append(re.compile(rf"(?<!\w){re.escape(word)}(?:s|es)?(?!\w)"))
    return patterns


def searchable_text(item: dict, search_in: list[str]) -> str:
    parts = []
    for field in search_in:
        value = item.get(field, "")
        if isinstance(value, list):
            value = " ".join(value)
        parts.append(normalize(str(value)))
    return " ".join(parts)


def apply_limits(candidates: list[dict], config: dict, sources_cfg: dict) -> list[dict]:
    """Aplica max_per_author e max_per_source priorizando os itens de maior pontuação."""
    ordered = sorted(candidates, key=lambda i: i.get("created_at", ""), reverse=True)
    ordered.sort(key=lambda i: i.get("score", 0), reverse=True)  # estável: empate fica por data

    max_author = config.get("max_per_author")
    default_cap = config.get("max_per_source")
    by_author, by_source, kept = {}, {}, []

    for item in ordered:
        source_cfg = sources_cfg.get(item.get("source_key"), {})
        cap = source_cfg.get("max_per_source", default_cap) if isinstance(source_cfg, dict) else default_cap
        author = (item.get("author") or "").lower()
        source = item.get("source", "")

        if max_author and author and by_author.get(author, 0) >= int(max_author):
            continue
        if cap and by_source.get(source, 0) >= int(cap):
            continue

        by_author[author] = by_author.get(author, 0) + 1
        by_source[source] = by_source.get(source, 0) + 1
        kept.append(item)
    return kept


def filter_news(items: list[dict], config: dict) -> list[dict]:
    include = compile_keywords(config.get("keywords", []))
    exclude = compile_keywords(config.get("exclude_keywords", []))
    search_in = config.get("search_in", ["title", "tags"])
    sources_cfg = config.get("sources", {})
    blocked = {a.lower() for a in config.get("blocked_authors", [])}
    categories = set(config.get("categories") or [])

    cutoff = ""
    max_age = config.get("max_age_days")
    if max_age:
        limit = datetime.now(timezone.utc) - timedelta(days=int(max_age))
        cutoff = limit.strftime("%Y-%m-%dT%H:%M:%SZ")

    candidates = []
    for item in items:
        if not item.get("title"):
            continue

        source_cfg = sources_cfg.get(item.get("source_key"), {})
        if not isinstance(source_cfg, dict):
            source_cfg = {}

        if (item.get("author") or "").lower() in blocked:
            continue
        if categories and item.get("category") not in categories:
            continue
        if item.get("score", 0) < source_cfg.get("min_score", 0):
            continue

        created = item.get("created_at", "")
        if cutoff and created and created < cutoff:
            continue

        text = searchable_text(item, search_in) if (exclude or include) else ""
        if exclude and any(p.search(text) for p in exclude):
            continue
        if include and source_cfg.get("filter_keywords", True):
            if not any(p.search(text) for p in include):
                continue

        candidates.append(item)

    # Dedupe depois dos filtros: a versão de outra fonte vira "também em".
    candidates = dedupe_items(sorted(candidates, key=lambda i: i.get("score", 0), reverse=True))
    selected = apply_limits(candidates, config, sources_cfg)

    if config.get("sort_by", "date") == "score":
        selected.sort(key=lambda i: i.get("score", 0), reverse=True)
    else:
        selected.sort(key=lambda i: i.get("created_at", ""), reverse=True)

    max_items = config.get("max_items")
    return selected[:int(max_items)] if max_items else selected
