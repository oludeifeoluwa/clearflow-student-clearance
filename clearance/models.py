"""Database models — mirrors section 4 of the requirements document."""
from datetime import datetime, date

from werkzeug.security import generate_password_hash, check_password_hash

from .extensions import db


def now():
    return datetime.now()


class TimestampMixin:
    created_at = db.Column(db.DateTime, default=now, nullable=False)


# --------------------------------------------------------------------------
# Organisation structure
# --------------------------------------------------------------------------
class Faculty(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), unique=True, nullable=False)
    code = db.Column(db.String(20), unique=True, nullable=False)
    departments = db.relationship("Department", back_populates="faculty", order_by="Department.name")


class Department(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    code = db.Column(db.String(20), unique=True, nullable=False)
    faculty_id = db.Column(db.Integer, db.ForeignKey("faculty.id"), nullable=False)
    faculty = db.relationship("Faculty", back_populates="departments")


class Office(TimestampMixin, db.Model):
    """A clearance office. Scope decides which officers see which students:
    institution — one office for everyone (Library, Bursary)
    faculty     — officers are tied to a faculty (Faculty Officer)
    department  — officers are tied to a department (Head of Department)
    """
    SCOPES = ("institution", "faculty", "department")

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), unique=True, nullable=False)
    code = db.Column(db.String(20), unique=True, nullable=False)
    description = db.Column(db.Text, default="")
    scope = db.Column(db.String(20), default="institution", nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    officers = db.relationship("User", back_populates="office")


class ClearanceCategory(TimestampMixin, db.Model):
    """Graduation, withdrawal, transfer ... each with its own period and workflow."""
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), unique=True, nullable=False)
    code = db.Column(db.String(20), unique=True, nullable=False)
    description = db.Column(db.Text, default="")
    instructions = db.Column(db.Text, default="")
    eligible_levels = db.Column(db.String(100), default="")  # comma-separated, empty = all
    period_start = db.Column(db.Date)
    period_end = db.Column(db.Date)
    is_active = db.Column(db.Boolean, default=True, nullable=False)

    steps = db.relationship("WorkflowStep", back_populates="category",
                            order_by="(WorkflowStep.stage, WorkflowStep.id)",
                            cascade="all, delete-orphan")
    requirements = db.relationship("DocumentRequirement", back_populates="category",
                                   order_by="DocumentRequirement.id",
                                   cascade="all, delete-orphan")

    @property
    def period_open(self):
        today = date.today()
        if self.period_start and today < self.period_start:
            return False
        if self.period_end and today > self.period_end:
            return False
        return self.is_active

    @property
    def can_complete(self):
        """Applications finish when every mandatory office approves, so at least one is needed."""
        return any(s.is_mandatory and s.office.is_active for s in self.steps)

    def level_eligible(self, level):
        levels = [l.strip() for l in (self.eligible_levels or "").split(",") if l.strip()]
        return not levels or str(level) in levels


class WorkflowStep(db.Model):
    """Workflow rule: which office clears a category, at which stage.
    Offices in the same stage work in parallel; a stage opens only after all
    mandatory offices of earlier stages approve."""
    id = db.Column(db.Integer, primary_key=True)
    category_id = db.Column(db.Integer, db.ForeignKey("clearance_category.id"), nullable=False)
    office_id = db.Column(db.Integer, db.ForeignKey("office.id"), nullable=False)
    stage = db.Column(db.Integer, default=1, nullable=False)
    is_mandatory = db.Column(db.Boolean, default=True, nullable=False)
    category = db.relationship("ClearanceCategory", back_populates="steps")
    office = db.relationship("Office")
    __table_args__ = (db.UniqueConstraint("category_id", "office_id"),)


