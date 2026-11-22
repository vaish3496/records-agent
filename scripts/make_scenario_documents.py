"""Write the fictional case documents in data/scenarios/documents/ as simple one-page PDFs.

Usage: uv run python scripts/make_scenario_documents.py

The documents are file contents for docIds that data/projects.json lists by name only. The
Ortiz authorization deliberately leaves the date of birth blank: the client contact has no DOB
either, so the agent has to ask the firm for it.
"""
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "data" / "scenarios" / "documents"

DOCUMENTS = {
    "d-3": [
        ("AUTHORIZATION FOR RELEASE OF PROTECTED HEALTH INFORMATION", 13),
        ("Pursuant to HIPAA, 45 CFR 164.508", 9),
        ("", 10),
        ("Patient name:  Samuel Ortiz", 11),
        ("Date of birth:  ______________________", 11),
        ("Patient phone:  213-555-0122", 11),
        ("", 10),
        ("1. I authorize any physician, hospital, clinic, urgent care center or other health care", 10),
        ("   provider that has treated me, including Mercy Medical Group (all locations), to release", 10),
        ("   my protected health information to:", 10),
        ("", 10),
        ("   Okafor Injury Group, attorneys for the patient", 10),
        ("   Attorney: Chidi Okafor    Paralegal: Ravi Singh", 10),
        ("", 10),
        ("2. Information to be released: complete medical records, including office and visit notes,", 10),
        ("   emergency and urgent care records, diagnostic test results, imaging reports, and", 10),
        ("   itemized billing statements with CPT codes, charges, payments and adjustments.", 10),
        ("", 10),
        ("3. Dates of treatment: September 21, 2026 to present.", 10),
        ("", 10),
        ("4. Purpose: personal injury claim arising from the incident of September 21, 2026", 10),
        ("   (Samuel Ortiz v. Valley Transit).", 10),
        ("", 10),
        ("5. This authorization expires one year from the date signed. I may revoke it in writing at", 10),
        ("   any time, except to the extent action has already been taken in reliance on it. A copy", 10),
        ("   or fax of this authorization is as valid as the original.", 10),
        ("", 10),
        ("Signature of patient:  /s/ Samuel Ortiz", 11),
        ("Date signed:  10/01/2026", 11),
    ],
}


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def pdf(lines: list[tuple[str, int]]) -> bytes:
    """A minimal one-page US Letter PDF of plain Helvetica text lines."""
    ops, y = ["BT"], 740
    for text, size in lines:
        if text:
            ops.append(f"/F1 {size} Tf 1 0 0 1 60 {y} Tm ({_escape(text)}) Tj")
        y -= size + 6
    ops.append("ET")
    stream = "\n".join(ops).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for doc_id, lines in DOCUMENTS.items():
        (OUT / f"{doc_id}.pdf").write_bytes(pdf(lines))
        print(f"wrote {OUT / f'{doc_id}.pdf'}")
