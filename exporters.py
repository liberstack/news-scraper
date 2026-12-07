import csv
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from utils import CATEGORY_LABELS, atomic_open, item_key, merge_also_in

CSV_FIELDS = ["title", "source", "category", "score", "comments", "created_at",
              "author", "url", "discussion_url", "also_in", "tags"]
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(value):
    """Neutraliza injeção de fórmula (Excel/Sheets) em texto vindo de terceiros."""
    if isinstance(value, str) and value.startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


def export_csv(items: list[dict], path: Path) -> None:
    with atomic_open(path, newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for item in items:
            row = dict(item)
            row["tags"] = ";".join(item.get("tags", []))
            row["also_in"] = " | ".join(
                f"{a.get('source', '')}: {a.get('url', '')}" for a in item.get("also_in", []))
            writer.writerow({key: csv_safe(value) for key, value in row.items()})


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


def export_markdown(items: list[dict], path: Path, group_by_category: bool = True) -> None:
    """Digest legível, agrupado por categoria (notícias, releases, projetos, tutoriais, carreira...)."""
    with atomic_open(path, encoding="utf-8", newline="\n") as file:
        file.write(f"# DevNews — {date.today().isoformat()}\n\n")
        if not items:
            file.write("Nenhuma notícia encontrada.\n")
            return

        sources = sorted({item.get("source", "") for item in items})
        file.write(f"{len(items)} itens · {len(sources)} fontes: {', '.join(sources)}\n\n")

        if not group_by_category:
            for index, item in enumerate(items, start=1):
                file.write(_item_lines(index, item))
            return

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


def export_json(items: list[dict], path: Path, accumulate: bool = False,
                max_age_days: int | None = None) -> int:
    """Grava JSON de forma atômica. Com accumulate=True mescla com o arquivo existente,
    deduplicando pela mesma chave do scraper. max_age_days poda itens velhos do acervo."""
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
        result = [i for i in result if not i.get("created_at") or i["created_at"] >= limit]

    result.sort(key=lambda i: i.get("created_at", ""), reverse=True)
    with atomic_open(path, encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
    return len(result)
