import time
from datetime import datetime, timedelta, timezone

import requests

TIMEOUT = 20
HEADERS = {"User-Agent": "DevNewsScraper/1.0 (personal project)"}

SOURCE_NAMES = {
    "hackernews": "Hacker News",
    "devto": "dev.to",
    "tabnews": "TabNews",
    "lobsters": "Lobsters",
}


def to_iso(value) -> str:
    """Converte timestamp Unix ou texto ISO 8601 para 'YYYY-MM-DDTHH:MM:SSZ' (UTC)."""
    if value in (None, ""):
        return ""
    try:
        if isinstance(value, (int, float)):
            dt = datetime.fromtimestamp(value, tz=timezone.utc)
        else:
            dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OSError, OverflowError):
        return ""


def split_tags(value) -> list:
    if isinstance(value, str):
        return value.split(",")
    return list(value or [])


def make_item(source_key, title, url, created_at, score=0, comments=0,
              tags=None, author="", discussion_url="") -> dict:
    return {
        "title": (title or "").strip(),
        "url": (url or "").strip(),
        "source_key": source_key,
        "source": SOURCE_NAMES.get(source_key, source_key),
        "created_at": to_iso(created_at),
        "score": int(score or 0),
        "comments": int(comments or 0),
        "tags": [str(t).strip().lower() for t in (tags or []) if str(t).strip()],
        "author": author or "",
        "discussion_url": discussion_url or "",
    }


def fetch_hackernews(session: requests.Session, config: dict) -> list[dict]:
    """API do HN via Algolia: histórias recentes com pontuação mínima."""
    days = int(config.get("max_age_days") or 7)
    min_score = config.get("sources", {}).get("hackernews", {}).get("min_score", 0)
    cutoff = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())

    params = {
        "tags": "story",
        "numericFilters": f"created_at_i>{cutoff},points>{min_score}",
        "hitsPerPage": 100,
    }
    response = session.get("https://hn.algolia.com/api/v1/search",
                           params=params, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()

    items = []
    for hit in response.json().get("hits", []):
        title = hit.get("title")
        if not title:
            continue
        discussion = f"https://news.ycombinator.com/item?id={hit.get('objectID', '')}"
        items.append(make_item(
            "hackernews", title, hit.get("url") or discussion, hit.get("created_at_i"),
            hit.get("points"), hit.get("num_comments"), [], hit.get("author"), discussion,
        ))
    return items


def fetch_devto(session: requests.Session, config: dict) -> list[dict]:
    """API pública do dev.to: artigos mais votados por tag no período."""
    days = max(1, int(config.get("max_age_days") or 7))
    tags = config.get("devto_tags") or [None]

    items = []
    for tag in tags:
        params = {"per_page": 30, "top": days}
        if tag:
            params["tag"] = tag
        response = session.get("https://dev.to/api/articles",
                               params=params, headers=HEADERS, timeout=TIMEOUT)
        response.raise_for_status()

        for art in response.json():
            user = art.get("user") or {}
            items.append(make_item(
                "devto", art.get("title"), art.get("url"), art.get("published_at"),
                art.get("public_reactions_count"), art.get("comments_count"),
                split_tags(art.get("tag_list")), user.get("name") or user.get("username"),
            ))
        time.sleep(1)
    return items


def fetch_tabnews(session: requests.Session, config: dict) -> list[dict]:
    """API pública do TabNews (comunidade brasileira de tecnologia)."""
    params = {"page": 1, "per_page": 50, "strategy": "relevant"}
    response = session.get("https://www.tabnews.com.br/api/v1/contents",
                           params=params, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()

    items = []
    for content in response.json():
        title = content.get("title")
        if not title:
            continue
        link = f"https://www.tabnews.com.br/{content.get('owner_username', '')}/{content.get('slug', '')}"
        items.append(make_item(
            "tabnews", title, link, content.get("published_at"),
            content.get("tabcoins"), content.get("children_deep_count"),
            [], content.get("owner_username"),
        ))
    return items


def fetch_lobsters(session: requests.Session, config: dict) -> list[dict]:
    """JSON público do Lobsters (página 'hottest')."""
    response = session.get("https://lobste.rs/hottest.json", headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()

    items = []
    for story in response.json():
        submitter = story.get("submitter_user")
        author = submitter.get("username") if isinstance(submitter, dict) else submitter
        discussion = story.get("comments_url") or story.get("short_id_url") or ""
        items.append(make_item(
            "lobsters", story.get("title"), story.get("url") or discussion,
            story.get("created_at"), story.get("score"), story.get("comment_count"),
            story.get("tags"), author, discussion,
        ))
    return items


FETCHERS = {
    "hackernews": fetch_hackernews,
    "devto": fetch_devto,
    "tabnews": fetch_tabnews,
    "lobsters": fetch_lobsters,
}


def fetch_all_news(config: dict) -> list[dict]:
    sources = config.get("sources", {})
    news = []
    seen = set()

    with requests.Session() as session:
        for source_name, source_cfg in sources.items():
            enabled = source_cfg.get("enabled", True) if isinstance(source_cfg, dict) else bool(source_cfg)
            if not enabled:
                continue
            fetcher = FETCHERS.get(source_name)
            if not fetcher:
                print(f"Fonte ignorada (não implementada): {source_name}")
                continue

            try:
                print(f"- Consultando {source_name}...")
                results = fetcher(session, config)
                added = 0
                for item in results:
                    key = item["url"].rstrip("/").lower() or item["title"].lower()
                    if not item["title"] or key in seen:
                        continue
                    seen.add(key)
                    news.append(item)
                    added += 1
                print(f"  {added} itens")
                time.sleep(1)  # reduz a frequência de requisições
            except requests.RequestException as error:
                print(f"  Não foi possível consultar {source_name}: {error}")
            except (ValueError, KeyError, TypeError, AttributeError) as error:
                print(f"  Resposta inesperada de {source_name}: {error}")

    return news
