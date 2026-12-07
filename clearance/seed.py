"""Starter structure for a new install, the first administrator, and optional demo accounts.

Demo accounts share a password that is printed in the README, so they are only created in
local development or when explicitly asked for (DEMO_MODE=1 / init-db --demo)."""
from datetime import date, timedelta

from sqlalchemy import func

from .extensions import db
from .models import (Announcement, ClearanceCategory, Department, DocumentRequirement,
                     Faculty, InstitutionalRecord, Office, Setting, Student, User, WorkflowStep)

DEMO_PASSWORD = "Password123"

# (email, name, office code, department or faculty code for scoped offices, position)
DEMO_OFFICERS = [
    ("hod.csc@mtu.edu.ng", "Dr. Samuel Okon", "HOD", "CSC", "Head, Computer Science"),
    ("hod.mth@mtu.edu.ng", "Dr. Helen Abiola", "HOD", "MTH", "Head, Mathematics"),
    ("hod.mcb@mtu.edu.ng", "Dr. Victor Nwosu", "HOD", "MCB", "Head, Microbiology"),
    ("hod.eee@mtu.edu.ng", "Engr. Bola Ahmed", "HOD", "EEE", "Head, Electrical Engineering"),
    ("hod.cve@mtu.edu.ng", "Engr. Joy Ekanem", "HOD", "CVE", "Head, Civil Engineering"),
    ("hod.acc@mtu.edu.ng", "Dr. Felix Adamu", "HOD", "ACC", "Head, Accounting"),
    ("hod.bus@mtu.edu.ng", "Dr. Sola Martins", "HOD", "BUS", "Head, Business Administration"),
    ("hod.eng@mtu.edu.ng", "Dr. Clara Umeh", "HOD", "ENG-L", "Head, English & Literary Studies"),
    ("hod.his@mtu.edu.ng", "Dr. Musa Danladi", "HOD", "HIS", "Head, History"),
    ("faculty.sci@mtu.edu.ng", "Mrs. Ruth Danjuma", "FAC", "SCI", "Faculty Officer, Science"),
    ("faculty.eng@mtu.edu.ng", "Mr. Peter Akande", "FAC", "ENG", "Faculty Officer, Engineering"),
    ("faculty.mgs@mtu.edu.ng", "Mrs. Lilian Obi", "FAC", "MGS", "Faculty Officer, Management Sciences"),
    ("faculty.art@mtu.edu.ng", "Mr. Henry Cole", "FAC", "ART", "Faculty Officer, Arts"),
    ("library@mtu.edu.ng", "Mr. Tunde Bakare", "LIB", None, "Circulation Librarian"),
    ("bursary@mtu.edu.ng", "Mrs. Ngozi Eze", "BUR", None, "Bursary Officer"),
    ("affairs@mtu.edu.ng", "Mr. Ibrahim Musa", "SAD", None, "Dean's Office"),
    ("hostels@mtu.edu.ng", "Ms. Kemi Lawal", "HOS", None, "Hall Warden"),
    ("sports@mtu.edu.ng", "Coach Daniel Obi", "SPT", None, "Sports Officer"),
    ("registry@mtu.edu.ng", "Mr. Paul Etim", "REG", None, "Deputy Registrar"),
]
DEMO_ADMIN = "admin@mtu.edu.ng"
DEMO_STUDENTS = ("amaka.johnson@student.mtu.edu.ng", "david.mensah@student.mtu.edu.ng",
                 "chinedu.okafor@student.mtu.edu.ng")


# ---------------------------------------------------------------- administrators
def create_admin(email, password, name="System Administrator"):
    from .security import password_problems
    email = email.strip().lower()
    problems = password_problems(password)
    if "@" not in email:
        raise ValueError("Enter a valid administrator email.")
    if password == DEMO_PASSWORD:
        raise ValueError("The demo password is public. Choose another one.")
    if problems:
        raise ValueError("The administrator password needs " + ", ".join(problems) + ".")
    if User.query.filter(func.lower(User.email) == email).first():
        raise ValueError("That email is already in use.")
    user = User(email=email, full_name=name.strip() or "System Administrator", role="admin")
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    return user


