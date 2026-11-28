
import re


def normalize(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").lower()).strip()


def filter_jobs(jobs: list[dict], config: dict) -> list[dict]:
    keywords = [
        normalize(word)
        for word in config.get("keywords", [])
        if word.strip()
    ]

    locations = [
        normalize(place)
        for place in config.get("locations", [])
        if place.strip()
    ]

    include_remote = config.get("include_remote", True)

    selected = []

    for job in jobs:
        title = normalize(job.get("title", ""))
        location = normalize(job.get("location", ""))
        description = normalize(job.get("description", ""))

        searchable = f"{title} {description}"

        if keywords and not any(
            keyword in searchable for keyword in keywords
        ):
            continue

        if locations:
            location_match = any(
                place in location for place in locations
            )

            remote_match = (
                include_remote and job.get("remote", False)
            )

            if not (location_match or remote_match):
                continue

        selected.append(job)

    # Converte os valores para texto antes de ordenar.
    selected.sort(
        key=lambda item: str(item.get("created_at") or ""),
        reverse=True
    )

    return selected
