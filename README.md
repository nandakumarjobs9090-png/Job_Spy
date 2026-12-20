# Job_Spy — AI Job Discovery & Tailoring Bot

A free, 24/7 hybrid job-search and application assistant powered by **Telegram**, **Render.com**, **GitHub Actions**, **Gemini**, and **Google Apps Script**.

## Architecture

- **Telegram Bot (`bot.py` + `server.py` on Render Free Tier):**
  - 100% button-driven UI (`🌍 Global Scan`, `🔍 Scan SG Jobs`, `📋 Recent Apps`, `✉️ Follow-Up`).
  - Accepts Job IDs, public job URLs (with We Work Remotely RSS fallback), or raw pasted Job Descriptions.
  - **0-token Pre-Gemini Title Filter** warns before spending AI tokens on unrelated roles.
  - **1-tap approval buttons** (`✅ Send Email`, `📝 Save Draft`, `❌ Skip`).
- **On-Demand 4-Region Scanner (`daily_scan.py` on GitHub Actions — 7 GB RAM, 0 AI tokens):**
  - Scans **Singapore**, **Dubai (UAE)**, **Europe (Visa Sponsored)**, and **Remote (Global)** via `python-jobspy`, Arbeitnow API, Remotive API, We Work Remotely RSS, and `jobsinsingapore.in`.
  - Scores full JDs against `master_profile.json`, extracts salary + recruiter emails (filtering out PDPA/privacy/noreply footers), and deduplicates cross-site reposts via `seen_jobs.json`.
- **Truth-Preserving Resume & Humanized Email (`tailor.py`, `pdf_builder.py`, `docx_builder.py`):**
  - Inspired by `resume-tailoring-skill` and `blader/humanizer` (no fabricated skills, no AI clichés).
  - Prompt-injection defense strips hidden LLM honeypots from untrusted JDs.
  - Automatically matches relocation/remote logistics to the job's region and generates **`.docx` only** when MS Word is requested (otherwise **`.pdf` only**).
- **HTTPS Gmail Bridge (`google_apps_script.gs` + `mailer.py`):**
  - Bypasses Render Free Tier's blocked SMTP ports (`465`/`587`) by sending/drafting via a private Google Apps Script Web App over HTTPS (`443`).

## Setup

1. **Configure your profile:**
   ```bash
   cp master_profile.example.json master_profile.json
   ```
   Edit `master_profile.json` with your real details (it is gitignored by default).

2. **Deploy the Gmail HTTPS Bridge (optional for Render):**
   - Paste `google_apps_script.gs` into [script.google.com](https://script.google.com), set your `SECRET_TOKEN`, and deploy as a **Web App**.

3. **Deploy to Render.com (Free Web Service):**
   - Connect your repo using `render.yaml` and set `TELEGRAM_BOT_TOKEN`, `ALLOWED_TELEGRAM_CHAT_ID`, `GEMINI_API_KEY`, `GMAIL_WEBHOOK_URL`, `GMAIL_WEBHOOK_SECRET`, `GITHUB_REPO`, and `GITHUB_DISPATCH_TOKEN`.

4. **Enable Global Scan on GitHub Actions:**
   - Add `TELEGRAM_BOT_TOKEN` and `ALLOWED_TELEGRAM_CHAT_ID` to **Settings → Secrets and variables → Actions**.
