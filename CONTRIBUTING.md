# Contributing to Job_Spy

Thanks for your interest in contributing to **Job_Spy**! Pull requests, bug reports, and new job-source adapters are very welcome.

## Getting Started

1. Fork the repository and create a new branch:
   ```bash
   git checkout -b feat/your-feature-name
   ```
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   pip install -r requirements-scanner.txt
   ```
3. Copy the example profile and environment files (never commit your real `.env` or `master_profile.json`):
   ```bash
   cp master_profile.example.json master_profile.json
   cp .env.example .env
   ```

## Ideas for Good First Issues

- **New Job Sources:** Add free API/RSS adapters (e.g., Adzuna, Hacker News "Who is Hiring?", Himalayas, or EU tech boards) in `daily_scan.py`.
- **Telegram UX:** Add `/stats` (application counts by status/region) or paginated `/list` results.
- **Resume Styling:** Add configurable accent colors or font themes in `pdf_builder.py` / `docx_builder.py`.
- **Unit Tests:** Add `pytest` coverage for `scraper.py`, `tailor.py` (`_format_email_body`, `_detect_target_region`), and `daily_scan.py` (`qualify_job`).

## Pull Request Checklist

- Verify Python syntax across all modules:
  ```bash
  python -m py_compile *.py
  ```
- Confirm no personal credentials, `.env`, `master_profile.json`, or `seen_jobs.json` are staged.
- Keep functions modular and focused.
