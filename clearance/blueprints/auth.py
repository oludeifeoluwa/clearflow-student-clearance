"""Registration, login, logout and password reset."""
import re
import time

from flask import (Blueprint, current_app, flash, g, redirect, render_template,
                   request, session, url_for)
from sqlalchemy import func

from ..extensions import db
from ..models import Department, Faculty, InstitutionalRecord, Setting, Student, User
from ..security import (audit, email_token_matches, home_for, is_locked, login_required,
                        login_user, logout_user, password_problems, register_failed_login,
                        safe_path, verify_reset_token)
from ..services import (email_check_available, email_configured, mark_email_confirmed,
                        password_reset_link, require_email_check, send_confirmation, send_email)

bp = Blueprint("auth", __name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-zA-Z]{2,}$")
MATRIC_RE = re.compile(r"^\d{11}$")


def _find_user(identifier):
    identifier = identifier.strip()
    if "@" in identifier:
        return User.query.filter(func.lower(User.email) == identifier.lower()).first()
    student = Student.query.filter(func.upper(Student.matric_no) == identifier.upper()).first()
    return student.user if student else None


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(home_for(g.user))
    if request.method == "POST":
        identifier = request.form.get("identifier", "")
        password = request.form.get("password", "")
        user = _find_user(identifier) if identifier else None
        error = "That matric number/email and password don't match our records."
        if user and is_locked(user):
            error = "Too many failed attempts. Your account is locked for 15 minutes."
        elif user and not user.is_active:
            error = "This account has been deactivated. Contact the Academic Registry."
        elif user and user.check_password(password):
            login_user(user)
            audit("auth.login", "user", user.id, user=user)
            db.session.commit()
            resp = redirect(safe_path(request.args.get("next")) or home_for(user))
            if request.form.get("remember"):
                resp.set_cookie("cf_id", identifier.strip()[:150], max_age=60 * 60 * 24 * 90, httponly=True,
                                samesite="Lax", secure=current_app.config["SESSION_COOKIE_SECURE"])
            else:
                resp.delete_cookie("cf_id")
            return resp
        elif user:
            register_failed_login(user)
            audit("auth.login_failed", "user", user.id, user=user)
        db.session.commit()
        flash(error, "danger")
        return render_template("auth/login.html", identifier=identifier), 401
    remembered = request.cookies.get("cf_id", "")
    return render_template("auth/login.html", identifier=remembered, remembered=bool(remembered))


@bp.route("/logout", methods=["POST"])
def logout():
    if g.user:
        audit("auth.logout", "user", g.user.id)
        db.session.commit()
    logout_user()
    flash("You have been signed out.", "info")
    return redirect(url_for("auth.login"))


@bp.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(home_for(g.user))
    if Setting.get("allow_registration") != "1":
        flash("Self-registration is currently closed. Contact the Academic Registry.", "warning")
        return redirect(url_for("auth.login"))
    departments = Department.query.join(Department.faculty).order_by(Faculty.name, Department.name).all()
    form = request.form
    if request.method == "POST":
        errors = {}
        # Accept "23010306033", "230 103 060 33" or "23/01/03/06/033": keep only the digits
        matric = re.sub(r"\D", "", form.get("matric_no", ""))
        email = form.get("email", "").strip().lower()
        name = " ".join(form.get("full_name", "").split())
        if name.islower() or name.isupper():
            name = name.title()
        password = form.get("password", "")
        if not MATRIC_RE.match(matric):
            errors["matric_no"] = "Matric numbers are 11 digits, e.g. 23010306033."
        if not EMAIL_RE.match(email):
            errors["email"] = "Enter a valid email address."
        if len(name) < 3:
            errors["full_name"] = "Enter your full name as it appears on school records."
        probs = password_problems(password)
        if probs:
            errors["password"] = "Password needs " + ", ".join(probs) + "."
        elif password != form.get("confirm", ""):
            errors["confirm"] = "Passwords don't match."
        if Student.query.filter_by(matric_no=matric).first():
            errors["matric_no"] = "An account already exists for this matric number. Sign in or reset your password."
        if User.query.filter(func.lower(User.email) == email).first():
            errors["email"] = "This email is already registered."

        record = InstitutionalRecord.query.filter_by(matric_no=matric).first()
        require_match = Setting.get("require_registry_match") == "1"
        if not errors:
            if record is None and require_match:
                errors["matric_no"] = "We couldn't find this matric number in the student registry."
            elif record is not None and (record.email.lower() != email or record.status != "active"):
                errors["email"] = "This email doesn't match the one on your institutional record."

        dept_id = record.department_id if record else form.get("department_id", type=int)
        if not record and not db.session.get(Department, dept_id or 0):
            errors["department_id"] = "Choose your department."
        level = form.get("level", "400")
        if level not in ("100", "200", "300", "400", "500", "600"):
            level = "400"

        if errors:
            return render_template("auth/register.html", departments=departments, form=form, errors=errors), 422

        user = User(email=email, full_name=record.full_name if record else name, role="student",
                    phone=form.get("phone", "").strip()[:30])
        user.set_password(password)
        db.session.add(user)
        db.session.add(Student(
            user=user, matric_no=matric, department_id=dept_id,
            programme=record.programme if record else form.get("programme", "").strip()[:150] or "Undeclared",
            level=record.level if record else level,
            entry_year=record.entry_year if record else None))
        db.session.flush()
        audit("auth.register", "user", user.id, matric, user=user)
        needs_check = email_check_available()
        if needs_check:
            require_email_check(user)
        login_user(user)
        db.session.commit()
        flash(f"Welcome, {user.first_name}! " + ("Your details were filled in from the student registry."
              if record else "Your account is ready. You can start your clearance now."), "success")
        if needs_check:
            _send_confirmation(user)
        return redirect(url_for("student.dashboard"))
    return render_template("auth/register.html", departments=departments, form=form, errors={})


