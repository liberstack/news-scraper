import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from html import unescape
from xml.etree.ElementTree import ParseError

import requests
try:
    from defusedxml import ElementTree as ET
except ImportError:  # sem defusedxml, cai para o parser da stdlib (menos robusto contra XML malicioso)
    from xml.etree import ElementTree as ET
    print("Aviso: defusedxml não instalado; usando xml.etree. Rode: pip install -r requirements.txt")
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from utils import strip_html, to_iso

TIMEOUT = (10, 25)  # (conexão, leitura)
HEADERS = {"User-Agent": "DevNewsScraper/2.0 (personal project)"}
# O Reddit rejeita UA genérico: pede "plataforma:app:versão (by /u/usuário)".
REDDIT_USER_AGENT = "script:devnews-scraper:2.0 (personal project)"

SOURCE_NAMES = {
    "hackernews": "Hacker News",
    "devto": "dev.to",
    "tabnews": "TabNews",
    "lobsters": "Lobsters",
    "github": "GitHub",
    "stackoverflow": "Stack Overflow",
    "hashnode": "Hashnode",
    "reddit": "Reddit",
    "rss": "RSS",
}


# ---------------------------------------------------------------- infraestrutura

def make_session() -> requests.Session:
    """Session com retry e backoff para 429/5xx."""
    retry = Retry(
        total=3, connect=3, read=3, status=3, backoff_factor=1,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET", "POST"}),
        respect_retry_after_header=True, raise_on_status=False,
    )
    session = requests.Session()
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


class FetchContext:
    """Requisições com intervalo mínimo entre chamadas e coleta de erros por requisição."""

    def __init__(self, session: requests.Session, config: dict):
        self.session = session
        self.config = config
        self.delay = float(config.get("request_delay_seconds", 1))
        self.days = max(1, int(config.get("max_age_days") or 7))
        self.errors: list[str] = []
        self._last = 0.0

    def cutoff(self) -> datetime:
        return datetime.now(timezone.utc) - timedelta(days=self.days)

    def request(self, method: str, url: str, **kwargs) -> requests.Response:
        wait = self.delay - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        kwargs.setdefault("timeout", TIMEOUT)
        headers = {**HEADERS, **kwargs.pop("headers", {})}
        try:
            response = self.session.request(method, url, headers=headers, **kwargs)
        finally:
            self._last = time.monotonic()
        response.raise_for_status()
        return response

    @staticmethod
    def parse_json(response):
        """response.json() com erro legível: mostra status, content-type e o começo do corpo."""
        try:
            return response.json()
        except ValueError as error:
            headers = getattr(response, "headers", None) or {}
            snippet = " ".join((getattr(response, "text", "") or "")[:120].split())
            raise ValueError(
                f"resposta não é JSON (HTTP {response.status_code}, "
                f"{headers.get('Content-Type', '?')}, url={getattr(response, 'url', '?')}): {snippet!r}"
            ) from error

    def json(self, url: str, **kwargs):
        return self.parse_json(self.request("GET", url, **kwargs))

    def attempt(self, label: str, func, *args, **kwargs):
        """Executa uma requisição (+ parse). Falha isolada não derruba o resto da fonte."""
        try:
            return func(*args, **kwargs)
        except (requests.RequestException, ValueError, KeyError, TypeError,
                AttributeError, ParseError) as error:
            message = f"{label}: {type(error).__name__}: {error}"
            print(f"  Falha em {message}")
            self.errors.append(message)
            return None


@dataclass
class FetchReport:
    items: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    per_source: dict = field(default_factory=dict)


def split_tags(value) -> list:
    if isinstance(value, str):
        return value.split(",")
    return list(value or [])


def make_item(source_key, title, url, created_at, score=0, comments=0, tags=None,
              author="", discussion_url="", category="noticia", source_name=None,
              summary="") -> dict:
    return {
        "title": (title or "").strip(),
        "url": (url or "").strip(),
        "source_key": source_key,
        "source": source_name or SOURCE_NAMES.get(source_key, source_key),
        "category": category,
        "created_at": to_iso(created_at),
        "score": int(score or 0),
        "comments": int(comments or 0),
        "tags": [str(t).strip().lower() for t in (tags or []) if str(t).strip()],
        "author": author or "",
        "discussion_url": discussion_url or "",
        "also_in": [],
        "summary": (summary or "").strip(),
    }


