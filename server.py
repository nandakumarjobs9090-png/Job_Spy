import hashlib
import hmac
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict
import requests
from flask import Flask, jsonify, request, send_file

from bot import (
    ALLOWED_CHAT_ID,
    BOT_TOKEN,
    GEMINI_API_KEY,
    GEMINI_MODEL,
    GITHUB_DISPATCH_TOKEN,
    GITHUB_REPO,
    GMAIL_ADDRESS,
    GMAIL_APP_PASSWORD,
    OUTPUT_PDF_DIR,
    _looks_relevant_role,
    _wants_word_only,
    handle_callback_query,
    handle_job_request,
    run_global_scan_command,
    send_welcome_menu,
    send_tg_message,
)
from docx_builder import build_resume_docx
from mailer import save_gmail_draft, send_email
from pdf_builder import build_resume_pdf
from scraper import parse_job_input
from sync_previous_data import sync_gmail_sent_and_replies
from tailor import load_master_profile, tailor_application, tailor_followup, tailor_interview_prep, tailor_linkedin_dm
from tracker import _get_firestore, get_applied_entry, save_applied_entry
from tracker import _get_firestore, save_applied_entry

app = Flask(__name__)

ALLOWED_WEB_EMAIL = os.getenv("ALLOWED_WEB_EMAIL", "you@gmail.com").strip().lower()
_RAW_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()
WEBHOOK_SECRET = hashlib.sha256(_RAW_SECRET.encode("utf-8")).hexdigest()[:32] if _RAW_SECRET else ""
RENDER_EXTERNAL_URL = os.getenv("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
_webhook_registered = False

PENDING_WEB_FILES: Dict[str, Path] = {}


@app.after_request
def add_cors_headers(response):
    origin = request.headers.get("Origin", "")
    if origin in ("https://your-tracker.web.app", "https://your-tracker.firebaseapp.com") or origin.startswith("http://localhost"):
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


def _verify_firebase_user():
    """Verify Firebase Auth ID token and lock strictly to ALLOWED_WEB_EMAIL."""
    auth_hdr = request.headers.get("Authorization", "")
    if not auth_hdr.startswith("Bearer "):
        return None
    token = auth_hdr.split(" ", 1)[1].strip()
    if not token:
        return None
    _get_firestore()  # ensures firebase_admin app is initialized
    from firebase_admin import auth as fb_auth
    decoded = fb_auth.verify_id_token(token)
    email = (decoded.get("email") or "").lower()
    if email != ALLOWED_WEB_EMAIL or not decoded.get("email_verified"):
        return None
    return decoded


def register_webhook(base_url: str) -> dict:
    global _webhook_registered
    if not BOT_TOKEN:
        return {"ok": False, "error": "Missing TELEGRAM_BOT_TOKEN"}
    if not base_url:
        return {"ok": False, "error": "Missing base_url"}
    webhook_url = f"{base_url.rstrip('/')}/webhook"
    payload = {"url": webhook_url}
    if WEBHOOK_SECRET:
        payload["secret_token"] = WEBHOOK_SECRET
    resp = requests.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/setWebhook",
        json=payload,
        timeout=15,
    )
    data = resp.json()
    print(f"[INFO] Telegram setWebhook -> {webhook_url}: {data}", flush=True)
    if data.get("ok"):
        _webhook_registered = True
    return data


if RENDER_EXTERNAL_URL and BOT_TOKEN:
    try:
        register_webhook(RENDER_EXTERNAL_URL)
    except Exception as exc:
        print(f"[WARN] Startup setWebhook failed: {exc}", flush=True)


@app.get("/")
@app.get("/health")
def health():
    return jsonify({"status": "ok", "webhook_registered": _webhook_registered, "has_token": bool(BOT_TOKEN), "has_chat_id": bool(ALLOWED_CHAT_ID)}), 200


