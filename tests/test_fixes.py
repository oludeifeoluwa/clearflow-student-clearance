"""Regression tests: safe installs, document evidence, optional offices, staffing, seals, email checks,
emailed links, redirects, duplicate names, accessibility."""
import io

import pytest

from clearance.extensions import db
from clearance.models import (AuditLog, Certificate, ClearanceCategory, ClearanceDecision, ClearanceRequest,
                              Department, Faculty, Notification, Office, Setting, User)
from clearance.seed import DEMO_ADMIN, DEMO_PASSWORD, accounts_with_demo_password
from clearance.services import close_leftover_reviews, staffing_gaps
from test_system import PDF, app, approve, client, login, start_and_submit  # noqa: F401  (fixtures)

STUDENT = "21010306001"
MANDATORY = [("HOD", "hod.csc@mtu.edu.ng"), ("LIB", "library@mtu.edu.ng"), ("BUR", "bursary@mtu.edu.ng"),
             ("SAD", "affairs@mtu.edu.ng"), ("HOS", "hostels@mtu.edu.ng"), ("FAC", "faculty.sci@mtu.edu.ng"),
             ("REG", "registry@mtu.edu.ng")]


def decision(req, code):
    return next(d for d in req.decisions if d.office.code == code)


def clear(client, req):
    for code, email in MANDATORY:
        approve(client, req, code, email)
    db.session.refresh(req)
    assert req.status == "completed"


# ------------------------------------------------------------------ installs
@pytest.fixture
def empty_app(tmp_path):
    from clearance import create_app
    from clearance.config import TestConfig

    class Cfg(TestConfig):
        SQLALCHEMY_DATABASE_URI = "sqlite:///" + str(tmp_path / "new.db")
        UPLOAD_FOLDER = str(tmp_path / "uploads")
        BACKUP_FOLDER = str(tmp_path / "backups")
        DEMO_MODE = False
        TESTING = False  # behave like a real deployment
    return create_app(Cfg)


def test_new_install_has_no_demo_accounts(empty_app):
    run = empty_app.test_cli_runner(env={"ADMIN_EMAIL": "", "ADMIN_PASSWORD": ""})
    r = run.invoke(args=["init-db"])
    assert r.exit_code == 0 and "No administrator yet" in r.output
    with empty_app.app_context():
        assert User.query.count() == 0 and Office.query.count() == 8
    assert empty_app.test_client().get("/").status_code == 200


def test_first_admin_from_environment(empty_app):
    def init(password, email="boss@mtu.edu.ng"):
        return empty_app.test_cli_runner(env={"ADMIN_EMAIL": email, "ADMIN_PASSWORD": password}).invoke(args=["init-db"])
    assert init(DEMO_PASSWORD).exit_code != 0  # the public password is refused
    assert init("s3curepass").exit_code == 0
    assert init("different9").exit_code == 0  # a restart never resets a password changed in the app
    assert init("different9", "other@mtu.edu.ng").exit_code == 0  # or adds more administrators
    with empty_app.app_context():
        assert User.query.one().check_password("s3curepass")


def test_admin_moves_off_demo_password(app):
    assert DEMO_ADMIN in accounts_with_demo_password()
    run = app.test_cli_runner(env={"ADMIN_EMAIL": DEMO_ADMIN, "ADMIN_PASSWORD": "s3curepass"})
    r = run.invoke(args=["init-db", "--no-demo"])
    assert "WARNING" in r.output and "library@mtu.edu.ng" in r.output
    db.session.expire_all()
    assert User.query.filter_by(email=DEMO_ADMIN).one().check_password("s3curepass")


# ------------------------------------------------------------------ documents
def test_submitted_documents_cannot_be_deleted(client):
    req = start_and_submit(client)
    approve(client, req, "BUR", "bursary@mtu.edu.ng", "reject", "Receipt unreadable")
    login(client, STUDENT)
    before = len(req.documents)
    base = f"/student/applications/{req.reference}/documents"
    for d in list(req.documents):
        client.post(f"{base}/{d.id}/delete")
    db.session.refresh(req)
    assert len(req.documents) == before

    # A wrong file added while fixing the rejection can still be taken back...
    def upload():
        client.post(base, data={"doc_type": "Extra", "file": (io.BytesIO(PDF), "x.pdf")},
                    content_type="multipart/form-data")
        db.session.refresh(req)
        return max(req.documents, key=lambda d: d.id)
    new = upload()
    assert f"{base}/{new.id}/delete".encode() in client.get(base).data
    client.post(f"{base}/{new.id}/delete")
    db.session.refresh(req)
    assert len(req.documents) == before
    # ...until an office acts again
    new = upload()
    approve(client, req, "LIB", "library@mtu.edu.ng")
    login(client, STUDENT)
    client.post(f"{base}/{new.id}/delete")
    db.session.refresh(req)
    assert len(req.documents) == before + 1


