"""Testes offline: nenhuma requisição de rede."""
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

import main


def ago(days=0):
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def item(title="Python 4 lançado", url="https://exemplo.com/a", source="Hacker News",
         source_key="hackernews", score=100, days=0, **extra):
    return main.make_item(source_key, title, url, ago(days), score, source_name=source, **extra)


@pytest.fixture
def config():
    return {
        "keywords": ["python", "api"],
        "exclude_keywords": ["nft"],
        "search_in": ["title", "tags"],
        "max_age_days": 7,
        "sources": {"hackernews": {"enabled": True, "min_score": 40}},
    }


class FakeResponse:
    def __init__(self, payload=None, content=b"", status=200):
        self._payload = payload
        self.content = content
        self.status_code = status
        self.headers = {}
        self.url = "https://fake.test"
        self.text = ""

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Client Error", response=self)


class FakeSession:
    """Session falsa: handler(url, params) devolve uma FakeResponse."""

    def __init__(self, handler):
        self.handler = handler

    def request(self, method, url, headers=None, **kwargs):
        return self.handler(url, kwargs.get("params") or {})


def make_ctx(handler):
    return main.FetchContext(FakeSession(handler), {"request_delay_seconds": 0, "max_age_days": 7})


# ---------------------------------------------------------------- utilitários

@pytest.mark.parametrize("value", [0, "1970-01-01T00:00:00Z", "Thu, 01 Jan 1970 00:00:00 GMT"])
def test_to_iso_aceita_varios_formatos(value):
    assert main.to_iso(value) == "1970-01-01T00:00:00Z"


def test_to_iso_invalido():
    assert main.to_iso("ontem") == ""


def test_urls():
    url = "http://www.exemplo.com/x/?utm_source=a&id=1"
    assert main.normalize_url(url) == "https://exemplo.com/x?id=1"
    assert main.clean_url(url) == "http://www.exemplo.com/x/?id=1"


def test_le_rss_e_atom():
    rss = b"<rss><channel><item><title>T</title><link>https://a.com</link></item></channel></rss>"
    atom = (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>U</title>'
            b'<link href="https://b.com"/></entry></feed>')
    assert main.parse_feed(rss)[0]["url"] == "https://a.com"
    assert main.parse_feed(atom)[0]["url"] == "https://b.com"


def test_prefixo_de_release_nao_repete():
    assert main.prefix_title("Release: TypeScript", "TypeScript 7.1") == "Release: TypeScript 7.1"
    assert main.prefix_title("Release: Vite", "v8.4.1") == "Release: Vite v8.4.1"


# ---------------------------------------------------------------- filtros e limites

def test_filtros(config):
    items = [
        item("Nova API pública", "https://a.com"),
        item("APIs em Python", "https://b.com"),
        item("Python NFT", "https://c.com"),
        item("Receita de bolo", "https://d.com"),
        item("Python velho", "https://e.com", days=30),
        item("Python pouco votado", "https://f.com", score=1),
    ]
    assert {i["url"] for i in main.filter_news(items, config)} == {"https://a.com", "https://b.com"}


def test_item_sem_data_ou_sem_link_e_descartado(config):
    sem_data = item("Python sem data", "https://a.com")
    sem_data["created_at"] = ""
    sem_link = item("Python sem link", "")
    ok = item("Python ok", "https://b.com")
    assert [i["url"] for i in main.filter_news([sem_data, sem_link, ok], config)] == ["https://b.com"]


def test_dedupe_registra_outra_fonte(config):
    items = [
        item(url="https://exemplo.com/a"),
        item(url="https://www.exemplo.com/a/?utm_medium=x", source="Lobsters", source_key="lobsters"),
    ]
    result = main.filter_news(items, config)
    assert len(result) == 1
    assert result[0]["also_in"][0]["source"] == "Lobsters"


def test_dedupe_mantem_categoria_do_show_hn(config):
    """O Algolia pode devolver o Show HN também em 'story': vale a categoria mais específica."""
    show = item("Show HN: API em Python", "https://x.com", score=80, category="projeto")
    story = item("Show HN: API em Python", "https://x.com", score=80, category="noticia")
    result = main.filter_news([show, story], config)
    assert len(result) == 1
    assert result[0]["category"] == "projeto"


def test_limite_por_autor(config):
    config["max_per_author"] = 1
    items = [item(url=f"https://exemplo.com/{n}", author="ana") for n in range(3)]
    assert len(main.filter_news(items, config)) == 1


