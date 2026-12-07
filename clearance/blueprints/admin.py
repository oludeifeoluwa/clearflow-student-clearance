"""Administrator area: users, structure, offices, workflows, monitoring, reports, settings."""
import csv
import io
import os
import re
from datetime import datetime, timedelta

from flask import (Blueprint, Response, abort, current_app, flash, g, redirect,
                   render_template, request, send_from_directory, url_for)
from sqlalchemy import func, or_

from ..extensions import db
from ..models import (Announcement, AuditLog, Certificate, ClearanceCategory,
                      ClearanceDecision, ClearanceRequest, Department, DocumentRequirement,
                      Faculty, InstitutionalRecord, Office, Setting, Student, User, WorkflowStep)
from ..security import audit, password_problems, roles_required
from ..services import certificate_digest, mark_email_confirmed, seal_intact, staffing_gaps

bp = Blueprint("admin", __name__, url_prefix="/admin")

CODE_RE = re.compile(r"^[A-Z0-9-]{2,20}$")


@bp.before_request
@roles_required("admin")
def _guard():
    return None


def _clean(name, n=150):
    return " ".join((request.form.get(name) or "").split())[:n]


def _date(name):
    v = request.form.get(name)
    try:
        return datetime.strptime(v, "%Y-%m-%d").date() if v else None
    except ValueError:
        return None


def _valid_session(label):
    """An academic session such as 2025/2026: two years in a row."""
    m = re.fullmatch(r"([0-9]{4})/([0-9]{4})", label)
    return bool(m) and int(m[2]) == int(m[1]) + 1


SESSION_HELP = "Enter the academic session as two years in a row, such as 2025/2026."


def _csv_safe(value):
    """Stop Excel and Sheets from running user-supplied text as a formula."""
    if isinstance(value, str) and value.lstrip(" ").startswith(("=", "+", "-", "@", "\t", "\r", "\n")):
        return "'" + value
    return value


# ===================================================================== dashboard
@bp.route("/")
def dashboard():
    rq = ClearanceRequest.query
    stats = {
        "students": Student.query.count(),
        "officers": User.query.filter_by(role="officer", is_active=True).count(),
        "submitted": rq.filter(ClearanceRequest.status != "draft").count(),
        "in_progress": rq.filter_by(status="in_progress").count(),
        "action_required": rq.filter_by(status="action_required").count(),
        "completed": rq.filter_by(status="completed").count(),
        "drafts": rq.filter_by(status="draft").count(),
    }
    offices = []
    for o in Office.query.order_by(Office.id).all():
        ds = ClearanceDecision.query.filter_by(office_id=o.id)
        done = ds.filter(ClearanceDecision.decided_at.isnot(None), ClearanceDecision.activated_at.isnot(None)).all()
        avg = (sum((d.decided_at - d.activated_at).total_seconds() for d in done) / len(done) / 3600) if done else None
        offices.append({
            "office": o,
            "pending": ds.filter_by(status="pending").count(),
            "approved": ds.filter_by(status="approved").count(),
            "rejected": ds.filter_by(status="rejected").count(),
            "avg_hours": avg,
            "officers": sum(1 for u in o.officers if u.is_active),
            "officer_list": [u for u in o.officers if u.is_active],
            "requirements": DocumentRequirement.query.filter_by(office_id=o.id).all(),
            "mandatory": WorkflowStep.query.filter_by(office_id=o.id, is_mandatory=True).count() > 0,
            "in_workflow": WorkflowStep.query.filter_by(office_id=o.id).count() > 0,
        })
    max_pending = max([o["pending"] for o in offices] + [1])
    recent = AuditLog.query.order_by(AuditLog.created_at.desc()).limit(10).all()
    trail = (AuditLog.query.filter(or_(AuditLog.action.like("decision.%"), AuditLog.action.like("request.%"),
                                       AuditLog.action.like("certificate.%"), AuditLog.action.like("user.%")))
             .filter(AuditLog.action != "certificate.verify")
             .order_by(AuditLog.created_at.desc()).limit(8).all())
    cats = ClearanceCategory.query.filter_by(is_active=True).order_by(ClearanceCategory.period_start).all()
    window = next((c for c in cats if c.period_open), cats[0] if cats else None)
    # 14-day submissions trend
    start = datetime.now().date() - timedelta(days=13)
    rows = (db.session.query(func.date(ClearanceRequest.submitted_at), func.count())
            .filter(ClearanceRequest.submitted_at >= start).group_by(func.date(ClearanceRequest.submitted_at)).all())
    by_day = {str(d): c for d, c in rows}
    trend = [(start + timedelta(days=i), by_day.get(str(start + timedelta(days=i)), 0)) for i in range(14)]
    return render_template("admin/dashboard.html", stats=stats, offices=offices, max_pending=max_pending,
                           recent=recent, trail=trail, gaps=staffing_gaps(), window=window, categories=cats,
                           trend=trend, trend_max=max([c for _, c in trend] + [1]))


