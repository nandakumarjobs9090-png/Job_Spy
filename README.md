<div align="center">

<!-- Animated Typing Header -->
<a href="https://github.com/nandakumarjobs9090-png/Job_Spy">
  <img src="https://readme-typing-svg.demolab.com?font=JetBrains+Mono&weight=700&size=28&duration=3200&pause=1000&color=10B981&center=true&vCenter=true&width=720&lines=Job_Spy+%E2%80%94+AI+Job+Discovery+%26+Tailoring+Bot;4-Region+0-Token+Scanner+%C2%B7+Telegram+1-Tap+Apply;Truth-Preserving+CVs+%C2%B7+Humanized+Outreach" alt="Job_Spy Typing Header" />
</a>

<p align="center">
  <strong>A free, 24/7 hybrid job-discovery and application assistant powered by Telegram, Render, GitHub Actions, Gemini AI, and Google Apps Script.</strong><br/>
  🌐 <a href="https://job-spy-bot.web.app"><strong>Live Website: job-spy-bot.web.app</strong></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python" />
  <img src="https://img.shields.io/badge/Telegram-Webhook_Bot-26A5E4?style=for-the-badge&logo=telegram&logoColor=white" alt="Telegram" />
  <img src="https://img.shields.io/badge/GitHub_Actions-7GB_Scanner-2088FF?style=for-the-badge&logo=githubactions&logoColor=white" alt="GitHub Actions" />
  <img src="https://img.shields.io/badge/Render-Free_Tier-46E3B7?style=for-the-badge&logo=render&logoColor=black" alt="Render" />
  <img src="https://img.shields.io/badge/Gemini_AI-Truth--Preserving-8E75B2?style=for-the-badge&logo=googlegemini&logoColor=white" alt="Gemini" />
  <img src="https://img.shields.io/badge/License-MIT-F59E0B?style=for-the-badge" alt="MIT License" />
</p>

</div>

---

## Architecture Overview

`Job_Spy` splits heavy multi-site scraping from instant mobile interaction so the entire stack runs **for \$0/month**:

```mermaid
flowchart LR
    TG["📱 Telegram App<br/>(Button UI)"] <-->|Webhook / IPv4| RN["☁️ Render Free Web Service<br/>(server.py + bot.py)"]
    RN -->|Trigger dispatch| GA["⚙️ GitHub Actions (7 GB RAM)<br/>daily_scan.py · 0 AI Tokens"]
    GA -->|Digest + Review buttons| TG
    RN -->|Pre-filter pass| GM["🧠 Gemini API<br/>Truth-Preserving + Humanizer"]
    GM --> DOC["📄 PDF / DOCX Builder<br/>+ Prompt-Injection Guard"]
    DOC -->|1-Tap ✅ Send / 📝 Draft| GAS["✉️ Google Apps Script<br/>HTTPS Gmail Bridge (443)"]
```

---

## Key Features

