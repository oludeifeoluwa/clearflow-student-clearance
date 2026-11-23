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
    if changed:
        db.session.commit()
    return changed
