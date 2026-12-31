import email
import hashlib
import imaplib
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from email.header import decode_header
from email.message import Message
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Dict, List
from dotenv import load_dotenv
from tailor import classify_reply_is_auto

BASE_DIR = Path(__file__).parent
load_dotenv(BASE_DIR / ".env")

APPLIED_LOG_PATH = BASE_DIR / "applied_jobs.json"


def _decode_str(val: str) -> str:
    if not val:
        return ""
    parts = decode_header(val)
    out = []
    for text, enc in parts:
        if isinstance(text, bytes):
            out.append(text.decode(enc or "utf-8", errors="replace"))
        else:
            out.append(str(text))
    return "".join(out)


def _extract_plain_body(msg: Message) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in str(part.get("Content-Disposition", "")).lower():
                payload = part.get_payload(decode=True)
                if payload:
                    return payload.decode(part.get_content_charset() or "utf-8", errors="replace")
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            return payload.decode(msg.get_content_charset() or "utf-8", errors="replace")
    return ""


def _init_firestore(sa_path_arg: str = ""):
    import firebase_admin
    from firebase_admin import credentials, firestore

    sa_json = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
    if sa_path_arg:
        cred = credentials.Certificate(sa_path_arg)
    elif sa_json:
        cred = credentials.Certificate(json.loads(sa_json))
    else:
        raise RuntimeError(
            "Pass path to your Firebase service account JSON: "
            "python sync_previous_data.py path/to/service-account.json"
        )

    if not firebase_admin._apps:
        firebase_admin.initialize_app(cred)
    return firestore.client()


def sync_local_applied(db) -> int:
    if not APPLIED_LOG_PATH.exists():
        print("[INFO] No local applied_jobs.json found.")
        return 0
    data = json.loads(APPLIED_LOG_PATH.read_text(encoding="utf-8"))
    count = 0
    batch = db.batch()
    for job_id, entry in data.items():
        ref = db.collection("applied_jobs").document(str(job_id))
        batch.set(ref, entry, merge=True)
        count += 1
        if count % 400 == 0:
            batch.commit()
            batch = db.batch()
    if count % 400 != 0:
        batch.commit()
    print(f"[OK] Synced {count} entries from applied_jobs.json to Firestore.")
    return count


def _batch_fetch_headers(imap: imaplib.IMAP4_SSL, msg_nums: List[bytes]) -> List[tuple]:
    """Fetch only headers for a batch of message numbers (fast, no attachment downloads)."""
    if not msg_nums:
        return []
    id_set = b",".join(msg_nums).decode("ascii")
    _, data = imap.fetch(
        id_set,
        "(BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT DATE MESSAGE-ID AUTO-SUBMITTED X-AUTOREPLY PRECEDENCE)])",
    )
    results = []
    for item in data or []:
        if isinstance(item, tuple) and len(item) >= 2:
            m = re.match(rb"^(\d+)\s", item[0])
            if m:
                results.append((m.group(1), email.message_from_bytes(item[1])))
    return results


