import re
from typing import Any, Dict, List
from scraper import BASE_URL, _soup_to_listing, fetch_url_html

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


def scan_matching_jobs(
    already_applied_ids: set,
    limit: int = 10,
    check_emails: bool = False,
) -> List[Dict[str, Any]]:
    """Zero-token keyword scan of latest jobsinsingapore.in listings."""
    matches: List[Dict[str, Any]] = []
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
                entry: Dict[str, Any] = {"job_id": job_id, "title": title, "url": full_url, "emails": []}
                if check_emails:
                    try:
                        detail_soup = fetch_url_html(f"{BASE_URL}?jobid={job_id}", timeout=15)
                        listing = _soup_to_listing(job_id, full_url, detail_soup, [])
                        entry["emails"] = listing.emails
                    except Exception:
                        pass
                matches.append(entry)
                if len(matches) >= limit:
                    return matches

    return matches
