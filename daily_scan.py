import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import requests
from bs4 import BeautifulSoup

from scanner import scan_matching_jobs
from scraper import EMAIL_RE, _clean_emails
from tailor import load_master_profile

BASE_DIR = Path(__file__).parent
SEEN_JOBS_PATH = BASE_DIR / "seen_jobs.json"

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("ALLOWED_TELEGRAM_CHAT_ID", "").strip()

DEFAULT_PROFILE_SKILLS = (
    "vpn", "sftp", "rest api", "api", "ssl", "tls", "x.509", "hl7", "fhir",
    "aws", "cloud", "linux", "splunk", "kibana", "grafana", "graylog",
    "jira", "salesforce", "itil", "python", "typescript", "javascript",
    "react", "node.js", "kotlin", "sql", "troubleshooting", "sla",
    "onboarding", "migration", "integration", "incident", "firewall",
)

STRONG_TITLE_TERMS = (
    "forward deployed", "integration engineer", "application support",
    "solutions engineer", "implementation engineer", "network engineer",
    "technical support engineer", "customer engineer", "cloud support",
    "systems engineer", "support engineer", "deployment",
)

NON_TECH_BLOCKLIST = (
    "secretarial", "driver", "cleaner", "chef", "cook", "waiter", "nurse",
    "accountant", "bookkeeper", "cashier", "receptionist", "housekeeping",
    "beautician", "hairdresser", "salesgirl", "kitchen",
    "analog ic", "packaging", "robotics", "mechanical", "civil", "biomedical",
    "intern", "internship", "trainee", "part-time", "part time",
)

INELIGIBLE_PHRASES = (
    "no visa sponsorship", "no sponsorship", "will not sponsor", "cannot sponsor",
    "local citizens only", "singaporeans only", "pr only", "us citizens only",
    "security clearance", "sc clearance", "must reside in the us",
    "fluent german", "fluent french", "fluent dutch", "arabic required",
    "mandarin required", "cantonese required",
)

VISA_RELOC_PHRASES = (
    "visa sponsorship", "visa sponsor", "relocation", "relocate",
    "employment pass", "blue card", "work permit", "sponsorship provided",
    "worldwide", "work from anywhere", "anywhere in the world", "apac",
)

HEALTHCARE_SAAS_TERMS = ("healthcare", "hl7", "fhir", "saas", "b2b", "enterprise")

AGENCY_NAMES = (
    "persol", "recruitfirst", "randstad", "hays", "robert half", "capita",
    "optimum", "kopi recruit", "search personnel", "recruit express", "manpower",
    "adecco", "kelly services", "michael page",
)

SALARY_RE = re.compile(
    r"(?:(?:SGD|S\$|AED|EUR|€|USD|GBP|£|\$|INR|Rs\.?)\s?\d[\d,]*(?:\.\d+)?(?:\s?[kKmM])?(?:\s?[-–to]+\s?(?:SGD|S\$|AED|EUR|€|USD|GBP|£|\$|INR|Rs\.?)?\s?\d[\d,]*(?:\.\d+)?(?:\s?[kKmM])?)?(?:\s?(?:/\s?(?:yr|year|mo|month|mth|hr|hour)|per\s+(?:month|annum|year)|p\.m\.|p\.a\.|LPA))?|\d[\d,]*\s?[kK]\s?[-–to]+\s?\d[\d,]*\s?[kK]\s?(?:SGD|AED|EUR|USD|GBP))",
    re.IGNORECASE,
)


def load_seen() -> Dict[str, str]:
    if not SEEN_JOBS_PATH.exists():
        return {}
    return json.loads(SEEN_JOBS_PATH.read_text(encoding="utf-8"))


def save_seen(seen: Dict[str, str]) -> None:
    if len(seen) > 1500:
        seen = dict(list(seen.items())[-1500:])
    SEEN_JOBS_PATH.write_text(json.dumps(seen, indent=2), encoding="utf-8")


def send_tg(text: str, reply_markup: Optional[Dict[str, Any]] = None) -> None:
    if not BOT_TOKEN or not CHAT_ID:
        print(text)
        return
    payload: Dict[str, Any] = {
        "chat_id": CHAT_ID,
        "text": text[:4096],
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = json.dumps(reply_markup)
    resp = requests.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        data=payload,
        timeout=25,
    )
    resp.raise_for_status()


