# MTU e-Clearance — Online Student Clearance System (Mountain Top University)

A web application that replaces paper clearance forms. Students apply online and upload documents. Each office approves or rejects, giving a reason when it rejects. A verifiable certificate is issued once every mandatory office has approved.

Built with **Python (Flask) + SQLAlchemy**, HTML5/CSS3/JavaScript. It uses SQLite by default and runs on PostgreSQL or MySQL by setting one environment variable.

## Quick start

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
python run.py
```

Open http://127.0.0.1:5000. The database and demo data are created on first run. Demo accounts are only created this way (local debug mode) or with `DEMO_MODE=1` / `init-db --demo`, because their password is public.

**Demo accounts** (password `Password123`):

| Role | Sign in with |
|---|---|
| Student | `21010306001`, `21010306014`, `20020106009` |
| Head of Dept (Computer Science; other departments likewise) | `hod.csc@mtu.edu.ng` |
| Faculty Officer (Science; also `eng`, `mgs`, `art`) | `faculty.sci@mtu.edu.ng` |
| Library / Bursary / Student Affairs / Hostels / Sports / Registry | `library@`, `bursary@`, `affairs@`, `hostels@`, `sports@`, `registry@mtu.edu.ng` |
| Administrator | `admin@mtu.edu.ng` |

To try self-registration, use registry records that have no account yet. For example, matric `21010306027` with email `fatima.bello@student.mtu.edu.ng`.

To start again from a clean state, delete the `instance/` folder.

## What's implemented (mapped to the requirements)

| Requirement | Where |
|---|---|
| 2.1 Registration verified against institutional records; login by matric number **or** email; password reset; profile updates | `blueprints/auth.py`, `student.py` |
| 2.2 Student dashboard: details, progress ring, office checklist, pending/approved/rejected, notifications, announcements | `templates/student/dashboard.html` |
| 2.3 Application wizard: form, document upload, review, declaration, reference number, confirmation, tracking | `student.py` → `form` / `documents` / `review` / `application` |
| 2.4 Routing to offices in **stages**; department- and faculty-scoped officers; split-view officer workspace; **approve / reject with reason / request document re-upload**; officer and timestamp logged on every action; student resubmission | `services.py` (`submit`, `decide`, `resubmit`), `blueprints/officer.py` |
| 2.5 Admin: users (create/edit/deactivate), faculties, departments, offices, categories, officer assignment, clearance periods, eligible levels, required documents, workflow rules, monitoring, reports + CSV export | `blueprints/admin.py` |
| 2.6 Notifications in-system and by email (Brevo or SMTP, or `.eml` files in `instance/outbox` when neither is set up) | `services.notify` |
| 2.7 Certificate with unique number, verification code, **HMAC-SHA256 seal** and QR code; printable / save as PDF; public verification by seal hash or number + code; admin revoke/reinstate | `shared/certificate.html`, `/verify` |
| 4 Database tables: Students, Users, Faculties/Departments/Offices, Requests, Decisions (+ history), Documents, Notifications, Certificates, Audit logs | `models.py` |
| 8 Security | see below |
| 3 Backup & recovery | Admin → Settings & backup, or `flask --app run backup` / `restore` |
| 11 Testing | `pytest` (45 tests: unit, integration, access control) |
| Admin rules | Academic session and turnaround SLA (officers see items past SLA) set from the admin console |

### Security measures
- Self-registered students must confirm their email before submitting. This applies only when `BREVO_API_KEY` or `MAIL_SERVER` is set (or in local debug mode). An administrator can confirm an account by hand. To accept only students in the registry, turn on *Require a matching registry record* in Settings.
- Documents can't be deleted once an application has been submitted, except a new upload that no office has acted on yet.
- Verification recomputes each certificate's seal. If a name or matric number changes after issue, the certificate stops verifying until an administrator re-seals it. Seals depend on `SECRET_KEY`, so changing the key means re-sealing every certificate.
- Passwords are hashed with Werkzeug (scrypt), with a strength check. Accounts lock for 15 minutes after 5 failed sign-ins.
- Links in emails use the configured site address, never the request's Host header. Redirects only go to pages on this site.
- Every POST carries a CSRF token. Sessions expire after 30 minutes of inactivity (configurable) and are invalidated when the password changes.
- Access is role-based (student / officer / admin) **and** record-based. Officers see only their office's requests, limited to their department or faculty where that applies.
- Uploads accept only PDF, PNG and JPG, checked by extension **and** file signature, up to 5 MB each. Files get random names, are stored outside the web root, and are served only after an authorisation check.
- Recorded decisions cannot be changed. Every approval, rejection, upload, login and admin change is written to the audit log.
- Security headers are set (CSP, X-Frame-Options, nosniff, HSTS over HTTPS). Password-reset tokens are signed, time-limited and single-use.

## Production configuration

| Variable | Purpose |
|---|---|
| `SECRET_KEY` | **Required.** Long random string |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | First administrator, created by `init-db`. Also replaces the demo password if that administrator still uses it |
| `DATABASE_URL` | e.g. `postgresql+psycopg://user:pass@host/clearance` or `mysql+pymysql://...` |
| `SITE_URL` | **Required**, except on Render, which supplies its own address. The site's public address, e.g. `https://clearance.mtu.edu.ng`. Used for links in emails. On Render, set it if you use a custom domain |
| `BEHIND_PROXY` | Number of trusted proxies in front of the app (`0` = none). Decides which IP address the audit log records |
| `SESSION_COOKIE_SECURE=1` | Send cookies only over HTTPS |
| `BREVO_API_KEY` | Sends email through Brevo. Use this on Render's free plan, which blocks SMTP. Takes priority over SMTP |
| `MAIL_FROM`, `MAIL_FROM_NAME` | Sender address and name. With Brevo, the address must be a sender you verified there |
| `MAIL_SERVER`, `MAIL_PORT`, `MAIL_USERNAME`, `MAIL_PASSWORD` | Email through an SMTP server instead |
| `MAX_UPLOAD_MB`, `SESSION_TIMEOUT_MINUTES`, `INSTITUTION_NAME` | Tuning |