def test_apply_limits_por_fonte_e_autor():
    config = {"max_per_author": 1, "max_per_source": 10}
    items = [
        item(url="https://a.com/1", score=30, author="ana"),
        item(url="https://a.com/2", score=20, author="bia"),
        item(url="https://a.com/3", score=10, author="caio"),
        item(url="https://r.com/1", source="Release: X", source_key="rss", score=0, author="bot"),
        item(url="https://r.com/2", source="Release: Y", source_key="rss", score=0, author="bot"),
    ]

    sources_cfg = {"hackernews": {"max_per_source": 2}, "rss": {"ignore_author_limit": True}}
    urls = {i["url"] for i in main.apply_limits(items, config, sources_cfg)}
    assert urls == {"https://a.com/1", "https://a.com/2", "https://r.com/1", "https://r.com/2"}

    # sem ignore_author_limit, o mesmo "bot" só passa uma vez
    kept = main.apply_limits(items, config, {})
    assert len([i for i in kept if i["source_key"] == "rss"]) == 1


# ---------------------------------------------------------------- coleta (respostas fixas)

def test_parser_hackernews():
    created = int(datetime.now(timezone.utc).timestamp())

    def handler(url, params):
        assert params["tags"] == "show_hn"
        return FakeResponse({"nbPages": 1, "hits": [
            {"title": "Show HN: Meu app", "url": "https://app.com", "objectID": "42",
             "points": 80, "num_comments": 5, "created_at_i": created, "author": "ana"},
            {"title": None, "objectID": "43"},
        ]})

    found = main.fetch_hackernews(make_ctx(handler), {
        "min_score": 10, "feeds": [{"tag": "show_hn", "category": "projeto", "pages": 1}]})
    assert len(found) == 1
    assert found[0]["category"] == "projeto"
    assert found[0]["discussion_url"] == "https://news.ycombinator.com/item?id=42"
    assert (found[0]["score"], found[0]["comments"]) == (80, 5)


def test_parser_devto_aceita_tag_list_em_texto_e_em_lista():
    def handler(url, params):
        return FakeResponse([
            {"title": "Minha carreira", "url": "https://dev.to/a", "published_at": ago(1),
             "public_reactions_count": 30, "comments_count": 2,
             "tag_list": "python, career", "user": {"name": "Ana"}, "description": "Resumo"},
            {"title": "Guia", "url": "https://dev.to/b", "published_at": ago(1),
             "public_reactions_count": 25, "comments_count": 0,
             "tag_list": ["python"], "user": {"username": "bia"}},
        ])

    found = main.fetch_devto(make_ctx(handler), {"tags": ["python"]})
    assert [i["category"] for i in found] == ["carreira", "tutorial"]
    assert found[0]["tags"] == ["python", "career"]
    assert found[1]["author"] == "bia"


def test_parser_lobsters():
    def handler(url, params):
        assert url == "https://lobste.rs/hottest.json"
        return FakeResponse([{
            "title": "Meu projeto", "url": "", "comments_url": "https://lobste.rs/s/abc",
            "created_at": ago(1), "score": 12, "comment_count": 3,
            "tags": ["show", "python"], "submitter_user": "ana"}])

    found = main.fetch_lobsters(make_ctx(handler), {"feeds": ["hottest"], "pages": 1})
    assert found[0]["category"] == "projeto"
    assert found[0]["url"] == "https://lobste.rs/s/abc"
    assert found[0]["author"] == "ana"


def test_falha_de_requisicao_registra_o_link():
    ctx = make_ctx(lambda url, params: FakeResponse(status=404))
    feeds = [{"name": "Blog X", "url": "https://x.com/feed.xml"}]
    assert main.fetch_rss(ctx, {"feeds": feeds}) == []
    failure = ctx.failures[0]
    assert failure["label"] == "rss/Blog X"
    assert failure["url"] == "https://x.com/feed.xml"
    assert "404" in failure["error"]


def test_fonte_com_erro_nao_derruba_as_outras(monkeypatch):
    def quebra(ctx, cfg):
        raise RuntimeError("fora do ar")

    monkeypatch.setitem(main.FETCHERS, "devto", quebra)
    monkeypatch.setitem(main.FETCHERS, "hackernews", lambda ctx, cfg: [item()])
    report = main.fetch_all_news({"sources": {"devto": {}, "hackernews": {}}}, session=object())
    assert len(report.items) == 1
    assert len(report.errors) == 1
    assert report.failures[0]["label"] == "devto"