| Capability | How It Works | Token Cost |
| :--- | :--- | :---: |
| **🌍 4-Region Global Scanner** | Scans **Singapore**, **Dubai (UAE)**, **Europe (Visa Sponsored)**, and **Remote (Global)** via `python-jobspy`, Arbeitnow, Remotive, We Work Remotely RSS, and `jobsinsingapore.in`. | **0 tokens** |
| **🎯 Full-JD Qualification Engine** | Scores entire job descriptions against your `master_profile.json` skills, extracts salary (`SGD`, `AED`, `EUR`, `USD`) and valid recruiter emails (filtering out `dataprotection@` / `noreply@` footers), and deduplicates cross-site reposts via `seen_jobs.json`. | **0 tokens** |
| **🛡️ Pre-Gemini Title Filter** | Blocks unrelated listings (e.g., non-tech roles) before calling Gemini, with a **`⚡ Tailor Anyway`** override button. | **0 tokens** |
| **📄 Truth-Preserving CV Tailoring** | Inspired by `resume-tailoring-skill`. Preserves your complete career history and metrics—never fabricates skills—and generates **`.docx` only** when MS Word is requested, otherwise **`.pdf` only**. | 1 call / job |
| **✍️ Humanized Outreach** | Inspired by `blader/humanizer` (Wikipedia's *Signs of AI Writing*). Strips AI clichés, varies opening hooks, places `Portfolio \| LinkedIn \| GitHub` above the signature, and matches relocation/remote logistics to the job's region. | Included |
| **🔒 Prompt-Injection Defense** | Treats untrusted JDs as data and scrubs hidden LLM honeypot traps (`[llm alert]`, etc.) from subjects and bodies. | **0 tokens** |
| **✉️ HTTPS Gmail Bridge** | Sends emails or saves Gmail Drafts via a private Google Apps Script Web App (`port 443`), bypassing Render Free Tier's blocked SMTP ports (`465`/`587`). | **0 tokens** |

---

## Telegram Controls

```text
┌─────────────────────────┬─────────────────────────┐
│     🌍 Global Scan      │     📋 Recent Apps      │
├─────────────────────────┼─────────────────────────┤
│     ✉️ Follow-Up        │        ℹ️ Help          │
└─────────────────────────┴─────────────────────────┘
```

- **`🌍 Global Scan`** — Triggers the 4-region GitHub Actions scan on demand and streams qualified matches directly to Telegram.
- **Paste any Job ID, URL, or raw JD** — Runs the 0-token pre-filter, tailors your `.pdf` / `.docx` + cover letter, and presents **`✅ Send Email`**, **`📝 Save Draft`**, and **`❌ Skip`** buttons.
- **`📋 Recent Apps` / `✉️ Follow-Up`** — Browse logged applications and generate 1-tap follow-up emails.

---

## Quick Start

### 1. Create Your Profile
```bash
cp master_profile.example.json master_profile.json
```
Edit `master_profile.json` with your experience, projects, skills, and links (`master_profile.json` is gitignored by default).

### 2. Deploy the HTTPS Gmail Bridge
1. Open [script.google.com](https://script.google.com) → **New project** → paste [`google_apps_script.gs`](google_apps_script.gs).
2. Set `SECRET_TOKEN` to a private string and deploy as a **Web app** (`Execute as: Me`, `Who has access: Anyone`).

### 3. Deploy the Webhook Bot on Render.com (Free)
Create a Render Blueprint from [`render.yaml`](render.yaml) and configure these environment variables:

| Variable | Purpose |
| :--- | :--- |
| `TELEGRAM_BOT_TOKEN` | Token from `@BotFather` |
| `ALLOWED_TELEGRAM_CHAT_ID` | Your numeric Telegram user ID |
| `GEMINI_API_KEY` | Google AI Studio key (`AIza...`) |
| `GMAIL_WEBHOOK_URL` | Deployed Google Apps Script Web App URL |
| `GMAIL_WEBHOOK_SECRET` | Matching `SECRET_TOKEN` from Apps Script |
| `GITHUB_REPO` | Your repo slug (`username/Job_Spy`) |
| `GITHUB_DISPATCH_TOKEN` | Fine-grained GitHub PAT (`Actions: Read & Write`) |
| `FIREBASE_SERVICE_ACCOUNT_JSON` | *(Optional)* Service account JSON for persistent Firestore tracking |

### 4. Enable Global Scan on GitHub Actions
Add `TELEGRAM_BOT_TOKEN` and `ALLOWED_TELEGRAM_CHAT_ID` under **Settings → Secrets and variables → Actions** in your repository.

---

## Contributing & License

Contributions are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) for local setup and good-first-issue ideas.

Released under the [MIT License](LICENSE).

<div align="center">
  <sub>Built for fast, truth-preserving, human-first job outreach — zero cloud hosting bills.</sub>
</div>
