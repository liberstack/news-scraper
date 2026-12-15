"""DevNews: coleta notícias de programação e carreira dev, filtra e exporta.

Uso:
    python main.py                      # gera data/news.{md,json}
    python main.py --accumulate         # mantém o histórico no JSON
    python main.py --format md
    python main.py --sources hackernews,github
    python main.py --categories release,projeto

Config em config.json. GITHUB_TOKEN (opcional) aumenta o limite da busca no GitHub.
Saída: 0 ok | 1 config inválida ou nada coletado | 2 nada passou nos filtros | 3 erro ao gravar.
"""

import argparse
import html
import json
import os
import re
import sys
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit
from xml.etree.ElementTree import ParseError

import requests
from defusedxml import ElementTree as ET
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


# ==========================================================================
# Utilitários: datas, texto, URLs, deduplicação
# ==========================================================================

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


def clean_url(url: str) -> str:
    """Tira só os parâmetros de rastreio do link exibido; o resto fica igual."""
    url = (url or "").strip()
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    kept = [p for p in parts.query.split("&")
            if p and not p.lower().startswith("utm_") and p.split("=")[0].lower() not in TRACKING_PARAMS]
    return parts._replace(query="&".join(kept)).geturl()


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


# ==========================================================================
# Coleta: uma função por fonte
# ==========================================================================

TIMEOUT = (10, 25)  # (conexão, leitura)
HEADERS = {"User-Agent": "DevNewsScraper/2.0 (personal project)"}

SOURCE_NAMES = {
    "hackernews": "Hacker News",
    "devto": "dev.to",
    "tabnews": "TabNews",
    "lobsters": "Lobsters",
    "github": "GitHub",
    "stackoverflow": "Stack Overflow",
    "rss": "RSS",
}


# ---------------------------------------------------------------- infraestrutura

