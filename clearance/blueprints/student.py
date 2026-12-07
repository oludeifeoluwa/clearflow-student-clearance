"""Student area: dashboard, profile, application wizard, tracking, certificate."""
import re

from flask import (Blueprint, abort, flash, g, redirect, render_template, request,
                   url_for)
from sqlalchemy import or_

from ..extensions import db
from ..models import (Announcement, ClearanceCategory, ClearanceDecision,
                      ClearanceRequest, DocumentRequirement, Notification, Setting)
from ..security import audit, roles_required, safe_path
from ..services import (WorkflowError, can_delete_document, can_start, delete_document,
                        missing_requirements, qr_svg, resubmit, save_upload, seal_intact, submit, verify_url)

bp = Blueprint("student", __name__, url_prefix="/student")


def _student():
    if g.user.student is None:
        abort(403)
    return g.user.student


def _own_request(ref, draft_only=False):
    draft_id = int(ref) if re.fullmatch(r"[0-9]{1,9}", ref) else -1
    req = ClearanceRequest.query.filter(
        or_(ClearanceRequest.reference == ref, ClearanceRequest.id == draft_id)
    ).first_or_404()
    if req.student_id != _student().id:
        abort(404)
    if draft_only and req.status != "draft":
        flash("This application has been submitted and can no longer be edited.", "info")
        abort(redirect(url_for("student.application", ref=req.reference)))
    return req


def _key(req):
    return req.reference or str(req.id)


@bp.route("/")
@roles_required("student")
def dashboard():
    s = _student()
    active = next((r for r in s.requests if r.status in ("in_progress", "action_required", "draft")), None)
    latest = active or (s.requests[0] if s.requests else None)
    categories = ClearanceCategory.query.filter_by(is_active=True).order_by(ClearanceCategory.name).all()
    available = [(c, *can_start(s, c)) for c in categories]
    announcements = (Announcement.query.filter(Announcement.is_active.is_(True),
                                               Announcement.audience.in_(["all", "student"]))
                     .order_by(Announcement.created_at.desc()).limit(3).all())
    notes = (Notification.query.filter_by(user_id=g.user.id)
             .order_by(Notification.created_at.desc()).limit(5).all())
    missing = missing_requirements(latest) if latest and latest.status == "draft" else []
    return render_template("student/dashboard.html", s=s, latest=latest, available=available,
                           announcements=announcements, notes=notes, missing=missing)


@bp.route("/profile", methods=["GET", "POST"])
@roles_required("student")
def profile():
    s = _student()
    if request.method == "POST":
        u = g.user
        phone = request.form.get("phone", "").strip()[:30]
        if phone and not all(c.isdigit() or c in "+- ()" for c in phone):
            flash("Phone number can only contain digits, spaces, +, - and brackets.", "danger")
            return redirect(url_for("student.profile"))
        u.phone = phone
        s.address = request.form.get("address", "").strip()[:300]
        s.next_of_kin = request.form.get("next_of_kin", "").strip()[:150]
        s.next_of_kin_phone = request.form.get("next_of_kin_phone", "").strip()[:30]
        audit("profile.update", "user", u.id)
        db.session.commit()
        flash("Profile updated.", "success")
        return redirect(url_for("student.profile"))
    return render_template("student/profile.html", s=s)


@bp.route("/applications")
@roles_required("student")
def applications():
    return render_template("student/applications.html", s=_student())


@bp.route("/apply/<code>", methods=["POST"])
@roles_required("student")
def start(code):
    s = _student()
    cat = ClearanceCategory.query.filter_by(code=code).first_or_404()
    ok, why = can_start(s, cat)
    if not ok:
        flash(why, "warning")
        return redirect(url_for("student.dashboard"))
    req = ClearanceRequest(student=s, category=cat, status="draft", phone=g.user.phone,
                           forwarding_address=s.address, session_label=Setting.get("current_session"))
    db.session.add(req)
    db.session.flush()
    audit("request.start", "request", req.id, cat.name)
    db.session.commit()
    return redirect(url_for("student.form", ref=_key(req)))


@bp.route("/applications/<ref>/form", methods=["GET", "POST"])
@roles_required("student")
def form(ref):
    req = _own_request(ref, draft_only=True)
    errors = {}
    if request.method == "POST":
        f = request.form
        req.phone = f.get("phone", "").strip()[:30]
        req.forwarding_address = f.get("forwarding_address", "").strip()[:300]
        req.destination = f.get("destination", "").strip()[:200]
        req.reason = f.get("reason", "").strip()[:2000]
        if len(req.phone) < 7:
            errors["phone"] = "Enter a phone number we can reach you on."
        if len(req.forwarding_address) < 5:
            errors["forwarding_address"] = "Enter a forwarding address."
        if req.category.code != "GRD" and len(req.reason) < 10:
            errors["reason"] = "Briefly explain the reason for this clearance."
        if errors:
            db.session.rollback()
            return render_template("student/form.html", req=req, step=1, errors=errors, form=f), 422
        db.session.commit()
        return redirect(url_for("student.documents", ref=_key(req)))
    return render_template("student/form.html", req=req, step=1, errors=errors, form=None)


