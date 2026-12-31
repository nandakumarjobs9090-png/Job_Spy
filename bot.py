import json
import os
import re
import socket
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
import requests
import urllib3.util.connection as urllib3_cn
from dotenv import load_dotenv

# Render Free containers lack outbound IPv6 routing; force IPv4 to prevent Errno 101
urllib3_cn.allowed_gai_family = lambda: socket.AF_INET

from docx_builder import build_resume_docx
from friends import handle_friends_callback, handle_friends_message
from mailer import save_gmail_draft, send_email
from pdf_builder import build_resume_pdf
from scanner import scan_matching_jobs
from scraper import EMAIL_RE, parse_job_input
from tailor import load_master_profile, tailor_application
from tracker import get_applied_entry, load_applied_log, save_applied_entry

BASE_DIR = Path(__file__).parent
OUTPUT_PDF_DIR = BASE_DIR / "generated_resumes"
PENDING_ACTIONS_PATH = BASE_DIR / "pending_actions.json"

load_dotenv(BASE_DIR / ".env")

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
ALLOWED_CHAT_ID = os.getenv("ALLOWED_TELEGRAM_CHAT_ID", "").strip()
FRIENDS_CHAT_ID = os.getenv("FRIENDS_CHAT_ID", "-1005963945672").strip()


def is_friends_chat(chat_id: Any) -> bool:
    if not FRIENDS_CHAT_ID or chat_id is None:
        return False
    cid = str(chat_id).strip()
    fid = FRIENDS_CHAT_ID
    if cid == fid:
        return True
    # Telegram Web /k/ omits the -100 supergroup prefix
    return cid.lstrip("-").removeprefix("100") == fid.lstrip("-").removeprefix("100") and cid.startswith("-") and fid.startswith("-")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash-lite").strip() or "gemini-2.5-flash-lite"
ACTIVE_GEMINI_MODEL = GEMINI_MODEL
USE_SYSTEM_INSTRUCTION = True
GMAIL_ADDRESS = os.getenv("GMAIL_ADDRESS", "").strip()
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD", "").strip()
DEFAULT_SEND_MODE = os.getenv("SEND_MODE", "draft").strip().lower()
MIN_FIT_SCORE = int(os.getenv("MIN_FIT_SCORE", "6"))
GITHUB_DISPATCH_TOKEN = os.getenv("GITHUB_DISPATCH_TOKEN", "").strip()
GITHUB_REPO = os.getenv("GITHUB_REPO", "your-username/Job_Spy").strip()