@bp.route("/rules", methods=["POST"])
def rules():
    session_label = _clean("current_session", 20)
    if session_label and not _valid_session(session_label):
        flash(SESSION_HELP, "danger")
        return redirect(url_for("admin.dashboard"))
    if session_label:
        Setting.set("current_session", session_label)
    sla = request.form.get("sla_hours", type=int)
    if sla and 1 <= sla <= 720:
        Setting.set("sla_hours", str(sla))
    audit("settings.rules", "settings", "", f"session={Setting.get('current_session')} sla={Setting.get('sla_hours')}h")
    db.session.commit()
    flash("Session rules updated.", "success")
    return redirect(url_for("admin.dashboard"))


# ===================================================================== users
@bp.route("/users")
def users():
    role = request.args.get("role", "")
    q = request.args.get("q", "").strip()
    state = request.args.get("state", "")
    query = User.query.outerjoin(Student)
    if role in User.ROLES:
        query = query.filter(User.role == role)
    if state == "inactive":
        query = query.filter(User.is_active.is_(False))
    elif state == "active":
        query = query.filter(User.is_active.is_(True))
    if q:
        like = f"%{q}%"
        query = query.filter(or_(User.full_name.ilike(like), User.email.ilike(like), Student.matric_no.ilike(like)))
    page = (query.order_by(User.role, User.full_name)).paginate(per_page=25, error_out=False)
    counts = dict(db.session.query(User.role, func.count()).group_by(User.role).all())
    return render_template("admin/users.html", page=page, role=role, q=q, state=state, counts=counts)


def _user_form(user):
    """Apply the shared create/edit form. Returns an error dict."""
    errors = {}
    f = request.form
    email = f.get("email", "").strip().lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[a-zA-Z]{2,}$", email):
        errors["email"] = "Enter a valid email."
    elif User.query.filter(func.lower(User.email) == email, User.id != (user.id or 0)).first():
        errors["email"] = "Email already in use."
    name = _clean("full_name")
    if len(name) < 3:
        errors["full_name"] = "Enter a full name."
    role = f.get("role", user.role or "student")
    if role not in User.ROLES:
        errors["role"] = "Choose a role."
    if user.id == g.user.id and role != "admin":
        errors["role"] = "You can't remove your own administrator role."
    pw = f.get("password", "")
    if not user.id or pw:
        probs = password_problems(pw)
        if probs:
            errors["password"] = "Password needs " + ", ".join(probs) + "."

    matric = f.get("matric_no", "").strip().upper()
    if role == "student":
        if not re.fullmatch(r"\d{11}", matric):
            errors["matric_no"] = "Matric numbers are 11 digits, e.g. 23010306033."
        elif Student.query.filter(Student.matric_no == matric,
                                  Student.user_id != (user.id or 0)).first():
            errors["matric_no"] = "Matric number already in use."
        if not db.session.get(Department, f.get("department_id", type=int) or 0):
            errors["department_id"] = "Choose a department."
    office = None
    if role == "officer":
        office = db.session.get(Office, f.get("office_id", type=int) or 0)
        if office is None:
            errors["office_id"] = "Assign the officer to an office."
    if errors:
        return errors

    user.email, user.full_name, user.role = email, name, role
    user.phone = f.get("phone", "").strip()[:30]
    user.position = _clean("position", 100)
    if pw:
        user.set_password(pw)
    user.office_id = office.id if office else None
    user.scope_department_id = (f.get("scope_department_id", type=int) or None) if office and office.scope == "department" else None
    user.scope_faculty_id = (f.get("scope_faculty_id", type=int) or None) if office and office.scope == "faculty" else None
    if role == "student":
        s = user.student or Student(user=user)
        s.matric_no = matric
        s.department_id = f.get("department_id", type=int)
        s.programme = _clean("programme") or "Undeclared"
        s.level = f.get("level", "100")
        db.session.add(s)
    return {}