# ---------------------------------------------------------------- Hacker News

def fetch_hackernews(ctx: FetchContext, cfg: dict) -> list[dict]:
    """HN via Algolia: histórias, Show HN e Ask HN recentes, com paginação."""
    min_score = int(cfg.get("min_score", 0))
    cutoff = int(ctx.cutoff().timestamp())
    feeds = cfg.get("feeds") or [{"tag": "story", "pages": 1}]
    items = []

    for feed in feeds:
        tag = feed.get("tag", "story")
        category = feed.get("category", cfg.get("category", "noticia"))

        def load(page: int, tag=tag, category=category):
            params = {
                "tags": tag,
                "numericFilters": f"created_at_i>{cutoff},points>={min_score}",
                "hitsPerPage": 100,
                "page": page,
            }
            data = ctx.json("https://hn.algolia.com/api/v1/search", params=params)
            found = []
            for hit in data.get("hits", []):
                title = hit.get("title")
                if not title:
                    continue
                discussion = f"https://news.ycombinator.com/item?id={hit.get('objectID', '')}"
                found.append(make_item(
                    "hackernews", title, hit.get("url") or discussion, hit.get("created_at_i"),
                    hit.get("points"), hit.get("num_comments"), [], hit.get("author"),
                    discussion, category,
                ))
            return found, page + 1 < int(data.get("nbPages", 1))

        for page in range(int(feed.get("pages", 1))):
            result = ctx.attempt(f"hackernews/{tag} p{page + 1}", load, page)
            if result is None:
                break
            found, has_more = result
            items.extend(found)
            if not has_more:
                break
    return items


# ---------------------------------------------------------------- dev.to

def fetch_devto(ctx: FetchContext, cfg: dict) -> list[dict]:
    """dev.to: artigos mais votados por tag no período. Cada tag é uma requisição isolada."""
    tags = cfg.get("tags") or ctx.config.get("devto_tags") or [None]
    default_category = cfg.get("category", "tutorial")
    items = []

    def load(tag):
        params = {"per_page": int(cfg.get("per_page", 30)), "top": ctx.days}
        if tag:
            params["tag"] = tag
        found = []
        for art in ctx.json("https://dev.to/api/articles", params=params):
            user = art.get("user") or {}
            art_tags = split_tags(art.get("tag_list"))
            category = "carreira" if "career" in art_tags else default_category
            found.append(make_item(
                "devto", art.get("title"), art.get("url"), art.get("published_at"),
                art.get("public_reactions_count"), art.get("comments_count"), art_tags,
                user.get("name") or user.get("username"), "", category,
                summary=art.get("description"),
            ))
        return found

    for tag in tags:
        items.extend(ctx.attempt(f"devto/{tag or 'geral'}", load, tag) or [])
    return items


# ---------------------------------------------------------------- TabNews

def fetch_tabnews(ctx: FetchContext, cfg: dict) -> list[dict]:
    """TabNews: estratégias 'relevant' e 'new' (a primeira ignora data), com paginação."""
    strategies = cfg.get("strategies") or ["relevant"]
    pages = int(cfg.get("pages", 1))
    category = cfg.get("category", "noticia")
    items = []

    def load(strategy, page):
        params = {"page": page, "per_page": int(cfg.get("per_page", 30)), "strategy": strategy}
        found = []
        for content in ctx.json("https://www.tabnews.com.br/api/v1/contents", params=params):
            title = content.get("title")
            if not title:
                continue
            link = f"https://www.tabnews.com.br/{content.get('owner_username', '')}/{content.get('slug', '')}"
            found.append(make_item(
                "tabnews", title, link, content.get("published_at"),
                content.get("tabcoins"), content.get("children_deep_count"),
                [], content.get("owner_username"), "", category,
            ))
        return found

    for strategy in strategies:
        for page in range(1, pages + 1):
            result = ctx.attempt(f"tabnews/{strategy} p{page}", load, strategy, page)
            if not result:
                break
            items.extend(result)
    return items


# ---------------------------------------------------------------- Lobsters

