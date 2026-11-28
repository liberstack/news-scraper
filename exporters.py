import csv
from pathlib import Path

FIELDS = ["title", "company", "location", "source", "created_at", "url"]


def export_csv(jobs: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(jobs)


def export_txt(jobs: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as file:
        if not jobs:
            file.write("Nenhuma vaga encontrada.\\n")
            return

        for index, job in enumerate(jobs, start=1):
            file.write(f"{index}. {job.get('title', 'Sem título')}\\n")
            file.write(f"   Empresa: {job.get('company', 'Não informada')}\\n")
            file.write(f"   Local: {job.get('location', 'Não informado')}\\n")
            file.write(f"   Fonte: {job.get('source', '')}\\n")
            file.write(f"   Publicação: {job.get('created_at', '')}\\n")
            file.write(f"   Link: {job.get('url', '')}\\n")
            file.write("-" * 72 + "\\n")