def _user_ctx():
    return {"offices": Office.query.order_by(Office.name).all(),
            "departments": Department.query.order_by(Department.name).all(),
            "faculties": Faculty.query.order_by(Faculty.name).all()}


@bp.route("/users/new", methods=["GET", "POST"])
def user_new():
    user = User(role=request.args.get("role", "student"))
    errors = {}
    if request.method == "POST":
        with db.session.no_autoflush:
            errors = _user_form(user)
        if not errors:
            db.session.add(user)
            db.session.flush()
            audit("user.create", "user", user.id, f"{user.role}: {user.email}")
            db.session.commit()
            flash(f"Account created for {user.full_name}.", "success")
            return redirect(url_for("admin.users", role=user.role))
        db.session.rollback()
        user = User(role=request.form.get("role", "student"))
    return render_template("admin/user_form.html", user=user, errors=errors, form=request.form, **_user_ctx())


@bp.route("/users/<int:uid>", methods=["GET", "POST"])
def user_edit(uid):
    user = db.get_or_404(User, uid)
    errors = {}
    if request.method == "POST":
        with db.session.no_autoflush:
            errors = _user_form(user)
        if not errors:
            audit("user.update", "user", user.id, f"{user.role}: {user.email}")
            db.session.commit()
            flash("Account updated.", "success")
            if user.student and any(r.certificate and not seal_intact(r.certificate) for r in user.student.requests):
                flash("This student's certificate no longer matches their record. "
                      "Open their application and re-seal it.", "warning")
            return redirect(url_for("admin.user_edit", uid=user.id))
        db.session.rollback()
        user = db.session.get(User, uid)
    return render_template("admin/user_form.html", user=user, errors=errors, form=request.form, **_user_ctx())


@bp.route("/users/<int:uid>/toggle", methods=["POST"])
def user_toggle(uid):
    user = db.get_or_404(User, uid)
    if user.id == g.user.id:
        flash("You can't deactivate your own account.", "warning")
    else:
        user.is_active = not user.is_active
        user.locked_until = None
        audit("user.activate" if user.is_active else "user.deactivate", "user", user.id, user.email)
        db.session.commit()
        flash(f"{user.full_name} {'reactivated' if user.is_active else 'deactivated'}.", "info")
    return redirect(request.referrer or url_for("admin.users"))


@bp.route("/users/<int:uid>/confirm-email", methods=["POST"])
def user_confirm_email(uid):
    user = db.get_or_404(User, uid)
    if user.email_pending:
        mark_email_confirmed(user)
        audit("user.confirm_email", "user", user.id, user.email)
        db.session.commit()
        flash(f"Email confirmed for {user.full_name}.", "success")
    return redirect(url_for("admin.user_edit", uid=uid))


# ===================================================================== registry
@bp.route("/registry", methods=["GET", "POST"])
def registry():
    if request.method == "POST":
        f = request.form
        matric = f.get("matric_no", "").strip().upper()
        dept = db.session.get(Department, f.get("department_id", type=int) or 0)
        if not re.fullmatch(r"\d{11}", matric) or not dept or not _clean("full_name") or "@" not in f.get("email", ""):
            flash("Enter an 11-digit matric number, name, email and department.", "danger")
        elif InstitutionalRecord.query.filter_by(matric_no=matric).first():
            flash("That matric number is already in the registry.", "danger")
        else:
            db.session.add(InstitutionalRecord(
                matric_no=matric, full_name=_clean("full_name"), email=f.get("email").strip().lower(),
                department=dept, programme=_clean("programme") or dept.name, level=f.get("level", "100"),
                entry_year=f.get("entry_year", type=int)))
            audit("registry.add", "record", matric)
            db.session.commit()
            flash(f"{matric} added to the registry.", "success")
        return redirect(url_for("admin.registry"))
    q = request.args.get("q", "").strip()
    query = InstitutionalRecord.query
    if q:
        query = query.filter(or_(InstitutionalRecord.matric_no.ilike(f"%{q}%"),
                                 InstitutionalRecord.full_name.ilike(f"%{q}%")))
    records = query.order_by(InstitutionalRecord.matric_no).limit(300).all()
    registered = {s.matric_no for s in Student.query.with_entities(Student.matric_no)}
    return render_template("admin/registry.html", records=records, registered=registered, q=q,
                           departments=Department.query.order_by(Department.name).all())


