"""Unit, integration and security tests for the clearance workflow."""
import io
import re

import pytest

from clearance import create_app
from clearance.config import TestConfig
from clearance.extensions import db
from clearance.models import (AuditLog, Certificate, ClearanceDecision, ClearanceRequest,
                              Notification, Student, User)
from clearance.seed import DEMO_PASSWORD, seed_demo

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


@pytest.fixture
def app(tmp_path):
    class Cfg(TestConfig):
        UPLOAD_FOLDER = str(tmp_path / "uploads")
        BACKUP_FOLDER = str(tmp_path / "backups")
        OUTBOX_FOLDER = str(tmp_path / "outbox")
    app = create_app(Cfg)
    with app.app_context():
        seed_demo()
        yield app


@pytest.fixture
def client(app):
    return app.test_client()


def login(client, who, pw=DEMO_PASSWORD):
    client.post("/logout")
    return client.post("/login", data={"identifier": who, "password": pw})


def start_and_submit(client, student="CSC/2021/001"):
    login(client, student)
    r = client.post("/student/apply/GRD")
    assert r.status_code == 302
    req = ClearanceRequest.query.order_by(ClearanceRequest.id.desc()).first()
    key = str(req.id)
    r = client.post(f"/student/applications/{key}/form",
                    data={"phone": "+2348030000000", "forwarding_address": "12 Main Street, Lagos"})
    assert r.status_code == 302
    for requirement in req.category.requirements:
        if requirement.is_required:
            r = client.post(f"/student/applications/{key}/documents", data={
                "requirement_id": requirement.id, "file": (io.BytesIO(PDF), "doc.pdf")},
                content_type="multipart/form-data")
            assert r.status_code == 302
    r = client.post(f"/student/applications/{key}/review", data={"declaration": "on"})
    assert r.status_code == 302, r.data
    db.session.refresh(req)
    return req


def approve(client, req, office_code, officer_email, action="approve", comment=""):
    d = next(d for d in req.decisions if d.office.code == office_code)
    login(client, officer_email)
    return client.post(f"/officer/review/{d.id}", data={"action": action, "comment": comment})


# ------------------------------------------------------------------ auth
def test_login_with_matric_and_email(client):
    assert login(client, "CSC/2021/001").headers["Location"].endswith("/student/")
    assert login(client, "admin@crestfield.edu").headers["Location"].endswith("/admin/")
    assert login(client, "library@crestfield.edu").headers["Location"].endswith("/officer/")


def test_bad_password_and_lockout(client, app):
    for _ in range(app.config["MAX_FAILED_LOGINS"]):
        assert login(client, "CSC/2021/001", "wrong").status_code == 401
    # Correct password is now refused because the account is locked
    assert login(client, "CSC/2021/001").status_code == 401


def test_registration_verified_against_registry(client):
    data = {"matric_no": "CSC/2021/027", "full_name": "Fatima Bello", "password": "abc12345", "confirm": "abc12345"}
    r = client.post("/register", data={**data, "email": "wrong@x.com"})
    assert r.status_code == 422
    r = client.post("/register", data={**data, "matric_no": "CSC/2021/999", "email": "x@y.com"})
    assert r.status_code == 422 and b"registry" in r.data
    r = client.post("/register", data={**data, "email": "fatima.bello@student.crestfield.edu"})
    assert r.status_code == 302
    assert Student.query.filter_by(matric_no="CSC/2021/027").one().level == "400"


def test_password_reset_token_is_single_use(client, app):
    from clearance.security import make_reset_token
    user = User.query.filter_by(email="admin@crestfield.edu").one()
    token = make_reset_token(user)
    r = client.post(f"/reset-password/{token}", data={"password": "newpass99", "confirm": "newpass99"})
    assert r.status_code == 302
    assert login(client, "admin@crestfield.edu", "newpass99").status_code == 302
    r = client.get(f"/reset-password/{token}")
    assert r.status_code == 302 and "/forgot-password" in r.headers["Location"]


# ------------------------------------------------------------------ RBAC
def test_role_based_access(client):
    assert client.get("/admin/").status_code == 302  # anonymous → login
    login(client, "CSC/2021/001")
    assert client.get("/admin/").status_code == 403
    assert client.get("/officer/").status_code == 403
    login(client, "library@crestfield.edu")
    assert client.get("/student/").status_code == 403
    assert AuditLog.query.filter_by(action="access.denied").count() >= 1


def test_csrf_enforced(app):
    app.config["CSRF_ENABLED"] = True
    c = app.test_client()
    assert c.post("/login", data={"identifier": "x", "password": "y"}).status_code == 400