@bp.route("/applications/<ref>/documents", methods=["GET", "POST"])
@roles_required("student")
def documents(ref):
    req = _own_request(ref)
    if req.status in ("completed", "cancelled"):
        return redirect(url_for("student.application", ref=_key(req)))
    if request.method == "POST":
        req_id = request.form.get("requirement_id", type=int)
        requirement = db.session.get(DocumentRequirement, req_id) if req_id else None
        if requirement and requirement.category_id != req.category_id:
            abort(400)
        doc_type = requirement.name if requirement else (request.form.get("doc_type") or "Other document").strip()
        try:
            save_upload(req, g.user, request.files.get("file"), doc_type, requirement)
            db.session.commit()
            flash(f"Uploaded {doc_type}.", "success")
        except WorkflowError as e:
            db.session.rollback()
            flash(str(e), "danger")
        return redirect(safe_path(request.form.get("back")) or url_for("student.documents", ref=_key(req)))
    return render_template("student/documents.html", req=req, step=2, missing=missing_requirements(req),
                           can_delete=can_delete_document)


@bp.route("/applications/<ref>/documents/<int:doc_id>/delete", methods=["POST"])
@roles_required("student")
def delete_doc(ref, doc_id):
    req = _own_request(ref)
    doc = next((d for d in req.documents if d.id == doc_id), None)
    if doc is None:
        abort(404)
    if not can_delete_document(doc):
        flash("This document is part of your submitted application, so it can't be removed. "
              "Upload a corrected copy instead.", "warning")
    else:
        delete_document(doc)
        db.session.commit()
        flash("Document removed.", "info")
    return redirect(safe_path(request.form.get("back")) or url_for("student.documents", ref=_key(req)))


@bp.route("/applications/<ref>/review", methods=["GET", "POST"])
@roles_required("student")
def review(ref):
    req = _own_request(ref, draft_only=True)
    if request.method == "POST":
        req.declaration = request.form.get("declaration") == "on"
        try:
            submit(req, g.user)
            db.session.commit()
            return redirect(url_for("student.submitted", ref=req.reference))
        except WorkflowError as e:
            db.session.rollback()
            flash(str(e), "danger")
    return render_template("student/review.html", req=req, step=3, missing=missing_requirements(req))


@bp.route("/applications/<ref>/cancel", methods=["POST"])
@roles_required("student")
def cancel(ref):
    req = _own_request(ref, draft_only=True)
    for d in list(req.documents):
        delete_document(d)
    audit("request.discard", "request", req.id)
    db.session.delete(req)
    db.session.commit()
    flash("Draft application discarded.", "info")
    return redirect(url_for("student.dashboard"))


@bp.route("/applications/<ref>/submitted")
@roles_required("student")
def submitted(ref):
    return render_template("student/submitted.html", req=_own_request(ref))


@bp.route("/applications/<ref>")
@roles_required("student")
def application(ref):
    req = _own_request(ref)
    if req.status == "draft":
        return redirect(url_for("student.form", ref=_key(req)))
    stages = {}
    for d in req.decisions:
        stages.setdefault(d.stage, []).append(d)
    return render_template("student/application.html", req=req, stages=stages)


@bp.route("/applications/<ref>/resubmit/<int:decision_id>", methods=["POST"])
@roles_required("student")
def resubmit_decision(ref, decision_id):
    req = _own_request(ref)
    decision = ClearanceDecision.query.filter_by(id=decision_id, request_id=req.id).first_or_404()
    try:
        resubmit(decision, g.user, request.form.get("response"))
        db.session.commit()
        flash(f"Sent back to {decision.office.name} for another look.", "success")
    except WorkflowError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("student.application", ref=req.reference))


@bp.route("/applications/<ref>/certificate")
@roles_required("student")
def certificate(ref):
    req = _own_request(ref)
    if req.status != "completed" or not req.certificate:
        flash("Your certificate will be available once every mandatory office has cleared you.", "info")
        return redirect(url_for("student.application", ref=_key(req)))
    cert = req.certificate
    url = verify_url(cert)
    return render_template("shared/certificate.html", req=req, cert=cert, qr=qr_svg(url), verify_link=url,
                           seal_ok=seal_intact(cert), registrar=Setting.get("registrar_name"))
