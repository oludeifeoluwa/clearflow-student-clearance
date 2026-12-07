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


def start_and_submit(client, student="21010306001"):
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
    assert login(client, "21010306001").headers["Location"].endswith("/student/")
    assert login(client, "admin@mtu.edu.ng").headers["Location"].endswith("/admin/")
    assert login(client, "library@mtu.edu.ng").headers["Location"].endswith("/officer/")


def test_bad_password_and_lockout(client, app):
    for _ in range(app.config["MAX_FAILED_LOGINS"]):
        assert login(client, "21010306001", "wrong").status_code == 401
    # Correct password is now refused because the account is locked
    assert login(client, "21010306001").status_code == 401


def test_registration_verified_against_registry(client):
    data = {"matric_no": "21010306027", "full_name": "Fatima Bello", "password": "abc12345", "confirm": "abc12345"}
    # A matric number in the registry must use the email on that record
    r = client.post("/register", data={**data, "email": "wrong@x.com"})
    assert r.status_code == 422
    r = client.post("/register", data={**data, "email": "fatima.bello@student.mtu.edu.ng"})
    assert r.status_code == 302
    assert Student.query.filter_by(matric_no="21010306027").one().level == "400"


def test_registration_open_to_students_not_in_registry(client):
    from clearance.models import Department
    dept = Department.query.filter_by(code="CSC").one()
    data = {"matric_no": "230 103 060 33", "full_name": "Tobi Adewale", "email": "tobi@gmail.com",
            "password": "abc12345", "confirm": "abc12345"}
    r = client.post("/register", data=data)  # no department chosen yet
    assert r.status_code == 422 and b"Choose your department" in r.data
    r = client.post("/register", data={**data, "department_id": dept.id, "programme": "B.Sc. Computer Science",
                                       "level": "400"})
    assert r.status_code == 302
    s = Student.query.filter_by(matric_no="23010306033").one()
    assert (s.department_id, s.level, s.programme) == (dept.id, "400", "B.Sc. Computer Science")


def test_strict_registry_mode_still_available(client):
    from clearance.models import Department, Setting
    Setting.set("require_registry_match", "1")
    db.session.commit()
    dept = Department.query.first()
    r = client.post("/register", data={"matric_no": "21010306999", "full_name": "Not Listed", "email": "x@y.com",
                                       "password": "abc12345", "confirm": "abc12345", "department_id": dept.id})
    assert r.status_code == 422 and b"registry" in r.data


def test_password_reset_token_is_single_use(client, app):
    from clearance.security import make_reset_token
    user = User.query.filter_by(email="admin@mtu.edu.ng").one()
    token = make_reset_token(user)
    r = client.post(f"/reset-password/{token}", data={"password": "newpass99", "confirm": "newpass99"})
    assert r.status_code == 302
    assert login(client, "admin@mtu.edu.ng", "newpass99").status_code == 302
    r = client.get(f"/reset-password/{token}")
    assert r.status_code == 302 and "/forgot-password" in r.headers["Location"]


# ------------------------------------------------------------------ RBAC
def test_role_based_access(client):
    assert client.get("/admin/").status_code == 302  # anonymous → login
    login(client, "21010306001")
    assert client.get("/admin/").status_code == 403
    assert client.get("/officer/").status_code == 403
    login(client, "library@mtu.edu.ng")
    assert client.get("/student/").status_code == 403
    assert AuditLog.query.filter_by(action="access.denied").count() >= 1


def test_csrf_enforced(app):
    app.config["CSRF_ENABLED"] = True
    c = app.test_client()
    assert c.post("/login", data={"identifier": "x", "password": "y"}).status_code == 400


# ------------------------------------------------------------------ uploads
def test_upload_rejects_wrong_types(client):
    login(client, "21010306001")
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
    login(client, "21010306001")
    client.post("/student/apply/GRD")
    req = ClearanceRequest.query.one()
    client.post(f"/student/applications/{req.id}/review", data={"declaration": "on"})
    db.session.refresh(req)
    assert req.status == "draft"


def test_documents_private_to_owner_and_assigned_offices(client):
    req = start_and_submit(client)
    doc = req.documents[0]
    login(client, "21010306014")  # another student
    assert client.get(f"/documents/{doc.id}").status_code == 403
    login(client, "hod.eee@mtu.edu.ng")  # HOD of another department
    assert client.get(f"/documents/{doc.id}").status_code == 403
    login(client, "hod.csc@mtu.edu.ng")
    assert client.get(f"/documents/{doc.id}").status_code == 200


