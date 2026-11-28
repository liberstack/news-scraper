import argparse
from pathlib import Path

from scraper import fetch_all_jobs
from filters import filter_jobs
from exporters import export_csv, export_txt


def load_config(path: str) -> dict:
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Arquivo de configuração não encontrado: {config_path}")
    with config_path.open("r", encoding="utf-8") as file:
        import json
        return json.load(file)


def main():
    parser = argparse.ArgumentParser(
        description="Pesquisa vagas públicas e exporta os resultados para CSV e/ou TXT."
    )
    parser.add_argument("--config", default="config.json", help="Caminho do arquivo JSON de configuração.")
    parser.add_argument("--format", choices=["both", "csv", "txt"], default="both",
                        help="Formato de saída. Padrão: both.")
    parser.add_argument("--output", default="results", help="Prefixo/nome-base dos arquivos gerados.")
    args = parser.parse_args()

    config = load_config(args.config)
    print("Buscando vagas nas fontes configuradas...")

    jobs = fetch_all_jobs(config)
    print(f"Vagas recebidas das fontes: {len(jobs)}")

    filtered = filter_jobs(jobs, config)
    print(f"Vagas após filtros: {len(filtered)}")

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)

    if args.format in ("both", "csv"):
        csv_path = output.with_suffix(".csv")
        export_csv(filtered, csv_path)
        print(f"CSV salvo em: {csv_path.resolve()}")

    if args.format in ("both", "txt"):
        txt_path = output.with_suffix(".txt")
        export_txt(filtered, txt_path)
        print(f"TXT salvo em: {txt_path.resolve()}")

    if not filtered:
        print("Nenhuma vaga correspondeu aos filtros. Tente ampliar as palavras-chave ou a localização.")


if __name__ == "__main__":
    main()