# ------------------------------------------------------------------ uploads
def test_upload_rejects_wrong_types(client):
    login(client, "CSC/2021/001")
    client.post("/student/apply/GRD")
    req = ClearanceRequest.query.one()
    url = f"/student/applications/{req.id}/documents"
    client.post(url, data={"file": (io.BytesIO(b"MZ..."), "virus.exe")}, content_type="multipart/form-data")
    client.post(url, data={"file": (io.BytesIO(b"not a pdf"), "fake.pdf")}, content_type="multipart/form-data")
    assert len(req.documents) == 0
    client.post(url, data={"file": (io.BytesIO(PNG), "photo.png")}, content_type="multipart/form-data")
    db.session.refresh(req)
    assert len(req.documents) == 1


def test_cannot_submit_without_required_documents(client):
    login(client, "CSC/2021/001")
    client.post("/student/apply/GRD")
    req = ClearanceRequest.query.one()
    client.post(f"/student/applications/{req.id}/review", data={"declaration": "on"})
    db.session.refresh(req)
    assert req.status == "draft"


def test_documents_private_to_owner_and_assigned_offices(client):
    req = start_and_submit(client)
    doc = req.documents[0]
    login(client, "CSC/2021/014")  # another student
    assert client.get(f"/documents/{doc.id}").status_code == 403
    login(client, "hod.eee@crestfield.edu")  # HOD of another department
    assert client.get(f"/documents/{doc.id}").status_code == 403
    login(client, "hod.csc@crestfield.edu")
    assert client.get(f"/documents/{doc.id}").status_code == 200


# ------------------------------------------------------------------ workflow
def test_full_clearance_flow_issues_certificate(client):
    req = start_and_submit(client)
    assert req.reference.startswith("CLR-GRD-")
    statuses = {d.office.code: d.status for d in req.decisions}
    assert statuses["HOD"] == "pending" and statuses["FAC"] == "waiting" and statuses["REG"] == "waiting"

    # Department-scoped officer from another department can't see it
    other = next(d for d in req.decisions if d.office.code == "HOD")
    login(client, "hod.eee@crestfield.edu")
    assert client.get(f"/officer/review/{other.id}").status_code == 404

    # Rejection requires a reason
    approve(client, req, "BUR", "bursary@crestfield.edu", "reject", "")
    db.session.refresh(req)
    assert next(d for d in req.decisions if d.office.code == "BUR").status == "pending"
    approve(client, req, "BUR", "bursary@crestfield.edu", "reject", "2023/24 receipt missing")
    db.session.refresh(req)
    assert req.status == "action_required"
    assert Notification.query.filter(Notification.title.like("Bursary%")).count() == 1

    # Student resubmits
    bur = next(d for d in req.decisions if d.office.code == "BUR")
    login(client, "CSC/2021/001")
    client.post(f"/student/applications/{req.reference}/resubmit/{bur.id}", data={"response": "Uploaded the receipt"})
    db.session.refresh(req)
    assert req.status == "in_progress" and bur.status == "pending"

    for code, email in [("HOD", "hod.csc@crestfield.edu"), ("LIB", "library@crestfield.edu"),
                        ("BUR", "bursary@crestfield.edu"), ("SAD", "affairs@crestfield.edu"),
                        ("HOS", "hostels@crestfield.edu")]:
        approve(client, req, code, email)
    db.session.refresh(req)
    # Sports is optional — stage 2 opens without it
    assert next(d for d in req.decisions if d.office.code == "FAC").status == "pending"
    approve(client, req, "FAC", "faculty.sci@crestfield.edu")
    approve(client, req, "REG", "registry@crestfield.edu")
    db.session.refresh(req)
    assert req.status == "completed" and req.progress == 100
    cert = Certificate.query.one()

    # Decisions can't be changed afterwards
    hod = next(d for d in req.decisions if d.office.code == "HOD")
    login(client, "hod.csc@crestfield.edu")
    client.post(f"/officer/review/{hod.id}", data={"action": "reject", "comment": "changed my mind"})
    db.session.refresh(hod)
    assert hod.status == "approved"

    # Certificate page + public verification
    login(client, "CSC/2021/001")
    r = client.get(f"/student/applications/{req.reference}/certificate")
    assert r.status_code == 200 and cert.number.encode() in r.data and b"<svg" in r.data
    client.post("/logout")
    assert b"Valid certificate" in client.get(f"/verify?number={cert.number}&code={cert.verification_code}").data
    assert b"No matching certificate" in client.get(f"/verify?number={cert.number}&code=WRONG").data

    # Every decision is logged with officer and time
    assert ClearanceDecision.query.filter(ClearanceDecision.status == "approved",
                                          ClearanceDecision.officer_id.is_(None)).count() == 0


def test_closed_period_blocks_applications(client):
    from datetime import date, timedelta
    from clearance.models import ClearanceCategory
    cat = ClearanceCategory.query.filter_by(code="GRD").one()
    cat.period_end = date.today() - timedelta(days=1)
    db.session.commit()
    login(client, "CSC/2021/001")
    client.post("/student/apply/GRD")
    assert ClearanceRequest.query.count() == 0


