import argparse
import json
from pathlib import Path

from scraper import fetch_all_news
from filters import filter_news
from exporters import export_csv, export_markdown, export_json


def load_config(path: str) -> dict:
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Arquivo de configuração não encontrado: {config_path}")
    with config_path.open("r", encoding="utf-8") as file:
        return json.load(file)


def main():
    parser = argparse.ArgumentParser(
        description="Coleta notícias de desenvolvimento (HN, dev.to, TabNews, Lobsters) e exporta."
    )
    parser.add_argument("--config", default="config.json", help="Caminho do arquivo JSON de configuração.")
    parser.add_argument("--format", choices=["all", "md", "csv", "json"], default="all",
                        help="Formato de saída. Padrão: all.")
    parser.add_argument("--output", default="news", help="Nome-base dos arquivos gerados.")
    parser.add_argument("--accumulate", action="store_true",
                        help="No JSON, mescla com o arquivo existente em vez de sobrescrever.")
    args = parser.parse_args()

    config = load_config(args.config)
    print("Buscando notícias nas fontes configuradas...")

    items = fetch_all_news(config)
    print(f"Itens recebidos das fontes: {len(items)}")

    filtered = filter_news(items, config)
    print(f"Itens após filtros: {len(filtered)}")

    output = Path(args.output)

    if args.format in ("all", "md"):
        path = output.with_suffix(".md")
        export_markdown(filtered, path)
        print(f"Markdown salvo em: {path.resolve()}")

    if args.format in ("all", "csv"):
        path = output.with_suffix(".csv")
        export_csv(filtered, path)
        print(f"CSV salvo em: {path.resolve()}")

    if args.format in ("all", "json"):
        path = output.with_suffix(".json")
        total = export_json(filtered, path, accumulate=args.accumulate)
        print(f"JSON salvo em: {path.resolve()} ({total} itens no arquivo)")

    if not filtered:
        print("Nenhum item correspondeu aos filtros. Reduza min_score ou amplie keywords/max_age_days.")


if __name__ == "__main__":
    main()
