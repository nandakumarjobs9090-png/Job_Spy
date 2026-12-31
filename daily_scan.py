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

from friend_scan import _is_closed_job, _is_remote_compatible
from job_apis import fetch_ats_board_jobs, fetch_cloud_api_jobs, fetch_himalayas_jobs, fetch_remoteok_jobs
from scanner import scan_matching_jobs
from scraper import EMAIL_RE, _clean_emails
from tracker import get_applied_entry, load_applied_log, save_applied_entry, save_scan_status, save_scanned_jobs

BASE_DIR = Path(__file__).parent
SEEN_JOBS_PATH = BASE_DIR / "seen_jobs.json"

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("ALLOWED_TELEGRAM_CHAT_ID", "").strip()
EMAIL_ONLY = os.getenv("EMAIL_ONLY", "false").strip().lower() in ("1", "true", "yes")

# Core stack keywords from the candidate's real profile
PROFILE_SKILLS = (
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
) -> Optional[Dict[str, Any]]:
    """Score and filter a job against the candidate's stack, visa/relocation, and eligibility."""
    title_l = title.lower()
    desc_l = (desc or "").lower()
    combined = f"{title_l}\n{desc_l}"

    if any(bad in title_l for bad in NON_TECH_BLOCKLIST):
        return None
    if any(inelig in combined for inelig in INELIGIBLE_PHRASES):
        return None
    if _is_closed_job(title, desc):
        return None

    matched_skills = [sk for sk in PROFILE_SKILLS if re.search(rf"\b{re.escape(sk)}\b", combined)]
    strong_title = any(t in title_l for t in STRONG_TITLE_TERMS)

    # Require >=3 stack skills in JD, or strong target title + >=2 skills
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

    compact_jd = re.sub(r"\s+", " ", (desc or "")).strip()[:1200]
    return {
        "key": hashlib.sha1(url.encode("utf-8")).hexdigest()[:12],
        "tc_key": _title_company_key(title, company),
        "region": region,
        "source": source,
        "title": title.strip(),
        "company": (company or "Company").strip(),
        "url": url.strip(),
        "emails": emails,
        "jd_excerpt": compact_jd,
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
            sites = ["naukri", "indeed", "google", "linkedin"] if country_indeed == "India" else ["indeed", "google", "linkedin"]
            kwargs: Dict[str, Any] = {
                "site_name": sites,
                "search_term": query,
                "location": location,
                "results_wanted": 10,
                "hours_old": hours_old,
                "is_remote": is_remote,
                "linkedin_fetch_description": True,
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
            if min_amt == min_amt and min_amt:  # not NaN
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
                q = qualify_job(title, company, f"{desc}\nLocation: {loc}", url, "Remote (India/Global)", "Remotive", structured_salary=rem_sal)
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
                q = qualify_job(title, "Remote", desc, url, "Remote (India/Global)", "WWR")
                if q and q["key"] not in seen and q["tc_key"] not in seen:
                    found.append(q)
        except Exception as exc:
            print(f"[WARN] WWR ({feed_url}) failed: {exc}")
    return found


def _format_job_line(j: Dict[str, Any]) -> str:
    badges = []
    badges.append("🤝 Agency" if j["is_agency"] else "🏢 Direct")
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


def _fetch_api_region(
    region: str,
    location: str,
    country_code: str,
    queries: List[str],
    seen: Dict[str, str],
) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    for item in fetch_cloud_api_jobs(queries, location, country_code=country_code):
        q = qualify_job(
            item["title"],
            item["company"],
            item["desc"],
            item["url"],
            region,
            item.get("source", "API"),
            structured_salary=item.get("salary", ""),
        )
        if q and q["key"] not in seen and q["tc_key"] not in seen:
            found.append(q)
    return found


def _pretailor_email_jobs(email_jobs: List[Dict[str, Any]], now_iso: str) -> int:
    """Pre-tailor top email-bearing jobs into Firestore status='drafted' for 0s-wait 1-click send."""
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    openrouter_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not gemini_key and not openrouter_key:
        return 0
    from scraper import parse_job_input
    from tailor import tailor_application

    gemini_model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash-lite").strip()
    count = 0
    for j in email_jobs[:6]:
        try:
            url = j.get("url", "")
            emails = j.get("emails") or []
            if not url or not emails:
                continue
            job = parse_job_input(f"{url}\n{emails[0]}")
            if get_applied_entry(job.job_id):
                continue
            tailored = tailor_application(
                job,
                gemini_key,
                gemini_model,
                openrouter_api_key=openrouter_key,
            )
            save_applied_entry(
                job.job_id,
                {
                    "job_id": job.job_id,
                    "url": job.url,
                    "company": tailored.get("company", j.get("company", "Company")),
                    "role_title": tailored.get("role_title", j.get("title", "")),
                    "recruiter_email": tailored.get("recruiter_email") or emails[0],
                    "fit_score": tailored.get("fit_score", j.get("score", 7)),
                    "status": "drafted",
                    "target_region": tailored.get("target_region", j.get("region", "Global")),
                    "matched_keywords": tailored.get("matched_keywords", []),
                    "gaps": tailored.get("gaps", "None"),
                    "email_subject": tailored.get("email_subject", ""),
                    "email_body": tailored.get("email_body", ""),
                    "tailored_headline": tailored.get("tailored_headline", ""),
                    "tailored_summary": tailored.get("tailored_summary", ""),
                    "top_role_bullets": tailored.get("top_role_bullets", []),
                    "jd_text": job.description[:8000],
                    "scrape_source": f"{j.get('source', 'Global Scan')} (Daily Scan)",
                    "scraped_at": now_iso,
                    "apply_method": "email",
                    "timestamp": now_iso,
                },
            )
            count += 1
        except Exception as exc:
            print(f"[WARN] Pre-tailor failed for {j.get('title')}: {exc}")
    return count


def _pretailor_due_followups() -> int:
    """Pre-tailor due 5-day follow-ups (1..4) into Firestore using OpenRouter :free only."""
    openrouter_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not openrouter_key:
        return 0
    from tailor import tailor_followup

    now = datetime.now(timezone.utc)
    applied = load_applied_log()
    count = 0
    for job_id, j in applied.items():
        if count >= 8:
            break
        if (j.get("status") or "").lower() != "sent" or j.get("reply_received") or not j.get("recruiter_email"):
            continue
        fc = j.get("followup_count") if isinstance(j.get("followup_count"), int) else (1 if j.get("followup_sent_at") else 0)
        if fc >= 4:
            continue
        next_num = fc + 1
        if j.get("followup_draft_for_count") == next_num and j.get("followup_draft_body"):
            continue
        ref_iso = j.get("followup_sent_at") or j.get("applied_at") or j.get("timestamp") or ""
        if not ref_iso:
            continue
        try:
            ref_dt = datetime.fromisoformat(ref_iso.replace("Z", "+00:00"))
            if ref_dt.tzinfo is None:
                ref_dt = ref_dt.replace(tzinfo=timezone.utc)
            if (now - ref_dt).days < 5:
                continue
        except Exception:
            continue
        try:
            prev_fus = [
                m.get("body", "")
                for m in (j.get("email_history") or [])
                if m.get("direction") == "sent" and m.get("followup_number")
            ]
            res = tailor_followup(
                j.get("role_title", ""),
                j.get("company", ""),
                j.get("jd_text", ""),
                j.get("matched_keywords", []),
                j.get("email_body", ""),
                "",
                "",
                openrouter_api_key=openrouter_key,
                followup_number=next_num,
                previous_followups=prev_fus,
            )
            save_applied_entry(
                job_id,
                {
                    "followup_draft_subject": res.get("subject", ""),
                    "followup_draft_body": res.get("body", ""),
                    "followup_draft_for_count": next_num,
                },
            )
            count += 1
        except Exception as exc:
            print(f"[WARN] Pre-tailor follow-up failed for {job_id}: {exc}")
    return count


def main() -> None:
    seen = load_seen()
    now_iso = datetime.now(timezone.utc).isoformat()

    # 1. Singapore: jobsinsingapore.in + JobSpy SG + Adzuna/Jooble SG
    sg_board = [m for m in scan_matching_jobs(set(seen.keys()), limit=8, check_emails=True) if m["job_id"] not in seen]
    sg_queries = ["Forward Deployed Engineer", "Application Support Engineer", "Integration Engineer", "Network Engineer AWS"]
    sg_jobs = (
        _fetch_api_region("Singapore", "Singapore", "sg", sg_queries[:3], seen)
        + _fetch_jobspy_region("Singapore", "Singapore", sg_queries, is_remote=False, country_indeed="Singapore", seen=seen)
    )

    # 2. Dubai (UAE) - Jooble + JobSpy
    dubai_queries = ["Application Support Engineer", "Integration Engineer", "Solutions Engineer", "Network Engineer"]
    dubai_jobs = (
        _fetch_api_region("Dubai", "Dubai", "", dubai_queries[:3], seen)
        + _fetch_jobspy_region("Dubai", "Dubai", dubai_queries, is_remote=False, country_indeed="United Arab Emirates", hours_old=72, seen=seen)
    )

    # 3. Europe (Visa Sponsored / Relocation) - Arbeitnow + Adzuna/Jooble + JobSpy
    eu_queries = ["Solutions Engineer", "Integration Engineer", "Application Support Engineer"]
    eu_jobs = (
        _fetch_arbeitnow_europe(seen)
        + _fetch_api_region("Europe (Visa)", "Germany", "de", eu_queries, seen)
        + _fetch_api_region("Europe (Visa)", "Netherlands", "nl", eu_queries, seen)
        + _fetch_jobspy_region(
            "Europe (Visa)", "Germany",
            ["Forward Deployed Engineer", "Solutions Engineer", "Integration Engineer", "Application Support Engineer"],
            is_remote=False, country_indeed="Germany", hours_old=72, seen=seen,
        )
        + _fetch_jobspy_region(
            "Europe (Visa)", "Netherlands",
            eu_queries,
            is_remote=False, country_indeed="Netherlands", hours_old=72, seen=seen,
        )
    )

    # 4. Remote (Work from India / Worldwide) + Public ATS Boards (Greenhouse/Lever/Ashby)
    remote_queries = ["Application Support Engineer", "Integration Engineer", "Solutions Engineer"]
    public_remote: List[Dict[str, Any]] = []
    for item in fetch_himalayas_jobs() + fetch_remoteok_jobs() + fetch_ats_board_jobs("Singapore India Remote Europe Dubai"):
        if "remote" in item.get("location", "").lower() and not _is_remote_compatible(item.get("location", ""), "India, Remote"):
            continue
        q = qualify_job(
            item["title"],
            item["company"],
            f"{item['desc']}\nLocation: {item['location']}",
            item["url"],
            "Remote (India/Global)",
            item.get("source", "RemoteAPI"),
            structured_salary=item.get("salary", ""),
        )
        if q and q["key"] not in seen and q["tc_key"] not in seen:
            public_remote.append(q)

    remote_jobs = (
        _fetch_remotive_remote(seen)
        + _fetch_wwr_remote(seen)
        + public_remote
        + _fetch_api_region("Remote (India/Global)", "India", "in", remote_queries, seen)
        + _fetch_jobspy_region(
            "Remote (India/Global)", "India",
            remote_queries,
            is_remote=True, country_indeed="India", hours_old=24, seen=seen,
        )
    )

    print(
        f"[SCAN] sg_board={len(sg_board)} sg={len(sg_jobs)} dubai={len(dubai_jobs)} eu={len(eu_jobs)} remote={len(remote_jobs)}",
        flush=True,
    )

    total_sent = 0

    if sg_board:
        email_board = [m for m in sg_board if m.get("emails")]
        portal_board = [m for m in sg_board if not m.get("emails")]

        for m in email_board:
            jid = m["job_id"]
            if _is_closed_job(m["title"], "", m["url"], verify_live=True):
                continue
            em = m["emails"][0]
            msg_text = (
                f"🇸🇬 Email-Available Job (jobsinsingapore.in)\n"
                f"{m['title']}\n"
                f"Email: {em}\n"
                f"Job ID: {jid}"
            )
            buttons = [[
                {"text": "⚡ Tailor & Review", "callback_data": f"cmd:review:{jid}"},
                {"text": "👀 Preview Resume", "callback_data": f"cmd:preview:{jid}"},
            ]]
            send_tg(msg_text, reply_markup={"inline_keyboard": buttons})
            seen[jid] = now_iso
            total_sent += 1

        if not EMAIL_ONLY and portal_board:
            lines = ["🌐 Portal-Only on jobsinsingapore.in (No Email Listed):"]
            buttons = []
            for m in portal_board:
                jid = m["job_id"]
                lines.append(f"• {jid} — {m['title']}")
                buttons.append([{"text": f"👀 Preview Resume {jid}", "callback_data": f"cmd:preview:{jid}"}])
                seen[jid] = now_iso
            send_tg("\n".join(lines), reply_markup={"inline_keyboard": buttons})
            for m in portal_board:
                all_for_firestore.append({
                    "job_id": m["job_id"],
                    "title": m.get("title", ""),
                    "company": m.get("company", "jobsinsingapore.in"),
                    "region": "Singapore",
                    "source": "jobsinsingapore.in",
                    "url": f"https://jobsinsingapore.in/job-details?jobid={m['job_id']}",
                    "emails": [],
                    "skills": [],
                    "salary": "",
                    "has_visa": False,
                    "is_agency": False,
                    "score": m.get("score", 7),
                })
            total_sent += len(portal_board)

    all_for_firestore: List[Dict[str, Any]] = []
    # Email-available global matches as individual 1-tap cards
    all_global = sg_jobs + dubai_jobs + eu_jobs + remote_jobs
    email_global = [j for j in all_global if j.get("emails")]
    if email_global:
        dedup_em: Dict[str, Dict[str, Any]] = {}
        seen_tc_em = set()
        for j in email_global:
            if j["key"] not in dedup_em and j["tc_key"] not in seen_tc_em:
                dedup_em[j["key"]] = j
                seen_tc_em.add(j["tc_key"])
        ranked_em = sorted(dedup_em.values(), key=lambda x: x["score"], reverse=True)
        sent_em = 0
        for j in ranked_em:
            if _is_closed_job(j["title"], j.get("jd_excerpt", ""), j["url"], verify_live=True):
                continue
            sal_line = f" | 💰 {j['salary']}" if j.get("salary") else ""
            card = (
                f"📧 {j['title']} @ {j['company']}\n"
                f"{j['region']} · {j['source']}{sal_line}\n"
                f"Email: {', '.join(j['emails'][:2])}\n"
                f"URL: {j['url']}\n"
                f"JD: {j.get('jd_excerpt', '')}"
            )
            buttons = [[
                {"text": "⚡ Tailor & Review", "callback_data": "card:review"},
                {"text": "👀 Preview Resume", "callback_data": "card:preview"},
            ]]
            send_tg(card[:4000], reply_markup={"inline_keyboard": buttons})
            seen[j["key"]] = now_iso
            seen[j["tc_key"]] = now_iso
            all_for_firestore.append(j)
            total_sent += 1
            sent_em += 1
            if sent_em >= 8:
                break

    if not EMAIL_ONLY:
        sections: List[Tuple[str, List[Dict[str, Any]]]] = [
            ("🇸🇬 Singapore — Portal Matches", [j for j in sg_jobs if not j.get("emails")]),
            ("🇦🇪 Dubai (UAE) — Portal Matches", [j for j in dubai_jobs if not j.get("emails")]),
            ("🇪🇺 Europe — Visa-Sponsored Portal Matches", [j for j in eu_jobs if not j.get("emails")]),
            ("🌍 Remote (India / Worldwide) — Portal Matches", [j for j in remote_jobs if not j.get("emails")]),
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
            all_for_firestore.extend(top)
            lines = [header + ":"]
            for j in top:
                lines.append(_format_job_line(j))
                seen[j["key"]] = now_iso
                seen[j["tc_key"]] = now_iso
            send_tg("\n".join(lines))
            total_sent += len(top)

    save_scanned_jobs(all_for_firestore, now_iso)
    pre_apps = _pretailor_email_jobs([j for j in all_for_firestore if j.get("emails")], now_iso)
    pre_fus = _pretailor_due_followups()
    if pre_apps or pre_fus:
        send_tg(f"✨ Pre-tailored {pre_apps} application draft(s) and {pre_fus} follow-up draft(s) — ready for 1-click send in the web app.")
    save_scan_status(total_sent, EMAIL_ONLY, now_iso)

    if total_sent == 0:
        msg = (
            "Email-Only Scan complete: No new email-bearing jobs found since the last scan."
            if EMAIL_ONLY
            else "Global Scan complete (Dubai, Singapore, Europe Visa, Remote): No new matching jobs found since the last scan."
        )
        send_tg(msg)
        print(msg)
        return

    save_seen(seen)
    print(f"Qualified digest sent: {total_sent} jobs.")


if __name__ == "__main__":
    main()