def fetch_lobsters(ctx: FetchContext, cfg: dict) -> list[dict]:
    """Lobsters: feeds 'hottest' e 'newest', com paginação."""
    feeds = cfg.get("feeds") or ["hottest"]
    pages = int(cfg.get("pages", 1))
    default_category = cfg.get("category", "noticia")
    items = []

    def load(feed, page):
        found = []
        for story in ctx.json(f"https://lobste.rs/{feed}.json", params={"page": page}):
            submitter = story.get("submitter_user")
            author = submitter.get("username") if isinstance(submitter, dict) else submitter
            discussion = story.get("comments_url") or story.get("short_id_url") or ""
            tags = story.get("tags") or []
            category = default_category
            if "show" in tags:
                category = "projeto"
            elif "ask" in tags:
                category = "discussao"
            found.append(make_item(
                "lobsters", story.get("title"), story.get("url") or discussion,
                story.get("created_at"), story.get("score"), story.get("comment_count"),
                tags, author, discussion, category,
            ))
        return found

    for feed in feeds:
        for page in range(1, pages + 1):
            result = ctx.attempt(f"lobsters/{feed} p{page}", load, feed, page)
            if not result:
                break
            items.extend(result)
    return items


# ---------------------------------------------------------------- GitHub

def fetch_github(ctx: FetchContext, cfg: dict) -> list[dict]:
    """Repositórios novos que ganharam estrelas no período (Search API).
    Sem token o limite é 10 buscas/min; defina GITHUB_TOKEN para ampliar."""
    since = ctx.cutoff().strftime("%Y-%m-%d")
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    queries = cfg.get("queries") or ["created:>{since} stars:>50"]
    category = cfg.get("category", "repositorio")
    items = []

    def load(query):
        params = {"q": query.replace("{since}", since), "sort": "stars", "order": "desc",
                  "per_page": int(cfg.get("per_page", 30))}
        data = ctx.json("https://api.github.com/search/repositories", params=params, headers=headers)
        found = []
        for repo in data.get("items", []):
            name = repo.get("full_name") or ""
            description = (repo.get("description") or "").strip()
            title = f"{name}: {description}" if description else name
            tags = list(repo.get("topics") or [])
            if repo.get("language"):
                tags.append(repo["language"])
            found.append(make_item(
                "github", title[:180], repo.get("html_url"), repo.get("created_at"),
                repo.get("stargazers_count"), 0, tags,
                (repo.get("owner") or {}).get("login"), "", category,
                summary=description,
            ))
        return found

    for query in queries:
        items.extend(ctx.attempt(f"github/{query[:40]}", load, query) or [])
    return items


# ---------------------------------------------------------------- Stack Overflow

def fetch_stackoverflow(ctx: FetchContext, cfg: dict) -> list[dict]:
    """Perguntas mais votadas do período por tag (API do Stack Exchange, sem chave)."""
    site = cfg.get("site", "stackoverflow")
    tags = cfg.get("tags") or [None]
    fromdate = int(ctx.cutoff().timestamp())
    category = cfg.get("category", "pergunta")
    items = []

    def load(tag):
        params = {"order": "desc", "sort": cfg.get("sort", "votes"), "site": site,
                  "fromdate": fromdate, "pagesize": int(cfg.get("pagesize", 20))}
        if tag:
            params["tagged"] = tag
        found = []
        for question in ctx.json("https://api.stackexchange.com/2.3/questions", params=params).get("items", []):
            owner = question.get("owner") or {}
            found.append(make_item(
                "stackoverflow", unescape(question.get("title", "")), question.get("link"),
                question.get("creation_date"), question.get("score"), question.get("answer_count"),
                question.get("tags"), unescape(owner.get("display_name", "")), "", category,
            ))
        return found

    for tag in tags:
        items.extend(ctx.attempt(f"stackoverflow/{tag or 'geral'}", load, tag) or [])
    return items


# ---------------------------------------------------------------- Hashnode

HASHNODE_QUERY = """
query Feed($first: Int!, $type: FeedType!) {
  feed(first: $first, filter: {type: $type}) {
    edges { node {
      title url publishedAt reactionCount responseCount brief
      tags { slug } author { username }
    } }
  }
}
"""


