"""Run a few demo applications through the real workflow so dashboards aren't empty.

Used by `flask --app run init-db` (on Render this runs on every start but only
acts on an empty database)."""
import io

from .models import ClearanceDecision, ClearanceRequest
from .seed import DEMO_PASSWORD

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
OFFICERS = {"HOD": "hod.csc@crestfield.edu", "LIB": "library@crestfield.edu", "BUR": "bursary@crestfield.edu",
            "SAD": "affairs@crestfield.edu", "HOS": "hostels@crestfield.edu", "SPT": "sports@crestfield.edu",
            "FAC": "faculty.sci@crestfield.edu", "REG": "registry@crestfield.edu"}


def seed_activity(app):
    if ClearanceRequest.query.first():
        return
    was = app.config.get("CSRF_ENABLED", True)
    app.config["CSRF_ENABLED"] = False
    c = app.test_client()

    def login(who):
        c.post("/logout")
        c.post("/login", data={"identifier": who, "password": DEMO_PASSWORD})

    def submit(who):
        login(who)
        c.post("/student/apply/GRD")
        req = ClearanceRequest.query.order_by(ClearanceRequest.id.desc()).first()
        c.post(f"/student/applications/{req.id}/form", data={
            "phone": "+234 803 555 0101", "forwarding_address": "14 Marina Road, Lagos", "destination": "NYSC"})
        for r in req.category.requirements:
            if r.is_required:
                c.post(f"/student/applications/{req.id}/documents", content_type="multipart/form-data",
                       data={"requirement_id": r.id, "file": (io.BytesIO(PDF), "scan.pdf")})
        c.post(f"/student/applications/{req.id}/review", data={"declaration": "on"})
        return req.id

    def act(rid, code, action="approve", comment=""):
        d = next(x for x in ClearanceDecision.query.filter_by(request_id=rid) if x.office.code == code)
        login(OFFICERS[code])
        c.post(f"/officer/review/{d.id}", data={"action": action, "comment": comment})

    try:
        cleared = submit("21010306014")
        for code in ["HOD", "LIB", "BUR", "SAD", "HOS", "SPT", "FAC", "REG"]:
            act(cleared, code)
        busy = submit("21010306001")
        for code in ["LIB", "BUR", "SAD"]:
            act(busy, code)
        act(busy, "HOS", "reject", "Room B14 key has not been returned to the hall warden. Return it and resubmit.")
        submit("20020106009")
        c.post("/logout")
    finally:
        app.config["CSRF_ENABLED"] = was