@app.get("/setup-webhook")
def setup_webhook():
    base = RENDER_EXTERNAL_URL or request.url_root.rstrip("/").replace("http://", "https://", 1)
    try:
        result = register_webhook(base)
        return jsonify({"webhook_base": base, "telegram": result}), 200 if result.get("ok") else 500
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.get("/cron-scan")
def cron_scan():
    if WEBHOOK_SECRET:
        supplied = request.args.get("secret", "")
        if not hmac.compare_digest(supplied, WEBHOOK_SECRET):
            return jsonify({"error": "unauthorized"}), 403
    if not ALLOWED_CHAT_ID:
        return jsonify({"error": "ALLOWED_TELEGRAM_CHAT_ID not set"}), 400
    threading.Thread(target=run_global_scan_command, args=(int(ALLOWED_CHAT_ID),), daemon=True).start()
    return jsonify({"ok": True, "started": "scan"}), 200


# --- Web App Authenticated API ---

@app.route("/api/<path:_any>", methods=["OPTIONS"])
def api_options(_any):
    return ("", 204)


@app.post("/api/scan")
def api_scan():
    if not _verify_firebase_user():
        return jsonify({"error": "Unauthorized"}), 401
    if not GITHUB_DISPATCH_TOKEN or not GITHUB_REPO:
        return jsonify({"error": "Missing GITHUB_DISPATCH_TOKEN or GITHUB_REPO on Render"}), 400
    resp = requests.post(
        f"https://api.github.com/repos/{GITHUB_REPO}/actions/workflows/daily_job_scan.yml/dispatches",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {GITHUB_DISPATCH_TOKEN}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        json={"ref": "main"},
        timeout=15,
    )
    if resp.status_code == 204:
        return jsonify({"ok": True}), 200
    return jsonify({"error": f"GitHub dispatch failed ({resp.status_code}): {resp.text[:200]}"}), 500


@app.post("/api/tailor")
def api_tailor():
    if not _verify_firebase_user():
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    raw_input = (data.get("input") or "").strip()
    force = bool(data.get("force", False))
    fmt = (data.get("format") or "auto").lower()
    if not raw_input:
        return jsonify({"error": "Missing input"}), 400

    try:
        job = parse_job_input(raw_input)
        if not force and not _looks_relevant_role(job.title, job.description):
            return jsonify({"ok": True, "low_fit_warning": True, "title": job.title, "url": job.url}), 200

        tailored = tailor_application(
            job,
            GEMINI_API_KEY,
            GEMINI_MODEL,
            openrouter_api_key=data.get("openrouter_key", ""),
            openrouter_model=data.get("openrouter_model", ""),
        )
        profile = load_master_profile()

        wants_word = _wants_word_only(job.description)
        gen_pdf = fmt in ("pdf", "both") or (fmt == "auto" and not wants_word)
        gen_docx = fmt in ("docx", "both") or (fmt == "auto" and wants_word)

        files = []
        if gen_pdf:
            p = build_resume_pdf(profile, tailored, OUTPUT_PDF_DIR, job.job_id)
            fid = uuid.uuid4().hex[:12]
            PENDING_WEB_FILES[fid] = p
            files.append({"id": fid, "filename": p.name, "kind": "PDF"})
        if gen_docx:
            d = build_resume_docx(profile, tailored, OUTPUT_PDF_DIR, job.job_id)
            fid = uuid.uuid4().hex[:12]
            PENDING_WEB_FILES[fid] = d
            files.append({"id": fid, "filename": d.name, "kind": "DOCX"})

        return jsonify({
            "ok": True,
            "job_id": job.job_id,
            "url": job.url,
            "jd_text": job.description[:8000],
            "company": tailored.get("company", "Company"),
            "role_title": tailored.get("role_title", job.title),
            "recruiter_email": tailored.get("recruiter_email") or "",
            "fit_score": tailored.get("fit_score", 0),
            "fit_reason": tailored.get("fit_reason", ""),
            "matched_keywords": tailored.get("matched_keywords", []),
            "gaps": tailored.get("gaps", "None"),
            "target_region": tailored.get("target_region", ""),
            "email_subject": tailored.get("email_subject", ""),
            "email_body": tailored.get("email_body", ""),
            "tailored_headline": tailored.get("tailored_headline", ""),
            "tailored_summary": tailored.get("tailored_summary", ""),
            "attachment_type": " + ".join(f["kind"] for f in files),
            "files": files,
        }), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