# ---------------------------------------------------------------- exportação

def test_markdown_com_rodape_de_falhas(tmp_path):
    path = tmp_path / "n.md"
    failures = [{"label": "rss/Blog [X]", "url": "https://x.com/feed.xml", "error": "HTTPError: 404"}]
    main.export_markdown([item("Python 4 [beta]", "https://a.com/x")], path, True, failures)
    text = path.read_text(encoding="utf-8")
    assert "[Python 4 \\[beta\\]](https://a.com/x)" in text
    assert "## Fontes com falha (1)" in text
    assert "[rss/Blog \\[X\\]](https://x.com/feed.xml): HTTPError: 404" in text
    assert text.index("## Fontes com falha") > text.index("https://a.com/x")


def test_markdown_sem_falhas_nao_tem_rodape(tmp_path):
    path = tmp_path / "n.md"
    main.export_markdown([item()], path, False)
    text = path.read_text(encoding="utf-8")
    assert "1. [Python 4 lançado](https://exemplo.com/a)" in text
    assert "Fontes com falha" not in text


def test_json_acumula_e_poda(tmp_path):
    path = tmp_path / "n.json"
    main.export_json([item(url="https://velho.com", days=40)], path)
    total = main.export_json([item(url="https://novo.com")], path, accumulate=True, max_age_days=30)
    assert total == 1
    assert json.loads(path.read_text(encoding="utf-8"))[0]["url"] == "https://novo.com"


def test_json_poda_item_sem_data(tmp_path):
    path = tmp_path / "n.json"
    sem_data = item(url="https://sem-data.com")
    sem_data["created_at"] = ""
    main.export_json([sem_data], path)
    total = main.export_json([item(url="https://novo.com")], path, accumulate=True, max_age_days=30)
    assert total == 1


def test_json_corrompido_nao_e_sobrescrito(tmp_path):
    path = tmp_path / "n.json"
    path.write_text("{quebrado", encoding="utf-8")
    with pytest.raises(RuntimeError):
        main.export_json([item()], path, accumulate=True)
    assert path.read_text(encoding="utf-8") == "{quebrado"


# ---------------------------------------------------------------- configuração

def test_config_json_do_projeto_e_consistente(capsys):
    config = main.load_config(str(Path(main.__file__).with_name("config.json")))
    main.validate_config(config)
    assert "Aviso" not in capsys.readouterr().out
    github = config["sources"]["github"]
    for query in github["queries"]:
        stars = int(re.search(r"stars:>(\d+)", query).group(1))
        assert stars >= github["min_score"], f"query descartada pelo min_score: {query}"


def test_validate_config_avisa_chave_aninhada(capsys):
    main.validate_config({"max_age_days": 7, "sources": {"hackernews": {"filter_keyword": True}}})
    assert "filter_keyword" in capsys.readouterr().out


@pytest.mark.parametrize("value", [None, 0, "7"])
def test_validate_config_exige_max_age_days(value):
    with pytest.raises(ValueError):
        main.validate_config({"max_age_days": value, "sources": {}})


def test_validate_config_feed_rss_precisa_de_nome_e_url():
    config = {"max_age_days": 7, "sources": {"rss": {"feeds": [{"name": "Sem URL"}]}}}
    with pytest.raises(ValueError):
        main.validate_config(config)


# ---------------------------------------------------------------- execução completa

def test_execucao_completa(tmp_path, monkeypatch):
    monkeypatch.setitem(main.FETCHERS, "hackernews", lambda ctx, cfg: [item()])
    monkeypatch.setattr(sys, "argv", ["main.py", "--sources", "hackernews",
                                      "--output", str(tmp_path / "data" / "news")])
    assert main.main() == 0
    assert {p.name for p in (tmp_path / "data").iterdir()} == {"news.md", "news.json"}


def test_execucao_com_falha_gera_rodape(tmp_path, monkeypatch):
    def quebra(ctx, cfg):
        raise RuntimeError("fora do ar")

    monkeypatch.setitem(main.FETCHERS, "devto", quebra)
    monkeypatch.setitem(main.FETCHERS, "hackernews", lambda ctx, cfg: [item()])
    monkeypatch.setattr(sys, "argv", ["main.py", "--sources", "hackernews,devto",
                                      "--output", str(tmp_path / "news")])
    assert main.main() == 0
    text = (tmp_path / "news.md").read_text(encoding="utf-8")
    assert "## Fontes com falha (1)" in text
    assert "devto" in text