def ensure_admin(email, password):
    """Runs on every start, so it must never undo changes made in the app. It only creates the
    first administrator, or replaces the public demo password on an existing one."""
    if User.query.filter_by(role="admin").first() is None:
        create_admin(email, password)
        return "created"
    user = User.query.filter(func.lower(User.email) == email.strip().lower(), User.role == "admin").first()
    if user and password != DEMO_PASSWORD and user.check_password(DEMO_PASSWORD):
        user.set_password(password)
        db.session.commit()
        return "moved off the demo password"
    return None


def accounts_with_demo_password():
    emails = [DEMO_ADMIN, *(o[0] for o in DEMO_OFFICERS), *DEMO_STUDENTS]
    users = User.query.filter(User.email.in_(emails), User.is_active.is_(True)).order_by(User.email).all()
    return [u.email for u in users if u.check_password(DEMO_PASSWORD)]


# ---------------------------------------------------------------- starter structure
def seed_structure():
    """Faculties, departments, offices, categories and workflows. No people. Admins can edit all of it."""
    if Faculty.query.first() or Office.query.first() or ClearanceCategory.query.first():
        return

    # Faculties & departments
    structure = {
        ("Faculty of Science", "SCI"): [("Computer Science", "CSC"), ("Mathematics", "MTH"), ("Microbiology", "MCB")],
        ("Faculty of Engineering", "ENG"): [("Electrical Engineering", "EEE"), ("Civil Engineering", "CVE")],
        ("Faculty of Management Sciences", "MGS"): [("Accounting", "ACC"), ("Business Administration", "BUS")],
        ("Faculty of Arts", "ART"): [("English & Literary Studies", "ENG-L"), ("History", "HIS")],
    }
    depts = {}
    for (fname, fcode), dlist in structure.items():
        fac = Faculty(name=fname, code=fcode)
        db.session.add(fac)
        for dname, dcode in dlist:
            d = Department(name=dname, code=dcode, faculty=fac)
            db.session.add(d)
            depts[dcode] = d
    db.session.flush()

    # Offices
    offices = {}
    for name, code, scope, desc in [
        ("Head of Department", "HOD", "department", "Confirms the student has completed all departmental requirements and returned departmental property."),
        ("Faculty Officer", "FAC", "faculty", "Verifies faculty records, results and registration history."),
        ("University Library", "LIB", "institution", "Confirms no outstanding books, fines or library materials."),
        ("Bursary", "BUR", "institution", "Confirms all school fees and charges have been paid in full."),
        ("Student Affairs", "SAD", "institution", "Confirms no pending disciplinary matters; returns ID card."),
        ("Hostels & Accommodation", "HOS", "institution", "Confirms hostel room has been vacated and keys returned."),
        ("Sports Directorate", "SPT", "institution", "Confirms return of sports kits and equipment."),
        ("Academic Registry", "REG", "institution", "Final verification of records before clearance is issued."),
    ]:
        o = Office(name=name, code=code, scope=scope, description=desc)
        db.session.add(o)
        offices[code] = o
    db.session.flush()

    today = date.today()
    grad = ClearanceCategory(
        name="Graduation", code="GRD",
        description="Final-year clearance required before collecting certificates and NYSC mobilisation.",
        instructions="Ensure all fees are paid and library books returned before you start. Upload clear scans of each document.",
        eligible_levels="400,500", period_start=today - timedelta(days=30), period_end=today + timedelta(days=60))
    wdr = ClearanceCategory(
        name="Withdrawal", code="WDR",
        description="For students leaving the institution before completing their programme.",
        instructions="Attach your approved withdrawal letter from the Head of Department.",
        period_start=today - timedelta(days=30), period_end=today + timedelta(days=180))
    trf = ClearanceCategory(
        name="Transfer", code="TRF",
        description="For students transferring to another institution.",
        instructions="Provide the admission letter from the receiving institution.",
        period_start=today - timedelta(days=30), period_end=today + timedelta(days=180))
    db.session.add_all([grad, wdr, trf])
    db.session.flush()

    def steps(cat, plan):
        for stage, codes in enumerate(plan, start=1):
            for code in codes:
                mandatory = code != "SPT"
                db.session.add(WorkflowStep(category=cat, office=offices[code], stage=stage, is_mandatory=mandatory))

    steps(grad, [["HOD", "LIB", "BUR", "SAD", "HOS", "SPT"], ["FAC"], ["REG"]])
    steps(wdr, [["HOD", "LIB", "BUR", "HOS"], ["REG"]])
    steps(trf, [["HOD", "LIB", "BUR"], ["FAC"], ["REG"]])

    for cat, reqs in [
        (grad, [("School fees receipts (all sessions)", "One combined PDF is fine.", True, "BUR"),
                ("Final-year result slip / transcript", "", True, "FAC"),
                ("Library clearance slip", "Issued at the library circulation desk.", True, "LIB"),
                ("Passport photograph", "Recent, white background.", True, None),
                ("Hostel exit form", "Only if you lived in a university hostel.", False, "HOS")]),
        (wdr, [("Approved withdrawal letter", "", True, "HOD"),
               ("School fees receipts", "", True, "BUR")]),
        (trf, [("Admission letter from receiving institution", "", True, "REG"),
               ("School fees receipts", "", True, "BUR"),
               ("Transcript request form", "", True, "FAC")]),
    ]:
        for name, desc, req, office in reqs:
            db.session.add(DocumentRequirement(category=cat, name=name, description=desc, is_required=req,
                                               office=offices[office] if office else None))

    for k, v in Setting.DEFAULTS.items():
        if db.session.get(Setting, k) is None:
            Setting.set(k, v)
    db.session.commit()