def fetch_hashnode(ctx: FetchContext, cfg: dict) -> list[dict]:
    """Hashnode (GraphQL). ATENÇÃO: desde 13/05/2026 a API exige plano Pro e o endpoint
    gql.hashnode.com redireciona (301) para um aviso. Fonte desligada por padrão."""
    category = cfg.get("category", "tutorial")
    items = []

    def load(feed_type):
        payload = {"query": HASHNODE_QUERY,
                   "variables": {"first": int(cfg.get("per_feed", 20)), "type": feed_type}}
        response = ctx.request("POST", "https://gql.hashnode.com", json=payload,
                               headers={"Accept": "application/json"})
        if getattr(response, "history", None):
            raise ValueError(f"endpoint redirecionou para {response.url}: a API GraphQL do "
                             "Hashnode virou paga (Pro) em 13/05/2026")
        body = ctx.parse_json(response)
        if body.get("errors") and not body.get("data"):
            raise ValueError(body["errors"][0].get("message", "erro GraphQL"))
        found = []
        for edge in body["data"]["feed"]["edges"]:
            node = edge["node"]
            found.append(make_item(
                "hashnode", node.get("title"), node.get("url"), node.get("publishedAt"),
                node.get("reactionCount"), node.get("responseCount"),
                [t.get("slug") for t in node.get("tags") or []],
                (node.get("author") or {}).get("username"), "", category,
                summary=node.get("brief"),
            ))
        return found

    for feed_type in cfg.get("feeds") or ["RELEVANT"]:
        items.extend(ctx.attempt(f"hashnode/{feed_type}", load, feed_type) or [])
    return items


# ---------------------------------------------------------------- Reddit

def reddit_period(days: int) -> str:
    if days <= 1:
        return "day"
    if days <= 7:
        return "week"
    return "month" if days <= 31 else "year"


def fetch_reddit(ctx: FetchContext, cfg: dict) -> list[dict]:
    """Top do período em subreddits de programação (JSON público; pode responder 403/429)."""
    period = reddit_period(ctx.days)
    default_category = cfg.get("category", "discussao")
    items = []

    blocked = False

    def load(name, category):
        nonlocal blocked
        params = {"t": period, "limit": int(cfg.get("limit", 50)), "raw_json": 1}
        try:
            data = ctx.json(f"https://www.reddit.com/r/{name}/top.json", params=params,
                            headers={"User-Agent": REDDIT_USER_AGENT})
        except requests.HTTPError as error:
            if error.response is not None and error.response.status_code in (403, 429):
                blocked = True
            raise
        found = []
        for child in data["data"]["children"]:
            post = child["data"]
            if post.get("stickied") or post.get("over_18"):
                continue
            discussion = "https://www.reddit.com" + post.get("permalink", "")
            tags = [post.get("subreddit") or name]
            if post.get("link_flair_text"):
                tags.append(post["link_flair_text"])
            found.append(make_item(
                "reddit", post.get("title"), post.get("url") or discussion,
                post.get("created_utc"), post.get("score"), post.get("num_comments"),
                tags, post.get("author"), discussion, category,
            ))
        return found

    for entry in cfg.get("subreddits", []):
        name, category = (entry, default_category) if isinstance(entry, str) else (
            entry["name"], entry.get("category", default_category))
        items.extend(ctx.attempt(f"reddit/r/{name}", load, name, category) or [])
        if blocked:
            print("  Reddit bloqueou o acesso anônimo; demais subreddits ignorados.")
            break
    return items


# ---------------------------------------------------------------- RSS / Atom

def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _child_text(node, *names) -> str:
    """Texto do primeiro filho que casa, respeitando a ORDEM DE PRIORIDADE de `names`
    (e não a ordem do XML): em Atom, `published` vence `updated`."""
    for name in names:
        for child in node:
            if _local(child.tag) == name and (child.text or "").strip():
                return child.text.strip()
    return ""


def _entry_link(node) -> str:
    fallback = ""
    for child in node:
        if _local(child.tag) != "link":
            continue
        href = child.attrib.get("href")
        if href:
            if child.attrib.get("rel", "alternate") == "alternate":
                return href.strip()
            fallback = fallback or href.strip()
        elif (child.text or "").strip():
            return child.text.strip()
    if fallback:
        return fallback
    guid = _child_text(node, "guid", "id")
    return guid if guid.startswith("http") else ""


