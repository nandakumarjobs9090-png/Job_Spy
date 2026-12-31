<div align="center">

<!-- Animated Typing Header -->
<a href="https://github.com/nandakumarjobs9090-png/Job_Spy">
  <img src="https://readme-typing-svg.demolab.com?font=JetBrains+Mono&weight=700&size=28&duration=3000&pause=900&color=10B981&center=true&vCenter=true&width=780&lines=Job_Spy+%E2%80%94+Autonomous+AI+Job+Pipeline;4-Region+Scanner+%C2%B7+0s-Wait+Pre-Tailored+Drafts;Dual-AI+Engine+(Gemini+%2B+OpenRouter+Parallel+Racing);Stage-Aware+Follow-Ups+%C2%B7+Smart+Inbox+Reply+Sync" alt="Job_Spy Typing Header" />
</a>

<p align="center">
  <strong>A \$0/month, privacy-first job discovery, tailoring, and application tracking engine powered by Telegram, a Firebase PWA Kanban Dashboard, Render, GitHub Actions, Gemini AI, OpenRouter <code>:free</code> Parallel Racing, and Gmail.</strong><br/>
  🌐 <a href="https://job-spy-bot.web.app"><strong>Project Showcase: job-spy-bot.web.app</strong></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python" />
  <img src="https://img.shields.io/badge/Telegram-1--Tap_Bot-26A5E4?style=for-the-badge&logo=telegram&logoColor=white" alt="Telegram" />
  <img src="https://img.shields.io/badge/Firebase-Firestore_%2B_PWA-FFCA28?style=for-the-badge&logo=firebase&logoColor=black" alt="Firebase" />
  <img src="https://img.shields.io/badge/GitHub_Actions-7GB_Pre--Tailor-2088FF?style=for-the-badge&logo=githubactions&logoColor=white" alt="GitHub Actions" />
  <img src="https://img.shields.io/badge/OpenRouter-Parallel_:free_Racing-6366F1?style=for-the-badge" alt="OpenRouter" />
  <img src="https://img.shields.io/badge/Gemini_AI-Truth--Preserving-8E75B2?style=for-the-badge&logo=googlegemini&logoColor=white" alt="Gemini" />
  <img src="https://img.shields.io/badge/License-MIT-10B981?style=for-the-badge" alt="MIT License" />
</p>

</div>

---

## Why `Job_Spy`?

Most job tools either spam generic AI templates or force you to wait 30–60 seconds per application. `Job_Spy` separates **heavy scraping & background pre-tailoring** (GitHub Actions) from **instant 1-click review & send** (Telegram + Web Kanban Dashboard):

- **Zero Waiting:** Top matching email jobs and due 5-day follow-ups are **pre-tailored in the background** before you even open the app.
- **Zero Hallucinations:** Every CV, email, and follow-up is strictly grounded in your `master_profile.json` and passes `pypdf` ATS parseability verification.
- **Zero Privacy Leaks:** Inbox reply sync uses **headers-only batch IMAP + a strict `applied_jobs` allowlist** — bank OTPs, statements, and personal emails are dropped before any body is read or sent to AI.
- **\$0/Month Stack:** Runs on Render Free Tier + GitHub Actions + Firebase Spark + OpenRouter `:free` + Google Apps Script.

---

## System Architecture

```mermaid
flowchart LR
    TG["📱 Telegram Bot<br/>(Instant Commands)"] <--> RN["☁️ Render Web Service<br/>(server.py + bot.py)"]
    PWA["🖥️ Firebase PWA Dashboard<br/>(Kanban · Discover · Audit Trail)"] <-->|Bearer Auth + CORS| RN
    PWA <-->|Real-Time onSnapshot| FS[("🔥 Cloud Firestore<br/>applied_jobs · scanned_jobs")]
    RN -->|Workflow Dispatch| GA["⚙️ GitHub Actions (7 GB RAM)<br/>daily_scan.py + Pre-Tailor"]
    GA -->|Sync Jobs + Drafts| FS
    GA -->|Digest + Status| TG
    RN & GA --> AI["🧠 Dual-AI Engine<br/>Gemini Primary + OpenRouter 4x Parallel :free"]
    AI --> DOC["📄 PDF / DOCX Builder<br/>+ pypdf ATS Check"]
    DOC -->|HTTPS 443| GAS["✉️ Google Apps Script<br/>Gmail Send & Draft Bridge"]
    RN <-->|Header-First Allowlist IMAP| GM["📬 Gmail Inbox & Sent<br/>Real Reply vs OOO Classifier"]
```

---

## Core Capabilities

### 1. Discovery, Qualification & Background Pre-Tailoring
| Feature | How It Works | Cost |
| :--- | :--- | :---: |
| **🌍 4-Region Global Scanner** | Scans **Singapore**, **Dubai (UAE)**, **Europe (Visa Sponsored)**, and **Remote (Global)** across `python-jobspy` (LinkedIn, Indeed, Google, Naukri), Remotive, Arbeitnow, We Work Remotely, Greenhouse/Lever/Ashby, and regional boards. | **0 AI tokens** |
| **⚡ 0s-Wait Background Pre-Tailoring** | `daily_scan.py` automatically tailors top email-bearing matches into `applied_jobs` (`status: "drafted"`) and pre-drafts due 5-day follow-ups so your morning queue is ready for **1-click send**. | Background |
| **🎯 Full-JD Qualification & Dedupe** | Scores full descriptions against `master_profile.json`, extracts salary (`SGD`, `AED`, `EUR`, `USD`) and direct recruiter emails (filtering out `noreply@` / `dataprotection@`), and syncs `settings/last_scan` completion alerts to Telegram & Web. | **0 AI tokens** |