# ---------------------------------------------------------------- email confirmation
def _send_confirmation(user):
    link, status = send_confirmation(user)
    session["confirm_sent"] = time.time()
    if status == "failed":
        flash("We couldn't send your confirmation email. Try again in a minute.", "danger")
    elif current_app.debug and not email_configured():
        flash(f'Development mode — email not configured. <a href="{link}">Confirm this email</a>.', "dev")
    else:
        flash(f"We sent a confirmation link to {user.email}.", "info")


@bp.route("/confirm-email/resend", methods=["POST"])
@login_required
def resend_confirmation():
    if g.user.email_pending:
        if time.time() - session.get("confirm_sent", 0) < 60:
            flash("We just sent a link. Wait a minute before asking for another.", "warning")
        else:
            _send_confirmation(g.user)
    return redirect(home_for(g.user))


@bp.route("/confirm-email/<token>")
@login_required  # only the account's own holder can confirm, not whoever receives a stray email
def confirm_email(token):
    if not g.user.email_pending:
        flash("Your email address is already confirmed.", "info")
    elif email_token_matches(token, g.user):
        mark_email_confirmed(g.user)
        audit("auth.email_confirmed", "user", g.user.id)
        db.session.commit()
        flash("Email address confirmed.", "success")
    else:
        flash("That confirmation link is invalid, expired or for another account.", "danger")
    return redirect(home_for(g.user))


@bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    mail_on = email_configured()
    if request.method == "POST" and not mail_on and not current_app.debug:
        # Email isn't set up, so a reset link can never arrive: say so instead of pretending.
        flash("Password reset emails aren't available on this portal yet. Ask the clearance desk "
              "(a portal administrator) to set a new password for you.", "warning")
        return redirect(url_for("auth.forgot_password"))
    if request.method == "POST":
        user = _find_user(request.form.get("identifier", ""))
        if user and user.is_active:
            link = password_reset_link(user)
            sent = send_email(user.email, "Reset your clearance portal password",
                              f"Dear {user.full_name},\n\nUse this link within one hour to choose a new password:\n{link}\n\n"
                              "If you didn't ask for this, you can ignore this email.")
            audit("auth.reset_requested", "user", user.id, user=user)
            db.session.commit()
            if sent == "failed":
                current_app.logger.warning("Password reset email for user %s could not be sent", user.id)
            if current_app.debug and not mail_on:
                flash(f'Development mode — email not configured. <a href="{link}">Open the reset link</a>.', "dev")
        # Same message either way so accounts can't be enumerated
        flash("If an account matches, a password reset link has been sent to its email address.", "info")
        return redirect(url_for("auth.forgot_password"))
    return render_template("auth/forgot.html", mail_on=mail_on)


@bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    user = verify_reset_token(token)
    if user is None:
        flash("That reset link is invalid or has expired. Request a new one.", "danger")
        return redirect(url_for("auth.forgot_password"))
    error = None
    if request.method == "POST":
        password = request.form.get("password", "")
        probs = password_problems(password)
        if probs:
            error = "Password needs " + ", ".join(probs) + "."
        elif password != request.form.get("confirm"):
            error = "Passwords don't match."
        else:
            user.set_password(password)
            user.failed_logins = 0
            user.locked_until = None
            mark_email_confirmed(user)  # the reset link went to this address
            audit("auth.password_reset", "user", user.id, user=user)
            db.session.commit()
            flash("Password updated. You can now sign in.", "success")
            return redirect(url_for("auth.login"))
    return render_template("auth/reset.html", error=error)
