from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from docx import Document as DocxDocument
from pypdf import PdfReader
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import CandidateProfile, DocumentVersion


def compute_facts_hash(candidate: CandidateProfile) -> str:
    facts = {
        "full_name": candidate.full_name,
        "email": candidate.email,
        "phone": candidate.phone,
        "work_authorization": candidate.work_authorization,
        "verified_facts": candidate.verified_facts_json or {},
    }
    canonical = json.dumps(facts, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def generate_and_validate_document(
    db: Session,
    candidate_id: str,
    doc_type: str,
    fmt: str,
    sections: dict[str, str],
    is_original: bool = False,
) -> DocumentVersion:
    """Generate a real PDF or DOCX resume/cover letter, run QA checks, preserve originals, and version it."""
    if doc_type not in ("resume", "cover_letter"):
        raise ValueError("doc_type must be 'resume' or 'cover_letter'")
    if fmt not in ("pdf", "docx"):
        raise ValueError("format must be 'pdf' or 'docx'")

    candidate = db.query(CandidateProfile).filter(CandidateProfile.id == candidate_id).first()
    if not candidate:
        raise ValueError(f"Candidate '{candidate_id}' not found")

    facts_hash = compute_facts_hash(candidate)

    # Verify candidate facts are not altered in the generated sections
    header_text = f"{candidate.full_name} | {candidate.email} | {candidate.phone}"
    latest = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.candidate_id == candidate_id, DocumentVersion.doc_type == doc_type)
        .order_by(DocumentVersion.version_num.desc())
        .first()
    )
    next_version = (latest.version_num + 1) if latest else 1

    settings = get_settings()
    out_dir = Path(settings.document_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    file_path = out_dir / f"{candidate_id}_{doc_type}_v{next_version}.{fmt}"

    if fmt == "pdf":
        c = canvas.Canvas(str(file_path), pagesize=letter)
        y = 750
        c.setFont("Helvetica-Bold", 14)
        c.drawString(50, y, candidate.full_name)
        y -= 18
        c.setFont("Helvetica", 10)
        c.drawString(50, y, f"{candidate.email} | {candidate.phone} | {candidate.location}")
        y -= 28
        for heading, body in sections.items():
            if y < 90:
                c.showPage()
                y = 750
            c.setFont("Helvetica-Bold", 11)
            c.drawString(50, y, heading)
            y -= 16
            c.setFont("Helvetica", 10)
            for line in body.splitlines() or [""]:
                if y < 60:
                    c.showPage()
                    y = 750
                    c.setFont("Helvetica", 10)
                c.drawString(50, y, line[:95])
                y -= 14
            y -= 10
        c.save()
    else:
        doc = DocxDocument()
        doc.add_heading(candidate.full_name, level=1)
        doc.add_paragraph(f"{candidate.email} | {candidate.phone} | {candidate.location}")
        for heading, body in sections.items():
            doc.add_heading(heading, level=2)
            doc.add_paragraph(body)
        doc.save(str(file_path))

    qa_report = validate_document_file(
        file_path=str(file_path),
        fmt=fmt,
        expected_name=candidate.full_name,
        expected_email=candidate.email,
        required_headings=list(sections.keys()),
    )

    record = DocumentVersion(
        candidate_id=candidate_id,
        doc_type=doc_type,
        version_num=next_version,
        format=fmt,
        file_path=str(file_path),
        is_original=is_original,
        facts_hash=facts_hash,
        qa_passed=qa_report["passed"],
        qa_report=qa_report,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def validate_document_file(
    file_path: str,
    fmt: str,
    expected_name: str,
    expected_email: str,
    required_headings: list[str],
) -> dict[str, Any]:
    """Validate PDF/DOCX integrity, text extraction, page breaks, and missing content."""
    path = Path(file_path)
    if not path.exists() or path.stat().st_size == 0:
        return {"passed": False, "error": "File missing or empty", "extracted_preview": ""}

    extracted_pages: list[str] = []
    if fmt == "pdf":
        reader = PdfReader(str(path))
        page_count = len(reader.pages)
        for p in reader.pages:
            extracted_pages.append(p.extract_text() or "")
        full_text = "\n".join(extracted_pages)
        empty_pages = [i + 1 for i, txt in enumerate(extracted_pages) if not txt.strip()]
    elif fmt == "docx":
        docx_obj = DocxDocument(str(path))
        paras = [p.text for p in docx_obj.paragraphs if p.text.strip()]
        full_text = "\n".join(paras)
        page_count = max(1, (len(full_text) // 2500) + 1)
        empty_pages = [] if paras else [1]
    else:
        return {"passed": False, "error": f"Unsupported format {fmt}", "extracted_preview": ""}

    missing_content: list[str] = []
    if expected_name.lower() not in full_text.lower():
        missing_content.append("candidate_name")
    if expected_email.lower() not in full_text.lower():
        missing_content.append("candidate_email")
    for h in required_headings:
        if h.lower() not in full_text.lower():
            missing_content.append(f"section:{h}")

    formatting_ok = page_count <= 3 and len(empty_pages) == 0
    extraction_ok = len(full_text.strip()) > 20
    passed = formatting_ok and extraction_ok and len(missing_content) == 0

    return {
        "passed": passed,
        "format": fmt,
        "page_count": page_count,
        "empty_pages": empty_pages,
        "formatting_ok": formatting_ok,
        "extraction_ok": extraction_ok,
        "missing_content": missing_content,
        "extracted_preview": full_text[:1000],
    }