def _title_company_key(title: str, company: str) -> str:
    norm_t = re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()
    norm_c = re.sub(r"[^a-z0-9]+", " ", (company or "").lower()).strip()
    return "tc:" + hashlib.sha1(f"{norm_t}|{norm_c}".encode("utf-8")).hexdigest()[:12]


def qualify_job(
    title: str,
    company: str,
    desc: str,
    url: str,
    region: str,
    source: str,
    structured_salary: str = "",
    profile_skills: Tuple[str, ...] = DEFAULT_PROFILE_SKILLS,
) -> Optional[Dict[str, Any]]:
    """Score and filter a job against stack skills, visa/relocation, and eligibility."""
    title_l = title.lower()
    desc_l = (desc or "").lower()
    combined = f"{title_l}\n{desc_l}"

    if any(bad in title_l for bad in NON_TECH_BLOCKLIST):
        return None
    if any(inelig in combined for inelig in INELIGIBLE_PHRASES):
        return None

    matched_skills = [sk for sk in profile_skills if re.search(rf"\b{re.escape(sk)}\b", combined)]
    strong_title = any(t in title_l for t in STRONG_TITLE_TERMS)

    if len(matched_skills) < 3 and not (strong_title and len(matched_skills) >= 2):
        return None

    emails = _clean_emails(EMAIL_RE.findall(desc or ""))
    has_visa = any(vp in combined for vp in VISA_RELOC_PHRASES)
    has_domain = any(dt in combined for dt in HEALTHCARE_SAAS_TERMS)
    is_agency = any(ag in (company or "").lower() for ag in AGENCY_NAMES)

    salary = (structured_salary or "").strip()
    if not salary:
        sal_match = SALARY_RE.search(desc or "")
        salary = sal_match.group(0).strip() if sal_match else ""

    score = len(matched_skills) + (3 if strong_title else 0) + (2 if has_visa else 0) + (1 if has_domain else 0) + (4 if emails else 0)

    return {
        "key": hashlib.sha1(url.encode("utf-8")).hexdigest()[:12],
        "tc_key": _title_company_key(title, company),
        "region": region,
        "source": source,
        "title": title.strip(),
        "company": (company or "Company").strip(),
        "url": url.strip(),
        "emails": emails,
        "skills": matched_skills[:6],
        "has_visa": has_visa,
        "has_domain": has_domain,
        "is_agency": is_agency,
        "salary": salary,
        "score": score,
    }


def _fetch_jobspy_region(
    region: str,
    location: str,
    queries: List[str],
    is_remote: bool = False,
    country_indeed: str = "Singapore",
    hours_old: int = 24,
    seen: Dict[str, str] = {},
) -> List[Dict[str, Any]]:
    try:
        from jobspy import scrape_jobs
    except Exception as exc:
        print(f"[WARN] jobspy import failed: {exc}")
        return []

    found: List[Dict[str, Any]] = []
    local_keys = set()

    for query in queries:
        try:
            kwargs: Dict[str, Any] = {
                "site_name": ["indeed", "google", "linkedin"],
                "search_term": query,
                "location": location,
                "results_wanted": 10,
                "hours_old": hours_old,
                "is_remote": is_remote,
                "description_format": "markdown",
            }
            if country_indeed:
                kwargs["country_indeed"] = country_indeed
            df = scrape_jobs(**kwargs)
        except Exception as exc:
            print(f"[WARN] jobspy ({region} / {query}) failed: {exc}")
            continue

        if df is None or df.empty:
            continue

        for _, row in df.iterrows():
            title = str(row.get("title") or "").strip()
            company = str(row.get("company") or "").strip()
            job_url = str(row.get("job_url") or "").strip()
            desc = str(row.get("description") or "")
            site = str(row.get("site") or "jobspy")
            if not title or not job_url:
                continue

            struct_sal = ""
            min_amt = row.get("min_amount")
            max_amt = row.get("max_amount")
            curr = str(row.get("currency") or "").strip()
            interval = str(row.get("interval") or "").strip()
            if min_amt == min_amt and min_amt:
                min_s = f"{int(min_amt):,}" if float(min_amt).is_integer() else str(min_amt)
                if max_amt == max_amt and max_amt:
                    max_s = f"{int(max_amt):,}" if float(max_amt).is_integer() else str(max_amt)
                    struct_sal = f"{curr} {min_s}-{max_s}".strip()
                else:
                    struct_sal = f"{curr} {min_s}+".strip()
                if interval:
                    struct_sal = f"{struct_sal}/{interval}"

            q = qualify_job(title, company, desc, job_url, region, site, structured_salary=struct_sal)
            if not q or q["key"] in seen or q["tc_key"] in seen or q["key"] in local_keys or q["tc_key"] in local_keys:
                continue
            local_keys.add(q["key"])
            local_keys.add(q["tc_key"])
            found.append(q)

    return found