# ===================================================================== faculties & departments
@bp.route("/structure", methods=["GET", "POST"])
def structure():
    if request.method == "POST":
        kind = request.form.get("kind")
        name, code = _clean("name"), _clean("code", 20).upper()
        if not name or not CODE_RE.match(code):
            flash("Enter a name and a short code (letters, numbers, dashes).", "danger")
        elif kind == "faculty":
            if Faculty.query.filter(or_(Faculty.name == name, Faculty.code == code)).first():
                flash("A faculty with that name or code exists.", "danger")
            else:
                db.session.add(Faculty(name=name, code=code))
                audit("faculty.create", "faculty", code, name)
                db.session.commit()
                flash(f"Faculty {name} created.", "success")
        elif kind == "department":
            fac = db.session.get(Faculty, request.form.get("faculty_id", type=int) or 0)
            if fac is None:
                flash("Choose a faculty.", "danger")
            elif Department.query.filter_by(code=code).first():
                flash("Department code already in use.", "danger")
            else:
                db.session.add(Department(name=name, code=code, faculty=fac))
                audit("department.create", "department", code, name)
                db.session.commit()
                flash(f"Department {name} created.", "success")
        return redirect(url_for("admin.structure"))
    faculties = Faculty.query.order_by(Faculty.name).all()
    counts = dict(db.session.query(Student.department_id, func.count()).group_by(Student.department_id).all())
    return render_template("admin/structure.html", faculties=faculties, counts=counts)


@bp.route("/structure/<kind>/<int:oid>", methods=["POST"])
def structure_edit(kind, oid):
    model = {"faculty": Faculty, "department": Department}.get(kind) or abort(404)
    obj = db.get_or_404(model, oid)
    if request.form.get("delete"):
        in_use = (obj.departments if kind == "faculty"
                  else Student.query.filter_by(department_id=obj.id).first()
                  or InstitutionalRecord.query.filter_by(department_id=obj.id).first())
        if in_use:
            flash(f"Can't delete {obj.name}: it still has {'departments' if kind == 'faculty' else 'students'}.", "warning")
        else:
            db.session.delete(obj)
            audit(f"{kind}.delete", kind, obj.code, obj.name)
            db.session.commit()
            flash(f"{obj.name} deleted.", "info")
    elif kind == "faculty" and Faculty.query.filter(Faculty.name == _clean("name"), Faculty.id != oid).first():
        flash("Another faculty uses that name.", "danger")
    else:
        obj.name = _clean("name") or obj.name
        audit(f"{kind}.update", kind, obj.code, obj.name)
        db.session.commit()
        flash("Saved.", "success")
    return redirect(url_for("admin.structure"))


# ===================================================================== offices
@bp.route("/offices", methods=["GET", "POST"])
def offices():
    if request.method == "POST":
        oid = request.form.get("id", type=int)
        office = db.session.get(Office, oid) if oid else Office()
        name, code = _clean("name"), _clean("code", 20).upper()
        scope = request.form.get("scope", "institution")
        clash = Office.query.filter(or_(Office.name == name, Office.code == code), Office.id != (oid or 0)).first()
        if not name or not CODE_RE.match(code) or scope not in Office.SCOPES:
            flash("Enter a name, valid code and scope.", "danger")
        elif clash:
            flash("Another office uses that name or code.", "danger")
        else:
            office.name, office.code, office.scope = name, code, scope
            office.description = (request.form.get("description") or "").strip()[:1000]
            office.is_active = request.form.get("is_active") == "on"
            db.session.add(office)
            db.session.flush()
            audit("office.update" if oid else "office.create", "office", office.code, name)
            db.session.commit()
            flash(f"Office {name} saved.", "success")
        return redirect(url_for("admin.offices"))
    items = Office.query.order_by(Office.name).all()
    edit = db.session.get(Office, request.args.get("edit", type=int) or 0)
    pending = dict(db.session.query(ClearanceDecision.office_id, func.count())
                   .filter(ClearanceDecision.status == "pending").group_by(ClearanceDecision.office_id).all())
    return render_template("admin/offices.html", items=items, edit=edit, pending=pending)


