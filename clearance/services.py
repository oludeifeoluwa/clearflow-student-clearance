"""Business logic: routing, decisions, notifications, uploads and certificates.

Views stay thin; every state change of a clearance request goes through here so
the rules (stages, mandatory offices, completion) are enforced in one place.
"""
import hashlib
import hmac
import io
import json
import os
import secrets
import smtplib
import string
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from email.message import EmailMessage

import qrcode
import qrcode.image.svg
from flask import current_app, url_for
from sqlalchemy import or_

from .extensions import db
from .models import (Certificate, ClearanceDecision, ClearanceRequest, DecisionLog,
                     Document, Notification, Office, Setting, Student, User)
from .security import audit


class WorkflowError(Exception):
    pass


# =========================================================== notifications
def email_configured(cfg=None):
    cfg = cfg or current_app.config
    return bool(cfg.get("BREVO_API_KEY") or cfg.get("MAIL_SERVER"))


def _send_brevo(cfg, to, subject, body):
    """Send through Brevo's HTTPS API (port 443 works on Render's free plan)."""
    payload = {"sender": {"email": cfg["MAIL_FROM"], "name": cfg.get("MAIL_FROM_NAME") or "MTU e-Clearance"},
               "to": [{"email": to}], "subject": subject, "textContent": body}
    req = urllib.request.Request(
        "https://api.brevo.com/v3/smtp/email", data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"api-key": cfg["BREVO_API_KEY"], "accept": "application/json", "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        if resp.status >= 300:
            raise RuntimeError(f"Brevo answered {resp.status}")


def send_email(to, subject, body):
    """Send by Brevo or SMTP when configured; otherwise drop a .eml file in instance/outbox."""
    cfg = current_app.config
    if cfg.get("TESTING") and not cfg.get("EMAIL_TEST_SEND"):
        return "logged"
    try:
        if cfg.get("BREVO_API_KEY"):
            _send_brevo(cfg, to, subject, body)
            return "sent"
        msg = EmailMessage()
        msg["From"] = cfg["MAIL_FROM"]
        msg["To"] = to
        msg["Subject"] = subject
        msg.set_content(body)
        if not cfg.get("MAIL_SERVER"):
            os.makedirs(cfg["OUTBOX_FOLDER"], exist_ok=True)
            name = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6] + ".eml"
            with open(os.path.join(cfg["OUTBOX_FOLDER"], name), "wb") as fh:
                fh.write(bytes(msg))
            current_app.logger.warning("Email NOT sent (no BREVO_API_KEY or MAIL_SERVER set): %s", subject)
            return "logged"
        with smtplib.SMTP(cfg["MAIL_SERVER"], cfg["MAIL_PORT"], timeout=10) as smtp:
            if cfg["MAIL_USE_TLS"]:
                smtp.starttls()
            if cfg["MAIL_USERNAME"]:
                smtp.login(cfg["MAIL_USERNAME"], cfg["MAIL_PASSWORD"])
            smtp.send_message(msg)
        return "sent"
    except urllib.error.HTTPError as exc:  # never let mail failure break a decision
        detail = exc.read()[:300].decode("utf-8", "replace")
        current_app.logger.warning("Email to %s failed: Brevo %s %s", to, exc.code, detail)
        return "failed"
    except Exception as exc:
        current_app.logger.warning("Email to %s failed: %s", to, exc)
        return "failed"


def notify(user, title, message, kind="info", link="", email=True):
    n = Notification(user_id=user.id, title=title, message=message, kind=kind, link=link)
    if email and Setting.get("email_notifications") == "1":
        body = f"Dear {user.full_name},\n\n{message}\n\n"
        if link:
            body += f"View it here: {_external(link)}\n\n"
        body += f"— {Setting.get('institution_name')} Clearance Office"
        n.email_status = send_email(user.email, title, body)
    db.session.add(n)
    return n


def _external(path):
    try:
        root = url_for("public.home", _external=True).rstrip("/")
    except RuntimeError:
        root = ""
    return root + path


# =========================================================== references
def _code(n, alphabet=string.ascii_uppercase + string.digits):
    alphabet = alphabet.replace("O", "").replace("0", "").replace("I", "").replace("1", "")
    return "".join(secrets.choice(alphabet) for _ in range(n))


def new_reference(category):
    while True:
        ref = f"CLR-{category.code}-{datetime.now():%y%m}-{_code(5)}"
        if not ClearanceRequest.query.filter_by(reference=ref).first():
            return ref