def _fetch_arbeitnow_europe(seen: Dict[str, str]) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    try:
        resp = requests.get("https://www.arbeitnow.com/api/job-board-api", timeout=20)
        resp.raise_for_status()
        for item in resp.json().get("data", [])[:100]:
            title = item.get("title", "")
            company = item.get("company_name", "")
            url = item.get("url", "")
            desc = BeautifulSoup(item.get("description", ""), "html.parser").get_text(" ", strip=True)
            tags = " ".join(item.get("tags", [])).lower()
            has_visa_flag = bool(item.get("visa_sponsorship")) or ("visa" in tags) or ("relocat" in desc.lower())
            if not has_visa_flag:
                continue
            q = qualify_job(title, company, desc, url, "Europe (Visa)", "Arbeitnow")
            if q and q["key"] not in seen and q["tc_key"] not in seen:
                q["has_visa"] = True
                found.append(q)
    except Exception as exc:
        print(f"[WARN] Arbeitnow failed: {exc}")
    return found


def _fetch_remotive_remote(seen: Dict[str, str]) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    for cat in ("devops", "customer-support", "software-dev"):
        try:
            resp = requests.get(f"https://remotive.com/api/remote-jobs?category={cat}&limit=25", timeout=20)
            resp.raise_for_status()
            for item in resp.json().get("jobs", []):
                loc = (item.get("candidate_required_location") or "").lower()
                if loc and not any(ok in loc for ok in ("worldwide", "anywhere", "apac", "india", "asia", "emea")):
                    continue
                title = item.get("title", "")
                company = item.get("company_name", "")
                url = item.get("url", "")
                desc = BeautifulSoup(item.get("description", ""), "html.parser").get_text(" ", strip=True)
                rem_sal = (item.get("salary") or "").strip()
                q = qualify_job(title, company, f"{desc}\nLocation: {loc}", url, "Remote (Global)", "Remotive", structured_salary=rem_sal)
                if q and q["key"] not in seen and q["tc_key"] not in seen:
                    found.append(q)
        except Exception as exc:
            print(f"[WARN] Remotive ({cat}) failed: {exc}")
    return found


def _fetch_wwr_remote(seen: Dict[str, str]) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    feeds = [
        "https://weworkremotely.com/categories/remote-devops-sysadmin-jobs.rss",
        "https://weworkremotely.com/categories/remote-customer-support-jobs.rss",
    ]
    for feed_url in feeds:
        try:
            resp = requests.get(feed_url, timeout=20)
            resp.raise_for_status()
            root = ET.fromstring(resp.text)
            for item in root.findall("./channel/item")[:20]:
                title = (item.findtext("title") or "").strip()
                url = (item.findtext("link") or "").strip()
                region_tag = (item.findtext("region") or "").lower()
                if region_tag and "anywhere" not in region_tag and "world" not in region_tag and "india" not in region_tag:
                    continue
                desc = BeautifulSoup(item.findtext("description") or "", "html.parser").get_text(" ", strip=True)
                q = qualify_job(title, "Remote", desc, url, "Remote (Global)", "WWR")
                if q and q["key"] not in seen and q["tc_key"] not in seen:
                    found.append(q)
        except Exception as exc:
            print(f"[WARN] WWR ({feed_url}) failed: {exc}")
    return found


def _format_job_line(j: Dict[str, Any]) -> str:
    badges = ["🤝 Agency" if j["is_agency"] else "🏢 Direct"]
    if j["has_visa"]:
        badges.append("🛂 Visa/Reloc")
    if j["has_domain"]:
        badges.append("🏥 SaaS/Health")
    if j["salary"]:
        badges.append(f"💰 {j['salary']}")
    badge_str = " · ".join(badges)
    skills_str = ", ".join(j["skills"])
    email_line = f"\n  📧 Email: {', '.join(j['emails'][:2])}" if j["emails"] else ""
    return (
        f"• {j['title']} @ {j['company']} ({j['source']})\n"
        f"  {badge_str}\n"
        f"  Skills: {skills_str}{email_line}\n"
        f"  {j['url']}"
    )