# ===================================================================== categories & workflow
@bp.route("/categories", methods=["GET", "POST"])
def categories():
    if request.method == "POST":
        name, code = _clean("name", 100), _clean("code", 20).upper()
        if not name or not CODE_RE.match(code):
            flash("Enter a name and a short code.", "danger")
        elif ClearanceCategory.query.filter(or_(ClearanceCategory.name == name, ClearanceCategory.code == code)).first():
            flash("A category with that name or code exists.", "danger")
        else:
            cat = ClearanceCategory(name=name, code=code, is_active=False)
            db.session.add(cat)
            db.session.flush()
            audit("category.create", "category", code, name)
            db.session.commit()
            flash("Category created. Add offices and documents, then activate it.", "success")
            return redirect(url_for("admin.category", cid=cat.id))
    items = ClearanceCategory.query.order_by(ClearanceCategory.name).all()
    counts = dict(db.session.query(ClearanceRequest.category_id, func.count())
                  .group_by(ClearanceRequest.category_id).all())
    return render_template("admin/categories.html", items=items, counts=counts)


@bp.route("/categories/<int:cid>", methods=["GET", "POST"])
def category(cid):
    cat = db.get_or_404(ClearanceCategory, cid)
    if request.method == "POST":
        action = request.form.get("action")
        if action == "details":
            if ClearanceCategory.query.filter(ClearanceCategory.name == _clean("name", 100), ClearanceCategory.id != cid).first():
                flash("Another category uses that name. Nothing was saved.", "danger")
                return redirect(url_for("admin.category", cid=cid))
            cat.name = _clean("name", 100) or cat.name
            cat.description = (request.form.get("description") or "").strip()[:2000]
            cat.instructions = (request.form.get("instructions") or "").strip()[:4000]
            levels = [l.strip() for l in (request.form.get("eligible_levels") or "").split(",") if l.strip().isdigit()]
            cat.eligible_levels = ",".join(levels)
            cat.period_start, cat.period_end = _date("period_start"), _date("period_end")
            if cat.period_start and cat.period_end and cat.period_end < cat.period_start:
                flash("The period must end after it starts.", "danger")
                db.session.rollback()
                return redirect(url_for("admin.category", cid=cid))
            cat.is_active = request.form.get("is_active") == "on"
            if cat.is_active and not cat.can_complete:
                cat.is_active = False
                flash("Add at least one active, mandatory clearance office before activating.", "warning")
            audit("category.update", "category", cat.code, f"period {cat.period_start}–{cat.period_end}, active={cat.is_active}")
            flash("Category settings saved.", "success")
        elif action == "add_step":
            office = db.session.get(Office, request.form.get("office_id", type=int) or 0)
            stage = max(1, min(9, request.form.get("stage", type=int) or 1))
            if office and not WorkflowStep.query.filter_by(category_id=cat.id, office_id=office.id).first():
                db.session.add(WorkflowStep(category=cat, office=office, stage=stage,
                                            is_mandatory=request.form.get("is_mandatory") == "on"))
                audit("workflow.add", "category", cat.code, f"{office.name} at stage {stage}")
                flash(f"{office.name} added to stage {stage}.", "success")
        elif action == "update_step":
            step = WorkflowStep.query.filter_by(id=request.form.get("step_id", type=int), category_id=cat.id).first_or_404()
            step.stage = max(1, min(9, request.form.get("stage", type=int) or step.stage))
            step.is_mandatory = request.form.get("is_mandatory") == "on"
            audit("workflow.update", "category", cat.code, f"{step.office.name}: stage {step.stage}, mandatory={step.is_mandatory}")
            flash("Workflow step updated. Changes apply to new submissions.", "success")
        elif action == "remove_step":
            step = WorkflowStep.query.filter_by(id=request.form.get("step_id", type=int), category_id=cat.id).first_or_404()
            audit("workflow.remove", "category", cat.code, step.office.name)
            db.session.delete(step)
            flash("Office removed from workflow.", "info")
        elif action == "add_doc":
            name = _clean("doc_name")
            if name:
                db.session.add(DocumentRequirement(
                    category=cat, name=name, description=_clean("doc_description", 300),
                    is_required=request.form.get("doc_required") == "on",
                    office_id=request.form.get("doc_office_id", type=int) or None))
                audit("requirement.add", "category", cat.code, name)
                flash(f"Document “{name}” added.", "success")
        elif action == "remove_doc":
            doc = DocumentRequirement.query.filter_by(id=request.form.get("doc_id", type=int), category_id=cat.id).first_or_404()
            from ..models import Document
            Document.query.filter_by(requirement_id=doc.id).update({"requirement_id": None})
            audit("requirement.remove", "category", cat.code, doc.name)
            db.session.delete(doc)
            flash("Document requirement removed.", "info")
        db.session.flush()
        db.session.expire(cat, ["steps"])
        if cat.is_active and not cat.can_complete:
            cat.is_active = False
            audit("category.close", "category", cat.code, "no mandatory office left")
            flash(f"{cat.name} was closed because it has no mandatory office left. Add one, then activate it again.", "warning")
        db.session.commit()
        return redirect(url_for("admin.category", cid=cid))
    stages = {}
    for s in cat.steps:
        stages.setdefault(s.stage, []).append(s)
    used = {s.office_id for s in cat.steps}
    return render_template("admin/category.html", cat=cat, stages=stages,
                           available=[o for o in Office.query.filter_by(is_active=True).order_by(Office.name) if o.id not in used],
                           offices=Office.query.order_by(Office.name).all())


