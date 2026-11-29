import csv
import json
from datetime import date
from pathlib import Path

CSV_FIELDS = ["title", "source", "score", "comments", "created_at", "url", "discussion_url", "tags"]


def export_csv(items: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for item in items:
            row = dict(item)
            row["tags"] = ";".join(item.get("tags", []))
            writer.writerow(row)


def export_markdown(items: list[dict], path: Path) -> None:
    """Digest legível: um item por linha, com fonte, pontos e link da discussão."""
    path.parent.mkdir(parents=True, exist_ok=True)
    sources = sorted({item.get("source", "") for item in items})

    with path.open("w", encoding="utf-8") as file:
        file.write(f"# DevNews — {date.today().isoformat()}\n\n")
        if not items:
            file.write("Nenhuma notícia encontrada.\n")
            return

        file.write(f"{len(items)} itens · fontes: {', '.join(sources)}\n\n")
        for index, item in enumerate(items, start=1):
            file.write(f"{index}. [{item.get('title') or 'Sem título'}]({item.get('url', '')})\n")

            meta = [item.get("source", ""), f"{item.get('score', 0)} pts",
                    f"{item.get('comments', 0)} comentários"]
            if item.get("created_at"):
                meta.append(item["created_at"][:10])
            if item.get("tags"):
                meta.append(", ".join(item["tags"]))
            line = " · ".join(part for part in meta if part)

            if item.get("discussion_url") and item["discussion_url"] != item.get("url"):
                line += f" · [discussão]({item['discussion_url']})"
            file.write(f"   {line}\n\n")


def export_json(items: list[dict], path: Path, accumulate: bool = False) -> int:
    """Grava JSON. Com accumulate=True, mescla com o arquivo existente (sem duplicar URLs)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    merged = {item["url"]: item for item in items if item.get("url")}

    if accumulate and path.exists():
        try:
            with path.open("r", encoding="utf-8") as file:
                for old in json.load(file):
                    merged.setdefault(old.get("url"), old)
        except (json.JSONDecodeError, OSError, AttributeError):
            print(f"Aviso: não foi possível ler o acervo existente em {path}; será sobrescrito.")

    result = sorted(merged.values(), key=lambda i: i.get("created_at", ""), reverse=True)
    with path.open("w", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
    return len(result)