# ------------------------------------------------------------------ optional offices
def test_optional_review_closes_on_completion(client):
    req = start_and_submit(client)
    clear(client, req)
    spt = decision(req, "SPT")
    assert spt.status == "skipped"
    login(client, "sports@mtu.edu.ng")
    assert b"Queue is clear" in client.get("/officer/").data
    assert b"No decision needed" in client.get(f"/officer/review/{spt.id}").data
    login(client, STUDENT)
    for url in ("/student/", f"/student/applications/{req.reference}"):
        assert b"Not required" in client.get(url).data


def test_old_stuck_reviews_are_repaired(client):
    req = start_and_submit(client)
    clear(client, req)
    decision(req, "SPT").status = "pending"  # as left by earlier versions
    db.session.commit()
    assert close_leftover_reviews() == 1 and close_leftover_reviews() == 0
    assert decision(req, "SPT").status == "skipped"


def test_cannot_resubmit_after_completion(client):
    req = start_and_submit(client)
    approve(client, req, "SPT", "sports@mtu.edu.ng", "reject", "Kit not returned")
    clear(client, req)
    done = req.completed_at
    login(client, STUDENT)
    client.post(f"/student/applications/{req.reference}/resubmit/{decision(req, 'SPT').id}",
                data={"response": "Returned it"})
    db.session.refresh(req)
    assert req.completed_at == done and decision(req, "SPT").status == "rejected"
    assert Notification.query.filter(Notification.title.like("Clearance complete%")).count() == 1


# ------------------------------------------------------------------ staffing
def test_missing_officer_is_flagged(client):
    assert staffing_gaps() == []  # demo data covers every department and faculty
    User.query.filter_by(email="faculty.sci@mtu.edu.ng").one().is_active = False
    db.session.commit()
    assert [(o.code, who) for o, who in staffing_gaps()] == [("FAC", ["Faculty of Science"])]
    req = start_and_submit(client)
    for code, email in MANDATORY[:5]:
        approve(client, req, code, email)
    note = Notification.query.filter_by(title="No officer for Faculty Officer").one()
    assert note.user.email == DEMO_ADMIN
    login(client, DEMO_ADMIN)
    assert b"no officer to clear them" in client.get("/admin/").data
    assert client.get(note.link).status_code == 200


# ------------------------------------------------------------------ certificates & export
def test_changed_record_breaks_seal_until_resealed(client):
    req = start_and_submit(client)
    clear(client, req)
    cert = Certificate.query.one()
    s = req.student
    login(client, DEMO_ADMIN)
    r = client.post(f"/admin/users/{s.user_id}", data={
        "role": "student", "full_name": "Someone Else", "email": s.user.email, "matric_no": s.matric_no,
        "department_id": s.department_id, "programme": s.programme, "level": s.level}, follow_redirects=True)
    assert b"re-seal it" in r.data
    by_number = f"/verify?number={cert.number}&code={cert.verification_code}"
    for url in (by_number, f"/verify?h={cert.digest}"):
        page = client.get(url).data
        assert b"match</h2>" in page and b"Valid certificate" not in page and b"Someone Else" not in page
    assert b"Re-seal certificate" in client.get(f"/admin/applications/{req.id}").data
    client.post(f"/admin/applications/{req.id}", data={"action": "reseal"})
    assert b"Valid certificate" in client.get(by_number).data


def test_csv_export_neutralises_formulas(client):
    req = start_and_submit(client)
    req.student.user.full_name = "=1+1"
    db.session.commit()
    login(client, DEMO_ADMIN)
    text = client.get("/admin/reports/export.csv").get_data(as_text=True)
    assert ",'=1+1," in text and ",=1+1," not in text


# ------------------------------------------------------------------ email confirmation
def register(client):
    r = client.post("/register", data={
        "matric_no": "21010306027", "full_name": "Fatima Bello", "email": "fatima.bello@student.mtu.edu.ng",
        "password": "abc12345", "confirm": "abc12345"})
    assert r.status_code == 302
    return User.query.filter_by(email="fatima.bello@student.mtu.edu.ng").one()