# ===================================================================== applications
def _filtered_requests():
    a = request.args
    q = (ClearanceRequest.query.join(Student).join(User, Student.user_id == User.id)
         .join(Department, Student.department_id == Department.id))
    if a.get("status"):
        q = q.filter(ClearanceRequest.status == a["status"])
    else:
        q = q.filter(ClearanceRequest.status != "draft")
    if a.get("category", type=int):
        q = q.filter(ClearanceRequest.category_id == a.get("category", type=int))
    if a.get("faculty", type=int):
        q = q.filter(Department.faculty_id == a.get("faculty", type=int))
    if a.get("department", type=int):
        q = q.filter(Student.department_id == a.get("department", type=int))
    for key, op in (("from", ">="), ("to", "<=")):
        try:
            d = datetime.strptime(a.get(key, ""), "%Y-%m-%d")
            q = q.filter(ClearanceRequest.submitted_at >= d if op == ">=" else
                         ClearanceRequest.submitted_at < d + timedelta(days=1))
        except ValueError:
            pass
    if a.get("q"):
        like = f"%{a['q'].strip()}%"
        q = q.filter(or_(User.full_name.ilike(like), Student.matric_no.ilike(like), ClearanceRequest.reference.ilike(like)))
    return q


def _filter_ctx():
    return {"categories": ClearanceCategory.query.order_by(ClearanceCategory.name).all(),
            "faculties": Faculty.query.order_by(Faculty.name).all(),
            "departments": Department.query.order_by(Department.name).all(),
            "args": request.args}


@bp.route("/applications")
def applications():
    page = _filtered_requests().order_by(ClearanceRequest.submitted_at.desc()).paginate(
        per_page=25, error_out=False)
    return render_template("admin/applications.html", page=page, **_filter_ctx())


