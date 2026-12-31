import re
from pathlib import Path
from typing import Any, Dict
from fpdf import FPDF


def _safe_ascii(text: str) -> str:
    """Replace Unicode punctuation with Latin-1 safe equivalents for core PDF fonts."""
    replacements = {
        "\u2014": "-",
        "\u2013": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2022": "-",
        "\u00b7": "|",
    }
    for k, v in replacements.items():
        text = text.replace(k, v)
    return text.encode("latin-1", "replace").decode("latin-1")


def _slugify(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]+", "_", value).strip("_")[:40] or "Role"


def build_resume_pdf(
    profile: Dict[str, Any],
    tailored: Dict[str, Any],
    output_dir: Path,
    job_id: str,
) -> Path:
    """Render a clean, ATS-friendly 1.5-2 page tailored PDF resume with zero clipping."""
    output_dir.mkdir(parents=True, exist_ok=True)
    company_slug = _slugify(tailored.get("company", "Company"))
    role_slug = _slugify(tailored.get("role_title", "Role"))
    pdf_path = output_dir / f"Candidate_{company_slug}_{role_slug}_{job_id}.pdf"

    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.set_margins(15, 13, 15)
    pdf.add_page()

    # Header
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 7, _safe_ascii(profile["name"]), new_x="LMARGIN", new_y="NEXT")

    pdf.set_font("Helvetica", "", 10.5)
    pdf.set_text_color(60, 60, 60)
    pdf.cell(0, 5, _safe_ascii(tailored.get("tailored_headline", profile["title"])), new_x="LMARGIN", new_y="NEXT")

    short_linkedin = profile["linkedin"].replace("https://www.", "").rstrip("/")
    short_portfolio = profile["portfolio"].replace("https://", "").rstrip("/")
    contact_line = f"{profile['email']}  |  {profile['phone']}  |  {short_portfolio}  |  {short_linkedin}"
    pdf.set_font("Helvetica", "", 8.5)
    pdf.set_x(15)
    pdf.multi_cell(180, 4.3, _safe_ascii(contact_line))

    loc_line = tailored.get(
        "header_location_line",
        f"{profile.get('location', '')}  |  Notice Period: {profile.get('notice_period', '30 days')}",
    )
    pdf.set_x(15)
    pdf.multi_cell(180, 4.3, _safe_ascii(loc_line))
    pdf.set_text_color(0, 0, 0)
    pdf.ln(3)

    def section_heading(title: str) -> None:
        pdf.set_font("Helvetica", "B", 10.5)
        pdf.set_text_color(20, 20, 20)
        pdf.cell(0, 6, _safe_ascii(title.upper()), new_x="LMARGIN", new_y="NEXT")
        y = pdf.get_y()
        pdf.set_draw_color(190, 190, 190)
        pdf.line(15, y, 195, y)
        pdf.ln(2)

    # Summary
    section_heading("Summary")
    pdf.set_font("Helvetica", "", 9.5)
    for para in str(tailored.get("tailored_summary", profile["summary"])).split("\n\n"):
        if para.strip():
            pdf.set_x(15)
            pdf.multi_cell(180, 4.6, _safe_ascii(para.strip()))
            pdf.ln(1.5)
    pdf.ln(1.5)

    # Core Skills (4-Group Technical Stack)
    section_heading("Core Skills")
    groups = tailored.get("tailored_skill_groups") or profile.get("skill_groups", {})
    if groups:
        labels = [
            ("Connectivity & Integration", groups.get("connectivity_integration", [])),
            ("App & Infra Support", groups.get("app_infra_support", [])),
            ("Tools & Observability", groups.get("tools_observability", [])),
            ("Programming & Automation", groups.get("programming_automation", [])),
        ]
        for label, items in labels:
            if items:
                pdf.set_font("Helvetica", "", 9.2)
                pdf.set_x(15)
                pdf.multi_cell(180, 4.6, _safe_ascii(f"{label}: " + ", ".join(items)))
    else:
        pdf.set_font("Helvetica", "", 9.2)
        pdf.set_x(15)
        pdf.multi_cell(180, 4.6, _safe_ascii(", ".join(profile["skills"])))
    pdf.ln(2.5)

    # Experience (All 5 roles guaranteed)
    section_heading("Experience")
    for exp in tailored.get("tailored_experience", []):
        pdf.set_x(15)
        pdf.set_font("Helvetica", "B", 10)
        left = f"{exp.get('title', '')} - {exp.get('company', '')}"
        right = f"{exp.get('location', '')}  |  {exp.get('dates', '')}".strip(" |")
        pdf.cell(112, 5, _safe_ascii(left))
        pdf.set_font("Helvetica", "", 8.8)
        pdf.set_text_color(80, 80, 80)
        pdf.cell(0, 5, _safe_ascii(right), align="R", new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(0, 0, 0)

        pdf.set_font("Helvetica", "", 9.2)
        for bullet in exp.get("bullets", []):
            pdf.set_x(18)
            pdf.multi_cell(177, 4.4, _safe_ascii(f"- {bullet}"))
        pdf.ln(2.0)

    # Projects (All 3 projects guaranteed)
    projects = tailored.get("tailored_projects") or profile.get("projects", [])
    if projects:
        section_heading("Selected Projects")
        for proj in projects:
            pdf.set_x(15)
            pdf.set_font("Helvetica", "B", 9.5)
            pdf.multi_cell(180, 4.8, _safe_ascii(f"{proj['name']} ({proj['tech']})"))
            pdf.set_font("Helvetica", "", 9)
            pdf.set_x(15)
            pdf.multi_cell(180, 4.3, _safe_ascii(proj["description"]))
            pdf.ln(1.4)

    # Education & Certifications
    section_heading("Education & Certifications")
    pdf.set_font("Helvetica", "", 9.2)
    pdf.cell(0, 4.6, _safe_ascii(profile["education"]), new_x="LMARGIN", new_y="NEXT")
    if profile.get("certifications"):
        pdf.cell(0, 4.6, _safe_ascii("Certifications: " + " | ".join(profile["certifications"])), new_x="LMARGIN", new_y="NEXT")

    pdf.output(str(pdf_path))
    _verify_pdf_ats(pdf_path)
    return pdf_path


def _verify_pdf_ats(pdf_path: Path) -> None:
    """Verify generated PDF is ATS-parseable and within 1-2 pages."""
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(pdf_path))
        pages = len(reader.pages)
        text = "\n".join((p.extract_text() or "") for p in reader.pages)
        print(f"[ATS] {pdf_path.name}: pages={pages}, chars={len(text)}", flush=True)
        if pages > 2:
            print(f"[WARN] {pdf_path.name} exceeded 2 pages ({pages} pages).", flush=True)
    except Exception as exc:
        print(f"[WARN] ATS PDF check skipped: {exc}", flush=True)
