# AttendEase

AttendEase is a role-aware attendance management application for students, teachers, and campus administrators. It uses Django templates with Bootstrap 5, Django ORM, and MySQL for deployments. Local tests default to SQLite so the suite runs without a database service.

For step-by-step installation, see [INSTALL.md](INSTALL.md).

## Starting the app

Both ways need a `.env` (copy `.env.example`) and use `WEB_PORT` (default 49000), so run only one at a time.

| | Local | Docker |
| --- | --- | --- |
| Build | `just app-build` (dependencies and migrations) | `just docker-build` |
| Start | `just app-start` | `just docker-start` (background) or `just docker-run` (foreground, with logs) |
| Start for phones on the same Wi-Fi | `just app-start-lan` | set `PUBLIC_BASE_URL` and `DJANGO_ALLOWED_HOSTS` in `.env` |
| Add demo people and courses | `just seed` | `just docker-seed` |
| Stop | Ctrl+C | `just docker-stop` (keeps data) |
| Open in browser | http://localhost:49000 or https://localhost:49001 | `just docker-open` |
| Rebuild without cache | | `just docker-rebuild` |

HTTPS uses `HTTPS_PORT` (default 49001) and a self-signed certificate that the `just` recipes create in `certs/` (not committed). Browsers warn about it once per device; continue past the warning. The certificate covers `localhost` and this computer's current LAN address and is renewed when that address changes. It is for local use only.

For local use, first run `just setup` once and activate the virtual environment. Local uses the database selected by `DB_PROVIDER`; Docker always uses its own MySQL.

## Local setup

Requirements: Python 3.10-3.13 (Django 5.1 does not support 3.14). MySQL 8 is only needed with `DB_PROVIDER=mysql`.

1. Create/activate a virtual environment and install `requirements.txt`.
2. Copy `.env.example` to `.env`; provide a long, unique `DJANGO_SECRET_KEY` and choose the database with `DB_PROVIDER`: `sqlite` (file `db.sqlite3`) or `mysql` (set the `MYSQL_*` values). Each database has its own data; run `migrate` after switching. A non-Docker MySQL server also needs its timezone tables loaded once (`just mysql-timezones`); without them, date filters silently match nothing unless `INSTITUTION_TIME_ZONE=UTC`.
3. Run `python manage.py migrate`.
4. For production (or production-mode local execution), run `python manage.py ensure_cache_table` to create the shared cache table used for cross-worker rate limiting.
5. Create an admin with `python manage.py createsuperuser`, or populate a local demo campus with `python manage.py seed_demo`. The seed command generates a random initial password unless `--password` or `DEMO_INITIAL_PASSWORD` is supplied.
6. Run `python manage.py runserver`; health checks are `/health/` and `/ready/`.

For a quick isolated test run, run `DB_PROVIDER=sqlite python manage.py test`; Django uses an in-memory SQLite database. CI also runs the test suite against MySQL 8.4.

## Docker Compose

Copy `.env.example` to `.env`, replace the local passwords, then run `just docker-run` (or `docker compose up --build`). The app is published on `WEB_PORT` (default 49000); MySQL is not published to the host. The compose stack starts MySQL, applies migrations, collects static assets, and runs Gunicorn. It is a local reference setup, not a substitute for production secret management, HTTPS termination, backups, or managed database operations.

## Taking attendance with a QR code

1. The teacher opens **Take attendance** for a class on their dashboard (or **Start a session**) and creates the session.
2. The session page shows the QR code. The teacher can project it, or press **Send QR code to students**. That puts it on the dashboard of every enrolled student who has not checked in, and emails it if SMTP is configured (`EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend` and the `EMAIL_*` values).
3. The student scans the code, signs in if needed, and presses **ATTEND**. The teacher's page updates every few seconds.

Phones cannot open `localhost`. Use `just app-start-lan`, or set `PUBLIC_BASE_URL` to an address they can reach. A sent QR code can be used from anywhere until it expires; turn on **Requires location** for proof of presence. Browsers only share location over HTTPS (or on localhost), so location checks need an HTTPS address; `just app-start-lan` puts the HTTPS address into the QR codes.

## Roles and administration

The admin dashboard links to the lists and forms for students, teachers, admins, and courses with their enrollments.

`seed_demo` adds two admins, three teachers, ten students, and three courses with a daily timetable. It keeps existing accounts and their passwords; `--reset-passwords` gives all demo accounts the new password.

Accounts are created by authorized staff in Django Admin (`/admin/`). Assign the `student`, `teacher`, or `admin` role. Admins manage departments, subjects, rooms, course offerings, enrollments, and timetable slots there. Sessions, attendance records, requests, reports, and audit events are read-only there: they change only through the audited application workflows. Accounts with audit events cannot be deleted; deactivate them instead. Teachers may start sessions only for their own courses. Students can view only their own attendance and submit requests only for enrolled courses.

## Attendance and workflows

- Teachers open short-lived attendance sessions. A signed QR encodes the check-in URL, session identifier, nonce, and expiry; the server verifies signature, state, expiry, enrollment, and one-record-per-student uniqueness.
- Room GPS coordinates/radius are enforced when the session requires location. Browser location is only advisory; coordinates are independently validated server-side.
- Closing or expiring a session fills missing enrollments as absent. Docker Compose runs `python manage.py close_expired_sessions` every minute in its `scheduler` service; schedule it yourself in other deployments (locally: `just close-sessions`).
- Leave and correction decisions run transactionally and create immutable audit events.
- PDF and XLSX reports use the requester’s authorized scope and are retained in the configured media storage for secure owner-only downloads.

## Configuration

See `.env.example`. Production must set `DJANGO_DEBUG=false`, a strong `DJANGO_SECRET_KEY`, a database (`DB_PROVIDER=mysql` with `MYSQL_HOST` and credentials, or explicitly `DB_PROVIDER=sqlite` for a small single-server site), `DJANGO_ALLOWED_HOSTS`, and `CSRF_TRUSTED_ORIGINS` as appropriate. HTTPS cookies, HSTS, SSL redirect, secure headers, and JSON request logs are enabled in production settings. Use a least-privilege database account and a managed secrets store.

Parent email is opt-in via institution-approved SMTP settings and `PARENT_EMAIL_NOTIFICATIONS=true`. The AI assistant is advisory and disabled by default; `AI_PROVIDER=openai-compatible`, `AI_ENDPOINT`, `AI_MODEL`, and `AI_API_KEY` enable the optional compatible adapter. It sends aggregate attendance metrics only and falls back safely when unavailable.

## Migrations, tests, and operations

```text
python manage.py makemigrations
python manage.py migrate
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
python manage.py collectstatic --noinput
```

Back up MySQL and media independently and test restoration before release. Deploy migrations as a single release step before routing traffic. Keep secrets and `.env` out of source control.