def _entry_author(node) -> str:
    for child in node:
        name = _local(child.tag)
        if name == "creator" and (child.text or "").strip():
            return child.text.strip()
        if name == "author":
            return (_child_text(child, "name") or (child.text or "")).strip()
    return ""


def _entry_tags(node) -> list[str]:
    tags = []
    for child in node:
        if _local(child.tag) == "category":
            term = child.attrib.get("term") or (child.text or "")
            if term.strip():
                tags.append(term.strip())
    return tags


def parse_feed(content: bytes) -> list[dict]:
    """Lê RSS 2.0 ou Atom. Retorna dicts brutos (title, url, date, author, tags, summary)."""
    root = ET.fromstring(content)
    entries = []
    for node in root.iter():
        if _local(node.tag) not in ("item", "entry"):
            continue
        entries.append({
            "title": strip_html(_child_text(node, "title")),
            "url": _entry_link(node),
            "date": _child_text(node, "pubDate", "published", "updated", "date"),
            "author": _entry_author(node),
            "tags": _entry_tags(node),
            "summary": strip_html(_child_text(node, "description", "summary", "content", "encoded"))[:300],
        })
    return entries


def fetch_rss(ctx: FetchContext, cfg: dict) -> list[dict]:
    """Feeds RSS/Atom configurados: blogs de engenharia, releases (Atom do GitHub), newsletters."""
    default_category = cfg.get("category", "engenharia")
    limit = int(cfg.get("per_feed_limit", 15))
    items = []

    def load(feed):
        name = feed["name"]
        category = feed.get("category", default_category)
        found = []
        for entry in parse_feed(ctx.request("GET", feed["url"]).content)[:limit]:
            title = entry["title"]
            if feed.get("prefix_title"):
                title = f"{name} {title}"
            found.append(make_item(
                "rss", title, entry["url"], entry["date"], 0, 0, entry["tags"],
                entry["author"], "", category, source_name=name, summary=entry["summary"],
            ))
        return found

    for feed in cfg.get("feeds", []):
        items.extend(ctx.attempt(f"rss/{feed.get('name', feed.get('url'))}", load, feed) or [])
    return items


FETCHERS = {
    "hackernews": fetch_hackernews,
    "devto": fetch_devto,
    "tabnews": fetch_tabnews,
    "lobsters": fetch_lobsters,
    "github": fetch_github,
    "stackoverflow": fetch_stackoverflow,
    "hashnode": fetch_hashnode,
    "reddit": fetch_reddit,
    "rss": fetch_rss,
}


def fetch_all_news(config: dict, session: requests.Session | None = None) -> FetchReport:
    """Consulta todas as fontes habilitadas. Não deduplica: isso acontece em filter_news,
    depois dos filtros, para que o min_score de uma fonte não esconda a versão de outra."""
    report = FetchReport()
    own_session = session is None
    session = session or make_session()
    ctx = FetchContext(session, config)

    try:
        for source_name, source_cfg in config.get("sources", {}).items():
            if isinstance(source_cfg, dict):
                enabled, cfg = source_cfg.get("enabled", True), source_cfg
            else:
                enabled, cfg = bool(source_cfg), {}
            if not enabled:
                continue
            fetcher = FETCHERS.get(source_name)
            if not fetcher:
                print(f"Fonte ignorada (não implementada): {source_name}")
                continue

            print(f"- Consultando {source_name}...")
            errors_before = len(ctx.errors)
            try:
                results = fetcher(ctx, cfg)
            except Exception as error:  # limite de orquestração: uma fonte nunca derruba as outras
                message = f"{source_name}: {type(error).__name__}: {error}"
                print(f"  Falha inesperada em {message}")
                ctx.errors.append(message)
                results = []
            report.items.extend(results)
            report.per_source[source_name] = len(results)
            print(f"  {len(results)} itens ({len(ctx.errors) - errors_before} falhas)")
    finally:
        if own_session:
            session.close()

    report.errors = ctx.errors
    return report