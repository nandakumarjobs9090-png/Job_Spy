import hashlib
import hmac
import os
import threading
import requests
from flask import Flask, jsonify, request

from bot import (
    ALLOWED_CHAT_ID,
    BOT_TOKEN,
    handle_callback_query,
    handle_job_request,
    run_global_scan_command,
    send_tg_message,
    send_welcome_menu,
)

app = Flask(__name__)

_RAW_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()
# Telegram secret_token only allows A-Z, a-z, 0-9, _ and - (Render generateValue can include + / =)
WEBHOOK_SECRET = hashlib.sha256(_RAW_SECRET.encode("utf-8")).hexdigest()[:32] if _RAW_SECRET else ""
RENDER_EXTERNAL_URL = os.getenv("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
_webhook_registered = False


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
