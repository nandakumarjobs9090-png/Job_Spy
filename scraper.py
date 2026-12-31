import hashlib
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import List, Optional
import requests
from bs4 import BeautifulSoup

BASE_URL = "https://jobsinsingapore.in/job-details"
EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
IGNORED_EMAIL_DOMAINS = {"jobsinsingapore.in", "example.com", "sentry.io", "wixpress.com"}
IGNORED_EMAIL_PREFIXES = (
    "dataprotection", "sg.dataprotection", "privacy", "dpo", "pdpa",
    "noreply", "no-reply", "donotreply", "unsubscribe", "legal", "compliance",
)


@dataclass
class JobListing:
    job_id: str
    url: str
    title: str
    description: str
    emails: List[str]


def _clean_emails(candidates: List[str]) -> List[str]:
    clean: List[str] = []
    seen = set()
    for email in candidates:
        lower = email.lower().strip()
        local, _, domain = lower.partition("@")
        if domain in IGNORED_EMAIL_DOMAINS or lower in seen:
            continue
        if any(local.startswith(p) or p in local for p in IGNORED_EMAIL_PREFIXES):
            continue
        seen.add(lower)
        clean.append(email.strip())
    return clean


def extract_job_id(text: str) -> Optional[str]:
    """Extract a numeric Job ID from plain digits or a jobsinsingapore.in URL."""
    stripped = re.sub(r"^/\w+\s*", "", text).strip()
    if stripped.isdigit():
        return stripped
    match = re.search(r"jobsinsingapore\.in/[^\s]*jobid=(\d+)", stripped, re.IGNORECASE)
    if match:
        return match.group(1)
    if re.fullmatch(r"\d{4,8}", stripped):
        return stripped
    return None


def extract_url(text: str) -> Optional[str]:
    match = URL_RE.search(text)
    return match.group(0).rstrip(".,);]") if match else None


def fetch_url_html(url: str, timeout: int = 20) -> BeautifulSoup:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
    }
    resp = requests.get(url, headers=headers, timeout=timeout)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "noscript", "ins"]):
        tag.decompose()
    return soup


def _fetch_wwr_from_rss(target_url: str, extra_emails: List[str]) -> Optional[JobListing]:
    """Fallback for weworkremotely.com 403s by reading WWR's public RSS feeds."""
    slug = target_url.split("?")[0].rstrip("/").rsplit("/", 1)[-1].lower()
    feeds = (
        "https://weworkremotely.com/categories/remote-customer-support-jobs.rss",
        "https://weworkremotely.com/categories/remote-devops-sysadmin-jobs.rss",
        "https://weworkremotely.com/categories/remote-programming-jobs.rss",
    )
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
    }
    for feed_url in feeds:
        try:
            resp = requests.get(feed_url, headers=headers, timeout=15)
            if not resp.ok:
                continue
            root = ET.fromstring(resp.text)
            for item in root.findall("./channel/item"):
                link = (item.findtext("link") or "").strip()
                if slug and slug in link.lower():
                    title = (item.findtext("title") or "").strip()
                    desc = BeautifulSoup(item.findtext("description") or "", "html.parser").get_text("\n", strip=True)
                    emails = _clean_emails(list(extra_emails) + EMAIL_RE.findall(desc))
                    short_hash = hashlib.sha1(target_url.encode("utf-8")).hexdigest()[:8]
                    return JobListing(
                        job_id=f"url-{short_hash}",
                        url=target_url,
                        title=title or slug,
                        description=desc[:12000],
                        emails=emails,
                    )
        except Exception:
            continue
    return None