def test_unconfirmed_student_cannot_submit(client):
    from clearance.security import make_email_token
    user = register(client)
    assert user.email_pending and b"Confirm your email address" in client.get("/student/").data
    client.post("/student/apply/GRD")
    req = ClearanceRequest.query.one()
    for r in req.category.requirements:
        client.post(f"/student/applications/{req.id}/documents", content_type="multipart/form-data",
                    data={"requirement_id": r.id, "file": (io.BytesIO(PDF), "doc.pdf")})
    review = f"/student/applications/{req.id}/review"
    assert b"Confirm your email address before submitting" in client.post(review, data={"declaration": "on"}).data
    db.session.refresh(req)
    assert req.status == "draft" and ClearanceDecision.query.count() == 0

    token = make_email_token(user)
    login(client, STUDENT)  # another account can't use the link
    client.get(f"/confirm-email/{token}")
    db.session.expire_all()
    assert user.email_pending
    login(client, user.email, "abc12345")
    client.get("/confirm-email/not-a-token")
    db.session.expire_all()
    assert user.email_pending
    client.get(f"/confirm-email/{token}")
    db.session.expire_all()
    assert not user.email_pending
    assert client.post(review, data={"declaration": "on"}).status_code == 302
    db.session.refresh(req)
    assert req.status == "in_progress"


def test_admin_or_password_reset_confirms_email(client):
    from clearance.security import make_reset_token
    user = register(client)
    login(client, DEMO_ADMIN)
    assert b"Confirm email" in client.get(f"/admin/users/{user.id}").data
    client.post(f"/admin/users/{user.id}/confirm-email")
    db.session.expire_all()
    assert not user.email_pending

    user.email_check.verified_at = None
    db.session.commit()
    client.post("/logout")
    client.post(f"/reset-password/{make_reset_token(user)}", data={"password": "newpass99", "confirm": "newpass99"})
    db.session.expire_all()
    assert not user.email_pending


def test_no_email_check_when_mail_cannot_be_delivered(empty_app):
    empty_app.test_cli_runner().invoke(args=["init-db", "--demo"])
    empty_app.config["CSRF_ENABLED"] = False
    with empty_app.app_context():
        assert Faculty.query.count() == 4 and Department.query.count() == 9
        assert not register(empty_app.test_client()).email_pending


def test_brevo_turns_on_the_email_check(empty_app, monkeypatch):
    empty_app.test_cli_runner().invoke(args=["init-db", "--demo"])
    empty_app.config.update(CSRF_ENABLED=False, BREVO_API_KEY="test-key", MAIL_SERVER="", SITE_URL="https://clear.mtu.edu.ng")
    sent = []
    monkeypatch.setattr("clearance.services._send_brevo", lambda cfg, to, subject, body: sent.append(body))
    with empty_app.app_context():
        assert register(empty_app.test_client()).email_pending
    assert len(sent) == 1 and "https://clear.mtu.edu.ng/confirm-email/" in sent[0]


# ------------------------------------------------------------------ emailed links, redirects, audit
@pytest.mark.parametrize("site_url, expected", [("", "http://127.0.0.1:5000/"), ("https://clear.mtu.edu.ng", "https://clear.mtu.edu.ng/")])
def test_emailed_links_ignore_forged_host(client, app, monkeypatch, site_url, expected):
    sent = []
    for module in ("clearance.services", "clearance.blueprints.auth"):
        monkeypatch.setattr(f"{module}.send_email", lambda to, subject, body: sent.append(body) or "sent")
    app.config.update(SITE_URL=site_url, BREVO_API_KEY="test-key")
    evil = {"base_url": "http://evil.example"}
    client.post("/forgot-password", data={"identifier": STUDENT}, **evil)
    client.post("/register", data={
        "matric_no": "21010306027", "full_name": "Fatima Bello", "email": "fatima.bello@student.mtu.edu.ng",
        "password": "abc12345", "confirm": "abc12345"}, **evil)
    text = " ".join(sent)
    assert "evil.example" not in text
    assert expected + "reset-password/" in text and expected + "confirm-email/" in text


def test_redirects_stay_on_site(client):
    login(client, STUDENT)
    client.post("/student/apply/GRD")
    url = f"/student/applications/{ClearanceRequest.query.one().id}/documents"

    def upload(back):
        return client.post(url, data={"file": (io.BytesIO(PDF), "x.pdf"), "back": back},
                           content_type="multipart/form-data").location
    for bad in ("https://evil.example", "//evil.example", "/\\evil.example", "/\t/evil.example"):
        assert upload(bad) == url
    assert upload("/student/") == "/student/"
    doc = ClearanceRequest.query.one().documents[0]
    assert client.post(f"{url}/{doc.id}/delete", data={"back": "https://evil.example"}).location == url


