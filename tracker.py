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
        db.collection("applied_jobs").document(job_id).set(entry)
        return
    log = load_applied_log()
    log[job_id] = entry
    APPLIED_LOG_PATH.write_text(json.dumps(log, indent=2), encoding="utf-8")