# =========================================================== officer scope
def officer_decisions_query(officer):
    """Decisions an officer is allowed to see — role-based *and* record-based."""
    q = (ClearanceDecision.query.join(ClearanceRequest).join(Student)
         .filter(ClearanceDecision.office_id == officer.office_id))
    office = officer.office
    if office and office.scope == "department" and officer.scope_department_id:
        q = q.filter(Student.department_id == officer.scope_department_id)
    elif office and office.scope == "faculty" and officer.scope_faculty_id:
        from .models import Department
        q = q.join(Department, Student.department_id == Department.id).filter(
            Department.faculty_id == officer.scope_faculty_id)
    return q


def officer_can_act(officer, decision):
    if officer.role != "officer" or not officer.is_active or officer.office_id != decision.office_id:
        return False
    return officer_decisions_query(officer).filter(ClearanceDecision.id == decision.id).count() == 1


def officers_for(decision):
    student = decision.request.student
    q = User.query.filter_by(role="officer", is_active=True, office_id=decision.office_id)
    if decision.office.scope == "department":
        q = q.filter(or_(User.scope_department_id == student.department_id, User.scope_department_id.is_(None)))
    elif decision.office.scope == "faculty":
        q = q.filter(or_(User.scope_faculty_id == student.department.faculty_id, User.scope_faculty_id.is_(None)))
    return q.all()


# =========================================================== documents
def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in current_app.config["ALLOWED_EXTENSIONS"]


MAGIC = {
    "pdf": [b"%PDF"],
    "png": [b"\x89PNG"],
    "jpg": [b"\xff\xd8\xff"],
    "jpeg": [b"\xff\xd8\xff"],
}


def save_upload(req, owner, file_storage, doc_type, requirement=None):
    """Validate type (extension + file signature) and size, then store with a random name."""
    if not file_storage or not file_storage.filename:
        raise WorkflowError("Choose a file to upload.")
    original = os.path.basename(file_storage.filename.replace("\\", "/"))[:200]
    if not allowed_file(original):
        raise WorkflowError("Only PDF, PNG and JPG files are accepted.")
    data = file_storage.read()
    limit = current_app.config["MAX_UPLOAD_MB"] * 1024 * 1024
    if len(data) == 0:
        raise WorkflowError("The file is empty.")
    if len(data) > limit:
        raise WorkflowError(f"Files must be {current_app.config['MAX_UPLOAD_MB']} MB or smaller.")
    ext = original.rsplit(".", 1)[1].lower()
    if not any(data.startswith(sig) for sig in MAGIC[ext]):
        raise WorkflowError("The file contents don't match its type. Upload a genuine PDF or image.")
    stored = f"{uuid.uuid4().hex}.{ext}"
    doc = Document(content=data, 
        request_id=req.id, owner_id=owner.id, requirement_id=requirement.id if requirement else None,
        doc_type=doc_type[:150], original_name=original, stored_name=stored,
        mime_type={"pdf": "application/pdf", "png": "image/png"}.get(ext, "image/jpeg"),
        size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
    )
    db.session.add(doc)
    audit("document.upload", "request", req.reference or req.id, f"{doc_type}: {original}")
    return doc


PHOTO_SIZE = 320
PHOTO_MAX_MB = 5


def process_photo(file_storage):
    """Check an uploaded picture and return it as a square JPEG of PHOTO_SIZE pixels.

    Re-encoding drops EXIF metadata (including GPS location) and anything hidden inside the file.
    """
    from PIL import Image, ImageOps, UnidentifiedImageError

    if not file_storage or not file_storage.filename:
        raise WorkflowError("Choose a photo to upload.")
    data = file_storage.read()
    if not data:
        raise WorkflowError("The file is empty.")
    if len(data) > PHOTO_MAX_MB * 1024 * 1024:
        raise WorkflowError(f"Photos must be {PHOTO_MAX_MB} MB or smaller.")
    try:
        img = Image.open(io.BytesIO(data))
        if img.format not in ("JPEG", "PNG", "WEBP"):
            raise WorkflowError("Upload a JPG, PNG or WebP photo.")
        if img.width * img.height > 40_000_000:
            raise WorkflowError("That photo is too large. Use one under 40 megapixels.")
        img = ImageOps.exif_transpose(img)
        img = ImageOps.fit(img.convert("RGB"), (PHOTO_SIZE, PHOTO_SIZE), Image.Resampling.LANCZOS)
    except WorkflowError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise WorkflowError("That file isn't a photo we can read. Upload a JPG, PNG or WebP image.")
    out = io.BytesIO()
    img.save(out, "JPEG", quality=86, optimize=True)
    return out.getvalue()