# Persistent cache for 1-tap approval buttons, error recovery, & follow-ups
def _load_pending_actions() -> Dict[str, Dict[str, Any]]:
    if not PENDING_ACTIONS_PATH.exists():
        return {}
    try:
        data = json.loads(PENDING_ACTIONS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_pending_actions() -> None:
    try:
        trimmed = dict(list(PENDING_ACTIONS.items())[-50:])
        PENDING_ACTIONS_PATH.write_text(json.dumps(trimmed, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:
        print(f"[WARN] Could not persist pending_actions.json: {exc}", flush=True)


def _set_pending(token: str, payload: Dict[str, Any]) -> None:
    PENDING_ACTIONS[token] = payload
    _save_pending_actions()


def _pop_pending(token: str) -> Optional[Dict[str, Any]]:
    if token not in PENDING_ACTIONS:
        PENDING_ACTIONS.update(_load_pending_actions())
    val = PENDING_ACTIONS.pop(token, None)
    if val is not None:
        _save_pending_actions()
    return val


PENDING_ACTIONS: Dict[str, Dict[str, Any]] = _load_pending_actions()
AWAITING_JD_CONTEXT: Dict[int, Dict[str, Any]] = {}


def tg_api(method: str, data: Optional[Dict[str, Any]] = None, files: Any = None) -> Dict[str, Any]:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    resp = requests.post(url, data=data, files=files, timeout=35)
    resp.raise_for_status()
    return resp.json()


def send_tg_message(
    chat_id: int,
    text: str,
    reply_markup: Optional[Dict[str, Any]] = None,
) -> None:
    payload: Dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = json.dumps(reply_markup)
    tg_api("sendMessage", data=payload)


def send_tg_document(
    chat_id: int,
    file_path: Path,
    caption: str = "",
    reply_markup: Optional[Dict[str, Any]] = None,
) -> None:
    mime = (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        if file_path.suffix.lower() == ".docx"
        else "application/pdf"
    )
    payload: Dict[str, Any] = {"chat_id": chat_id, "caption": caption[:1024]}
    if reply_markup:
        payload["reply_markup"] = json.dumps(reply_markup)
    with open(file_path, "rb") as f:
        tg_api(
            "sendDocument",
            data=payload,
            files={"document": (file_path.name, f, mime)},
        )


MAIN_MENU_KEYBOARD: Dict[str, Any] = {
    "keyboard": [
        [{"text": "🌍 Global Scan"}, {"text": "📧 Scan Email Jobs"}],
        [{"text": "📋 Recent Apps"}, {"text": "✉️ Follow-Up"}],
        [{"text": "ℹ️ Help"}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
}


WORD_ONLY_RE = re.compile(
    r"\b(?:ms\s+word|microsoft\s+word|word\s+format|in\s+word|word\s+document|word\s+cv|word\s+resume|\.docx?)\b",
    re.IGNORECASE,
)

TECH_FIT_KEYWORDS = (
    "support", "network", "integration", "engineer", "solutions", "cloud", "aws",
    "api", "python", "devops", "system", "technical", "it ", "it-", "software",
    "developer", "analyst", "incident", "helpdesk", "service desk", "infrastructure",
    "security", "sftp", "vpn", "application", "implementation", "onboarding",
    "noc", "sre", "forward deployed", "deployment", "sysadmin", "systems",
)

NON_TECH_BLOCKLIST = (
    "secretarial", "driver", "cleaner", "chef", "cook", "waiter", "nurse",
    "accountant", "bookkeeper", "cashier", "receptionist", "housekeeping",
    "beautician", "hairdresser", "salesgirl", "kitchen",
)


def _looks_relevant_role(title: str, description: str) -> bool:
    """Quick 0-token pre-filter before calling Gemini."""
    haystack = f"{title} {description[:500]}".lower()
    title_lower = title.lower()
    if any(bad in title_lower for bad in NON_TECH_BLOCKLIST):
        return False
    return any(good in haystack for good in TECH_FIT_KEYWORDS)


def _wants_word_only(jd_text: str) -> bool:
    """Return True if the JD explicitly requests MS Word / Word format."""
    return bool(WORD_ONLY_RE.search(jd_text or ""))


def _approval_keyboard(token: str, send_label: str = "✅ Send Email", draft_label: str = "📝 Save Draft") -> Dict[str, Any]:
    return {
        "inline_keyboard": [
            [
                {"text": send_label, "callback_data": f"act:send:{token}"},
                {"text": draft_label, "callback_data": f"act:draft:{token}"},
                {"text": "❌ Skip", "callback_data": f"act:skip:{token}"},
            ]
        ]
    }


def send_welcome_menu(chat_id: int) -> None:
    send_tg_message(
        chat_id,
        "Tap a button below, or paste any Job ID / URL / Job Description:",
        reply_markup=MAIN_MENU_KEYBOARD,
    )


def run_global_scan_command(chat_id: int, email_only: bool = False) -> None:
    if not GITHUB_DISPATCH_TOKEN:
        send_tg_message(
            chat_id,
            "Missing GITHUB_DISPATCH_TOKEN in Render Environment.\n"
            "Create a GitHub fine-grained PAT (Actions: Read & Write on Job_Spy) and add it to Render.",
            reply_markup=MAIN_MENU_KEYBOARD,
        )
        return
    try:
        resp = requests.post(
            f"https://api.github.com/repos/{GITHUB_REPO}/actions/workflows/daily_job_scan.yml/dispatches",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {GITHUB_DISPATCH_TOKEN}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            json={
                "ref": "main",
                "inputs": {"email_only": "true" if email_only else "false"},
            },
            timeout=15,
        )
        if resp.status_code == 204:
            label = "📧 Email-Only Scan" if email_only else "🌍 Global Scan"
            send_tg_message(
                chat_id,
                f"{label} started on GitHub Actions (Dubai, Singapore, Europe Visa, Remote).\n"
                "Results will arrive here in ~45 seconds!",
                reply_markup=MAIN_MENU_KEYBOARD,
            )
        else:
            send_tg_message(chat_id, f"GitHub dispatch error ({resp.status_code}): {resp.text[:200]}")
    except Exception as exc:
        send_tg_message(chat_id, f"Failed to trigger Global Scan: {exc}")


def run_scan_command(chat_id: int) -> None:
    send_tg_message(chat_id, "Scanning jobsinsingapore.in for email-available roles (0 AI tokens)...")
    applied = load_applied_log()
    matches = scan_matching_jobs(set(applied.keys()), limit=8, check_emails=True)
    if not matches:
        send_tg_message(chat_id, "No new matching roles found right now.", reply_markup=MAIN_MENU_KEYBOARD)
        return

    email_matches = [m for m in matches if m.get("emails")]
    portal_matches = [m for m in matches if not m.get("emails")]

    if email_matches:
        for m in email_matches:
            jid = m["job_id"]
            em = m["emails"][0]
            msg_text = (
                f"📧 Email-Available Job (jobsinsingapore.in)\n"
                f"{m['title']}\n"
                f"Email: {em}\n"
                f"Job ID: {jid}"
            )
            inline_rows = [[
                {"text": "⚡ Tailor & Review", "callback_data": f"cmd:review:{jid}"},
                {"text": "👀 Preview Resume", "callback_data": f"cmd:preview:{jid}"},
            ]]
            send_tg_message(chat_id, msg_text, reply_markup={"inline_keyboard": inline_rows})

    if portal_matches:
        lines = ["🌐 Portal-Only Jobs (No Email Listed):"]
        inline_rows = []
        for m in portal_matches:
            jid = m["job_id"]
            lines.append(f"• {jid} — {m['title']}")
            inline_rows.append([
                {"text": f"👀 Preview Resume {jid}", "callback_data": f"cmd:preview:{jid}"},
            ])
        send_tg_message(chat_id, "\n".join(lines), reply_markup={"inline_keyboard": inline_rows})


def run_list_command(chat_id: int, prompt_followup: bool = False) -> None:
    applied = load_applied_log()
    if not applied:
        send_tg_message(chat_id, "No applications logged yet.", reply_markup=MAIN_MENU_KEYBOARD)
        return
    items = sorted(
        applied.values(),
        key=lambda x: x.get("timestamp", ""),
        reverse=True,
    )[:8]
    lines = ["Select a job to follow up:" if prompt_followup else "Recent applications (tap to follow up):"]
    inline_rows: List[List[Dict[str, str]]] = []
    for item in items:
        jid = str(item.get("job_id", ""))
        company = item.get("company", "Company")
        role = item.get("role_title", "Role")
        status = item.get("status", "").upper()
        lines.append(f"• {jid} | {company} — {role} [{status}] (Fit {item.get('fit_score', '?')}/10)")
        if item.get("recruiter_email"):
            inline_rows.append([
                {"text": f"✉️ Follow-Up: {role[:22]} @ {company[:16]}", "callback_data": f"cmd:followup:{jid}"}
            ])
    reply_markup = {"inline_keyboard": inline_rows} if inline_rows else MAIN_MENU_KEYBOARD
    send_tg_message(chat_id, "\n".join(lines), reply_markup=reply_markup)


def run_followup_command(chat_id: int, raw_text: str) -> None:
    parts = raw_text.strip().split(maxsplit=1)
    if len(parts) < 2:
        send_tg_message(chat_id, "Usage: /followup <job_id> (e.g. /followup 27355)")
        return
    job_id = parts[1].strip()
    entry = get_applied_entry(job_id)
    if not entry:
        send_tg_message(chat_id, f"No logged application found for Job ID {job_id}.")
        return
    recruiter_email = entry.get("recruiter_email")
    if not recruiter_email:
        send_tg_message(chat_id, f"Job {job_id} has no recruiter email saved.")
        return

    role_title = entry.get("role_title", "the role")
    company = entry.get("company", "your team")
    subject = f"Follow-up: Application for {role_title} — Candidate Name"
    body = (
        f"Hi Hiring Team,\n\n"
        f"I hope you're doing well. I'm following up on my recent application for the {role_title} "
        f"position at {company}. With 8+ years across enterprise connectivity (VPN, SFTP, REST APIs, SSL/TLS), "
        f"266 AWS interface migrations, and a 98% 1-day SLA, I'd welcome the chance to discuss how I can contribute.\n\n"
        f"Based in Chennai, India — ready to relocate to Singapore (Employment Pass / EP sponsorship required).\n"
        f"Notice Period: 30 days | Portfolio: https://your-portfolio.example.com\n\n"
        f"Best regards,\nCandidate Name\n+00 0000000000"
    )

    token = uuid.uuid4().hex[:10]
    _set_pending(token, {
        "kind": "followup",
        "job_id": job_id,
        "url": entry.get("url", ""),
        "company": company,
        "role_title": role_title,
        "recruiter_email": recruiter_email,
        "fit_score": entry.get("fit_score", 0),
        "subject": subject,
        "body": body,
        "attachments": [],
    })
    send_tg_message(
        chat_id,
        f"Follow-up for {role_title} @ {company}\nTo: {recruiter_email}\nSubject: {subject}\n\n{body}",
        reply_markup=_approval_keyboard(token, "✅ Send Follow-Up", "📝 Draft Follow-Up"),
    )


def _send_error_with_recovery(chat_id: int, raw_text: str, exc: Exception) -> None:
    err_str = str(exc)
    err_lower = err_str.lower()
    token = uuid.uuid4().hex[:10]
    emails = EMAIL_RE.findall(raw_text or "")
    _set_pending(token, {
        "kind": "error_retry",
        "raw_text": raw_text,
        "emails": emails,
        "company": "this job",
        "role_title": "request",
    })

    if "gemini" in err_lower or "api error" in err_lower or "400" in err_lower or "429" in err_lower or "404" in err_lower:
        rows = [
            [
                {"text": "🔄 Use flash-lite & Retry", "callback_data": f"err:model:gemini-2.5-flash-lite:{token}"},
                {"text": "🔄 Use 2.5-flash & Retry", "callback_data": f"err:model:gemini-2.5-flash:{token}"},
            ],
            [
                {"text": "⚙️ Retry No System Prompt", "callback_data": f"err:nosys:{token}"},
                {"text": "❌ Skip", "callback_data": f"act:skip:{token}"},
            ],
        ]
    elif "401" in err_lower or "403" in err_lower or "blocked automated page read" in err_lower:
        rows = [
            [
                {"text": "📋 Paste JD (Keep Email)", "callback_data": f"err:paste:{token}"},
                {"text": "❌ Skip", "callback_data": f"act:skip:{token}"},
            ]
        ]
    else:
        rows = [
            [
                {"text": "🔁 Retry", "callback_data": f"err:retry:{token}"},
                {"text": "❌ Skip", "callback_data": f"act:skip:{token}"},
            ]
        ]

    send_tg_message(
        chat_id,
        f"❌ Failed (model: {ACTIVE_GEMINI_MODEL}):\n{err_str[:700]}",
        reply_markup={"inline_keyboard": rows},
    )


def handle_callback_query(cb: Dict[str, Any]) -> None:
    global ACTIVE_GEMINI_MODEL, USE_SYSTEM_INSTRUCTION
    cb_id = cb.get("id")
    chat_id = cb.get("message", {}).get("chat", {}).get("id")
    data = cb.get("data", "")

    if not chat_id or (":" not in data):
        return
    in_friends = is_friends_chat(chat_id)
    if not in_friends and ALLOWED_CHAT_ID and str(chat_id) != ALLOWED_CHAT_ID:
        return

    if cb_id:
        try:
            tg_api("answerCallbackQuery", data={"callback_query_id": cb_id})
        except Exception:
            pass

    if in_friends or data.startswith("fr:"):
        handle_friends_callback(
            chat_id,
            cb,
            send_tg_message,
            send_tg_document,
            gemini_api_key=GEMINI_API_KEY,
            github_token=GITHUB_DISPATCH_TOKEN,
            github_repo=GITHUB_REPO,
        )
        return

    if data.startswith("card:"):
        _, mode_name = data.split(":", 1)
        msg_text = (cb.get("message") or {}).get("text", "").strip()
        if not msg_text:
            send_tg_message(chat_id, "Could not read job card text. Please forward the job message here.")
            return
        prefix = mode_name if mode_name in ("review", "preview", "draft", "send") else "review"
        handle_job_request(chat_id, f"/{prefix} {msg_text}")
        return

    if data.startswith("err:"):
        parts = data.split(":")
        err_kind = parts[1]
        if err_kind == "model" and len(parts) == 4:
            new_model, token = parts[2], parts[3]
            pending = _pop_pending(token)
            if not pending:
                send_tg_message(chat_id, "This retry expired. Send the job again.")
                return
            ACTIVE_GEMINI_MODEL = new_model
            send_tg_message(chat_id, f"Switched model to `{ACTIVE_GEMINI_MODEL}`. Retrying...")
            handle_job_request(chat_id, pending["raw_text"])
            return
        if err_kind == "nosys" and len(parts) == 3:
            token = parts[2]
            pending = _pop_pending(token)
            if not pending:
                send_tg_message(chat_id, "This retry expired. Send the job again.")
                return
            USE_SYSTEM_INSTRUCTION = False
            send_tg_message(chat_id, "Disabled systemInstruction (moved to user prompt). Retrying...")
            handle_job_request(chat_id, pending["raw_text"])
            return
        if err_kind == "paste" and len(parts) == 3:
            token = parts[2]
            pending = _pop_pending(token)
            if not pending:
                send_tg_message(chat_id, "This action expired. Paste the JD + email directly.")
                return
            saved_emails = pending.get("emails") or []
            AWAITING_JD_CONTEXT[chat_id] = {"emails": saved_emails, "raw_text": pending.get("raw_text", "")}
            em_note = f" (saved email: {', '.join(saved_emails)})" if saved_emails else " (include recruiter email too)"
            send_tg_message(chat_id, f"📋 Paste the Job Description text now{em_note}:")
            return
        if err_kind == "retry" and len(parts) == 3:
            token = parts[2]
            pending = _pop_pending(token)
            if not pending:
                send_tg_message(chat_id, "This retry expired. Send the job again.")
                return
            handle_job_request(chat_id, pending["raw_text"])
            return

    if data.startswith("cmd:"):
        _, cmd_name, arg = data.split(":", 2)
        if cmd_name == "review":
            handle_job_request(chat_id, f"/review {arg}")
        elif cmd_name == "preview":
            handle_job_request(chat_id, f"/preview {arg}")
        elif cmd_name == "preview_raw":
            pending = _pop_pending(arg)
            if not pending:
                send_tg_message(chat_id, "This action expired. Send the Job ID or JD again.")
                return
            handle_job_request(chat_id, f"/preview {pending['raw_text']}")
        elif cmd_name == "followup":
            run_followup_command(chat_id, f"/followup {arg}")
        elif cmd_name == "force":
            pending = _pop_pending(arg)
            if not pending:
                send_tg_message(chat_id, "This action expired. Send the Job ID again.")
                return
            handle_job_request(chat_id, f"/force {pending['raw_text']}")
        return

    if not data.startswith("act:"):
        return

    _, action, token = data.split(":", 2)
    pending = _pop_pending(token)

    if not pending:
        send_tg_message(chat_id, "This action expired (server restarted). Send the Job ID again.")
        return

    if action == "skip":
        send_tg_message(chat_id, f"Skipped {pending['role_title']} @ {pending['company']}.")
        return

    attachments: List[Path] = [Path(p) for p in pending.get("attachments", []) if Path(p).exists()]
    if not attachments and pending.get("tailored"):
        try:
            profile = load_master_profile()
            regen_path = (
                build_resume_docx(profile, pending["tailored"], OUTPUT_PDF_DIR, pending["job_id"])
                if pending.get("wants_word")
                else build_resume_pdf(profile, pending["tailored"], OUTPUT_PDF_DIR, pending["job_id"])
            )
            attachments = [regen_path]
        except Exception as regen_exc:
            print(f"[WARN] Resume regeneration failed: {regen_exc}", flush=True)
    try:
        if action == "send":
            send_email(
                GMAIL_ADDRESS,
                GMAIL_APP_PASSWORD,
                pending["recruiter_email"],
                pending["subject"],
                pending["body"],
                attachments,
            )
            status = "followup_sent" if pending.get("kind") == "followup" else "sent"
        else:
            save_gmail_draft(
                GMAIL_ADDRESS,
                GMAIL_APP_PASSWORD,
                pending["recruiter_email"],
                pending["subject"],
                pending["body"],
                attachments,
            )
            status = "followup_drafted" if pending.get("kind") == "followup" else "drafted"
    except Exception as exc:
        _set_pending(token, pending)
        send_tg_message(
            chat_id,
            f"Gmail error: {exc}",
            reply_markup={
                "inline_keyboard": [[
                    {"text": "🔁 Retry Send", "callback_data": f"act:send:{token}"},
                    {"text": "📝 Save Draft", "callback_data": f"act:draft:{token}"},
                    {"text": "❌ Skip", "callback_data": f"act:skip:{token}"},
                ]]
            },
        )
        return

    if pending.get("kind") != "followup":
        now_iso = datetime.now(timezone.utc).isoformat()
        save_applied_entry(
            pending["job_id"],
            {
                "job_id": pending["job_id"],
                "url": pending["url"],
                "company": pending["company"],
                "role_title": pending["role_title"],
                "recruiter_email": pending["recruiter_email"],
                "fit_score": pending["fit_score"],
                "status": status,
                "target_region": pending.get("target_region", ""),
                "attachment_type": pending.get("attachment_type", ""),
                "matched_keywords": pending.get("matched_keywords", []),
                "gaps": pending.get("gaps", "None"),
                "email_subject": pending.get("subject", ""),
                "email_body": pending.get("body", ""),
                "jd_text": pending.get("jd_text", ""),
                "scrape_source": "Telegram Bot",
                "apply_method": "email",
                "applied_at": now_iso if status == "sent" else "",
                "timestamp": now_iso,
                "email_history": [{
                    "direction": "sent",
                    "timestamp": now_iso,
                    "subject": pending.get("subject", ""),
                    "from_addr": GMAIL_ADDRESS,
                    "to_addr": pending["recruiter_email"],
                    "body": pending.get("body", ""),
                }],
            },
        )
    send_tg_message(
        chat_id,
        f"Done: {status.upper()} to {pending['recruiter_email']} ({pending['role_title']} @ {pending['company']}).",
    )


def handle_job_request(chat_id: int, raw_text: str) -> None:
    stripped = raw_text.strip()
    lower = stripped.lower()

    if stripped in ("/start", "/menu", "ℹ️ Help") or lower in ("/help", "help", "menu"):
        send_welcome_menu(chat_id)
        return
    if stripped == "🌍 Global Scan" or lower.startswith(("/globalscan", "globalscan", "/scan")):
        run_global_scan_command(chat_id, email_only=False)
        return
    if stripped == "📧 Scan Email Jobs" or lower.startswith(("/emailscan", "emailscan")):
        run_global_scan_command(chat_id, email_only=True)
        return
    if stripped == "📋 Recent Apps" or lower.startswith("/list"):
        run_list_command(chat_id, prompt_followup=False)
        return
    if stripped == "✉️ Follow-Up":
        run_list_command(chat_id, prompt_followup=True)
        return
    if lower.startswith("/followup"):
        run_followup_command(chat_id, raw_text)
        return

    if chat_id in AWAITING_JD_CONTEXT and not lower.startswith("/"):
        ctx = AWAITING_JD_CONTEXT.pop(chat_id)
        saved_emails = ctx.get("emails") or []
        if saved_emails and not EMAIL_RE.search(raw_text):
            raw_text = f"{' '.join(saved_emails)}\n\n{raw_text}"
        stripped = raw_text.strip()
        lower = stripped.lower()

    mode = DEFAULT_SEND_MODE
    force = False

    if lower.startswith(("/preview", "preview ")):
        mode = "preview"
    elif lower.startswith(("/review", "review ")):
        mode = "confirm"
    elif lower.startswith(("/draft", "draft ")):
        mode = "draft"
    elif lower.startswith(("/send", "send ")):
        mode = "send"
    elif lower.startswith(("/force", "force ")):
        force = True

    send_tg_message(chat_id, "Reviewing job listing...")

    try:
        job = parse_job_input(raw_text)
        job_id = job.job_id

        if not force and mode != "preview":
            prev = get_applied_entry(job_id)
            if prev:
                send_tg_message(
                    chat_id,
                    f"Already processed {job_id} ({prev.get('company')} - {prev.get('role_title')}) "
                    f"with status '{prev.get('status')}'. Send `/force <same input>` to re-run.",
                )
                return

        if not force and mode != "preview" and not job.emails:
            token = uuid.uuid4().hex[:10]
            _set_pending(token, {
                "kind": "no_email",
                "raw_text": raw_text,
                "company": "this listing",
                "role_title": job.title,
            })
            send_tg_message(
                chat_id,
                f"🌐 No Recruiter Email Found (0 AI tokens used):\n\"{job.title}\"\n\nThis looks like a portal-only job. Choose an option:",
                reply_markup={
                    "inline_keyboard": [
                        [
                            {"text": "📋 Add Email & Paste JD", "callback_data": f"err:paste:{token}"},
                            {"text": "👀 Preview Resume", "callback_data": f"cmd:preview_raw:{token}"},
                        ],
                        [{"text": "❌ Skip", "callback_data": f"act:skip:{token}"}],
                    ]
                },
            )
            return

        if not force and not _looks_relevant_role(job.title, job.description):
            token = uuid.uuid4().hex[:10]
            _set_pending(token, {
                "kind": "force_tailor",
                "raw_text": raw_text,
                "company": "this listing",
                "role_title": job.title,
            })
            send_tg_message(
                chat_id,
                f"⚠️ Low-Fit Warning (0 AI tokens used):\n\"{job.title}\" doesn't look like an IT / Integration / Support / Engineering role.\n\nTap below if you still want to tailor & apply:",
                reply_markup={
                    "inline_keyboard": [[
                        {"text": "⚡ Tailor Anyway", "callback_data": f"cmd:force:{token}"},
                        {"text": "❌ Skip", "callback_data": f"act:skip:{token}"},
                    ]]
                },
            )
            return

        tailored = tailor_application(
            job,
            GEMINI_API_KEY,
            ACTIVE_GEMINI_MODEL,
            use_system_instruction=USE_SYSTEM_INSTRUCTION,
        )
        profile = load_master_profile()
        wants_word = _wants_word_only(job.description)
        resume_path = (
            build_resume_docx(profile, tailored, OUTPUT_PDF_DIR, job_id)
            if wants_word
            else build_resume_pdf(profile, tailored, OUTPUT_PDF_DIR, job_id)
        )
    except Exception as exc:
        _send_error_with_recovery(chat_id, raw_text, exc)
        return

    attachments = [resume_path]
    attach_note = "Word (.docx) only (requested in JD)" if wants_word else "PDF only"
    company = tailored.get("company", "Unknown")
    role_title = tailored.get("role_title", job.title)
    fit_score = int(tailored.get("fit_score", 0))
    fit_reason = tailored.get("fit_reason", "")
    recruiter_email = tailored.get("recruiter_email")
    subject = tailored.get("email_subject", f"Application for {role_title} - Candidate Name")
    body = tailored.get("email_body", "")

    matched_kw = ", ".join(tailored.get("matched_keywords", [])[:6])
    gaps = tailored.get("gaps", "None")
    summary_msg = (
        f"Role: {role_title}\n"
        f"Company: {company}\n"
        f"Fit: {fit_score}/10 — {fit_reason}\n"
        f"Matched: {matched_kw or 'N/A'}\n"
        f"Gaps: {gaps}\n"
        f"Attachment: {attach_note}\n"
        f"Recruiter Email: {recruiter_email or 'NOT FOUND'}\n"
        f"Job URL: {job.url}"
    )

    if mode == "preview":
        send_tg_document(chat_id, resume_path, caption=summary_msg)
        send_tg_message(chat_id, f"Subject: {subject}\n\n{body}")
        return

    if not recruiter_email:
        send_tg_document(chat_id, resume_path, caption=f"{summary_msg}\n\nNo recruiter email found—resume attached for manual apply.")
        return

    if mode == "confirm":
        token = uuid.uuid4().hex[:10]
        _set_pending(token, {
            "kind": "apply",
            "job_id": job_id,
            "url": job.url,
            "company": company,
            "role_title": role_title,
            "recruiter_email": recruiter_email,
            "fit_score": fit_score,
            "subject": subject,
            "body": body,
            "jd_text": job.description[:8000],
            "matched_keywords": tailored.get("matched_keywords", []),
            "gaps": tailored.get("gaps", "None"),
            "target_region": tailored.get("target_region", ""),
            "attachment_type": attach_note,
            "attachments": [str(p) for p in attachments],
            "tailored": tailored,
            "wants_word": wants_word,
        })
        try:
            send_tg_document(chat_id, resume_path, caption=summary_msg)
            send_tg_message(
                chat_id,
                f"Subject: {subject}\n\n{body}",
                reply_markup=_approval_keyboard(token),
            )
        except Exception as exc:
            print(f"[ERROR] Telegram confirm send failed: {exc}", flush=True)
            send_tg_message(chat_id, f"Generated resume for {role_title} @ {company}, but Telegram send failed: {exc}")
        return

    if mode == "send" and fit_score < MIN_FIT_SCORE and not force:
        send_tg_document(
            chat_id,
            resume_path,
            caption=f"{summary_msg}\n\nSkipped auto-send because fit ({fit_score}/10) < MIN_FIT_SCORE ({MIN_FIT_SCORE}). Use `/send {job_id}` or `/force {job_id}` to override.",
        )
        return

    try:
        if mode == "send":
            send_email(GMAIL_ADDRESS, GMAIL_APP_PASSWORD, recruiter_email, subject, body, attachments)
            status = "sent"
        else:
            save_gmail_draft(GMAIL_ADDRESS, GMAIL_APP_PASSWORD, recruiter_email, subject, body, attachments)
            status = "drafted"
    except Exception as exc:
        send_tg_document(chat_id, resume_path, caption=f"{summary_msg}\n\nGmail error: {exc}")
        return

    now_iso = datetime.now(timezone.utc).isoformat()
    save_applied_entry(
        job_id,
        {
            "job_id": job_id,
            "url": job.url,
            "company": company,
            "role_title": role_title,
            "recruiter_email": recruiter_email,
            "fit_score": fit_score,
            "status": status,
            "target_region": tailored.get("target_region", ""),
            "attachment_type": attach_note,
            "matched_keywords": tailored.get("matched_keywords", []),
            "gaps": tailored.get("gaps", "None"),
            "email_subject": subject,
            "email_body": body,
            "jd_text": job.description[:8000],
            "scrape_source": "Telegram Bot",
            "apply_method": "email",
            "applied_at": now_iso if status == "sent" else "",
            "timestamp": now_iso,
            "tailored_headline": tailored.get("tailored_headline", ""),
            "tailored_summary": tailored.get("tailored_summary", ""),
            "email_history": [{
                "direction": "sent",
                "timestamp": now_iso,
                "subject": subject,
                "from_addr": GMAIL_ADDRESS,
                "to_addr": recruiter_email,
                "body": body,
            }],
        },
    )

    send_tg_document(chat_id, resume_path, caption=f"Status: {status.upper()} ({attach_note})\n{summary_msg}")


def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("Missing TELEGRAM_BOT_TOKEN in .env")
    if not GEMINI_API_KEY:
        raise RuntimeError("Missing GEMINI_API_KEY in .env")

    me = requests.get(f"https://api.telegram.org/bot{BOT_TOKEN}/getMe", timeout=15).json()
    if not me.get("ok"):
        raise RuntimeError(f"Telegram getMe failed: {me}")
    bot_username = me["result"].get("username")
    requests.get(f"https://api.telegram.org/bot{BOT_TOKEN}/deleteWebhook", timeout=15)

    print(f"Singapore Job Apply Bot (@{bot_username}) is listening on Telegram...")
    offset = 0
    while True:
        try:
            res = requests.get(
                f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates",
                params={"offset": offset, "timeout": 20},
                timeout=30,
            ).json()

            if not res.get("ok"):
                print(f"[ERROR] Telegram getUpdates failed: {res}")
                time.sleep(5)
                continue

            for update in res.get("result", []):
                offset = update["update_id"] + 1
                if "callback_query" in update:
                    handle_callback_query(update["callback_query"])
                    continue

                msg = update.get("message") or {}
                chat_id = msg.get("chat", {}).get("id")
                text = msg.get("text", "")
                if not chat_id:
                    continue

                if is_friends_chat(chat_id):
                    if text or msg.get("document") or msg.get("caption"):
                        handle_friends_message(chat_id, msg, BOT_TOKEN, send_tg_message, gemini_api_key=GEMINI_API_KEY)
                    continue

                if not text:
                    continue

                print(f"[MSG] chat_id={chat_id} text={text!r}")

                if not ALLOWED_CHAT_ID:
                    send_tg_message(chat_id, f"Your Telegram Chat ID is: {chat_id}\nSet ALLOWED_TELEGRAM_CHAT_ID={chat_id} in .env to lock this bot to you.")
                    continue

                if str(chat_id) != ALLOWED_CHAT_ID:
                    continue

                if text.strip().lower() in ("/start", "/menu"):
                    send_welcome_menu(chat_id)
                    continue

                handle_job_request(chat_id, text)
        except KeyboardInterrupt:
            print("Stopped.")
            break
        except Exception as exc:
            print(f"[ERROR] Polling error: {exc}")
            time.sleep(5)


if __name__ == "__main__":
    main()
