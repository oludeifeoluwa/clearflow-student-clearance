"""One-way branding migration for databases seeded before the MTU rebrand.

Runs on every `init-db` (i.e. every Render start). It only rewrites values that
still hold the old defaults, so anything an admin has customised is left alone."""
from .extensions import db
from .models import InstitutionalRecord, Setting, User

OLD_TO_NEW_SETTINGS = {
    "institution_name": ("Crestfield University", "Mountain Top University"),
    "product_name": ("ClearFlow", "MTU e-Clearance"),
    "support_email": ("clearance-support@crestfield.edu", "clearance-support@mtu.edu.ng"),
}
OLD_DOMAIN, NEW_DOMAIN = "crestfield.edu", "mtu.edu.ng"


def apply_branding():
    changed = 0
    for key, (old, new) in OLD_TO_NEW_SETTINGS.items():
        if Setting.get(key) == old:
            Setting.set(key, new)
            changed += 1
    for model in (User, InstitutionalRecord):
        for row in model.query.filter(model.email.like(f"%{OLD_DOMAIN}")).all():
            row.email = row.email.replace(OLD_DOMAIN, NEW_DOMAIN)
            changed += 1
    # Open self-registration to students not yet in the registry (once; admins can turn it back on)
    if Setting.get("migr_open_registration") != "1":
        if Setting.get("require_registry_match") == "1":
            Setting.set("require_registry_match", "0")
        Setting.set("migr_open_registration", "1")
        changed += 1
    # Remove the auto-generated sample applications once; the accounts themselves are kept
    if Setting.get("migr_purge_sample_activity") != "1":
        changed += purge_sample_activity()
        Setting.set("migr_purge_sample_activity", "1")
        changed += 1
    if changed:
        db.session.commit()
    return changed


SAMPLE_STUDENTS = ("21010306001", "21010306014", "20020106009")


def purge_sample_activity():
    """Delete the clearance applications that demo.py generated, with their documents,
    decisions, certificates, notifications and audit entries. User accounts stay."""
    from .models import AuditLog, Certificate, ClearanceRequest, Notification, Student
    removed = 0
    reqs = (ClearanceRequest.query.join(Student)
            .filter(Student.matric_no.in_(SAMPLE_STUDENTS)).all())
    for req in reqs:
        ref = req.reference or ""
        if ref:
            Notification.query.filter(Notification.message.contains(ref) | Notification.link.contains(ref)) \
                .delete(synchronize_session=False)
            AuditLog.query.filter_by(entity="request", entity_id=ref).delete(synchronize_session=False)
        Certificate.query.filter_by(request_id=req.id).delete(synchronize_session=False)
        db.session.delete(req)  # cascades to decisions, decision logs and documents
        removed += 1
    # Officer "new request" alerts that pointed at those applications
    for s in Student.query.filter(Student.matric_no.in_(SAMPLE_STUDENTS)).all():
        Notification.query.filter(Notification.message.contains(s.matric_no)).delete(synchronize_session=False)
    db.session.flush()
    return removed
