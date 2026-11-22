"""Seed the Delgado sample case (data/*.json, project 6001) into a real Filevine test project.

Everything is labelled [TEST] and assigned to the API service account (stand-in for casebot),
so no firm staff get notified. Created ids go to var/filevine_seed.json so a rerun skips
what already exists and --cleanup can remove it.

Usage:
  uv run python scripts/seed_filevine.py            # dry run: print what would be created
  uv run python scripts/seed_filevine.py --apply    # create in Filevine
  uv run python scripts/seed_filevine.py --cleanup  # delete what --apply created
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

API = "https://api.filevineapp.com/fv-app/v2"
TOKEN_URL = "https://identity.filevine.com/connect/token"
SCOPES = "fv.api.gateway.access tenant filevine.v2.api.* openid email fv.auth.tenant.read"
PROJECT_ID = 5393138  # "Downey, Jr., Robert TEST" in the frplegal org
MANIFEST = ROOT / "var" / "filevine_seed.json"
TAG = "[TEST]"


def client() -> tuple[httpx.Client, int]:
    tok = httpx.post(TOKEN_URL, data={
        "grant_type": "personal_access_token",
        "token": os.environ["FILEVINE_PAT"],
        "client_id": os.environ["FILEVINE_CLIENT_ID"],
        "client_secret": os.environ["FILEVINE_CLIENT_SECRET"],
        "scope": SCOPES,
    }, timeout=30)
    tok.raise_for_status()
    access = tok.json()["access_token"]
    who = httpx.post(f"{API}/utils/GetUserOrgsWithToken", headers={"Authorization": f"Bearer {access}"}, timeout=30).json()
    user_id, org_id = who["user"]["userId"]["native"], who["orgs"][0]["orgId"]
    c = httpx.Client(base_url=API, timeout=60, headers={
        "Authorization": f"Bearer {access}", "x-fv-orgid": str(org_id), "x-fv-userid": str(user_id),
    })
    return c, user_id


def load_manifest() -> dict[str, Any]:
    return json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}


def save_manifest(m: dict[str, Any]) -> None:
    MANIFEST.parent.mkdir(exist_ok=True)
    MANIFEST.write_text(json.dumps(m, indent=2))


def check(r: httpx.Response) -> dict[str, Any]:
    if r.status_code >= 300:
        sys.exit(f"{r.request.method} {r.request.url} -> {r.status_code}\n{r.text[:1500]}")
    return r.json() if r.content else {}


def day(d: str) -> str:
    return f"{d}T00:00:00Z"


# --- the Delgado case, from data/*.json plus dummy medical and billing data ------------

def sample() -> dict[str, Any]:
    load = lambda name: json.loads((ROOT / "data" / f"{name}.json").read_text())[name]
    project = next(p for p in load("projects") if p["projectId"] == 6001)
    contacts = {c["personId"]: c for c in load("contacts")}
    tasks = [t for t in load("tasks") if t["projectId"] == 6001]
    activity = [a for a in load("activity") if a["projectId"] == 6001]
    return {"project": project, "contacts": contacts, "tasks": tasks, "activity": activity}


def contact_body(c: dict[str, Any], person_type: str, notes: str) -> dict[str, Any]:
    # Filevine only keeps its own phone labels (Main, Work, Fax, ...), so the sample's labels go in notes.
    phones = [{"number": p["number"], "label": "Main"} for p in c.get("phones", [])]
    phones += [{"number": f["number"], "label": "Fax"} for f in c.get("faxes", [])]
    labels = "; ".join(f"{x['number']}: {x['label']}" for x in c.get("phones", []) + c.get("faxes", []))
    notes = f"{notes} Numbers: {labels}."
    return {
        "firstName": f"{c['fullName']} {TAG}",
        "isSingleName": True,
        "fromCompany": c["fullName"],
        "personTypes": [person_type],
        "phones": phones,
        "emails": [{"address": e["address"], "label": e["label"]} for e in c.get("emails", [])],
        "notes": notes,
    }


TREATMENT = [
    {
        "dateofservice": day("2026-07-03"), "provider": "Coastal General Hospital", "facility": "Emergency Department",
        "reasonforvisit": "Rear-end collision as rideshare passenger, same day.",
        "chiefComplaint": "Neck pain and low back pain after motor vehicle collision.",
        "painscore": "8/10",
        "objective": "Paraspinal tenderness C4-C7 and L3-L5. Reduced cervical rotation. Neuro intact.",
        "imaging": "CT cervical spine: no fracture. X-ray lumbar spine: no acute findings.",
        "assessment": "Acute cervical and lumbar strain.",
        "iCD10CMCodes": "S16.1XXA cervical strain; S39.012A lumbar strain; V43.52XA car passenger injured in collision",
        "medicationsprescribed": "Cyclobenzaprine 10 mg; ibuprofen 800 mg.",
        "cPTCodes": "99284; 72125; 72100",
        "followupsorreferralsordered": "Referred to physical therapy. Follow up with PCP in 1 week.",
    },
    {
        "dateofservice": day("2026-07-08"), "provider": "Bayview Physical Therapy", "facility": "Bayview PT - Main",
        "reasonforvisit": "PT initial evaluation, referred from ED.",
        "subjective": "Constant neck stiffness, low back pain worse with sitting > 20 min.",
        "painscore": "7/10",
        "objective": "Cervical ROM 60% of normal. Lumbar flexion limited. Positive muscle guarding.",
        "assessment": "Cervical and lumbar strain with functional limitation.",
        "cPTCodes": "97161; 97110; 97140",
        "plan": "PT 3x/week for 6 weeks: therapeutic exercise, manual therapy, e-stim.",
        "prognosis": "Good with adherence to plan.",
    },
    {
        "dateofservice": day("2026-07-29"), "provider": "Bayview Physical Therapy", "facility": "Bayview PT - Main",
        "reasonforvisit": "PT progress note (visit 9).",
        "subjective": "Improving. Still sore after prolonged driving.",
        "painscore": "5/10",
        "objective": "Cervical ROM 80% of normal.",
        "cPTCodes": "97110; 97140; 97014",
        "plan": "Continue plan of care.",
    },
    {
        "dateofservice": day("2026-08-19"), "provider": "Bayview Physical Therapy", "facility": "Bayview PT - Main",
        "reasonforvisit": "PT progress note (visit 17).",
        "subjective": "Mild intermittent pain, back to work full time.",
        "painscore": "3/10",
        "objective": "Cervical ROM 90% of normal. Lumbar flexion near full.",
        "cPTCodes": "97110; 97140",
        "plan": "Taper to 2x/week, discharge planned mid-September.",
    },
]

BILL_LINES = [
    ("2026-07-03", "Coastal General Hospital", "Emergency Department", "ED visit, high severity", "99284", 1450.00),
    ("2026-07-03", "Coastal General Hospital", "Radiology", "CT cervical spine w/o contrast", "72125", 690.00),
    ("2026-07-03", "Coastal General Hospital", "Radiology", "X-ray lumbar spine 2-3 views", "72100", 210.00),
    ("2026-07-08", "Bayview Physical Therapy", "Bayview PT - Main", "PT evaluation, low complexity", "97161", 225.00),
    ("2026-07-08", "Bayview Physical Therapy", "Bayview PT - Main", "Therapeutic exercise, 2 units", "97110", 130.00),
    ("2026-07-08", "Bayview Physical Therapy", "Bayview PT - Main", "Manual therapy, 1 unit", "97140", 70.00),
    ("2026-07-29", "Bayview Physical Therapy", "Bayview PT - Main", "Therapeutic exercise, 2 units", "97110", 130.00),
    ("2026-07-29", "Bayview Physical Therapy", "Bayview PT - Main", "Manual therapy, 1 unit", "97140", 70.00),
    ("2026-07-29", "Bayview Physical Therapy", "Bayview PT - Main", "Electrical stimulation, unattended", "97014", 45.00),
    ("2026-08-19", "Bayview Physical Therapy", "Bayview PT - Main", "Therapeutic exercise, 2 units", "97110", 130.00),
    ("2026-08-19", "Bayview Physical Therapy", "Bayview PT - Main", "Manual therapy, 1 unit", "97140", 70.00),
]


def plan(s: dict[str, Any], user_id: int) -> list[tuple[str, str, str, Any]]:
    """Ordered steps as (manifest key, kind, description, payload). Payloads may reference
    contact ids created earlier as "$contact:<key>"."""
    bayview, granite = s["contacts"]["p-202"], s["contacts"]["i-300"]
    claim = next(c["claimNumber"] for c in s["project"]["contacts"] if c["personId"] == "i-300")
    steps: list[tuple[str, str, str, Any]] = [
        ("contact:bayview", "contact", "Contact: Bayview Physical Therapy",
         contact_body(bayview, "Medical Provider", f"{TAG} {bayview['notes']}")),
        ("contact:granite", "contact", "Contact: Granite Mutual Insurance",
         contact_body(granite, "Insurance Company", f"{TAG} Never email. Fax only.")),
        ("item:insurance", "collection:insurance", f"Insurance: Granite Mutual, claim {claim}", {
            "insurer": {"id": "$contact:granite"}, "claimnumber": claim, "insurancetype": "Auto Insurance",
            "notes": f"{TAG} PIP carrier. Fax only, never email.",
        }),
        ("item:medrequest", "collection:meds2", "Med Request: Bayview PT records + bills ordered by fax", {
            "provider": {"id": "$contact:bayview"}, "requestedFrom": {"id": "$contact:bayview"},
            "providertype": "Physical Therapist", "plaintiffstreatmentstatus": "Actively Treating",
            "datetreatmentstarted": day("2026-07-08"), "recordsordereddate": day("2026-08-01"),
            "methodOfRecordRequest": "Fax", "recordsDOSRequested": "07/08/2026 - present",
            "notes": f"{TAG} Records request faxed 2026-08-01 to 305-555-0411 failed (not in service). "
                     "Itemized bill still outstanding.",
        }),
    ]
    for i, t in enumerate(TREATMENT, 1):
        steps.append((f"item:treatment:{i}", "collection:treatmentTimeline",
                      f"Treatment: {t['dateofservice'][:10]} {t['provider']}",
                      {**t, "reasonforvisit": f"{TAG} {t['reasonforvisit']}"}))
    for i, (dos, provider, facility, desc, code, amount) in enumerate(BILL_LINES, 1):
        steps.append((f"item:billing:{i}", "collection:medicalBilling", f"Bill line: {dos} {code} ${amount:.2f}", {
            "dateofservice": day(dos), "provider": provider, "facility": facility, "patientName": "Robert Downey",
            "description": f"{TAG} {desc}", "billingCode": code, "amount": amount,
        }))
    er_total = sum(b[5] for b in BILL_LINES if b[1] == "Coastal General Hospital")
    pt_total = sum(b[5] for b in BILL_LINES if b[1] == "Bayview Physical Therapy")
    steps += [
        ("item:medchron:er", "collection:medChron", f"Med Chron: Coastal General ER, billed ${er_total:.2f}", {
            "dOS": "07/03/2026", "diagnosis": f"{TAG} Acute cervical strain (S16.1XXA), lumbar strain (S39.012A).",
            "treatmentPlan": "ED eval, CT C-spine, lumbar X-ray, meds, PT referral.",
            "billedamount": er_total, "paymentAmount": 0, "finalBalanceConfirmed": True,
            "dateFinalBalanceConfirmed": day("2026-08-15"),
        }),
        ("item:medchron:bayview", "collection:medChron", f"Med Chron: Bayview PT, billed ${pt_total:.2f}, PIP paid $600", {
            "provider": {"id": "$contact:bayview"}, "dOS": "07/08/2026 - present",
            "diagnosis": f"{TAG} Cervical and lumbar strain with functional limitation.",
            "treatmentPlan": "PT 3x/week x 6 weeks, tapering.",
            "billedamount": pt_total, "paymentAmount": 600, "paymentType": "No Fault Insurance",
            "finalBalanceConfirmed": False,
        }),
    ]
    for t in s["tasks"]:
        body = t["body"].replace("@casebot", "casebot:")
        steps.append((f"task:{t['noteId']}", "task", f"Task: {body[:70]}", {
            "projectId": {"native": PROJECT_ID}, "body": f"{TAG} {body}",
            "assigneeId": {"native": user_id}, "targetDate": day(t["targetDate"]),
        }))
    for a in s["activity"]:
        steps.append((f"note:{a['id']}", "note", f"Note: {a['summary']}", {
            "projectId": {"native": PROJECT_ID},
            "body": f"{TAG} {a['at'][:10]}: {a['channel']} to {a['to']} {a['outcome']}. {a['summary']}",
        }))
    for doc in s["project"]["documents"]:
        steps.append((f"doc:{doc['docId']}", "document", f"Document: TEST_{doc['filename']}", {
            "filename": f"TEST_{doc['filename']}",
            "lines": [f"{TAG} DUMMY DOCUMENT - not a real authorization", "",
                      "AUTHORIZATION FOR RELEASE OF PROTECTED HEALTH INFORMATION (HIPAA)",
                      "Patient: Robert Downey (sample case: Priya Nair v. Coastal Rideshare)",
                      "Release to: Delgado Law (sample firm)",
                      "Providers: Bayview Physical Therapy; Coastal General Hospital",
                      "Information: complete medical records and itemized billing, 07/03/2026 - present",
                      f"Signed (dummy): {doc['uploadedAt'][:10]}"],
        }))
    steps += [
        ("doc:er-record", "document", "Document: TEST_CoastalGeneral_ER_Record_2026-07-03.pdf", {
            "filename": "TEST_CoastalGeneral_ER_Record_2026-07-03.pdf",
            "lines": [f"{TAG} DUMMY MEDICAL RECORD", "", "Coastal General Hospital - Emergency Department",
                      "Date of service: 07/03/2026   Patient: Robert Downey"]
                     + [f"{k}: {v}" for k, v in TREATMENT[0].items() if k not in ("dateofservice", "provider", "facility")],
        }),
        ("doc:pt-eval", "document", "Document: TEST_BayviewPT_Initial_Eval_2026-07-08.pdf", {
            "filename": "TEST_BayviewPT_Initial_Eval_2026-07-08.pdf",
            "lines": [f"{TAG} DUMMY MEDICAL RECORD", "", "Bayview Physical Therapy - Initial Evaluation",
                      "Date of service: 07/08/2026   Patient: Robert Downey"]
                     + [f"{k}: {v}" for k, v in TREATMENT[1].items() if k not in ("dateofservice", "provider", "facility")],
        }),
        ("doc:er-bill", "document", "Document: TEST_CoastalGeneral_Itemized_Bill.pdf", {
            "filename": "TEST_CoastalGeneral_Itemized_Bill.pdf",
            "lines": [f"{TAG} DUMMY ITEMIZED BILL", "", "Coastal General Hospital   Patient: Robert Downey", ""]
                     + [f"{b[0]}  CPT {b[4]}  {b[3]:<40} ${b[5]:>9.2f}" for b in BILL_LINES if b[1] == "Coastal General Hospital"]
                     + ["", f"TOTAL CHARGES: ${er_total:.2f}"],
        }),
    ]
    return steps


def pdf(lines: list[str]) -> bytes:
    """A one-page Helvetica PDF of the given lines, so the script needs no PDF library."""
    esc = lambda s: s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    text = "BT /F1 10 Tf 50 750 Td 14 TL " + " ".join(f"({esc(line)}) '" for line in lines) + " ET"
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(text)} >>\nstream\n{text}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = "%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offsets)
    out += f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    return out.encode("latin-1")


def resolve(payload: Any, m: dict[str, Any]) -> Any:
    if isinstance(payload, dict):
        return {k: resolve(v, m) for k, v in payload.items()}
    if isinstance(payload, str) and payload.startswith("$contact:"):
        return m["contact:" + payload.split(":", 1)[1]]["id"]
    return payload


def apply(c: httpx.Client, steps: list[tuple[str, str, str, Any]]) -> None:
    m = load_manifest()
    for key, kind, desc, payload in steps:
        if key in m:
            print(f"skip    {desc}")
            continue
        payload = resolve(payload, m)
        if kind == "contact":
            r = check(c.post("/contacts", json=payload))
            m[key] = {"kind": kind, "id": r["personId"]["native"]}
        elif kind.startswith("collection:"):
            sel = kind.split(":", 1)[1]
            r = check(c.post(f"/projects/{PROJECT_ID}/collections/{sel}", json={"dataObject": payload}))
            m[key] = {"kind": kind, "id": r["itemId"]["native"]}
        elif kind == "task":
            r = check(c.post("/tasks", json=payload))
            m[key] = {"kind": kind, "id": r["noteId"]["native"]}
        elif kind == "note":
            r = check(c.post("/notes", json=payload))
            m[key] = {"kind": kind, "id": r["noteId"]["native"]}
        elif kind == "document":
            # Three steps: get a presigned S3 url, upload the bytes, then attach to the project.
            data = pdf(payload["lines"])
            up = check(c.post("/Documents", json={"filename": payload["filename"], "size": len(data)}))
            put = httpx.put(up["url"], content=data, headers={"Content-Type": up["contentType"]}, timeout=60)
            put.raise_for_status()
            doc_id = up["documentId"]["native"]
            r = check(c.post(f"/projects/{PROJECT_ID}/documents/{doc_id}",
                             json={"filename": payload["filename"], "size": len(data)}))
            m[key] = {"kind": kind, "id": r["documentId"]["native"]}
        save_manifest(m)
        print(f"created {desc} -> {m[key]['id']}")


def cleanup(c: httpx.Client) -> None:
    m = load_manifest()
    for key, entry in reversed(list(m.items())):
        kind, id_ = entry["kind"], entry["id"]
        if kind.startswith("collection:"):
            r = c.delete(f"/projects/{PROJECT_ID}/collections/{kind.split(':', 1)[1]}/{id_}")
        elif kind in ("task", "note"):
            r = c.delete(f"/notes/{id_}")
        elif kind == "document":
            r = c.delete(f"/documents/{id_}")
        else:
            r = c.delete(f"/contacts/{id_}")
        print(f"{r.status_code} delete {key} ({id_})")
        if r.status_code < 300:
            del m[key]
            save_manifest(m)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--cleanup", action="store_true")
    args = ap.parse_args()
    c, user_id = client()
    if args.cleanup:
        return cleanup(c)
    steps = plan(sample(), user_id)
    if args.apply:
        return apply(c, steps)
    for _key, kind, desc, payload in steps:
        print(f"[{kind}] {desc}")
    print(f"\n{len(steps)} steps. Rerun with --apply to create them in project {PROJECT_ID}.")


if __name__ == "__main__":
    main()