def sync_gmail_sent_and_replies(db, openrouter_key: str = "", openrouter_model: str = "") -> int:
    gmail_addr = os.getenv("GMAIL_ADDRESS", "").strip()
    app_pw = os.getenv("GMAIL_APP_PASSWORD", "").strip()
    if not gmail_addr or not app_pw:
        print("[WARN] Skipping Gmail IMAP backfill (GMAIL_ADDRESS or GMAIL_APP_PASSWORD missing in .env).")
        return 0

    # Load existing Firestore applied_jobs to build strict allowlist
    existing_docs = {d.id: d.to_dict() for d in db.collection("applied_jobs").stream()}
    by_email: Dict[str, str] = {}
    by_subj: Dict[str, str] = {}
    for doc_id, data in existing_docs.items():
        em = (data.get("recruiter_email") or "").strip().lower()
        if em:
            by_email[em] = doc_id
        sj = re.sub(r"^(?:re|fwd?)\s*:\s*", "", (data.get("email_subject") or ""), flags=re.IGNORECASE).strip().lower()
        if sj:
            by_subj[sj] = doc_id

    since_str = (datetime.now(timezone.utc) - timedelta(days=21)).strftime("%d-%b-%Y")
    sent_records: List[Dict[str, Any]] = []
    inbox_msgs_by_subj: Dict[str, List[Dict[str, Any]]] = {}
    inbox_msgs_by_sender: Dict[str, List[Dict[str, Any]]] = {}
    sent_msgs_by_subj: Dict[str, List[Dict[str, Any]]] = {}
    sent_msgs_by_recip: Dict[str, List[Dict[str, Any]]] = {}

    with imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=20) as imap:
        imap.login(gmail_addr, app_pw)

        # 1. Scan INBOX headers only (last 21 days), then fetch text body ONLY for strict allowlist matches
        imap.select("INBOX", readonly=True)
        _, msg_nums = imap.search(None, f'(SINCE "{since_str}")')
        nums = (msg_nums[0].split() if msg_nums and msg_nums[0] else [])[-150:]
        for num, hdr_msg in _batch_fetch_headers(imap, nums):
            from_hdr = _decode_str(hdr_msg.get("From", ""))
            if gmail_addr.lower() in from_hdr.lower():
                continue
            m_sender = re.search(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}", from_hdr)
            sender_email = m_sender.group(0).lower() if m_sender else ""
            subj = _decode_str(hdr_msg.get("Subject", ""))
            norm_subj = re.sub(r"^(?:re|fwd?)\s*:\s*", "", subj, flags=re.IGNORECASE).strip().lower()

            # Strict privacy allowlist: ignore bank OTPs, personal emails, etc.
            if sender_email not in by_email and norm_subj not in by_subj:
                continue

            _, body_data = imap.fetch(num, "(BODY.PEEK[TEXT])")
            raw_text = body_data[0][1] if body_data and isinstance(body_data[0], tuple) else b""
            full_body = raw_text.decode("utf-8", errors="ignore").strip()[:4000]

            auto_hdr = (
                (hdr_msg.get("Auto-Submitted") or "").lower() not in ("", "no")
                or bool(hdr_msg.get("X-Autoreply"))
                or (hdr_msg.get("Precedence") or "").lower() in ("bulk", "auto_reply", "junk")
                or "mailer-daemon" in sender_email
            )
            is_auto = auto_hdr or classify_reply_is_auto(subj, full_body, openrouter_key, openrouter_model)

            date_hdr = hdr_msg.get("Date", "")
            try:
                reply_iso = parsedate_to_datetime(date_hdr).isoformat()
            except Exception:
                reply_iso = ""
            rec_item = {
                "direction": "received",
                "timestamp": reply_iso,
                "subject": subj,
                "from_addr": sender_email or from_hdr,
                "to_addr": gmail_addr,
                "body": full_body,
                "message_id": (hdr_msg.get("Message-ID") or "").strip(),
                "is_auto_reply": bool(is_auto),
            }
            if norm_subj:
                inbox_msgs_by_subj.setdefault(norm_subj, []).append(rec_item)
            if sender_email:
                inbox_msgs_by_sender.setdefault(sender_email, []).append(rec_item)

        # 2. Scan Sent Mail headers only (last 21 days) for matched threads
        imap.select('"[Gmail]/Sent Mail"', readonly=True)
        _, sent_nums = imap.search(None, f'(SINCE "{since_str}")')
        s_nums = (sent_nums[0].split() if sent_nums and sent_nums[0] else [])[-150:]
        for num, hdr_msg in _batch_fetch_headers(imap, s_nums):
            to_hdr = _decode_str(hdr_msg.get("To", ""))
            m_email = re.search(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}", to_hdr)
            recruiter_email = m_email.group(0) if m_email else to_hdr
            subj = _decode_str(hdr_msg.get("Subject", ""))
            norm_subj = re.sub(r"^(?:re|fwd?)\s*:\s*", "", subj, flags=re.IGNORECASE).strip().lower()
            if recruiter_email.lower() not in by_email and norm_subj not in by_subj:
                continue

            _, body_data = imap.fetch(num, "(BODY.PEEK[TEXT])")
            raw_text = body_data[0][1] if body_data and isinstance(body_data[0], tuple) else b""
            body = raw_text.decode("utf-8", errors="ignore").strip()[:4000]
            date_hdr = hdr_msg.get("Date", "")
            try:
                ts_iso = parsedate_to_datetime(date_hdr).isoformat()
            except Exception:
                ts_iso = ""

            sent_item = {
                "direction": "sent",
                "timestamp": ts_iso,
                "subject": subj,
                "from_addr": gmail_addr,
                "to_addr": recruiter_email,
                "body": body,
                "message_id": (hdr_msg.get("Message-ID") or "").strip(),
            }
            if norm_subj:
                sent_msgs_by_subj.setdefault(norm_subj, []).append(sent_item)
            if recruiter_email:
                sent_msgs_by_recip.setdefault(recruiter_email.lower(), []).append(sent_item)

        # Update existing Firestore applied_jobs docs with latest replies & full email thread
        updated_existing = 0
        batch = db.batch()
        for doc_id, data in existing_docs.items():
            em = (data.get("recruiter_email") or "").strip().lower()
            sj = re.sub(r"^(?:re|fwd?)\s*:\s*", "", (data.get("email_subject") or ""), flags=re.IGNORECASE).strip().lower()
            reps = (inbox_msgs_by_sender.get(em) or []) + (inbox_msgs_by_subj.get(sj) or [])
            sents = (sent_msgs_by_recip.get(em) or []) + (sent_msgs_by_subj.get(sj) or [])
            seen = set()
            merged: List[Dict[str, Any]] = []
            for item in list(data.get("email_history") or []) + reps + sents:
                k = (item.get("direction", ""), item.get("timestamp", ""), item.get("subject", ""))
                if k in seen:
                    continue
                seen.add(k)
                merged.append(item)
            if not merged and data.get("email_body"):
                merged.append({
                    "direction": "sent",
                    "timestamp": data.get("applied_at") or data.get("timestamp") or "",
                    "subject": data.get("email_subject") or "",
                    "from_addr": gmail_addr,
                    "to_addr": data.get("recruiter_email") or "",
                    "body": data.get("email_body") or "",
                    "message_id": "",
                })
            merged.sort(key=lambda x: x.get("timestamp") or "")

            patch: Dict[str, Any] = {}
            if len(merged) > len(data.get("email_history") or []):
                patch["email_history"] = merged

            real_reps = [r for r in reps if not r.get("is_auto_reply")]
            auto_reps = [r for r in reps if r.get("is_auto_reply")]
            if real_reps:
                latest_rep = sorted(real_reps, key=lambda x: x.get("timestamp") or "")[-1]
                if (
                    not data.get("reply_received")
                    or latest_rep["timestamp"] != data.get("last_reply_at")
                    or not data.get("reply_body")
                ):
                    patch["reply_received"] = True
                    patch["reply_type"] = "real_reply"
                    if (data.get("status") or "sent") in ("sent", "drafted"):
                        patch["status"] = "replied"
                    patch["reply_snippet"] = latest_rep["body"].replace("\n", " ")[:240]
                    patch["reply_body"] = latest_rep["body"]
                    patch["last_reply_at"] = latest_rep["timestamp"]
                    patch["last_reply_subject"] = latest_rep["subject"]
                    patch["last_reply_message_id"] = latest_rep["message_id"]
            elif auto_reps and not data.get("reply_received"):
                latest_auto = sorted(auto_reps, key=lambda x: x.get("timestamp") or "")[-1]
                if data.get("reply_type") != "auto_reply" or latest_auto["timestamp"] != data.get("last_reply_at"):
                    patch["reply_type"] = "auto_reply"
                    patch["reply_snippet"] = latest_auto["body"].replace("\n", " ")[:240]
                    patch["reply_body"] = latest_auto["body"]
                    patch["last_reply_at"] = latest_auto["timestamp"]
            if patch:
                batch.set(db.collection("applied_jobs").document(doc_id), patch, merge=True)
                updated_existing += 1
        if updated_existing:
            batch.commit()

    if sent_records:
        batch = db.batch()
        for entry in sent_records:
            batch.set(db.collection("applied_jobs").document(entry["job_id"]), entry, merge=True)
        batch.commit()

    total_synced = updated_existing + len(sent_records)
    print(f"[OK] Replies matched on existing docs: {updated_existing}; Sent backfilled: {len(sent_records)}")
    return total_synced


def main() -> None:
    sa_path = sys.argv[1] if len(sys.argv) > 1 else ""
    db = _init_firestore(sa_path)
    sync_local_applied(db)
    sync_gmail_sent_and_replies(db)


if __name__ == "__main__":
    main()
