import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from exporters import export_csv, export_json, export_markdown
from filters import filter_news
from scraper import FETCHERS, fetch_all_news
from utils import CATEGORY_LABELS

KNOWN_EXTS = {".md", ".csv", ".json"}
KNOWN_KEYS = {
    "keywords", "exclude_keywords", "search_in", "max_age_days", "sort_by", "max_items",
    "max_per_source", "max_per_author", "blocked_authors", "categories", "devto_tags",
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


def validate_config(config: dict) -> None:
    if not isinstance(config, dict) or not isinstance(config.get("sources"), dict):
        raise ValueError("config.json precisa ser um objeto com a chave 'sources'.")
    for key in sorted(set(config) - KNOWN_KEYS):
        print(f"Aviso: chave desconhecida no config: {key}")
    for name in config["sources"]:
        if name not in FETCHERS:
            print(f"Aviso: fonte sem implementação: {name}")
    if config.get("sort_by", "date") not in ("date", "score"):
        raise ValueError("sort_by deve ser 'date' ou 'score'.")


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
    parser.add_argument("--config", default="config.json", help="Caminho do arquivo JSON de configuração.")
    parser.add_argument("--format", choices=["all", "md", "csv", "json"], default="all",
                        help="Formato de saída. Padrão: all.")
    parser.add_argument("--output", default="news", help="Nome-base dos arquivos gerados.")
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
            export_markdown(filtered, path, config.get("markdown_group_by_category", True))
            print(f"Markdown salvo em: {path.resolve()}")

        if args.format in ("all", "csv"):
            path = output_path(args.output, ".csv")
            export_csv(filtered, path)
            print(f"CSV salvo em: {path.resolve()}")

        if args.format in ("all", "json"):
            path = output_path(args.output, ".json")
            total = export_json(filtered, path, accumulate=args.accumulate,
                                max_age_days=config.get("archive_max_age_days"))
            print(f"JSON salvo em: {path.resolve()} ({total} itens no arquivo)")
    except (OSError, RuntimeError) as error:
        print(f"Erro ao gravar: {error}")
        print("Se o arquivo estiver aberto no Excel ou editor, feche e rode de novo.")
        return EXIT_WRITE_ERROR

    if report.errors:
        print(f"\nRequisições com falha ({len(report.errors)}):")
        for error in report.errors:
            print(f"  - {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