# ------------------------------------------------------------------ workflow
def test_full_clearance_flow_issues_certificate(client):
    req = start_and_submit(client)
    assert req.reference.startswith("CLR-GRD-")
    statuses = {d.office.code: d.status for d in req.decisions}
    assert statuses["HOD"] == "pending" and statuses["FAC"] == "waiting" and statuses["REG"] == "waiting"

    # Department-scoped officer from another department can't see it
    other = next(d for d in req.decisions if d.office.code == "HOD")
    login(client, "hod.eee@mtu.edu.ng")
    assert client.get(f"/officer/review/{other.id}").status_code == 404

    # Rejection requires a reason
    approve(client, req, "BUR", "bursary@mtu.edu.ng", "reject", "")
    db.session.refresh(req)
    assert next(d for d in req.decisions if d.office.code == "BUR").status == "pending"
    approve(client, req, "BUR", "bursary@mtu.edu.ng", "reject", "2023/24 receipt missing")
    db.session.refresh(req)
    assert req.status == "action_required"
    assert Notification.query.filter(Notification.title.like("Bursary%")).count() == 1

    # Student resubmits
    bur = next(d for d in req.decisions if d.office.code == "BUR")
    login(client, "21010306001")
    client.post(f"/student/applications/{req.reference}/resubmit/{bur.id}", data={"response": "Uploaded the receipt"})
    db.session.refresh(req)
    assert req.status == "in_progress" and bur.status == "pending"

    for code, email in [("HOD", "hod.csc@mtu.edu.ng"), ("LIB", "library@mtu.edu.ng"),
                        ("BUR", "bursary@mtu.edu.ng"), ("SAD", "affairs@mtu.edu.ng"),
                        ("HOS", "hostels@mtu.edu.ng")]:
        approve(client, req, code, email)
    db.session.refresh(req)
    # Sports is optional — stage 2 opens without it
    assert next(d for d in req.decisions if d.office.code == "FAC").status == "pending"
    approve(client, req, "FAC", "faculty.sci@mtu.edu.ng")
    approve(client, req, "REG", "registry@mtu.edu.ng")
    db.session.refresh(req)
    assert req.status == "completed" and req.progress == 100
    cert = Certificate.query.one()

    # Decisions can't be changed afterwards
    hod = next(d for d in req.decisions if d.office.code == "HOD")
    login(client, "hod.csc@mtu.edu.ng")
    client.post(f"/officer/review/{hod.id}", data={"action": "reject", "comment": "changed my mind"})
    db.session.refresh(hod)
    assert hod.status == "approved"

    # Certificate page + public verification
    login(client, "21010306001")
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
    login(client, "21010306001")
    client.post("/student/apply/GRD")
    assert ClearanceRequest.query.count() == 0


def test_level_eligibility(client):
    # Yusuf is 200 level; graduation is for 400/500 only
    client.post("/register", data={"matric_no": "23010106005", "full_name": "Yusuf Garba",
                                   "email": "yusuf.garba@student.mtu.edu.ng", "password": "abc12345", "confirm": "abc12345"})
    client.post("/student/apply/GRD")
    assert ClearanceRequest.query.count() == 0


# ------------------------------------------------------------------ admin & pages render
def test_every_page_renders(client):
    req = start_and_submit(client)
    login(client, "21010306001")
    for url in ["/student/", "/student/profile", "/student/applications", f"/student/applications/{req.reference}",
                f"/student/applications/{req.reference}/documents", "/notifications", "/account/password"]:
        assert client.get(url).status_code == 200, url
    login(client, "hod.csc@mtu.edu.ng")
    d = next(d for d in req.decisions if d.office.code == "HOD")
    for url in ["/officer/", "/officer/records", "/officer/records?status=pending", "/officer/history", f"/officer/review/{d.id}"]:
        assert client.get(url).status_code == 200, url
    login(client, "admin@mtu.edu.ng")
    for url in ["/admin/", "/admin/users", "/admin/users?role=officer", "/admin/users/new", "/admin/users/1",
                "/admin/registry", "/admin/structure", "/admin/offices", "/admin/offices?edit=1",
                "/admin/categories", "/admin/categories/1", "/admin/applications", f"/admin/applications/{req.id}",
                "/admin/reports", "/admin/reports/export.csv", "/admin/announcements", "/admin/audit", "/admin/settings"]:
        assert client.get(url).status_code == 200, url


def test_admin_creates_officer_and_deactivates(client):
    login(client, "admin@mtu.edu.ng")
    from clearance.models import Office
    lib = Office.query.filter_by(code="LIB").one()
    r = client.post("/admin/users/new", data={"role": "officer", "full_name": "New Librarian",
                                              "email": "new.lib@mtu.edu.ng", "password": "abc12345",
                                              "office_id": lib.id})
    assert r.status_code == 302
    u = User.query.filter_by(email="new.lib@mtu.edu.ng").one()
    assert u.office_id == lib.id
    client.post(f"/admin/users/{u.id}/toggle")
    db.session.refresh(u)
    assert not u.is_active
    assert login(client, "new.lib@mtu.edu.ng", "abc12345").status_code == 401


def test_csv_export_contains_application(client):
    req = start_and_submit(client)
    login(client, "admin@mtu.edu.ng")
    r = client.get("/admin/reports/export.csv")
    assert r.mimetype == "text/csv" and req.reference in r.get_data(as_text=True)


