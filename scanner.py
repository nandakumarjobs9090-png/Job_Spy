import re
from typing import Dict, List
from scraper import fetch_url_html

SEARCH_URLS = [
    "https://jobsinsingapore.in/job-search",
    "https://jobsinsingapore.in/",
]

TARGET_KEYWORDS = (
    "integration",
    "forward deployed",
    "solutions",
    "network",
    "support engineer",
    "application support",
    "technical support",
    "implementation",
    "cloud",
    "aws",
    "api",
    "python",
    "devops",
    "system engineer",
    "it engineer",
    "software",
)


def scan_matching_jobs(already_applied_ids: set, limit: int = 10) -> List[Dict[str, str]]:
    """Zero-token keyword scan of latest jobsinsingapore.in listings."""
    matches: List[Dict[str, str]] = []
    seen_ids = set()

    for url in SEARCH_URLS:
        try:
            soup = fetch_url_html(url, timeout=20)
        except Exception:
            continue

        for a in soup.find_all("a", href=True):
            href = a["href"]
            m = re.search(r"jobid=(\d+)", href, re.IGNORECASE)
            if not m:
                continue
            job_id = m.group(1)
            if job_id in seen_ids or job_id in already_applied_ids:
                continue

            title = a.get_text(" ", strip=True)
            if len(title) < 4:
                continue

            lower = title.lower()
            if any(kw in lower for kw in TARGET_KEYWORDS):
                seen_ids.add(job_id)
                full_url = href if href.startswith("http") else f"https://jobsinsingapore.in/{href.lstrip('/')}"
                matches.append({"job_id": job_id, "title": title, "url": full_url})
                if len(matches) >= limit:
                    return matches

    return matches