@bp.route("/applications/<int:rid>", methods=["GET", "POST"])
def application(rid):
    req = db.get_or_404(ClearanceRequest, rid)
    if request.method == "POST" and req.certificate:
        cert = req.certificate
        if request.form.get("action") == "revoke":
            reason = _clean("reason", 300)
            if len(reason) < 5:
                flash("Give a reason for revoking the certificate.", "danger")
            else:
                cert.is_revoked, cert.revoked_reason = True, reason
                audit("certificate.revoke", "certificate", cert.number, reason)
                flash("Certificate revoked. Verification will now report it as revoked.", "warning")
        elif request.form.get("action") == "reinstate":
            cert.is_revoked, cert.revoked_reason = False, ""
            audit("certificate.reinstate", "certificate", cert.number)
            flash("Certificate reinstated.", "success")
        elif request.form.get("action") == "reseal" and not seal_intact(cert):
            old = cert.digest or ""
            cert.digest = certificate_digest(cert)
            audit("certificate.reseal", "certificate", cert.number,
                  f"{req.student.user.full_name} ({req.student.matric_no}); previous seal {old[:12]}")
            flash("Certificate re-sealed. Copies printed earlier have an old QR code and must be reprinted.", "success")
        db.session.commit()
        return redirect(url_for("admin.application", rid=rid))
    stages = {}
    for d in req.decisions:
        stages.setdefault(d.stage, []).append(d)
    logs = AuditLog.query.filter_by(entity="request", entity_id=req.reference or str(req.id)) \
        .order_by(AuditLog.created_at.desc()).all()
    return render_template("admin/application.html", req=req, stages=stages, logs=logs,
                           seal_ok=seal_intact(req.certificate) if req.certificate else True)


# ===================================================================== reports
@bp.route("/reports")
def reports():
    q = _filtered_requests()
    rows = q.all()
    summary = {s: sum(1 for r in rows if r.status == s) for s in ("in_progress", "action_required", "completed", "cancelled")}
    by_cat, by_dept = {}, {}
    for r in rows:
        for bucket, key in ((by_cat, r.category.name), (by_dept, r.student.department.name)):
            b = bucket.setdefault(key, {"total": 0, "completed": 0, "action_required": 0, "in_progress": 0})
            b["total"] += 1
            if r.status in b:
                b[r.status] += 1
    durations = [(r.completed_at - r.submitted_at).total_seconds() / 86400 for r in rows if r.completed_at and r.submitted_at]
    ids = [r.id for r in rows] or [-1]
    office_rows = (db.session.query(Office.name, ClearanceDecision.status, func.count())
                   .join(Office).filter(ClearanceDecision.request_id.in_(ids))
                   .group_by(Office.name, ClearanceDecision.status).all())
    by_office = {}
    for name, status, n in office_rows:
        by_office.setdefault(name, {"approved": 0, "rejected": 0, "pending": 0, "waiting": 0})[status] = n
    return render_template("admin/reports.html", total=len(rows), summary=summary, by_cat=by_cat, by_dept=by_dept,
                           by_office=by_office, avg_days=(sum(durations) / len(durations)) if durations else None,
                           **_filter_ctx())


@bp.route("/reports/export.csv")
def export_csv():
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Reference", "Matric No", "Student", "Faculty", "Department", "Programme", "Level", "Category",
                "Status", "Progress %", "Submitted", "Completed", "Certificate", "Rejections"])
    for r in _filtered_requests().order_by(ClearanceRequest.submitted_at.desc()):
        s = r.student
        w.writerow(_csv_safe(v) for v in [
                    r.reference, s.matric_no, s.user.full_name, s.faculty.name, s.department.name, s.programme,
                    s.level, r.category.name, r.status, r.progress,
                    r.submitted_at and r.submitted_at.strftime("%Y-%m-%d %H:%M"),
                    r.completed_at and r.completed_at.strftime("%Y-%m-%d %H:%M"),
                    r.certificate.number if r.certificate else "",
                    "; ".join(f"{d.office.name}: {d.comment}" for d in r.decisions if d.status == "rejected")])
    audit("report.export", "report", "", request.query_string.decode()[:300])
    db.session.commit()
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=clearance-report-{datetime.now():%Y%m%d}.csv"})


# ===================================================================== announcements
@bp.route("/announcements", methods=["GET", "POST"])
def announcements():
    if request.method == "POST":
        if request.form.get("toggle"):
            a = db.get_or_404(Announcement, request.form.get("toggle", type=int))
            a.is_active = not a.is_active
            audit("announcement.toggle", "announcement", a.id, str(a.is_active))
        else:
            title, body = _clean("title", 200), (request.form.get("body") or "").strip()[:4000]
            audience = request.form.get("audience", "all")
            if not title or not body or audience not in ("all", "student", "officer"):
                flash("Enter a title, message and audience.", "danger")
                return redirect(url_for("admin.announcements"))
            a = Announcement(title=title, body=body, audience=audience, author=g.user)
            db.session.add(a)
            db.session.flush()
            audit("announcement.create", "announcement", a.id, title)
            flash("Announcement published.", "success")
        db.session.commit()
        return redirect(url_for("admin.announcements"))
    items = Announcement.query.order_by(Announcement.created_at.desc()).all()
    return render_template("admin/announcements.html", items=items)