def test_level_eligibility(client):
    # Yusuf is 200 level; graduation is for 400/500 only
    client.post("/register", data={"matric_no": "MTH/2023/005", "full_name": "Yusuf Garba",
                                   "email": "yusuf.garba@student.crestfield.edu", "password": "abc12345", "confirm": "abc12345"})
    client.post("/student/apply/GRD")
    assert ClearanceRequest.query.count() == 0


# ------------------------------------------------------------------ admin & pages render
def test_every_page_renders(client):
    req = start_and_submit(client)
    login(client, "CSC/2021/001")
    for url in ["/student/", "/student/profile", "/student/applications", f"/student/applications/{req.reference}",
                f"/student/applications/{req.reference}/documents", "/notifications", "/account/password"]:
        assert client.get(url).status_code == 200, url
    login(client, "hod.csc@crestfield.edu")
    d = next(d for d in req.decisions if d.office.code == "HOD")
    for url in ["/officer/", "/officer/records", "/officer/records?status=pending", "/officer/history", f"/officer/review/{d.id}"]:
        assert client.get(url).status_code == 200, url
    login(client, "admin@crestfield.edu")
    for url in ["/admin/", "/admin/users", "/admin/users?role=officer", "/admin/users/new", "/admin/users/1",
                "/admin/registry", "/admin/structure", "/admin/offices", "/admin/offices?edit=1",
                "/admin/categories", "/admin/categories/1", "/admin/applications", f"/admin/applications/{req.id}",
                "/admin/reports", "/admin/reports/export.csv", "/admin/announcements", "/admin/audit", "/admin/settings"]:
        assert client.get(url).status_code == 200, url


def test_admin_creates_officer_and_deactivates(client):
    login(client, "admin@crestfield.edu")
    from clearance.models import Office
    lib = Office.query.filter_by(code="LIB").one()
    r = client.post("/admin/users/new", data={"role": "officer", "full_name": "New Librarian",
                                              "email": "new.lib@crestfield.edu", "password": "abc12345",
                                              "office_id": lib.id})
    assert r.status_code == 302
    u = User.query.filter_by(email="new.lib@crestfield.edu").one()
    assert u.office_id == lib.id
    client.post(f"/admin/users/{u.id}/toggle")
    db.session.refresh(u)
    assert not u.is_active
    assert login(client, "new.lib@crestfield.edu", "abc12345").status_code == 401


def test_csv_export_contains_application(client):
    req = start_and_submit(client)
    login(client, "admin@crestfield.edu")
    r = client.get("/admin/reports/export.csv")
    assert r.mimetype == "text/csv" and req.reference in r.get_data(as_text=True)


def test_reupload_request_and_resubmit(client):
    req = start_and_submit(client)
    d = next(d for d in req.decisions if d.office.code == "LIB")
    login(client, "library@crestfield.edu")
    # Needs a reason or ticked documents
    client.post(f"/officer/review/{d.id}", data={"action": "reupload"})
    db.session.refresh(d)
    assert d.status == "pending"
    client.post(f"/officer/review/{d.id}", data={"action": "reupload", "missing": ["Library clearance slip"]})
    db.session.refresh(d)
    assert d.status == "rejected" and d.reupload_requested and d.display_status == "reupload"
    assert Notification.query.filter(Notification.title.like("%re-upload requested")).count() == 1
    login(client, "CSC/2021/001")
    client.post(f"/student/applications/{req.reference}/resubmit/{d.id}", data={"response": "New scan uploaded"})
    db.session.refresh(d)
    assert d.status == "pending" and not d.reupload_requested


def test_certificate_seal_verification(client, app):
    req = start_and_submit(client)
    for code, email in [("HOD", "hod.csc@crestfield.edu"), ("LIB", "library@crestfield.edu"),
                        ("BUR", "bursary@crestfield.edu"), ("SAD", "affairs@crestfield.edu"),
                        ("HOS", "hostels@crestfield.edu"), ("FAC", "faculty.sci@crestfield.edu"),
                        ("REG", "registry@crestfield.edu")]:
        approve(client, req, code, email)
    cert = Certificate.query.one()
    assert len(cert.digest) == 64
    from clearance.services import certificate_digest
    assert certificate_digest(cert) == cert.digest  # seal is reproducible from the record
    client.post("/logout")
    assert b"Valid certificate" in client.get(f"/verify?h={cert.digest}").data
    assert b"Valid certificate" in client.get(f"/verify?number={cert.digest}").data  # pasted into number box
    assert b"No matching certificate" in client.get("/verify?h=" + "0" * 64).data
    assert b"No matching certificate" in client.get(f"/verify?number={cert.number}").data  # number alone isn't enough


def test_remember_me_prefills_identifier(client):
    r = client.post("/login", data={"identifier": "CSC/2021/001", "password": DEMO_PASSWORD, "remember": "on"})
    assert "cf_id=" in r.headers.get("Set-Cookie", "")
    client.post("/logout")
    assert b'value="CSC/2021/001"' in client.get("/login").data