class DocumentRequirement(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    category_id = db.Column(db.Integer, db.ForeignKey("clearance_category.id"), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    description = db.Column(db.String(300), default="")
    is_required = db.Column(db.Boolean, default=True, nullable=False)
    office_id = db.Column(db.Integer, db.ForeignKey("office.id"))  # office that mainly needs it
    category = db.relationship("ClearanceCategory", back_populates="requirements")
    office = db.relationship("Office")


# --------------------------------------------------------------------------
# People
# --------------------------------------------------------------------------
class User(TimestampMixin, db.Model):
    ROLES = ("student", "officer", "admin")

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(150), unique=True, nullable=False, index=True)
    full_name = db.Column(db.String(150), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="student")
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    phone = db.Column(db.String(30), default="")
    last_login_at = db.Column(db.DateTime)
    failed_logins = db.Column(db.Integer, default=0, nullable=False)
    locked_until = db.Column(db.DateTime)

    # Officer assignment
    office_id = db.Column(db.Integer, db.ForeignKey("office.id"))
    office = db.relationship("Office", back_populates="officers")
    scope_faculty_id = db.Column(db.Integer, db.ForeignKey("faculty.id"))
    scope_department_id = db.Column(db.Integer, db.ForeignKey("department.id"))
    scope_faculty = db.relationship("Faculty")
    scope_department = db.relationship("Department")
    position = db.Column(db.String(100), default="")

    student = db.relationship("Student", back_populates="user", uselist=False)
    email_check = db.relationship("EmailVerification", back_populates="user", uselist=False)

    @property
    def email_pending(self):
        return self.email_check is not None and self.email_check.verified_at is None

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def initials(self):
        parts = [p for p in self.full_name.split() if p]
        return "".join(p[0] for p in parts[:2]).upper() or "?"

    @property
    def first_name(self):
        return self.full_name.split()[0] if self.full_name else ""


class EmailVerification(TimestampMixin, db.Model):
    """Created when a student self-registers. Accounts without a row (created by an admin, or
    before this check existed) count as confirmed. A separate table, so existing databases
    need no migration."""
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
    verified_at = db.Column(db.DateTime)
    user = db.relationship("User", back_populates="email_check")


class Student(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), unique=True, nullable=False)
    matric_no = db.Column(db.String(30), unique=True, nullable=False, index=True)
    department_id = db.Column(db.Integer, db.ForeignKey("department.id"), nullable=False)
    programme = db.Column(db.String(150), nullable=False)
    level = db.Column(db.String(10), nullable=False)
    entry_year = db.Column(db.Integer)
    address = db.Column(db.String(300), default="")
    next_of_kin = db.Column(db.String(150), default="")
    next_of_kin_phone = db.Column(db.String(30), default="")

    user = db.relationship("User", back_populates="student")
    department = db.relationship("Department")
    requests = db.relationship("ClearanceRequest", back_populates="student",
                               order_by="ClearanceRequest.created_at.desc()")

    @property
    def faculty(self):
        return self.department.faculty


class InstitutionalRecord(db.Model):
    """Registry snapshot used to verify self-registration (stands in for an SIS integration)."""
    id = db.Column(db.Integer, primary_key=True)
    matric_no = db.Column(db.String(30), unique=True, nullable=False, index=True)
    full_name = db.Column(db.String(150), nullable=False)
    email = db.Column(db.String(150), nullable=False)
    department_id = db.Column(db.Integer, db.ForeignKey("department.id"), nullable=False)
    programme = db.Column(db.String(150), nullable=False)
    level = db.Column(db.String(10), nullable=False)
    entry_year = db.Column(db.Integer)
    status = db.Column(db.String(20), default="active")
    department = db.relationship("Department")


# --------------------------------------------------------------------------
# Clearance
# --------------------------------------------------------------------------
class ClearanceRequest(TimestampMixin, db.Model):
    STATUSES = ("draft", "in_progress", "action_required", "completed", "cancelled")

    id = db.Column(db.Integer, primary_key=True)
    reference = db.Column(db.String(30), unique=True, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("student.id"), nullable=False)
    category_id = db.Column(db.Integer, db.ForeignKey("clearance_category.id"), nullable=False)
    status = db.Column(db.String(20), default="draft", nullable=False)

    # Form fields
    session_label = db.Column(db.String(20), default="")       # academic session, e.g. 2025/2026
    reason = db.Column(db.Text, default="")
    phone = db.Column(db.String(30), default="")
    forwarding_address = db.Column(db.String(300), default="")
    destination = db.Column(db.String(200), default="")        # transfer institution / NYSC etc.
    declaration = db.Column(db.Boolean, default=False)

    submitted_at = db.Column(db.DateTime)
    completed_at = db.Column(db.DateTime)
    updated_at = db.Column(db.DateTime, default=now, onupdate=now)

    student = db.relationship("Student", back_populates="requests")
    category = db.relationship("ClearanceCategory")
    decisions = db.relationship("ClearanceDecision", back_populates="request",
                                order_by="(ClearanceDecision.stage, ClearanceDecision.id)",
                                cascade="all, delete-orphan")
    documents = db.relationship("Document", back_populates="request",
                                order_by="Document.uploaded_at", cascade="all, delete-orphan")
    certificate = db.relationship("Certificate", back_populates="request", uselist=False)

    @property
    def mandatory_decisions(self):
        return [d for d in self.decisions if d.is_mandatory]

    @property
    def progress(self):
        mand = self.mandatory_decisions
        if not mand:
            return 0
        return round(100 * sum(1 for d in mand if d.status == "approved") / len(mand))

    def counts(self):
        c = {"approved": 0, "pending": 0, "rejected": 0, "waiting": 0}
        for d in self.decisions:
            c[d.status] = c.get(d.status, 0) + 1
        return c


class ClearanceDecision(db.Model):
    """Current state of one office for one request."""
    # skipped: an optional office that hadn't decided when the application was completed
    STATUSES = ("waiting", "pending", "approved", "rejected", "skipped")

    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(db.Integer, db.ForeignKey("clearance_request.id"), nullable=False)
    office_id = db.Column(db.Integer, db.ForeignKey("office.id"), nullable=False)
    stage = db.Column(db.Integer, default=1, nullable=False)
    is_mandatory = db.Column(db.Boolean, default=True, nullable=False)
    status = db.Column(db.String(20), default="waiting", nullable=False)
    comment = db.Column(db.Text, default="")
    officer_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    decided_at = db.Column(db.DateTime)
    activated_at = db.Column(db.DateTime)
    student_response = db.Column(db.Text, default="")
    reupload_requested = db.Column(db.Boolean, default=False, nullable=False)

    @property
    def display_status(self):
        return "reupload" if self.status == "rejected" and self.reupload_requested else self.status

    request = db.relationship("ClearanceRequest", back_populates="decisions")
    office = db.relationship("Office")
    officer = db.relationship("User")
    logs = db.relationship("DecisionLog", back_populates="decision",
                           order_by="DecisionLog.created_at.desc()", cascade="all, delete-orphan")
    __table_args__ = (db.UniqueConstraint("request_id", "office_id"),)


