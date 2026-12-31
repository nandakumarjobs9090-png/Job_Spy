import os
from typing import Any, Dict, List
import requests
from bs4 import BeautifulSoup

from scraper import EMAIL_RE, _clean_emails

ADZUNA_SUPPORTED_COUNTRIES = {"in", "sg", "de", "nl", "gb", "us", "au", "ca", "fr"}
_ADZUNA_EXHAUSTED = False


def country_to_adzuna_code(country_name: str) -> str:
    c = (country_name or "").lower()
    if "singapore" in c:
        return "sg"
    if "germany" in c or "berlin" in c or "munich" in c:
        return "de"
    if "netherlands" in c or "amsterdam" in c:
        return "nl"
    if "uk" in c or "united kingdom" in c or "london" in c:
        return "gb"
    if "usa" in c or "united states" in c:
        return "us"
    if "dubai" in c or "uae" in c or "united arab emirates" in c:
        return ""
    return "in"


def fetch_adzuna_jobs(
    query: str,
    location: str,
    country_code: str = "in",
    max_results: int = 15,
) -> List[Dict[str, Any]]:
    global _ADZUNA_EXHAUSTED
    app_id = os.getenv("ADZUNA_APP_ID", "").strip()
    app_key = os.getenv("ADZUNA_APP_KEY", "").strip()
    if _ADZUNA_EXHAUSTED or not app_id or not app_key or country_code not in ADZUNA_SUPPORTED_COUNTRIES:
        return []

    url = f"https://api.adzuna.com/v1/api/jobs/{country_code}/search/1"
    params: Dict[str, Any] = {
        "app_id": app_id,
        "app_key": app_key,
        "results_per_page": max_results,
        "what": query,
        "max_days_old": 3,
        "content-type": "application/json",
    }
    if location and location.lower() not in ("remote", "india", "singapore", "germany", "netherlands"):
        params["where"] = location

    jobs: List[Dict[str, Any]] = []
    try:
        resp = requests.get(url, params=params, timeout=20)
        if not resp.ok:
            if resp.status_code in (401, 403, 429):
                _ADZUNA_EXHAUSTED = True
            print(f"[WARN] Adzuna ({country_code}/{query}) HTTP {resp.status_code}")
            return []
        for item in resp.json().get("results", []):
            title = (item.get("title") or "").strip()
            company = ((item.get("company") or {}).get("display_name") or "Company").strip()
            loc = ((item.get("location") or {}).get("display_name") or location or country_code.upper()).strip()
            desc = BeautifulSoup(item.get("description") or "", "html.parser").get_text(" ", strip=True)
            link = (item.get("redirect_url") or "").strip()
            if not title or not link:
                continue

            sal = ""
            smin = item.get("salary_min")
            smax = item.get("salary_max")
            if smin and smax:
                sal = f"{int(smin):,}-{int(smax):,}"
            elif smin:
                sal = f"{int(smin):,}+"

            jobs.append({
                "title": title,
                "company": company,
                "location": loc,
                "url": link,
                "emails": _clean_emails(EMAIL_RE.findall(desc)),
                "desc": desc[:1500],
                "salary": sal,
                "source": "Adzuna",
            })
    except Exception as exc:
        print(f"[WARN] Adzuna failed: {exc}")
    return jobs


