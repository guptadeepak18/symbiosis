"""Syllabus upload: PDF / Word / text extraction, proposal-only upload, and who may edit."""
import io

import pytest
from docx import Document

from app.assessment.docextract import ExtractError, extract_text


def make_docx(with_table=True) -> bytes:
    d = Document()
    d.add_heading("Marketing Management syllabus", 1)
    d.add_paragraph("Unit 1: Segmentation, targeting and positioning")
    if with_table:
        t = d.add_table(rows=2, cols=2)
        t.cell(0, 0).text, t.cell(0, 1).text = "Unit 2", "Pricing strategies: cost-plus, value-based"
        t.cell(1, 0).text, t.cell(1, 1).text = "Unit 3", "Consumer behaviour"
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def make_pdf(text="Unit 1: Segmentation, targeting and positioning. Unit 2: Pricing strategies and consumer behaviour.") -> bytes:
    stream = f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    x = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offs)
    return out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, x)


def test_extract_docx_includes_tables_in_order():
    text, trunc = extract_text("s.docx", make_docx())
    assert not trunc and text.index("Unit 1") < text.index("Unit 2 | Pricing strategies") < text.index("Unit 3 | Consumer behaviour")


def test_extract_pdf_and_text_and_errors():
    assert "Pricing strategies" in extract_text("s.pdf", make_pdf())[0]
    assert "Unit 1" in extract_text("notes.txt", b"Unit 1: Something useful here\r\nUnit 2: More")[0]
    for name, data, frag in [("a.pdf", b"", "empty"), ("a.doc", b"\xd0\xcf\x11\xe0" + b"x" * 50, ".docx"), ("a.exe", b"MZ" + b"x" * 50, "Unsupported"),
                             ("a.pdf", make_pdf(" "), "no selectable text"), ("a.pdf", b"%PDF-1.4 garbage garbage", "Could not read"), ("a.docx", b"PK\x03\x04junk" * 5, "Could not read")]:
        with pytest.raises(ExtractError, match=frag):
            extract_text(name, data)
    big, trunc = extract_text("b.txt", b"Unit 1: " + b"word " * 20000)
    assert trunc and len(big) == 60000


def test_upload_proposes_but_does_not_save_and_access_rules(world):
    admin, fac, fac2, s1, sid = world["admin"], world["fac"], world["fac2"], world["s1"], world["sid"]
    def subj():
        return next(s for s in admin.get("/api/subjects").json() if s["id"] == sid)
    before = subj()
    for client in (admin, fac):
        r = client.post(f"/api/subjects/{sid}/syllabus/upload", files={"file": ("syllabus.docx", make_docx(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["filename"] == "syllabus.docx" and "Pricing strategies" in j["text"] and len(j["topics"]) >= 1 and not j["truncated"]
    assert subj()["topics"] == before["topics"]  # proposal only
    pdf = fac.post(f"/api/subjects/{sid}/syllabus/upload", files={"file": ("s.pdf", make_pdf(), "application/pdf")})
    assert pdf.status_code == 200 and "Segmentation" in pdf.json()["text"]
    bad = fac.post(f"/api/subjects/{sid}/syllabus/upload", files={"file": ("s.pdf", make_pdf(" "), "application/pdf")})
    assert bad.status_code == 422 and "no selectable text" in bad.json()["detail"]
    # assigned faculty can save; other faculty and students cannot
    topics = pdf.json()["topics"]
    assert fac.put(f"/api/subjects/{sid}/syllabus", json={"syllabus_text": pdf.json()["text"], "topics": topics}).status_code == 200
    assert len(subj()["topics"]) == len(topics)
    assert fac2.put(f"/api/subjects/{sid}/syllabus", json={"syllabus_text": "x", "topics": []}).status_code == 404
    assert fac2.post(f"/api/subjects/{sid}/syllabus/upload", files={"file": ("s.docx", make_docx(), "x")}).status_code == 404
    assert s1.post(f"/api/subjects/{sid}/syllabus/upload", files={"file": ("s.docx", make_docx(), "x")}).status_code == 403
    assert s1.put(f"/api/subjects/{sid}/syllabus", json={"syllabus_text": "x", "topics": []}).status_code == 403
    keep = [{k: v for k, v in tp.items() if k in ("unit_no", "title", "content", "outcomes")} for tp in before["topics"]]  # the world fixture is shared: put the original syllabus back
    assert admin.put(f"/api/subjects/{sid}/syllabus", json={"syllabus_text": before["syllabus_text"], "topics": keep}).status_code == 200


def test_resaving_syllabus_keeps_ids_and_outcome_links(world):
    admin, sid = world["admin"], world["sid"]
    cur = next(s for s in admin.get("/api/subjects").json() if s["id"] == sid)
    first = cur["topics"][0]
    lo = admin.post(f"/api/subjects/{sid}/outcomes", json={"text": "Explain it", "bloom": "understand", "topic_id": first["id"]}).json()
    keep = [{k: tp[k] for k in ("unit_no", "title", "content", "outcomes")} for tp in cur["topics"]]
    body = {"syllabus_text": cur["syllabus_text"], "topics": [dict(keep[0], content="edited content")] + keep[1:]}
    after = admin.put(f"/api/subjects/{sid}/syllabus", json=body).json()
    assert [t["id"] for t in after["topics"]] == [t["id"] for t in cur["topics"]] and after["topics"][0]["content"] == "edited content"
    # removing a unit detaches outcomes instead of failing
    gone = admin.put(f"/api/subjects/{sid}/syllabus", json={"syllabus_text": cur["syllabus_text"], "topics": body["topics"][1:]})
    assert gone.status_code == 200 and len(gone.json()["topics"]) == len(keep) - 1
    assert next(o for o in admin.get(f"/api/subjects/{sid}/blueprint").json()["outcomes"] if o["id"] == lo["id"])["topic_id"] is None
    admin.put(f"/api/subjects/{sid}/syllabus", json={"syllabus_text": cur["syllabus_text"], "topics": keep})
    admin.delete(f"/api/outcomes/{lo['id']}")
