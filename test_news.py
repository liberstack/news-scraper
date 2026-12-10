"""Testes offline: nenhuma requisição de rede."""
import csv
import json
import sys
from datetime import datetime, timedelta, timezone

import pytest
from openpyxl import load_workbook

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


@pytest.mark.parametrize("value", [0, "1970-01-01T00:00:00Z", "Thu, 01 Jan 1970 00:00:00 GMT"])
def test_to_iso_aceita_varios_formatos(value):
    assert main.to_iso(value) == "1970-01-01T00:00:00Z"


def test_to_iso_invalido():
    assert main.to_iso("ontem") == ""


def test_urls():
    url = "http://www.exemplo.com/x/?utm_source=a&id=1"
    assert main.normalize_url(url) == "https://exemplo.com/x?id=1"
    assert main.clean_url(url) == "http://www.exemplo.com/x/?id=1"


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


def test_dedupe_registra_outra_fonte(config):
    items = [
        item(url="https://exemplo.com/a"),
        item(url="https://www.exemplo.com/a/?utm_medium=x", source="Lobsters", source_key="lobsters"),
    ]
    result = main.filter_news(items, config)
    assert len(result) == 1
    assert result[0]["also_in"][0]["source"] == "Lobsters"


def test_limite_por_autor(config):
    config["max_per_author"] = 1
    items = [item(url=f"https://exemplo.com/{n}", author="ana") for n in range(3)]
    assert len(main.filter_news(items, config)) == 1


def test_le_rss_e_atom():
    rss = b"<rss><channel><item><title>T</title><link>https://a.com</link></item></channel></rss>"
    atom = (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>U</title>'
            b'<link href="https://b.com"/></entry></feed>')
    assert main.parse_feed(rss)[0]["url"] == "https://a.com"
    assert main.parse_feed(atom)[0]["url"] == "https://b.com"


def test_prefixo_de_release_nao_repete():
    assert main.prefix_title("Release: TypeScript", "TypeScript 7.1") == "Release: TypeScript 7.1"
    assert main.prefix_title("Release: Vite", "v8.4.1") == "Release: Vite v8.4.1"


def test_fonte_com_erro_nao_derruba_as_outras(monkeypatch):
    def quebra(ctx, cfg):
        raise RuntimeError("fora do ar")

    monkeypatch.setitem(main.FETCHERS, "devto", quebra)
    monkeypatch.setitem(main.FETCHERS, "hackernews", lambda ctx, cfg: [item()])
    report = main.fetch_all_news({"sources": {"devto": {}, "hackernews": {}}}, session=object())
    assert len(report.items) == 1
    assert len(report.errors) == 1


def test_planilhas_neutralizam_formulas(tmp_path):
    items = [item("=HYPERLINK(1)")]
    main.export_csv(items, tmp_path / "n.csv")
    main.export_xlsx(items, tmp_path / "n.xlsx")

    with (tmp_path / "n.csv").open(encoding="utf-8-sig", newline="") as file:
        assert next(csv.DictReader(file))["title"] == "'=HYPERLINK(1)"
    cell = load_workbook(tmp_path / "n.xlsx").active["A2"]
    assert (cell.value, cell.data_type) == ("=HYPERLINK(1)", "s")


def test_json_acumula_e_poda(tmp_path):
    path = tmp_path / "n.json"
    main.export_json([item(url="https://velho.com", days=40)], path)
    total = main.export_json([item(url="https://novo.com")], path, accumulate=True, max_age_days=30)
    assert total == 1
    assert json.loads(path.read_text(encoding="utf-8"))[0]["url"] == "https://novo.com"


def test_json_corrompido_nao_e_sobrescrito(tmp_path):
    path = tmp_path / "n.json"
    path.write_text("{quebrado", encoding="utf-8")
    with pytest.raises(RuntimeError):
        main.export_json([item()], path, accumulate=True)
    assert path.read_text(encoding="utf-8") == "{quebrado"


def test_execucao_completa(tmp_path, monkeypatch):
    monkeypatch.setitem(main.FETCHERS, "hackernews", lambda ctx, cfg: [item()])
    monkeypatch.setattr(sys, "argv", ["main.py", "--sources", "hackernews",
                                      "--output", str(tmp_path / "data" / "news")])
    assert main.main() == 0
    assert {p.name for p in (tmp_path / "data").iterdir()} == {
        "news.md", "news.csv", "news.xlsx", "news.json"}