def main() -> None:
    _ = load_master_profile()
    seen = load_seen()
    now_iso = datetime.now(timezone.utc).isoformat()

    sg_board = [m for m in scan_matching_jobs(set(seen.keys()), limit=8) if m["job_id"] not in seen]
    sg_jobs = _fetch_jobspy_region(
        "Singapore", "Singapore",
        ["Forward Deployed Engineer", "Application Support Engineer", "Integration Engineer", "Network Engineer AWS"],
        is_remote=False, country_indeed="Singapore", hours_old=24, seen=seen,
    )
    dubai_jobs = _fetch_jobspy_region(
        "Dubai", "Dubai",
        ["Application Support Engineer", "Integration Engineer", "Solutions Engineer", "Network Engineer"],
        is_remote=False, country_indeed="United Arab Emirates", hours_old=72, seen=seen,
    )
    eu_jobs = (
        _fetch_arbeitnow_europe(seen)
        + _fetch_jobspy_region(
            "Europe (Visa)", "Germany",
            ["Forward Deployed Engineer", "Solutions Engineer", "Integration Engineer", "Application Support Engineer"],
            is_remote=False, country_indeed="Germany", hours_old=72, seen=seen,
        )
        + _fetch_jobspy_region(
            "Europe (Visa)", "Netherlands",
            ["Solutions Engineer", "Integration Engineer", "Application Support Engineer"],
            is_remote=False, country_indeed="Netherlands", hours_old=72, seen=seen,
        )
    )
    remote_jobs = _fetch_remotive_remote(seen) + _fetch_wwr_remote(seen) + _fetch_jobspy_region(
        "Remote (Global)", "India",
        ["Application Support Engineer", "Integration Engineer", "Solutions Engineer"],
        is_remote=True, country_indeed="India", hours_old=24, seen=seen,
    )

    print(
        f"[SCAN] sg_board={len(sg_board)} sg={len(sg_jobs)} dubai={len(dubai_jobs)} eu={len(eu_jobs)} remote={len(remote_jobs)}",
        flush=True,
    )

    total_sent = 0

    if sg_board:
        lines = ["🇸🇬 New on jobsinsingapore.in (tap to tailor on Render):"]
        buttons = []
        for m in sg_board:
            jid = m["job_id"]
            lines.append(f"• {jid} — {m['title']}")
            buttons.append([{"text": f"⚡ Review {jid} ({m['title'][:28]})", "callback_data": f"cmd:review:{jid}"}])
            seen[jid] = now_iso
        send_tg("\n".join(lines), reply_markup={"inline_keyboard": buttons})
        total_sent += len(sg_board)

    sections: List[Tuple[str, List[Dict[str, Any]]]] = [
        ("🇸🇬 Singapore — Qualified 24h Matches", sg_jobs),
        ("🇦🇪 Dubai (UAE) — Qualified Matches", dubai_jobs),
        ("🇪🇺 Europe — Visa-Sponsored / Relocation Matches", eu_jobs),
        ("🌍 Remote (Global) — Qualified Matches", remote_jobs),
    ]

    for header, jobs in sections:
        if not jobs:
            continue
        dedup: Dict[str, Dict[str, Any]] = {}
        seen_tc = set()
        for j in jobs:
            if j["key"] not in dedup and j["tc_key"] not in seen_tc:
                dedup[j["key"]] = j
                seen_tc.add(j["tc_key"])
        top = sorted(dedup.values(), key=lambda x: x["score"], reverse=True)[:6]
        lines = [header + ":"]
        for j in top:
            lines.append(_format_job_line(j))
            seen[j["key"]] = now_iso
            seen[j["tc_key"]] = now_iso
        send_tg("\n".join(lines))
        total_sent += len(top)

    if total_sent == 0:
        print("No new qualified jobs found.")
        return

    save_seen(seen)
    print(f"Qualified digest sent: {total_sent} jobs.")


if __name__ == "__main__":
    main()