### 2. Dual-AI Engine & Truth-Preserving CVs
| Feature | How It Works |
| :--- | :--- |
| **🏎️ OpenRouter `:free` Parallel Racing** | Queries `/api/v1/models` live, excludes tiny `< 7B` models (`1.7b`, `lfm`, `nano`, etc.), caps `max_tokens`, and **races 4 diverse `:free` models in parallel** (`ThreadPoolExecutor`) — validating JSON and scoring quality to pick the best response. |
| **🔀 Smart Quota Routing** | **Fresh Applications** use Gemini first with automatic OpenRouter `:free` failover. **Follow-Ups, LinkedIn DMs, Interview Prep, and OOO Classification** run on **OpenRouter `:free` only**, keeping your Gemini key reserved for fresh applications. |
| **📄 Truth-Preserving CV + `pypdf` ATS Check** | Preserves your real career history and metrics, generates **`.docx` only** when MS Word is requested (otherwise **`.pdf` only**), verifies `<= 2` pages and extractable text via `pypdf`, and scrubs prompt-injection traps (`[llm alert]`). |
| **✍️ Humanized Outreach (`blader/humanizer`)** | Enforces peer-to-peer business tone, strips AI clichés (*"I hope you are well"*, *"Thank you for considering me"*, em-dashes), and adapts relocation/visa logistics per target region. |

### 3. Follow-Up Lifecycle, Smart Inbox Sync & Web Kanban
```mermaid
stateDiagram-v2
    [*] --> Drafted: Pre-Tailored / Saved
    Drafted --> Sent: 1-Click Send (Email / Link / LinkedIn DM)
    Sent --> Sent: Follow-Up #1..#4 every 5d (Stage-Aware AI)
    Sent --> Replied: Real Human Reply Detected (IMAP + AI)
    Sent --> No_Reply: 4/4 Follow-Ups Sent + 5d Elapsed
    Replied --> Interview: Recruiter Call / Assessment
    Interview --> Offer
```

- **Stage-Aware Max-4 Follow-Ups:** Tracks `followup_count` (`1/4` → `4/4`) with distinct angles per stage (technical check-in → new proof point → quick call → closing the loop) and automatically moves unanswered applications to **`No Reply`** after 4 follow-ups.
- **Fast, Private Header-First Reply Sync:** Scans only the last 21 days of IMAP headers in batch, drops everything not matching your `applied_jobs` allowlist (bank OTPs/personal mail never leave Gmail), and uses OpenRouter to separate **Real Replies** from **OOO / Auto-Acknowledgements** (which stay grayed out without pausing follow-ups).
- **Full Audit Trail Modal & Extras:** Click any Kanban card to view **Applied?**, **Applied Date & Time**, **Apply Method** (`PDF` / `DOCX` / `Link` / `DM`), **Scraped Date & Source**, **Full JD**, **Latest Email + Complete `In-Reply-To` Thread**, **AI Interview Prep**, **LinkedIn Referral DM Drafter**, and **Side-by-Side Role Compare**.

---

## Quick Start

### 1. Create Your Master Profile
```bash
cp master_profile.example.json master_profile.json
```
Fill in `master_profile.json` with your real experience, metrics, projects, skills, and links (`master_profile.json` is gitignored).

### 2. Deploy the HTTPS Gmail Bridge
1. Open [script.google.com](https://script.google.com) → **New project** → paste [`google_apps_script.gs`](google_apps_script.gs).
2. Set `SECRET_TOKEN` and deploy as a **Web app** (`Execute as: Me`, `Who has access: Anyone`).

### 3. Deploy the Backend on Render (Free)
Create a Render Blueprint from [`render.yaml`](render.yaml) and configure:

| Variable | Purpose |
| :--- | :--- |
| `TELEGRAM_BOT_TOKEN` | Bot token from `@BotFather` |
| `ALLOWED_TELEGRAM_CHAT_ID` | Your numeric Telegram user ID |
| `GEMINI_API_KEY` | Google AI Studio key (used for fresh applications) |
| `OPENROUTER_API_KEY` | OpenRouter key (powers `:free` parallel racing for follow-ups, DMs, prep & fallback) |
| `GMAIL_WEBHOOK_URL` | Deployed Google Apps Script Web App URL |
| `GMAIL_WEBHOOK_SECRET` | Matching `SECRET_TOKEN` from Apps Script |
| `GMAIL_ADDRESS` / `GMAIL_APP_PASSWORD` | Gmail + App Password for fast header-first IMAP reply sync |
| `GITHUB_REPO` / `GITHUB_DISPATCH_TOKEN` | Repo slug (`username/Job_Spy`) + fine-grained PAT (`Actions: Read & Write`) |
| `FIREBASE_SERVICE_ACCOUNT_JSON` | Service account JSON for real-time Firestore sync |
| `ALLOWED_WEB_EMAIL` / `WEB_APP_URL` | *(Optional)* Firebase Auth email lock & PWA origin for CORS |

### 4. Configure GitHub Actions Secrets
Under **Settings → Secrets and variables → Actions**, add:
- `TELEGRAM_BOT_TOKEN`, `ALLOWED_TELEGRAM_CHAT_ID`
- `FIREBASE_SERVICE_ACCOUNT_JSON`
- `GEMINI_API_KEY` and `OPENROUTER_API_KEY` (for background pre-tailoring)

---

## Contributing & License

Contributions are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) for local setup and good-first-issue ideas.

Released under the [MIT License](LICENSE).

<div align="center">
  <sub>Built for fast, truth-preserving, human-first job outreach — zero cloud hosting bills.</sub>
</div>