# ===================================================================== audit
@bp.route("/audit")
def audit_log():
    q = AuditLog.query
    action = request.args.get("action", "").strip()
    if action:
        q = q.filter(AuditLog.action.ilike(f"{action}%"))
    page = (q.order_by(AuditLog.created_at.desc())).paginate(per_page=40, error_out=False)
    prefixes = sorted({a.split(".")[0] for (a,) in db.session.query(AuditLog.action).distinct()})
    return render_template("admin/audit.html", page=page, action=action, prefixes=prefixes)


# ===================================================================== settings & backups
@bp.route("/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        session_label = _clean("current_session", 200)
        if session_label and not _valid_session(session_label):
            flash(SESSION_HELP + " Nothing was saved.", "danger")
            return redirect(url_for("admin.settings"))
        for key in ("institution_name", "institution_motto", "registrar_name", "current_session",
                    "product_name", "support_email"):
            Setting.set(key, _clean(key, 200) or Setting.get(key))
        for key in ("allow_registration", "require_registry_match", "email_notifications"):
            Setting.set(key, "1" if request.form.get(key) == "on" else "0")
        sla = request.form.get("sla_hours", type=int)
        if sla and 1 <= sla <= 720:
            Setting.set("sla_hours", str(sla))
        audit("settings.update", "settings")
        db.session.commit()
        flash("Settings saved.", "success")
        return redirect(url_for("admin.settings"))
    folder = current_app.config["BACKUP_FOLDER"]
    backups = sorted([f for f in os.listdir(folder) if f.endswith(".db")], reverse=True) if os.path.isdir(folder) else []
    backups = [(f, os.path.getsize(os.path.join(folder, f))) for f in backups]
    values = {k: Setting.get(k) for k in Setting.DEFAULTS}
    return render_template("admin/settings.html", values=values, backups=backups,
                           mail_configured=bool(current_app.config.get("MAIL_SERVER")),
                           db_url=current_app.config["SQLALCHEMY_DATABASE_URI"].split("://")[0],
                           certs=Certificate.query.count())


@bp.route("/backups", methods=["POST"])
def backup_create():
    from .. import make_backup
    try:
        path = make_backup(current_app)
        audit("backup.create", "backup", os.path.basename(path))
        db.session.commit()
        flash(f"Backup {os.path.basename(path)} created (database + uploaded documents).", "success")
    except Exception as e:  # noqa: BLE001
        flash(str(e), "danger")
    return redirect(url_for("admin.settings"))


@bp.route("/backups/<name>")
def backup_download(name):
    if not re.match(r"^clearance-\d{8}-\d{6}(-uploads\.zip|\.db)$", name):
        abort(404)
    audit("backup.download", "backup", name)
    db.session.commit()
    return send_from_directory(current_app.config["BACKUP_FOLDER"], name, as_attachment=True)


@bp.route("/backups/<name>/restore", methods=["POST"])
def backup_restore(name):
    if not re.match(r"^clearance-\d{8}-\d{6}\.db$", name):
        abort(404)
    if request.form.get("confirm") != "RESTORE":
        flash("Type RESTORE to confirm. Restoring replaces all current data.", "warning")
        return redirect(url_for("admin.settings"))
    from .. import make_backup, restore_backup
    safety = make_backup(current_app)  # always keep a copy of the current state
    actor = g.user.email
    restore_backup(current_app, name)
    db.session.add(AuditLog(action="backup.restore", entity="backup", entity_id=name,
                            details=f"by {actor}; pre-restore copy {os.path.basename(safety)}"))
    db.session.commit()
    flash(f"Restored {name}. A safety copy of the previous state was saved first.", "success")
    return redirect(url_for("auth.login"))
