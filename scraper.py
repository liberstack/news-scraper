import time
import requests

TIMEOUT = 20
HEADERS = {"User-Agent": "JobScraper/1.0 (personal job-search project)"}


def fetch_arbeitnow(session: requests.Session, config: dict) -> list[dict]:
    """Consulta a API pública do Arbeitnow. A API pode retornar vagas de várias regiões."""
    url = "https://www.arbeitnow.com/api/job-board-api"
    response = session.get(url, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    payload = response.json()

    jobs = []
    for item in payload.get("data", []):
        jobs.append({
            "title": item.get("title", ""),
            "company": item.get("company_name", ""),
            "location": item.get("location", ""),
            "description": item.get("description", ""),
            "url": item.get("url", ""),
            "source": "Arbeitnow",
            "remote": bool(item.get("remote", False)),
            "created_at": item.get("created_at", ""),
        })
    return jobs


def fetch_remotive(session: requests.Session, config: dict) -> list[dict]:
    """Consulta a API pública da Remotive, focada em trabalho remoto."""
    url = "https://remotive.com/api/remote-jobs"
    terms = config.get("keywords", [])
    params = {}
    if terms:
        # A Remotive aceita uma consulta textual; usamos os primeiros termos.
        params["search"] = " ".join(terms[:3])

    response = session.get(url, params=params, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    payload = response.json()

    jobs = []
    for item in payload.get("jobs", []):
        jobs.append({
            "title": item.get("title", ""),
            "company": item.get("company_name", ""),
            "location": item.get("candidate_required_location", "Remote"),
            "description": item.get("description", ""),
            "url": item.get("url", ""),
            "source": "Remotive",
            "remote": True,
            "created_at": item.get("publication_date", ""),
        })
    return jobs


def fetch_all_jobs(config: dict) -> list[dict]:
    sources = config.get("sources", {})
    jobs = []
    seen_urls = set()

    with requests.Session() as session:
        fetchers = {
            "arbeitnow": fetch_arbeitnow,
            "remotive": fetch_remotive,
        }

        for source_name, enabled in sources.items():
            if not enabled:
                continue
            fetcher = fetchers.get(source_name)
            if not fetcher:
                print(f"Fonte ignorada (não implementada): {source_name}")
                continue

            try:
                print(f"- Consultando {source_name}...")
                results = fetcher(session, config)
                for job in results:
                    url = job.get("url", "").strip()
                    key = url or (
                        job.get("title", "").lower(),
                        job.get("company", "").lower()
                    )
                    if key not in seen_urls:
                        seen_urls.add(key)
                        jobs.append(job)
                time.sleep(1)  # reduz a frequência de requisições
            except requests.RequestException as error:
                print(f"  Não foi possível consultar {source_name}: {error}")
            except (ValueError, KeyError) as error:
                print(f"  Resposta inesperada de {source_name}: {error}")

    return jobs