@app.get("/api/download/<file_id>")
def api_download(file_id: str):
    if not _verify_firebase_user():
        return jsonify({"error": "Unauthorized"}), 401
    path = PENDING_WEB_FILES.get(file_id)
    if not path or not path.exists():
        return jsonify({"error": "File expired or not found"}), 404
    return send_file(path, as_attachment=True, download_name=path.name)


@app.post("/api/send")
def api_send():
    if not _verify_firebase_user():
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    mode = (data.get("mode") or "send").lower()
    recipient = (data.get("recruiter_email") or "").strip()
    if not recipient:
        return jsonify({"error": "Recruiter email is required"}), 400

    attachments = [PENDING_WEB_FILES[fid] for fid in data.get("file_ids", []) if fid in PENDING_WEB_FILES and PENDING_WEB_FILES[fid].exists()]
    try:
        if mode == "draft":
            save_gmail_draft(GMAIL_ADDRESS, GMAIL_APP_PASSWORD, recipient, data.get("email_subject", ""), data.get("email_body", ""), attachments)
            status = "drafted"
        else:
            send_email(GMAIL_ADDRESS, GMAIL_APP_PASSWORD, recipient, data.get("email_subject", ""), data.get("email_body", ""), attachments)
            status = "sent"
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500

    job_id = str(data.get("job_id") or uuid.uuid4().hex[:8])
    now_iso = datetime.now(timezone.utc).isoformat()
    subj = data.get("email_subject", "")
    body = data.get("email_body", "")
    existing = get_applied_entry(job_id) or {}
    history = list(existing.get("email_history") or [])
    history.append({
        "direction": "sent",
        "timestamp": now_iso,
        "subject": subj,
        "from_addr": GMAIL_ADDRESS,
        "to_addr": recipient,
        "body": body,
    })
    save_applied_entry(
        job_id,
        {
            "job_id": job_id,
            "url": data.get("url", ""),
            "company": data.get("company", ""),
            "role_title": data.get("role_title", ""),
            "recruiter_email": recipient,
            "fit_score": data.get("fit_score", 0),
            "status": status,
            "target_region": data.get("target_region", ""),
            "attachment_type": data.get("attachment_type", ""),
            "matched_keywords": data.get("matched_keywords", []),
            "gaps": data.get("gaps", "None"),
            "email_subject": subj,
            "email_body": body,
            "jd_text": data.get("jd_text", ""),
            "scrape_source": data.get("scrape_source") or existing.get("scrape_source") or "Web App",
            "scraped_at": data.get("scraped_at") or existing.get("scraped_at") or "",
            "apply_method": data.get("apply_method") or "email",
            "applied_at": now_iso if status == "sent" else existing.get("applied_at", ""),
            "tailored_headline": data.get("tailored_headline", ""),
            "tailored_summary": data.get("tailored_summary", ""),
            "email_history": history,
            "timestamp": now_iso,
        },
    )
    return jsonify({"ok": True, "status": status, "job_id": job_id}), 200