def fetch_jooble_jobs(
    query: str,
    location: str,
    max_results: int = 15,
) -> List[Dict[str, Any]]:
    api_key = os.getenv("JOOBLE_API_KEY", "").strip()
    if not api_key:
        return []

    jobs: List[Dict[str, Any]] = []
    try:
        resp = requests.post(
            f"https://jooble.org/api/{api_key}",
            json={"keywords": query, "location": location},
            timeout=20,
        )
        if not resp.ok:
            print(f"[WARN] Jooble ({location}/{query}) HTTP {resp.status_code}")
            return []
        for item in resp.json().get("jobs", [])[:max_results]:
            title = (item.get("title") or "").strip()
            company = (item.get("company") or "Company").strip()
            loc = (item.get("location") or location).strip()
            desc = BeautifulSoup(item.get("snippet") or "", "html.parser").get_text(" ", strip=True)
            link = (item.get("link") or "").strip()
            if not title or not link:
                continue
            jobs.append({
                "title": title,
                "company": company,
                "location": loc,
                "url": link,
                "emails": _clean_emails(EMAIL_RE.findall(desc)),
                "desc": desc[:1500],
                "salary": (item.get("salary") or "").strip(),
                "source": "Jooble",
            })
    except Exception as exc:
        print(f"[WARN] Jooble failed: {exc}")
    return jobs


def fetch_himalayas_jobs(max_results: int = 30) -> List[Dict[str, Any]]:
    """Card-free public JSON API for global/remote roles."""
    jobs: List[Dict[str, Any]] = []
    try:
        resp = requests.get(f"https://himalayas.app/jobs/api?limit={max_results}", timeout=20)
        if not resp.ok:
            return []
        for item in resp.json().get("jobs", []):
            title = (item.get("title") or "").strip()
            company = (item.get("companyName") or "Company").strip()
            link = (item.get("applicationLink") or item.get("guid") or "").strip()
            locs = item.get("locationRestrictions") or []
            loc = ", ".join(str(x) for x in locs) if locs else "Remote (Worldwide)"
            desc = BeautifulSoup(item.get("description") or item.get("excerpt") or "", "html.parser").get_text(" ", strip=True)
            if not title or not link:
                continue
            sal = ""
            smin = item.get("minSalary")
            smax = item.get("maxSalary")
            curr = (item.get("currency") or "USD").strip()
            if smin and smax:
                sal = f"{curr} {int(smin):,}-{int(smax):,}"
            jobs.append({
                "title": title,
                "company": company,
                "location": loc,
                "url": link,
                "emails": _clean_emails(EMAIL_RE.findall(desc)),
                "desc": desc[:1500],
                "salary": sal,
                "source": "Himalayas",
            })
    except Exception as exc:
        print(f"[WARN] Himalayas failed: {exc}")
    return jobs


def fetch_remoteok_jobs(max_results: int = 40) -> List[Dict[str, Any]]:
    """Card-free public JSON API for remote roles."""
    jobs: List[Dict[str, Any]] = []
    try:
        resp = requests.get(
            "https://remoteok.com/api",
            headers={"User-Agent": "Job_Spy/1.0"},
            timeout=20,
        )
        if not resp.ok:
            return []
        for item in resp.json()[1 : max_results + 1]:
            if not isinstance(item, dict):
                continue
            title = (item.get("position") or "").strip()
            company = (item.get("company") or "Company").strip()
            link = (item.get("url") or item.get("apply_url") or "").strip()
            loc = (item.get("location") or "Remote (Worldwide)").strip()
            desc = BeautifulSoup(item.get("description") or "", "html.parser").get_text(" ", strip=True)
            if not title or not link:
                continue
            jobs.append({
                "title": title,
                "company": company,
                "location": loc,
                "url": link,
                "emails": _clean_emails(EMAIL_RE.findall(desc)),
                "desc": desc[:1500],
                "salary": "",
                "source": "RemoteOK",
            })
    except Exception as exc:
        print(f"[WARN] RemoteOK failed: {exc}")
    return jobs


ATS_BOARDS = {
    "greenhouse": [
        "stripe", "datadog", "cloudflare", "grafanalabs", "gitlab", "razorpay",
        "carousell", "postman", "airwallex", "adyen", "remotecom", "deel",
    ],
    "lever": [
        "grab", "wise", "atlassian", "netflix", "palantir", "plaid",
    ],
    "ashby": [
        "linear", "notion", "vercel", "supabase", "openai", "replit",
    ],
}