def delete_document(doc):
    path = os.path.join(current_app.config["UPLOAD_FOLDER"], doc.stored_name)
    db.session.delete(doc)
    audit("document.delete", "request", doc.request.reference or doc.request_id, doc.original_name)
    if os.path.exists(path):
        os.remove(path)


def missing_requirements(req):
    have = {d.requirement_id for d in req.documents if d.requirement_id}
    return [r for r in req.category.requirements if r.is_required and r.id not in have]


# =========================================================== workflow
def can_start(student, category):
    if not category.period_open:
        return False, "This clearance category is not open right now."
    if not category.level_eligible(student.level):
        return False, f"{category.name} clearance is not available for {student.level} level students."
    open_req = ClearanceRequest.query.filter(
        ClearanceRequest.student_id == student.id, ClearanceRequest.category_id == category.id,
        ClearanceRequest.status.in_(["draft", "in_progress", "action_required", "completed"])).first()
    if open_req:
        return False, "You already have a clearance application in this category."
    if not category.steps:
        return False, "This category has no clearance offices configured yet."
    return True, ""


def submit(req, user):
    if req.status != "draft":
        raise WorkflowError("This application has already been submitted.")
    if not req.category.period_open:
        raise WorkflowError("The clearance period for this category is closed.")
    missing = missing_requirements(req)
    if missing:
        raise WorkflowError("Upload the required documents first: " + ", ".join(m.name for m in missing))
    if not req.declaration:
        raise WorkflowError("You must accept the declaration before submitting.")
    if not req.reference:
        req.reference = new_reference(req.category)
    req.status = "in_progress"
    req.submitted_at = datetime.now()
    for step in req.category.steps:
        if not step.office.is_active:
            continue
        db.session.add(ClearanceDecision(request=req, office_id=step.office_id, stage=step.stage,
                                         is_mandatory=step.is_mandatory, status="waiting"))
    db.session.flush()
    audit("request.submit", "request", req.reference, req.category.name, user=user)
    notify(user, "Application submitted",
           f"Your {req.category.name} clearance application {req.reference} was submitted successfully. "
           f"It has been routed to {len(req.decisions)} offices.", "success",
           url_for("student.application", ref=req.reference))
    _activate_next_stage(req)


def _activate_next_stage(req):
    """Open the earliest stage that still has work, once all earlier mandatory offices approved."""
    stages = sorted({d.stage for d in req.decisions})
    for stage in stages:
        in_stage = [d for d in req.decisions if d.stage == stage]
        waiting = [d for d in in_stage if d.status == "waiting"]
        for d in waiting:
            d.status = "pending"
            d.activated_at = datetime.now()
            db.session.add(DecisionLog(decision=d, action="activated", comment=f"Stage {stage} opened"))
            for officer in officers_for(d):
                notify(officer, "New clearance request",
                       f"{req.student.user.full_name} ({req.student.matric_no}) is awaiting {d.office.name} clearance.",
                       "info", url_for("officer.review", decision_id=d.id), email=False)
        if any(d.is_mandatory and d.status != "approved" for d in in_stage):
            break


