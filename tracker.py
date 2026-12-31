import json
import os
from pathlib import Path
from typing import Any, Dict

BASE_DIR = Path(__file__).parent
APPLIED_LOG_PATH = BASE_DIR / "applied_jobs.json"
FIREBASE_SA_JSON = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()

_firestore_db = None


def _get_firestore():
    global _firestore_db
    if _firestore_db is not None:
        return _firestore_db
    if not FIREBASE_SA_JSON:
        return None
    try:
        import firebase_admin
        from firebase_admin import credentials, firestore

        if not firebase_admin._apps:
            cred_dict = json.loads(FIREBASE_SA_JSON)
            cred = credentials.Certificate(cred_dict)
            firebase_admin.initialize_app(cred)
        _firestore_db = firestore.client()
        return _firestore_db
    except Exception as exc:
        print(f"[WARN] Firestore init failed, using local JSON fallback: {exc}", flush=True)
        return None


def load_applied_log() -> Dict[str, Any]:
    db = _get_firestore()
    if db is not None:
        docs = db.collection("applied_jobs").stream()
        return {doc.id: doc.to_dict() for doc in docs}
    if not APPLIED_LOG_PATH.exists():
        return {}
    return json.loads(APPLIED_LOG_PATH.read_text(encoding="utf-8"))


def get_applied_entry(job_id: str) -> Dict[str, Any] | None:
    db = _get_firestore()
    if db is not None:
        snap = db.collection("applied_jobs").document(job_id).get()
        return snap.to_dict() if snap.exists else None
    return load_applied_log().get(job_id)


def save_applied_entry(job_id: str, entry: Dict[str, Any]) -> None:
    db = _get_firestore()
    if db is not None:
        db.collection("applied_jobs").document(job_id).set(entry, merge=True)
        return
    log = load_applied_log()
    log[job_id] = entry
    APPLIED_LOG_PATH.write_text(json.dumps(log, indent=2), encoding="utf-8")


def save_scanned_jobs(jobs: list, scanned_at_iso: str) -> None:
    """Persist discovered qualified jobs into Firestore scanned_jobs collection."""
    db = _get_firestore()
    if db is None or not jobs:
        return
    batch = db.batch()
    for j in jobs:
        doc_id = str(j.get("job_id") or j.get("key") or "")
        if not doc_id:
            continue
        payload = {
            "title": j.get("title", ""),
            "company": j.get("company", ""),
            "region": j.get("region", "Singapore"),
            "source": j.get("source", ""),
            "url": j.get("url", ""),
            "emails": j.get("emails", []),
            "skills": j.get("skills", []),
            "salary": j.get("salary", ""),
            "has_visa": bool(j.get("has_visa")),
            "is_agency": bool(j.get("is_agency")),
            "score": j.get("score", 0),
            "scanned_at": scanned_at_iso,
        }
        batch.set(db.collection("scanned_jobs").document(doc_id), payload, merge=True)
    batch.commit()


def save_scan_status(total_found: int, email_only: bool, scanned_at_iso: str) -> None:
    """Persist last Global Scan completion status so the web app can notify the user."""
    db = _get_firestore()
    if db is None:
        return
    db.collection("settings").document("last_scan").set(
        {
            "finished_at": scanned_at_iso,
            "total_found": int(total_found),
            "email_only": bool(email_only),
        },
        merge=True,
    )