def fetch_ats_board_jobs(location_filter: str = "") -> List[Dict[str, Any]]:
    """Query public Greenhouse, Lever, and Ashby JSON APIs (zero HTML scraping, zero blocks)."""
    jobs: List[Dict[str, Any]] = []
    loc_tokens = [
        t.strip().lower() for t in location_filter.replace(",", " ").split()
        if len(t.strip()) > 2 and t.strip().lower() not in ("and", "the")
    ]

    def _matches_loc(job_loc: str) -> bool:
        if not loc_tokens:
            return True
        jl = (job_loc or "").lower()
        return any(tok in jl for tok in loc_tokens) or ("remote" in loc_tokens and ("anywhere" in jl or "global" in jl or "worldwide" in jl))

    # 1. Greenhouse
    for slug in ATS_BOARDS["greenhouse"]:
        try:
            resp = requests.get(
                f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true",
                timeout=8,
            )
            if not resp.ok:
                continue
            for item in resp.json().get("jobs", []):
                title = (item.get("title") or "").strip()
                loc = ((item.get("location") or {}).get("name") or "").strip()
                link = (item.get("absolute_url") or "").strip()
                if not title or not link or not _matches_loc(loc):
                    continue
                desc = BeautifulSoup(item.get("content") or "", "html.parser").get_text(" ", strip=True)
                jobs.append({
                    "title": title,
                    "company": slug.capitalize(),
                    "location": loc or "Global",
                    "url": link,
                    "emails": _clean_emails(EMAIL_RE.findall(desc)),
                    "desc": desc[:1500],
                    "salary": "",
                    "source": "Greenhouse",
                })
        except Exception:
            continue

    # 2. Lever
    for slug in ATS_BOARDS["lever"]:
        try:
            resp = requests.get(f"https://api.lever.co/v0/postings/{slug}?mode=json", timeout=8)
            if not resp.ok:
                continue
            for item in resp.json():
                if not isinstance(item, dict):
                    continue
                title = (item.get("text") or "").strip()
                loc = ((item.get("categories") or {}).get("location") or "").strip()
                link = (item.get("hostedUrl") or "").strip()
                if not title or not link or not _matches_loc(loc):
                    continue
                desc = BeautifulSoup(item.get("descriptionPlain") or item.get("description") or "", "html.parser").get_text(" ", strip=True)
                jobs.append({
                    "title": title,
                    "company": slug.capitalize(),
                    "location": loc or "Global",
                    "url": link,
                    "emails": _clean_emails(EMAIL_RE.findall(desc)),
                    "desc": desc[:1500],
                    "salary": "",
                    "source": "Lever",
                })
        except Exception:
            continue

    # 3. Ashby
    for slug in ATS_BOARDS["ashby"]:
        try:
            resp = requests.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", timeout=8)
            if not resp.ok:
                continue
            for item in resp.json().get("jobs", []):
                title = (item.get("title") or "").strip()
                loc = (item.get("location") or "").strip()
                link = (item.get("jobUrl") or "").strip()
                if not title or not link or not _matches_loc(loc):
                    continue
                desc = BeautifulSoup(item.get("descriptionPlain") or item.get("descriptionHtml") or "", "html.parser").get_text(" ", strip=True)
                jobs.append({
                    "title": title,
                    "company": slug.capitalize(),
                    "location": loc or "Global",
                    "url": link,
                    "emails": _clean_emails(EMAIL_RE.findall(desc)),
                    "desc": desc[:1500],
                    "salary": "",
                    "source": "Ashby",
                })
        except Exception:
            continue

    return jobs


def fetch_cloud_api_jobs(
    queries: List[str],
    location: str,
    country_code: str = "in",
) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    # Cap at 2 focused queries to conserve Jooble (100/day) & Adzuna quota
    for q in queries[:2]:
        if country_code:
            results.extend(fetch_adzuna_jobs(q, location, country_code=country_code))
        results.extend(fetch_jooble_jobs(q, location))
    return results
