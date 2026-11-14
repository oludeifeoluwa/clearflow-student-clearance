"""Demo data so the system can be explored immediately after install."""
from datetime import date, timedelta

from .extensions import db
from .models import (Announcement, ClearanceCategory, Department, DocumentRequirement,
                     Faculty, InstitutionalRecord, Office, Setting, Student, User, WorkflowStep)

DEMO_PASSWORD = "Password123"


def seed_demo():
    if User.query.first():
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

    # Users
    def user(email, name, role, **kw):
        u = User(email=email, full_name=name, role=role, **kw)
        u.set_password(DEMO_PASSWORD)
        db.session.add(u)
        return u

    admin = user("admin@crestfield.edu", "Grace Adeyemi", "admin", position="Systems Administrator")
    user("hod.csc@crestfield.edu", "Dr. Samuel Okon", "officer", office=offices["HOD"],
         scope_department=depts["CSC"], position="Head, Computer Science")
    user("hod.eee@crestfield.edu", "Engr. Bola Ahmed", "officer", office=offices["HOD"],
         scope_department=depts["EEE"], position="Head, Electrical Engineering")
    user("faculty.sci@crestfield.edu", "Mrs. Ruth Danjuma", "officer", office=offices["FAC"],
         scope_faculty=depts["CSC"].faculty, position="Faculty Officer, Science")
    user("library@crestfield.edu", "Mr. Tunde Bakare", "officer", office=offices["LIB"], position="Circulation Librarian")
    user("bursary@crestfield.edu", "Mrs. Ngozi Eze", "officer", office=offices["BUR"], position="Bursary Officer")
    user("affairs@crestfield.edu", "Mr. Ibrahim Musa", "officer", office=offices["SAD"], position="Dean's Office")
    user("hostels@crestfield.edu", "Ms. Kemi Lawal", "officer", office=offices["HOS"], position="Hall Warden")
    user("sports@crestfield.edu", "Coach Daniel Obi", "officer", office=offices["SPT"], position="Sports Officer")
    user("registry@crestfield.edu", "Mr. Paul Etim", "officer", office=offices["REG"], position="Deputy Registrar")

    # Registry records (some already registered, some available for self-registration)
    records = [
        ("CSC/2021/001", "Amaka Johnson", "amaka.johnson@student.crestfield.edu", "CSC", "B.Sc. Computer Science", "400", 2021),
        ("CSC/2021/014", "David Mensah", "david.mensah@student.crestfield.edu", "CSC", "B.Sc. Computer Science", "400", 2021),
        ("CSC/2021/027", "Fatima Bello", "fatima.bello@student.crestfield.edu", "CSC", "B.Sc. Computer Science", "400", 2021),
        ("EEE/2020/009", "Chinedu Okafor", "chinedu.okafor@student.crestfield.edu", "EEE", "B.Eng. Electrical Engineering", "500", 2020),
        ("ACC/2021/033", "Blessing Udo", "blessing.udo@student.crestfield.edu", "ACC", "B.Sc. Accounting", "400", 2021),
        ("MTH/2023/005", "Yusuf Garba", "yusuf.garba@student.crestfield.edu", "MTH", "B.Sc. Mathematics", "200", 2023),
    ]
    for matric, name, email, dcode, prog, level, year in records:
        db.session.add(InstitutionalRecord(matric_no=matric, full_name=name, email=email, department=depts[dcode],
                                           programme=prog, level=level, entry_year=year))

    for matric, name, email, dcode, prog, level, year in records[:2] + records[3:4]:
        u = user(email, name, "student", phone="+234 803 000 0000")
        db.session.add(Student(user=u, matric_no=matric, department=depts[dcode], programme=prog, level=level,
                               entry_year=year, address="12 University Road, Crestfield"))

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
    for k, v in Setting.DEFAULTS.items():
        Setting.set(k, v)
    db.session.commit()