def make_session() -> requests.Session:
    """Session com retry e backoff para 429/5xx."""
    retry = Retry(
        total=3, connect=3, read=3, status=3, backoff_factor=1,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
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
        self.failures: list[dict] = []  # {label, url, error}: alimenta o rodapé do Markdown
        self.last_url = ""
        self._last = 0.0

    def cutoff(self) -> datetime:
        return datetime.now(timezone.utc) - timedelta(days=self.days)

    def request(self, method: str, url: str, **kwargs) -> requests.Response:
        wait = self.delay - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        kwargs.setdefault("timeout", TIMEOUT)
        headers = {**HEADERS, **kwargs.pop("headers", {})}
        self.last_url = url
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

    def fail(self, label: str, error: Exception, url: str = "") -> str:
        """Registra uma falha (texto para o log e dados para o rodapé do Markdown)."""
        detail = f"{type(error).__name__}: {error}"
        self.errors.append(f"{label}: {detail}")
        self.failures.append({"label": label, "url": url, "error": detail})
        return f"{label}: {detail}"

    def attempt(self, label: str, func, *args, **kwargs):
        """Executa uma requisição (+ parse). Falha isolada não derruba o resto da fonte."""
        self.last_url = ""
        try:
            return func(*args, **kwargs)
        except (requests.RequestException, ValueError, KeyError, TypeError,
                AttributeError, ParseError) as error:
            print(f"  Falha em {self.fail(label, error, self.last_url)}")
            return None


@dataclass
class FetchReport:
    items: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    failures: list = field(default_factory=list)
    per_source: dict = field(default_factory=dict)


def split_tags(value) -> list:
    if isinstance(value, str):
        return [tag.strip() for tag in value.split(",")]
    return list(value or [])


def make_item(source_key, title, url, created_at, score=0, comments=0, tags=None,
              author="", discussion_url="", category="noticia", source_name=None,
              summary="") -> dict:
    return {
        "title": (title or "").strip(),
        "url": clean_url(url),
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
    tags = cfg.get("tags") or [None]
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


# ---------------------------------------------------------------- RSS / Atom

def prefix_title(name: str, title: str) -> str:
    """'Release: TypeScript' + 'TypeScript 7.1' não repete o nome do projeto."""
    project = name.split(":", 1)[-1].strip()
    if title.lower().startswith(project.lower()):
        title = title[len(project):].lstrip()
    return f"{name} {title}".strip()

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
                title = prefix_title(name, title)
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
                print(f"  Falha inesperada em {ctx.fail(source_name, error)}")
                results = []
            report.items.extend(results)
            report.per_source[source_name] = len(results)
            print(f"  {len(results)} itens ({len(ctx.errors) - errors_before} falhas)")
    finally:
        if own_session:
            session.close()

    report.errors = ctx.errors
    report.failures = ctx.failures
    return report


# ==========================================================================
# Filtros e limites
# ==========================================================================

def compile_keywords(keywords: list[str]) -> list[re.Pattern]:
    """Cada palavra-chave vira busca por palavra inteira, aceitando plural simples (api -> apis)."""
    patterns = []
    for word in keywords or []:
        word = normalize_text(word)
        if word:
            patterns.append(re.compile(rf"(?<!\w){re.escape(word)}(?:s|es)?(?!\w)"))
    return patterns


def searchable_text(item: dict, search_in: list[str]) -> str:
    parts = []
    for name in search_in:
        value = item.get(name, "")
        if isinstance(value, list):
            value = " ".join(value)
        parts.append(normalize_text(str(value)))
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
        if not isinstance(source_cfg, dict):
            source_cfg = {}
        cap = source_cfg.get("max_per_source", default_cap)
        # Fontes com ignore_author_limit (ex.: releases, cujo "autor" é um bot) não entram na conta.
        by_author_limit = bool(max_author) and not source_cfg.get("ignore_author_limit", False)
        author = (item.get("author") or "").lower()
        source = item.get("source", "")

        if by_author_limit and author and by_author.get(author, 0) >= int(max_author):
            continue
        if cap and by_source.get(source, 0) >= int(cap):
            continue

        if by_author_limit and author:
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
        if not item.get("title") or not item.get("url"):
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
        if not created:  # sem data não há como aplicar o corte de idade nem podar o acervo
            continue
        if cutoff and created < cutoff:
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


# ==========================================================================
# Exportação: Markdown e JSON
# ==========================================================================

def md_text(value: str) -> str:
    """Escapa o que quebra texto de link em Markdown."""
    text = " ".join(str(value).split())
    return text.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def md_url(value: str) -> str:
    return value.replace(" ", "%20").replace("(", "%28").replace(")", "%29")


def _plural(count: int, singular: str, plural: str) -> str:
    return f"{count} {singular if count == 1 else plural}"


def _item_lines(index: int, item: dict) -> str:
    title = md_text(item.get("title") or "Sem título")
    out = f"{index}. [{title}]({md_url(item.get('url', ''))})\n"

    meta = [item.get("source", "")]
    if item.get("score"):
        meta.append(f"{item['score']} pts")
    if item.get("comments"):
        meta.append(_plural(item["comments"], "comentário", "comentários"))
    if item.get("created_at"):
        meta.append(item["created_at"][:10])
    if item.get("tags"):
        meta.append(", ".join(item["tags"][:6]))
    line = " · ".join(part for part in meta if part)

    if item.get("discussion_url") and item["discussion_url"] != item.get("url"):
        line += f" · [discussão]({md_url(item['discussion_url'])})"
    also = [f"[{md_text(a['source'])}]({md_url(a['url'])})" for a in item.get("also_in", [])
            if a.get("url")]
    if also:
        line += " · também em: " + ", ".join(also)
    return out + f"    {line}\n\n"


def _failure_lines(failures: list[dict]) -> str:
    """Rodapé com as fontes/feeds que falharam na coleta, com o link de cada um."""
    out = f"\n---\n\n## Fontes com falha ({len(failures)})\n\n"
    for failure in failures:
        label = md_text(failure.get("label") or "?")
        url = failure.get("url") or ""
        error = md_text(failure.get("error") or "")
        if len(error) > 160:
            error = error[:157] + "..."
        target = f"[{label}]({md_url(url)})" if url else label
        out += f"- {target}: {error}\n"
    return out


def export_markdown(items: list[dict], path: Path, group_by_category: bool = True,
                    failures: list[dict] | None = None) -> None:
    """Digest legível, agrupado por categoria, com rodapé das fontes que falharam."""
    with atomic_open(path, encoding="utf-8", newline="\n") as file:
        file.write(f"# DevNews — {datetime.now(timezone.utc).date().isoformat()}\n\n")

        if not items:
            file.write("Nenhuma notícia encontrada.\n")
        else:
            sources = sorted({item.get("source", "") for item in items})
            file.write(f"{len(items)} itens · {len(sources)} fontes: {', '.join(sources)}\n\n")

            if not group_by_category:
                for index, item in enumerate(items, start=1):
                    file.write(_item_lines(index, item))
            else:
                groups = {}
                for item in items:
                    groups.setdefault(item.get("category") or "noticia", []).append(item)
                ordered = [c for c in CATEGORY_LABELS if c in groups] + sorted(
                    c for c in groups if c not in CATEGORY_LABELS)

                index = 1
                for category in ordered:
                    label = CATEGORY_LABELS.get(category, category.capitalize())
                    file.write(f"## {label} ({len(groups[category])})\n\n")
                    for item in groups[category]:
                        file.write(_item_lines(index, item))
                        index += 1

        if failures:
            file.write(_failure_lines(failures))


def export_json(items: list[dict], path: Path, accumulate: bool = False,
                max_age_days: int | None = None) -> int:
    """Grava JSON de forma atômica. Com accumulate=True mescla com o arquivo existente,
    deduplicando pela mesma chave do scraper. max_age_days poda itens velhos (e sem data) do acervo."""
    merged = {item_key(item): item for item in items}

    if accumulate and path.exists():
        try:
            with path.open("r", encoding="utf-8") as file:
                old_items = json.load(file)
            if not isinstance(old_items, list):
                raise ValueError("o acervo deveria ser uma lista")
            for old in old_items:
                if not isinstance(old, dict):
                    continue
                key = item_key(old)
                if key in merged:
                    merged[key]["also_in"] = merge_also_in(
                        merged[key].get("also_in", []), old.get("also_in", []))
                else:
                    merged[key] = old
        except (json.JSONDecodeError, OSError, ValueError) as error:
            raise RuntimeError(
                f"Acervo existente ilegível em {path} ({error}). "
                "Nada foi gravado; corrija ou renomeie o arquivo para não perder dados."
            ) from error

    result = list(merged.values())
    if max_age_days:
        limit = (datetime.now(timezone.utc) - timedelta(days=int(max_age_days))).strftime("%Y-%m-%dT%H:%M:%SZ")
        result = [i for i in result if i.get("created_at") and i["created_at"] >= limit]

    result.sort(key=lambda i: i.get("created_at", ""), reverse=True)
    with atomic_open(path, encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
    return len(result)


# ==========================================================================
# Linha de comando
# ==========================================================================

BASE_DIR = Path(__file__).resolve().parent
KNOWN_EXTS = {".md", ".json"}
KNOWN_KEYS = {
    "keywords", "exclude_keywords", "search_in", "max_age_days", "sort_by", "max_items",
    "max_per_source", "max_per_author", "blocked_authors", "categories",
    "request_delay_seconds", "archive_max_age_days", "markdown_group_by_category", "sources",
}

EXIT_NO_FETCH = 1
EXIT_NO_MATCH = 2
EXIT_WRITE_ERROR = 3


def load_config(path: str) -> dict:
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Arquivo de configuração não encontrado: {config_path}")
    with config_path.open("r", encoding="utf-8") as file:
        return json.load(file)


COMMON_SOURCE_KEYS = {"enabled", "min_score", "filter_keywords", "category",
                      "max_per_source", "ignore_author_limit"}
SOURCE_KEYS = {
    "hackernews": {"feeds"},
    "devto": {"tags", "per_page"},
    "tabnews": {"strategies", "pages", "per_page"},
    "lobsters": {"feeds", "pages"},
    "github": {"per_page", "queries"},
    "stackoverflow": {"site", "sort", "pagesize", "tags"},
    "rss": {"per_feed_limit", "feeds"},
}
FEED_KEYS = {  # fontes cujos feeds são objetos (no Lobsters, são só nomes)
    "hackernews": {"tag", "category", "pages"},
    "rss": {"name", "url", "category", "prefix_title"},
}
SEARCH_FIELDS = {"title", "tags", "summary"}


def validate_config(config: dict) -> None:
    if not isinstance(config, dict) or not isinstance(config.get("sources"), dict):
        raise ValueError("config.json precisa ser um objeto com a chave 'sources'.")
    for key in sorted(set(config) - KNOWN_KEYS):
        print(f"Aviso: chave desconhecida no config: {key}")

    max_age = config.get("max_age_days")
    if isinstance(max_age, bool) or not isinstance(max_age, int) or max_age < 1:
        raise ValueError("max_age_days deve ser um número inteiro maior que zero.")
    if config.get("sort_by", "date") not in ("date", "score"):
        raise ValueError("sort_by deve ser 'date' ou 'score'.")
    for name in sorted(set(config.get("search_in", [])) - SEARCH_FIELDS):
        print(f"Aviso: campo desconhecido em search_in: {name}")

    for name, cfg in config["sources"].items():
        if name not in FETCHERS:
            print(f"Aviso: fonte sem implementação: {name}")
            continue
        if not isinstance(cfg, dict):
            continue
        for key in sorted(set(cfg) - COMMON_SOURCE_KEYS - SOURCE_KEYS.get(name, set())):
            print(f"Aviso: chave desconhecida em sources.{name}: {key}")
        if name in FEED_KEYS:
            for feed in cfg.get("feeds") or []:
                if not isinstance(feed, dict):
                    raise ValueError(f"sources.{name}.feeds: cada feed deve ser um objeto.")
                for key in sorted(set(feed) - FEED_KEYS[name]):
                    print(f"Aviso: chave desconhecida em sources.{name}.feeds: {key}")
                if name == "rss" and not (feed.get("name") and feed.get("url")):
                    raise ValueError("sources.rss.feeds: todo feed precisa de 'name' e 'url'.")


def output_path(base: str, ext: str) -> Path:
    """Acrescenta a extensão sem engolir pontos do nome (digest-2026.11.29 -> digest-2026.11.29.md)."""
    path = Path(base)
    name = path.stem if path.suffix.lower() in KNOWN_EXTS else path.name
    return path.with_name(name + ext)


def apply_overrides(config: dict, sources: str | None, categories: str | None) -> None:
    if sources:
        wanted = {s.strip() for s in sources.split(",") if s.strip()}
        unknown = wanted - set(config["sources"])
        if unknown:
            raise ValueError(f"Fontes inexistentes no config: {', '.join(sorted(unknown))}")
        for name, cfg in config["sources"].items():
            if isinstance(cfg, dict):
                cfg["enabled"] = name in wanted
            else:
                config["sources"][name] = {"enabled": name in wanted}
    if categories:
        wanted = [c.strip() for c in categories.split(",") if c.strip()]
        for category in wanted:
            if category not in CATEGORY_LABELS:
                print(f"Aviso: categoria desconhecida: {category}")
        config["categories"] = wanted


def print_distribution(items: list[dict]) -> None:
    for source, count in Counter(i.get("source", "?") for i in items).most_common():
        print(f"  {source}: {count}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Coleta notícias de programação e carreira dev em várias fontes e exporta."
    )
    parser.add_argument("--config", default=str(BASE_DIR / "config.json"), help="Caminho do arquivo JSON de configuração.")
    parser.add_argument("--format", choices=["all", "md", "json"], default="all",
                        help="Formato de saída. Padrão: all.")
    parser.add_argument("--output", default=str(BASE_DIR / "data" / "news"),
                        help="Nome-base dos arquivos gerados. Padrão: data/news.")
    parser.add_argument("--accumulate", action="store_true",
                        help="No JSON, mescla com o arquivo existente em vez de sobrescrever.")
    parser.add_argument("--sources", help="Lista separada por vírgula; só essas fontes rodam.")
    parser.add_argument("--categories", help="Lista separada por vírgula; só essas categorias saem.")
    args = parser.parse_args()

    try:
        config = load_config(args.config)
        validate_config(config)
        apply_overrides(config, args.sources, args.categories)
    except (FileNotFoundError, ValueError) as error:
        print(f"Erro de configuração: {error}")
        return EXIT_NO_FETCH

    print("Buscando notícias nas fontes configuradas...")
    report = fetch_all_news(config)
    print(f"Itens recebidos das fontes: {len(report.items)}")

    if not report.items:
        print("Nenhum item recebido de nenhuma fonte. Arquivos existentes mantidos.")
        return EXIT_NO_FETCH

    filtered = filter_news(report.items, config)
    print(f"Itens após filtros: {len(filtered)}")
    print_distribution(filtered)

    if not filtered:
        print("Nenhum item correspondeu aos filtros. Arquivos existentes mantidos. "
              "Reduza min_score ou amplie keywords/max_age_days.")
        return EXIT_NO_MATCH

    try:
        if args.format in ("all", "md"):
            path = output_path(args.output, ".md")
            export_markdown(filtered, path, config.get("markdown_group_by_category", True),
                            report.failures)
            print(f"Markdown salvo em: {path.resolve()}")

        if args.format in ("all", "json"):
            path = output_path(args.output, ".json")
            total = export_json(filtered, path, accumulate=args.accumulate,
                                max_age_days=config.get("archive_max_age_days"))
            print(f"JSON salvo em: {path.resolve()} ({total} itens no arquivo)")
    except (OSError, RuntimeError) as error:
        print(f"Erro ao gravar: {error}")
        print("Se o arquivo estiver aberto em um editor, feche e rode de novo.")
        return EXIT_WRITE_ERROR

    if report.errors:
        print(f"\nRequisições com falha ({len(report.errors)}):")
        for error in report.errors:
            print(f"  - {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
