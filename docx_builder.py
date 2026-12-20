import re
from pathlib import Path
from typing import Any, Dict
from docx import Document
from docx.shared import Inches, Pt, RGBColor


def _slugify(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]+", "_", value).strip("_")[:40] or "Role"


def build_resume_docx(
    profile: Dict[str, Any],
    tailored: Dict[str, Any],
    output_dir: Path,
    job_id: str,
) -> Path:
    """Render a clean, ATS-friendly 1.5-2 page tailored Word (.docx) resume."""
    output_dir.mkdir(parents=True, exist_ok=True)
    name_slug = _slugify(profile.get("name", "Candidate"))
    company_slug = _slugify(tailored.get("company", "Company"))
    role_slug = _slugify(tailored.get("role_title", "Role"))
    docx_path = output_dir / f"{name_slug}_{company_slug}_{role_slug}_{job_id}.docx"

    doc = Document()
    for section in doc.sections:
        section.top_margin = Inches(0.55)
        section.bottom_margin = Inches(0.55)
        section.left_margin = Inches(0.65)
        section.right_margin = Inches(0.65)

    normal_style = doc.styles["Normal"]
    normal_style.font.name = "Calibri"
    normal_style.font.size = Pt(10)

    # Header
    p_name = doc.add_paragraph()
    p_name.paragraph_format.space_after = Pt(2)
    r_name = p_name.add_run(profile["name"])
    r_name.bold = True
    r_name.font.size = Pt(16)

    p_title = doc.add_paragraph()
    p_title.paragraph_format.space_after = Pt(2)
    r_title = p_title.add_run(tailored.get("tailored_headline", profile["title"]))
    r_title.font.size = Pt(10.5)
    r_title.font.color.rgb = RGBColor(65, 65, 65)

    short_linkedin = profile["linkedin"].replace("https://www.", "").rstrip("/")
    short_portfolio = profile["portfolio"].replace("https://", "").rstrip("/")
    p_contact = doc.add_paragraph()
    p_contact.paragraph_format.space_after = Pt(2)
    r_contact = p_contact.add_run(
        f"{profile['email']}  |  {profile['phone']}  |  {short_portfolio}  |  {short_linkedin}"
    )
    r_contact.font.size = Pt(9)
    r_contact.font.color.rgb = RGBColor(80, 80, 80)

    p_loc = doc.add_paragraph()
    p_loc.paragraph_format.space_after = Pt(8)
    r_loc = p_loc.add_run(
        tailored.get(
            "header_location_line",
            f"{profile.get('location', '')}  |  Notice Period: {profile.get('notice_period', '30 days')}",
        )
    )
    r_loc.font.size = Pt(9)
    r_loc.font.color.rgb = RGBColor(80, 80, 80)

    def add_heading(title: str) -> None:
        h = doc.add_paragraph()
        h.paragraph_format.space_before = Pt(6)
        h.paragraph_format.space_after = Pt(3)
        r = h.add_run(title.upper())
        r.bold = True
        r.font.size = Pt(10.5)

    # Summary
    add_heading("Summary")
    for para in str(tailored.get("tailored_summary", profile["summary"])).split("\n\n"):
        if para.strip():
            p_sum = doc.add_paragraph(para.strip())
            p_sum.paragraph_format.space_after = Pt(3)

    # Core Skills (4-Group Technical Stack)
    add_heading("Core Skills")
    groups = tailored.get("tailored_skill_groups") or profile.get("skill_groups", {})
    if groups:
        for label, key in [
            ("Connectivity & Integration", "connectivity_integration"),
            ("App & Infra Support", "app_infra_support"),
            ("Tools & Observability", "tools_observability"),
            ("Programming & Automation", "programming_automation"),
        ]:
            items = groups.get(key, [])
            if items:
                ps = doc.add_paragraph()
                ps.paragraph_format.space_after = Pt(1.5)
                rl = ps.add_run(f"{label}: ")
                rl.bold = True
                rl.font.size = Pt(9.5)
                rv = ps.add_run(", ".join(items))
                rv.font.size = Pt(9.5)
    else:
        p_skills = doc.add_paragraph(", ".join(profile["skills"]))
        p_skills.paragraph_format.space_after = Pt(4)

    # Experience
    add_heading("Experience")
    for exp in tailored.get("tailored_experience", []):
        p_role = doc.add_paragraph()
        p_role.paragraph_format.space_before = Pt(3)
        p_role.paragraph_format.space_after = Pt(2)
        loc_str = f" · {exp.get('location', '')}" if exp.get("location") else ""
        r_role = p_role.add_run(f"{exp.get('title', '')} — {exp.get('company', '')}{loc_str}  ({exp.get('dates', '')})")
        r_role.bold = True
        r_role.font.size = Pt(10)

        for bullet in exp.get("bullets", []):
            pb = doc.add_paragraph(style="List Bullet")
            pb.paragraph_format.space_after = Pt(1.5)
            rb = pb.add_run(bullet)
            rb.font.size = Pt(9.5)

    # Projects
    projects = tailored.get("tailored_projects") or profile.get("projects", [])
    if projects:
        add_heading("Selected Projects")
        for proj in projects:
            pp = doc.add_paragraph()
            pp.paragraph_format.space_after = Pt(1)
            rp = pp.add_run(f"{proj['name']} ({proj['tech']})")
            rp.bold = True
            rp.font.size = Pt(9.5)
            pd = doc.add_paragraph(proj["description"])
            pd.paragraph_format.space_after = Pt(3)

    # Education & Certifications
    add_heading("Education & Certifications")
    pe = doc.add_paragraph(profile["education"])
    pe.paragraph_format.space_after = Pt(1.5)
    if profile.get("certifications"):
        doc.add_paragraph("Certifications: " + " | ".join(profile["certifications"]))

    doc.save(str(docx_path))
    return docx_path