class DecisionLog(TimestampMixin, db.Model):
    """Immutable history — officer, action and date/time of every action."""
    id = db.Column(db.Integer, primary_key=True)
    decision_id = db.Column(db.Integer, db.ForeignKey("clearance_decision.id"), nullable=False)
    actor_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    action = db.Column(db.String(30), nullable=False)  # approved, rejected, reupload, resubmitted, activated, closed
    comment = db.Column(db.Text, default="")
    decision = db.relationship("ClearanceDecision", back_populates="logs")
    actor = db.relationship("User")


class Document(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(db.Integer, db.ForeignKey("clearance_request.id"), nullable=False)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    requirement_id = db.Column(db.Integer, db.ForeignKey("document_requirement.id"))
    doc_type = db.Column(db.String(150), nullable=False)
    original_name = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(255), unique=True, nullable=False)
    mime_type = db.Column(db.String(100))
    size_bytes = db.Column(db.Integer)
    sha256 = db.Column(db.String(64))
    # File bytes live in the database so uploads survive redeploys on hosts with ephemeral disks.
    content = db.orm.deferred(db.Column(db.LargeBinary))
    uploaded_at = db.Column(db.DateTime, default=now, nullable=False)

    request = db.relationship("ClearanceRequest", back_populates="documents")
    owner = db.relationship("User")
    requirement = db.relationship("DocumentRequirement")

    @property
    def size_label(self):
        size = self.size_bytes or 0
        if size < 1024:
            return "<1 KB"
        return f"{size / 1024:.0f} KB" if size < 1024 * 1024 else f"{size / 1048576:.1f} MB"

    @property
    def ext(self):
        return self.original_name.rsplit(".", 1)[-1].lower() if "." in self.original_name else ""


class Notification(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    title = db.Column(db.String(200), nullable=False)
    message = db.Column(db.Text, nullable=False)
    kind = db.Column(db.String(20), default="info")  # info, success, warning, danger
    link = db.Column(db.String(300), default="")
    is_read = db.Column(db.Boolean, default=False, nullable=False)
    email_status = db.Column(db.String(20), default="not_sent")  # not_sent, sent, logged, failed
    user = db.relationship("User")


class Announcement(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=False)
    audience = db.Column(db.String(20), default="all")  # all, student, officer
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    author_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    author = db.relationship("User")


class Certificate(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(db.Integer, db.ForeignKey("clearance_request.id"), unique=True, nullable=False)
    number = db.Column(db.String(40), unique=True, nullable=False, index=True)
    verification_code = db.Column(db.String(20), nullable=False)
    issued_at = db.Column(db.DateTime, default=now, nullable=False)
    is_revoked = db.Column(db.Boolean, default=False, nullable=False)
    revoked_reason = db.Column(db.String(300), default="")
    verify_count = db.Column(db.Integer, default=0, nullable=False)
    digest = db.Column(db.String(64), unique=True, index=True)  # HMAC-SHA256 seal

    @property
    def short_digest(self):
        return f"{self.digest[:10]}…{self.digest[-3:]}" if self.digest else ""
    request = db.relationship("ClearanceRequest", back_populates="certificate")


class AuditLog(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    action = db.Column(db.String(60), nullable=False, index=True)
    entity = db.Column(db.String(60), default="")
    entity_id = db.Column(db.String(40), default="")
    details = db.Column(db.Text, default="")
    ip_address = db.Column(db.String(60), default="")
    user = db.relationship("User")


class Setting(db.Model):
    key = db.Column(db.String(60), primary_key=True)
    value = db.Column(db.Text, default="")

    DEFAULTS = {
        "institution_name": "Mountain Top University",
        "institution_motto": "Knowledge · Integrity · Service",
        "registrar_name": "Dr. Adaeze N. Okafor",
        "current_session": "2025/2026",
        "allow_registration": "1",
        "require_registry_match": "0",
        "email_notifications": "1",
        "product_name": "MTU e-Clearance",
        "sla_hours": "48",
        "support_email": "clearance-support@mtu.edu.ng",
        "release_policy": "auto",
    }

    @classmethod
    def get(cls, key, default=None):
        row = db.session.get(cls, key)
        if row is not None:
            return row.value
        return cls.DEFAULTS.get(key, default)

    @classmethod
    def set(cls, key, value):
        row = db.session.get(cls, key)
        if row is None:
            row = cls(key=key)
            db.session.add(row)
        row.value = value