def test_audit_log_ignores_forged_address(client):
    client.post("/login", data={"identifier": STUDENT, "password": DEMO_PASSWORD}, headers={"X-Forwarded-For": "6.6.6.6"})
    assert AuditLog.query.filter_by(action="auth.login").one().ip_address == "127.0.0.1"


def test_odd_application_addresses_are_not_found(client):
    login(client, STUDENT)
    for ref in ("²", "٣", "9" * 30, "nothing"):
        assert client.get(f"/student/applications/{ref}").status_code == 404


# ------------------------------------------------------------------ admin checks
def test_duplicate_names_are_refused(client):
    login(client, DEMO_ADMIN)
    art = Faculty.query.filter_by(code="ART").one()
    old = art.name
    r = client.post(f"/admin/structure/faculty/{art.id}", data={"name": "Faculty of Science"}, follow_redirects=True)
    assert r.status_code == 200 and b"Another faculty uses that name" in r.data
    client.post(f"/admin/structure/faculty/{art.id}", data={"name": old})  # its own name is fine
    cat = ClearanceCategory.query.filter_by(code="TRF").one()
    r = client.post(f"/admin/categories/{cat.id}", data={"action": "details", "name": "Graduation", "is_active": "on"},
                    follow_redirects=True)
    assert r.status_code == 200 and b"Another category uses that name" in r.data
    db.session.expire_all()
    assert art.name == old and cat.name == "Transfer" and cat.is_active


def test_category_needs_a_mandatory_office(client):
    login(client, DEMO_ADMIN)
    client.post("/admin/categories", data={"name": "Deferment", "code": "DEF"})
    cat = ClearanceCategory.query.filter_by(code="DEF").one()
    lib = Office.query.filter_by(code="LIB").one()

    def post(**data):
        r = client.post(f"/admin/categories/{cat.id}", data=data, follow_redirects=True)
        db.session.expire_all()
        return r.data
    activate = {"action": "details", "name": "Deferment", "is_active": "on"}
    post(action="add_step", office_id=lib.id, stage=1)
    assert b"mandatory clearance office before activating" in post(**activate) and not cat.is_active
    step = cat.steps[0].id
    post(action="update_step", step_id=step, stage=1, is_mandatory="on")
    post(**activate)
    assert cat.is_active
    assert b"was closed because" in post(action="update_step", step_id=step, stage=1) and not cat.is_active
    post(action="update_step", step_id=step, stage=1, is_mandatory="on")
    post(**activate)
    assert cat.is_active
    lib.is_active = False  # switched off on the Offices page while the category is open
    db.session.commit()
    login(client, STUDENT)
    assert b"no mandatory clearance office" in client.post("/student/apply/DEF", follow_redirects=True).data
    lib.is_active = True
    db.session.commit()
    login(client, DEMO_ADMIN)
    assert b"was closed because" in post(action="remove_step", step_id=step) and not cat.is_active


def test_academic_session_format(client):
    login(client, DEMO_ADMIN)
    for url in ("/admin/settings", "/admin/rules"):
        for bad in ("abc", "2025/2030", "2025-2026"):
            r = client.post(url, data={"current_session": bad, "sla_hours": 48}, follow_redirects=True)
            assert b"two years in a row" in r.data and Setting.get("current_session") == "2025/2026"
    assert Setting.get("allow_registration") == "1"  # a refused form changes nothing else
    client.post("/admin/settings", data={"current_session": "2026/2027", "allow_registration": "on"})
    assert Setting.get("current_session") == "2026/2027"


# ------------------------------------------------------------------ accessibility
def test_accessible_names(client):
    side = client.get("/login").get_data(as_text=True).split("<aside", 1)[1].split("</aside>")[0]
    assert side.count("<a ") == side.count('tabindex="-1"') == 1
    login(client, STUDENT)
    page = client.get("/student/profile").data
    assert b'<label for="email">' in page and b'id="email"' in page
    client.post("/student/apply/GRD")
    form = client.get(f"/student/applications/{ClearanceRequest.query.one().id}/form").data
    assert b"<label>" not in form and b'id="ro-name"' in form
    login(client, DEMO_ADMIN)
    assert b'aria-label="Edit Bursary"' in client.get("/admin/offices").data
    assert b'<label for="release_policy">' in client.get("/admin/").data