@app.post("/api/send-draft")
def api_send_draft():
    """Build PDF/DOCX from pre-tailored Firestore draft (0 AI calls) and send via Gmail."""
    if not _verify_firebase_user():
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    job_id = str(data.get("job_id") or "").strip()
    recipient = (data.get("recruiter_email") or "").strip()
    subject = data.get("email_subject", "")
    body = data.get("email_body", "")
    fmt = (data.get("format") or "auto").lower()
    mode = (data.get("mode") or "send").lower()
    if not job_id or not recipient:
        return jsonify({"error": "job_id and recruiter_email are required"}), 400

    existing = get_applied_entry(job_id) or {}
    profile = load_master_profile()
    tailored = {
        "company": existing.get("company", "Company"),
        "role_title": existing.get("role_title", "Role"),
        "target_region": existing.get("target_region", "Global"),
        "tailored_headline": existing.get("tailored_headline", ""),
        "tailored_summary": existing.get("tailored_summary", ""),
        "top_role_bullets": existing.get("top_role_bullets", []),
        "matched_keywords": existing.get("matched_keywords", []),
    }
    wants_word = _wants_word_only(existing.get("jd_text", ""))
    gen_pdf = fmt in ("pdf", "both") or (fmt == "auto" and not wants_word)
    gen_docx = fmt in ("docx", "both") or (fmt == "auto" and wants_word)

    attachments = []
    kinds = []
    if gen_pdf:
        attachments.append(build_resume_pdf(profile, tailored, OUTPUT_PDF_DIR, job_id))
        kinds.append("PDF")
    if gen_docx:
        attachments.append(build_resume_docx(profile, tailored, OUTPUT_PDF_DIR, job_id))
        kinds.append("DOCX")

    try:
        if mode == "draft":
            save_gmail_draft(GMAIL_ADDRESS, GMAIL_APP_PASSWORD, recipient, subject, body, attachments)
            status = "drafted"
        else:
            send_email(GMAIL_ADDRESS, GMAIL_APP_PASSWORD, recipient, subject, body, attachments)
            status = "sent"
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500

    now_iso = datetime.now(timezone.utc).isoformat()
    history = list(existing.get("email_history") or [])
    if status == "sent":
        history.append({
            "direction": "sent",
            "timestamp": now_iso,
            "subject": subject,
            "from_addr": GMAIL_ADDRESS,
            "to_addr": recipient,
            "body": body,
        })
    save_applied_entry(
        job_id,
        {
            "recruiter_email": recipient,
            "email_subject": subject,
            "email_body": body,
            "attachment_type": " + ".join(kinds),
            "status": status,
            "applied_at": now_iso if status == "sent" else existing.get("applied_at", ""),
            "email_history": history,
            "timestamp": now_iso,
        },
    )
    return jsonify({"ok": True, "status": status, "job_id": job_id}), 200