def parse_job_input(raw_text: str) -> JobListing:
    """Resolve a jobsinsingapore.in Job ID, any public job URL, or raw pasted JD text."""
    # Strip optional leading /command or plain command word
    cleaned = re.sub(r"^/?(preview|review|draft|send|force)\s+", "", raw_text.strip(), flags=re.IGNORECASE).strip()
    user_emails = EMAIL_RE.findall(cleaned)

    # 1. jobsinsingapore.in Job ID or URL
    sg_id = extract_job_id(cleaned)
    if sg_id:
        url = f"{BASE_URL}?jobid={sg_id}"
        soup = fetch_url_html(url)
        return _soup_to_listing(sg_id, url, soup, user_emails)

    # 2. If message already has substantial JD text (>= 220 non-URL chars), use it directly without hitting blocked URLs
    other_url = extract_url(cleaned)
    non_url_text = URL_RE.sub("", cleaned).strip()
    if len(non_url_text) >= 220:
        short_hash = hashlib.sha1(non_url_text.encode("utf-8")).hexdigest()[:8]
        first_line = next((ln.strip() for ln in non_url_text.splitlines() if ln.strip()), "Pasted Job")[:90]
        return JobListing(
            job_id=f"jd-{short_hash}",
            url=other_url or "Pasted JD",
            title=first_line,
            description=non_url_text[:12000],
            emails=_clean_emails(user_emails),
        )

    # 3. Any other public job URL
    if other_url:
        short_hash = hashlib.sha1(other_url.encode("utf-8")).hexdigest()[:8]
        try:
            soup = fetch_url_html(other_url)
            return _soup_to_listing(f"url-{short_hash}", other_url, soup, user_emails)
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code in (401, 403):
                if "weworkremotely.com" in other_url.lower():
                    wwr_job = _fetch_wwr_from_rss(other_url, user_emails)
                    if wwr_job:
                        return wwr_job
                if len(non_url_text) >= 120:
                    first_line = next((ln.strip() for ln in non_url_text.splitlines() if ln.strip()), "Forwarded Job")[:90]
                    return JobListing(
                        job_id=f"jd-{short_hash}",
                        url=other_url,
                        title=first_line,
                        description=non_url_text[:12000],
                        emails=_clean_emails(user_emails),
                    )
                raise ValueError(
                    f"Site blocked automated page read (HTTP {exc.response.status_code}). "
                    "Copy-paste the Job Description text + recruiter email directly here instead!"
                )
            raise

    # 3. Raw pasted JD text
    if len(cleaned) >= 80:
        short_hash = hashlib.sha1(cleaned.encode("utf-8")).hexdigest()[:8]
        first_line = next((ln.strip() for ln in cleaned.splitlines() if ln.strip()), "Pasted Job")[:90]
        return JobListing(
            job_id=f"jd-{short_hash}",
            url="Pasted JD",
            title=first_line,
            description=cleaned[:12000],
            emails=_clean_emails(user_emails),
        )

    raise ValueError(
        "Send a jobsinsingapore.in Job ID (e.g. 27341), any public job URL, "
        "or paste the full Job Description text (include recruiter email if needed)."
    )


def _soup_to_listing(job_id: str, url: str, soup: BeautifulSoup, extra_emails: List[str]) -> JobListing:
    title_el = soup.find("h1") or soup.find("title")
    title = title_el.get_text(" ", strip=True) if title_el else f"Job {job_id}"

    found_emails: List[str] = list(extra_emails)
    for a in soup.find_all("a", href=True):
        if a["href"].lower().startswith("mailto:"):
            addr = a["href"].split(":", 1)[1].split("?")[0].strip()
            if EMAIL_RE.fullmatch(addr):
                found_emails.append(addr)

    body_text = soup.get_text("\n", strip=True)
    found_emails.extend(EMAIL_RE.findall(body_text))

    lines = [line.strip() for line in body_text.splitlines() if line.strip()]
    description = "\n".join(lines)[:12000]

    if len(description) < 80:
        raise ValueError(f"Page at {url} returned insufficient content (may be expired, login-walled, or JS-blocked).")

    return JobListing(
        job_id=job_id,
        url=url,
        title=title,
        description=description,
        emails=_clean_emails(found_emails),
    )