# ---------------------------------------------------------------- demo accounts
def seed_demo():
    if User.query.first():
        return
    seed_structure()
    today = date.today()
    depts = {d.code: d for d in Department.query}
    faculties = {f.code: f for f in Faculty.query}
    offices = {o.code: o for o in Office.query}

    def user(email, name, role, **kw):
        u = User(email=email, full_name=name, role=role, **kw)
        u.set_password(DEMO_PASSWORD)
        db.session.add(u)
        return u

    admin = user(DEMO_ADMIN, "Grace Adeyemi", "admin", position="Systems Administrator")
    for email, name, code, scope, position in DEMO_OFFICERS:
        user(email, name, "officer", office=offices[code], position=position,
             scope_department=depts[scope] if code == "HOD" else None,
             scope_faculty=faculties[scope] if code == "FAC" else None)

    # Registry records (some already registered, some available for self-registration)
    records = [
        ("21010306001", "Amaka Johnson", "amaka.johnson@student.mtu.edu.ng", "CSC", "B.Sc. Computer Science", "400", 2021),
        ("21010306014", "David Mensah", "david.mensah@student.mtu.edu.ng", "CSC", "B.Sc. Computer Science", "400", 2021),
        ("21010306027", "Fatima Bello", "fatima.bello@student.mtu.edu.ng", "CSC", "B.Sc. Computer Science", "400", 2021),
        ("20020106009", "Chinedu Okafor", "chinedu.okafor@student.mtu.edu.ng", "EEE", "B.Eng. Electrical Engineering", "500", 2020),
        ("21030106033", "Blessing Udo", "blessing.udo@student.mtu.edu.ng", "ACC", "B.Sc. Accounting", "400", 2021),
        ("23010106005", "Yusuf Garba", "yusuf.garba@student.mtu.edu.ng", "MTH", "B.Sc. Mathematics", "200", 2023),
    ]
    for matric, name, email, dcode, prog, level, year in records:
        db.session.add(InstitutionalRecord(matric_no=matric, full_name=name, email=email, department=depts[dcode],
                                           programme=prog, level=level, entry_year=year))

    for matric, name, email, dcode, prog, level, year in records[:2] + records[3:4]:
        u = user(email, name, "student", phone="+234 803 000 0000")
        db.session.add(Student(user=u, matric_no=matric, department=depts[dcode], programme=prog, level=level,
                               entry_year=year, address="12 University Road, MTU"))

    db.session.add(Announcement(
        title="2025/2026 graduation clearance is open",
        body="Final-year students can now apply for graduation clearance online. The window closes "
             f"{(today + timedelta(days=60)):%d %B %Y}. No paper forms will be accepted.",
        audience="student", author=admin))
    db.session.add(Announcement(
        title="Library amnesty week",
        body="Return overdue books this week with fines waived — it will speed up your library clearance.",
        audience="student", author=admin))
    db.session.add(Announcement(
        title="Reviewing turnaround",
        body="Please aim to process pending clearance requests within 3 working days.",
        audience="officer", author=admin))
    db.session.commit()