@app.post("/api/followup-tailor")
def api_followup_tailor():
    if not _verify_firebase_user():
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    try:
        res = tailor_followup(
            data.get("role_title", ""),
            data.get("company", ""),
            data.get("jd_text", ""),
            data.get("matched_keywords", []),
            data.get("email_body", ""),
            GEMINI_API_KEY,
            GEMINI_MODEL,
            openrouter_api_key=data.get("openrouter_key", ""),
            openrouter_model=data.get("openrouter_model", ""),
            followup_number=int(data.get("followup_number", 1)),
            previous_followups=data.get("previous_followups", []),
        )
        return jsonify({"ok": True, **res}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/api/linkedin-dm")
def api_linkedin_dm():
    if not _verify_firebase_user():
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    try:
        dm = tailor_linkedin_dm(
            data.get("role_title", ""),
            data.get("company", ""),
            data.get("skills", []),
            data.get("url", ""),
            GEMINI_API_KEY,
            GEMINI_MODEL,
            openrouter_api_key=data.get("openrouter_key", ""),
            openrouter_model=data.get("openrouter_model", ""),
        )
        return jsonify({"ok": True, "dm": dm}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/api/check-replies")
def api_check_replies():
    if not _verify_firebase_user():
        return jsonify({"error": "Unauthorized"}), 401
    db = _get_firestore()
    if db is None:
        return jsonify({"error": "Firestore not configured on Render"}), 400
    data = request.get_json(silent=True) or {}
    try:
        count = sync_gmail_sent_and_replies(
            db,
            openrouter_key=data.get("openrouter_key", ""),
            openrouter_model=data.get("openrouter_model", ""),
        )
        return jsonify({"ok": True, "synced": count}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/api/reply")
def api_reply():
    if not _verify_firebase_user():
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    job_id = str(data.get("job_id") or "").strip()
    recipient = (data.get("recruiter_email") or "").strip()
    subject = (data.get("subject") or "").strip()
    body = (data.get("body") or "").strip()
    in_reply_to = (data.get("in_reply_to") or "").strip()
    if not recipient or not body:
        return jsonify({"error": "Recipient and body are required"}), 400
    try:
        send_email(GMAIL_ADDRESS, GMAIL_APP_PASSWORD, recipient, subject, body, [], in_reply_to=in_reply_to)
        now_iso = datetime.now(timezone.utc).isoformat()
        if job_id:
            existing = get_applied_entry(job_id) or {}
            history = list(existing.get("email_history") or [])
            history.append({
                "direction": "sent",
                "timestamp": now_iso,
                "subject": subject,
                "from_addr": GMAIL_ADDRESS,
                "to_addr": recipient,
                "body": body,
            })
            save_applied_entry(job_id, {"email_history": history, "followup_sent_at": now_iso})
        return jsonify({"ok": True, "timestamp": now_iso}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/api/interview-prep")
def api_interview_prep():
    if not _verify_firebase_user():
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    try:
        prep = tailor_interview_prep(
            data.get("role_title", ""),
            data.get("company", ""),
            data.get("jd_text", ""),
            data.get("gaps", "None"),
            data.get("matched_keywords", []),
            GEMINI_API_KEY,
            GEMINI_MODEL,
            openrouter_api_key=data.get("openrouter_key", ""),
            openrouter_model=data.get("openrouter_model", ""),
        )
        job_id = str(data.get("job_id") or "").strip()
        if job_id:
            save_applied_entry(job_id, {"interview_prep": prep})
        return jsonify({"ok": True, "prep": prep}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/webhook")
def telegram_webhook():
    if WEBHOOK_SECRET:
        header_secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if not hmac.compare_digest(header_secret, WEBHOOK_SECRET):
            print("[WARN] Webhook rejected: invalid secret token", flush=True)
            return jsonify({"error": "unauthorized"}), 403

    update = request.get_json(silent=True) or {}
    if "callback_query" in update:
        print("[WEBHOOK] callback_query received", flush=True)
        threading.Thread(target=handle_callback_query, args=(update["callback_query"],), daemon=True).start()
        return jsonify({"ok": True}), 200

    msg = update.get("message") or {}
    chat_id = msg.get("chat", {}).get("id")
    text = msg.get("text", "")
    print(f"[WEBHOOK] chat_id={chat_id} text={text!r}", flush=True)

    if not chat_id or not text:
        return jsonify({"ok": True}), 200

    if ALLOWED_CHAT_ID and str(chat_id) != ALLOWED_CHAT_ID:
        print(f"[WARN] Ignored unauthorized chat_id={chat_id}", flush=True)
        return jsonify({"ok": True}), 200

    if not ALLOWED_CHAT_ID:
        threading.Thread(
            target=send_tg_message,
            args=(chat_id, f"Your Telegram Chat ID is: {chat_id}\nSet ALLOWED_TELEGRAM_CHAT_ID={chat_id} in Render Env Vars."),
            daemon=True,
        ).start()
        return jsonify({"ok": True}), 200

    if text.strip().lower() in ("/start", "/menu"):
        threading.Thread(target=send_welcome_menu, args=(chat_id,), daemon=True).start()
        return jsonify({"ok": True}), 200

    threading.Thread(target=handle_job_request, args=(chat_id, text), daemon=True).start()
    return jsonify({"ok": True}), 200