def test_reupload_request_and_resubmit(client):
    req = start_and_submit(client)
    d = next(d for d in req.decisions if d.office.code == "LIB")
    login(client, "library@mtu.edu.ng")
    # Needs a reason or ticked documents
    client.post(f"/officer/review/{d.id}", data={"action": "reupload"})
    db.session.refresh(d)
    assert d.status == "pending"
    client.post(f"/officer/review/{d.id}", data={"action": "reupload", "missing": ["Library clearance slip"]})
    db.session.refresh(d)
    assert d.status == "rejected" and d.reupload_requested and d.display_status == "reupload"
    assert Notification.query.filter(Notification.title.like("%re-upload requested")).count() == 1
    login(client, "21010306001")
    client.post(f"/student/applications/{req.reference}/resubmit/{d.id}", data={"response": "New scan uploaded"})
    db.session.refresh(d)
    assert d.status == "pending" and not d.reupload_requested


def test_certificate_seal_verification(client, app):
    req = start_and_submit(client)
    for code, email in [("HOD", "hod.csc@mtu.edu.ng"), ("LIB", "library@mtu.edu.ng"),
                        ("BUR", "bursary@mtu.edu.ng"), ("SAD", "affairs@mtu.edu.ng"),
                        ("HOS", "hostels@mtu.edu.ng"), ("FAC", "faculty.sci@mtu.edu.ng"),
                        ("REG", "registry@mtu.edu.ng")]:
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
    r = client.post("/login", data={"identifier": "21010306001", "password": DEMO_PASSWORD, "remember": "on"})
    assert "cf_id=" in r.headers.get("Set-Cookie", "")
    client.post("/logout")
    assert b'value="21010306001"' in client.get("/login").data


# ------------------------------------------------------------------ email delivery
def test_reset_email_sent_through_brevo_api(client, app, monkeypatch):
    import json as _json
    from clearance import services
    sent = []

    class FakeResp:
        status = 201
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_urlopen(req, timeout=10):
        sent.append(req)
        return FakeResp()

    monkeypatch.setattr(services.urllib.request, "urlopen", fake_urlopen)
    app.config.update(BREVO_API_KEY="test-key", EMAIL_TEST_SEND=True, MAIL_FROM="clearance@mtu.edu.ng")
    r = client.post("/forgot-password", data={"identifier": "21010306001"})
    assert r.status_code == 302
    assert len(sent) == 1
    req = sent[0]
    assert req.full_url == "https://api.brevo.com/v3/smtp/email"
    assert req.get_header("Api-key") == "test-key"
    body = _json.loads(req.data)
    student = Student.query.filter_by(matric_no="21010306001").one()
    assert body["to"] == [{"email": student.user.email}]
    assert body["sender"]["email"] == "clearance@mtu.edu.ng"
    assert "/reset-password/" in body["textContent"]


def test_forgot_password_is_honest_when_email_is_off(client, app):
    app.config.update(BREVO_API_KEY="", MAIL_SERVER="")
    page = client.get("/forgot-password").get_data(as_text=True)
    assert "aren't switched on" in page
    r = client.post("/forgot-password", data={"identifier": "21010306001"}, follow_redirects=True)
    assert "available on this portal yet" in r.get_data(as_text=True)


def _photo_bytes(size=(900, 600), fmt="PNG"):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", size, (90, 63, 145)).save(buf, fmt)
    return buf.getvalue()


def test_profile_photo_upload_view_and_remove(client, app):
    from PIL import Image
    login(client, "21010306001")
    me = User.query.filter_by(email=Student.query.filter_by(matric_no="21010306001").first().user.email).first()
    r = client.post("/account/photo", data={"photo": (io.BytesIO(_photo_bytes()), "me.png")},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "Profile photo updated" in r.get_data(as_text=True)
    db.session.refresh(me)
    assert me.photo is not None
    img = Image.open(io.BytesIO(me.photo.content))
    assert (img.format, img.size) == ("JPEG", (320, 320))  # re-encoded and cropped square
    assert f"/account/photo/{me.id}?v=" in client.get("/student/profile").get_data(as_text=True)
    assert client.get(f"/account/photo/{me.id}").status_code == 200

    # Another student can't fetch it; an officer can.
    login(client, "21010306014")
    assert client.get(f"/account/photo/{me.id}").status_code == 403
    login(client, "bursary@mtu.edu.ng")
    assert client.get(f"/account/photo/{me.id}").status_code == 200

    login(client, "21010306001")
    client.post("/account/photo/remove")
    db.session.expire_all()
    assert db.session.get(User, me.id).photo is None


def test_profile_photo_rejects_non_images(client):
    login(client, "21010306001")
    r = client.post("/account/photo", data={"photo": (io.BytesIO(PDF), "photo.jpg")},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "a photo we can read" in r.get_data(as_text=True)
    r = client.post("/account/photo", data={"photo": (io.BytesIO(_photo_bytes(fmt="GIF")), "a.gif")},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "JPG, PNG or WebP" in r.get_data(as_text=True)