Serve the app behind HTTPS with a WSGI server, for example `waitress-serve --port 8000 run:app` or `gunicorn run:app`. Run `flask --app run init-db` first: it creates the tables and starter faculties, offices and workflows, but no demo accounts. Create the first administrator with `ADMIN_EMAIL` / `ADMIN_PASSWORD` or `flask --app run create-admin`.

## Deploy to Render

The repo includes a Render Blueprint (`render.yaml`): a free Python web service (gunicorn) plus a free PostgreSQL database.

1. Open https://dashboard.render.com/blueprint/new?repo=https://github.com/oludeifeoluwa/clearflow-student-clearance
2. Connect GitHub when asked and give Render access to this repository.
3. Enter `ADMIN_EMAIL` and `ADMIN_PASSWORD` for the first administrator. To send real email, also enter `BREVO_API_KEY` and `MAIL_FROM`.
4. Click **Apply**. The first deploy creates the tables, starter offices and that administrator.

If your site was deployed before this change, it still has the demo accounts. Set `ADMIN_EMAIL=admin@mtu.edu.ng` and a new `ADMIN_PASSWORD`, redeploy, then change or deactivate the other accounts listed in the deploy log.

Notes: uploaded documents are stored in the database, so they survive redeploys. Render's free web services sleep after 15 minutes idle (first request then takes ~1 minute), and free Postgres databases expire after 30 days.

## Tests

```bash
python -m pytest -q
```

## Credits

Campus photos of Mountain Top University are from Wikimedia Commons (CC BY-SA 4.0). The photographers are credited in the home page footer. The photo of students on a balcony is from [Unsplash](https://unsplash.com) (Unsplash License).