def decide(decision, officer, action, comment="", missing_docs=None):
    if not officer_can_act(officer, decision):
        raise WorkflowError("You are not authorised to act on this request.")
    if decision.status != "pending":
        raise WorkflowError("This request is not awaiting a decision from your office.")
    req = decision.request
    if req.status not in ("in_progress", "action_required"):
        raise WorkflowError("This application is not open for decisions.")
    comment = (comment or "").strip()
    student_user = req.student.user
    link = url_for("student.application", ref=req.reference)

    if action == "approve":
        decision.status = "approved"
        decision.reupload_requested = False
    elif action == "reject":
        if len(comment) < 5:
            raise WorkflowError("Give the student a clear reason for the rejection (at least 5 characters).")
        decision.status = "rejected"
        decision.reupload_requested = False
    elif action == "reupload":
        if not missing_docs and len(comment) < 5:
            raise WorkflowError("Tick the documents to re-upload or explain what needs replacing.")
        decision.status = "rejected"
        decision.reupload_requested = True
        comment = comment or "Please re-upload clearer or corrected copies of the documents listed."
    else:
        raise WorkflowError("Unknown action.")

    if missing_docs:
        comment = (comment + "\n\nMissing / incorrect documents: " + ", ".join(missing_docs)).strip()
    decision.comment = comment
    decision.officer_id = officer.id
    decision.decided_at = datetime.now()
    log_action = "reupload" if decision.reupload_requested else decision.status
    db.session.add(DecisionLog(decision=decision, actor_id=officer.id, action=log_action, comment=comment))
    audit(f"decision.{log_action}", "request", req.reference,
          f"{decision.office.name}: {comment[:300]}", user=officer)

    if decision.status == "rejected":
        req.status = "action_required"
        if decision.reupload_requested:
            notify(student_user, f"{decision.office.name}: re-upload requested",
                   f"{decision.office.name} needs corrected documents for {req.reference}. {comment}", "warning", link)
            return
        notify(student_user, f"{decision.office.name} needs action",
               f"{decision.office.name} could not clear your application {req.reference}. Reason: {comment}",
               "danger", link)
        if missing_docs:
            notify(student_user, "Missing documents",
                   "Please upload: " + ", ".join(missing_docs) + f" for application {req.reference}.",
                   "warning", link, email=False)
        return

    notify(student_user, f"Cleared by {decision.office.name}",
           f"{decision.office.name} approved your clearance ({req.reference})."
           + (f" Note: {comment}" if comment else ""), "success", link)
    _activate_next_stage(req)
    _refresh_status(req)


def _refresh_status(req):
    mandatory = req.mandatory_decisions
    if mandatory and all(d.status == "approved" for d in mandatory):
        req.status = "completed"
        req.completed_at = datetime.now()
        cert = issue_certificate(req)
        notify(req.student.user, "Clearance complete 🎓",
               f"All offices have cleared your {req.category.name} application. "
               f"Your certificate {cert.number} is ready to download.", "success",
               url_for("student.certificate", ref=req.reference))
        audit("request.completed", "request", req.reference, cert.number, user=req.student.user)
    elif any(d.status == "rejected" for d in req.decisions):
        req.status = "action_required"
    else:
        req.status = "in_progress"


def resubmit(decision, user, response):
    req = decision.request
    if req.student.user_id != user.id:
        raise WorkflowError("Not your application.")
    if decision.status != "rejected":
        raise WorkflowError("Only rejected offices can be resubmitted.")
    response = (response or "").strip()
    if len(response) < 5:
        raise WorkflowError("Explain what you corrected so the officer can re-check it.")
    decision.status = "pending"
    decision.reupload_requested = False
    decision.student_response = response
    decision.activated_at = datetime.now()
    db.session.add(DecisionLog(decision=decision, actor_id=user.id, action="resubmitted", comment=response))
    audit("request.resubmit", "request", req.reference, f"{decision.office.name}: {response[:300]}", user=user)
    for officer in officers_for(decision):
        notify(officer, "Clearance resubmitted",
               f"{user.full_name} responded to your rejection on {req.reference}.", "info",
               url_for("officer.review", decision_id=decision.id), email=False)
    _refresh_status(req)


# =========================================================== certificates
def issue_certificate(req):
    if req.certificate:
        return req.certificate
    while True:
        number = f"{datetime.now():%Y}-{req.category.code}-{_code(6)}"
        if not Certificate.query.filter_by(number=number).first():
            break
    cert = Certificate(request=req, number=number, verification_code=_code(8),
                       issued_at=datetime.now().replace(microsecond=0))
    cert.digest = certificate_digest(cert)
    db.session.add(cert)
    return cert


def certificate_digest(cert):
    """HMAC-SHA256 seal over the certificate's facts; it can't be forged without the server key."""
    s = cert.request.student
    payload = "|".join([cert.number, s.matric_no, s.user.full_name, cert.request.category.code,
                        cert.issued_at.isoformat(timespec="seconds")])
    return hmac.new(current_app.config["SECRET_KEY"].encode(), payload.encode(), hashlib.sha256).hexdigest()


def qr_svg(data):
    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=1)
    buf = io.BytesIO()
    img.save(buf)
    svg = buf.getvalue().decode()
    return svg[svg.find("<svg"):]


def verify_url(cert):
    return url_for("public.verify", h=cert.digest, _external=True)
