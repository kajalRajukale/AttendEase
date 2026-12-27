# AttendEase Project Plan

**Status**: Ready for Scaffold
**Created**: 2026-12-25
**Mode**: Standard
**Project**: AttendEase
**App Type**: Server-rendered Django web application
**Services**: frontend (Django templates + Bootstrap 5), backend (Django application views and services)
**Data Stores**: MySQL

## 1. Project Summary

AttendEase is a production-oriented college attendance management application. It will provide separate Student, Teacher, and Admin experiences while preserving a single Django application and MySQL data model.

The delivered system will support:
- Role-based authentication and authorization.
- Expiring QR-code attendance sessions and optional GPS validation.
- Timetables, attendance history, calculations, and low-attendance alerts.
- Admin and teacher CRUD operations.
- Student leave requests and teacher/admin attendance corrections.
- PDF and Excel reports.
- Optional email notifications to parents.
- A configurable, provider-independent AI assistant for attendance summaries and risk explanations.
- Security controls, automated tests, and deployment configuration.

**Out of initial scope**: native mobile applications, SMS delivery, unattended automated disciplinary decisions, and a replacement for institutional identity providers. AI assistance will remain advisory and require explicit provider configuration.

## 2. Architecture

The application will use a modular monolithic Django architecture:
- Django templates and server-rendered HTML will provide the authenticated SPA-like experience.
- Bootstrap 5, HTML, CSS, JavaScript, and Chart.js will provide responsive dashboards and charts.
- Django URL/view and service modules will implement role workflows and preserve server-side authorization.
- Django ORM and MySQL will store users, timetables, sessions, attendance, leaves, corrections, reports, settings, and audit events.
- Django services will isolate QR generation/validation, GPS checks, attendance calculations, reporting, notifications, and AI integration.
- Background work is performed through Django management commands or a scheduled task adapter in the deployment phase; no separate worker service is required in the initial plan.

The architecture separates presentation, domain services, persistence, and integration boundaries so individual capabilities can be tested without coupling UI code to external providers.

## 3. Technology Stack

**Frontend**
- Language: TypeScript
- Framework/UI: Django templates with Bootstrap 5
- Optional client enhancement: JavaScript/TypeScript modules
- Charts: Chart.js
- Responsive layout: Bootstrap grid, components, and utilities

**Backend**
- Language: Python
- Framework: Django
- Authentication: Django authentication with role-based authorization
- Password handling: Django password hashing and validation
- Database access: Django ORM
- Reports: server-side PDF and Excel generation
- Email: Django email backend
- AI: configurable provider adapter with environment-based settings

**Data**
- Primary database: MySQL
- Local secrets and provider credentials: environment variables
- Report and optional uploaded evidence files: Django media storage; object storage may be selected for production deployment

## 4. Services & Features

### Frontend service: AttendEase Responsive Web UI

**Public and shared**
- Sign-in and sign-out.
- Password reset and secure session handling.
- Responsive navigation for desktop and mobile.
- Accessible form validation and role-specific menus.

**Student dashboard**
- Enrolled courses and today's timetable.
- Attendance percentage, attended/total counts, and risk status.
- Attendance history with course, date, status, and correction state.
- QR/GPS attendance submission with clear success and failure feedback.
- Leave request creation, status tracking, and optional evidence attachments.
- Alerts and configurable AI explanations/summaries.

**Teacher dashboard**
- Assigned timetable and course sessions.
- QR session creation, expiry, and session status.
- Manual attendance entry and correction review.
- Class attendance analytics and alert access.
- Student lists and course-level reports.

**Admin dashboard**
- User, role, department, subject, course, enrollment, room, and timetable CRUD.
- Leave and attendance correction review.
- Attendance calculations and report configuration.
- System settings for GPS thresholds, QR expiry, alert thresholds, email, and AI provider.
- Audit and operational views.

### Backend service: AttendEase Django API

- User and role management.
- Permission checks for every student, teacher, and admin action.
- Timetable-aware session lifecycle.
- Cryptographically signed, short-lived QR tokens bound to the session and expiry time.
- GPS validation using the configured center/radius and server-side validation of submitted coordinates.
- Duplicate/submitted-out-of-order attendance prevention.
- Attendance calculation with configurable present/absent/excused rules.
- Leave approval and attendance correction state machines.
- PDF and Excel export.
- Alert rules and notification delivery.
- Optional parent email notifications.
- Configurable provider adapter for AI summaries and explanations.
- Audit logging for authentication, role changes, corrections, and report/export operations.

## 5. Data Model & Storage

### Core entities
- **User**: identity, password, profile, active status, and role assignments.
- **Role/RoleAssignment**: Student, Teacher, Admin and future permission sets.
- **Department**: organizational grouping.
- **Subject**: subject code/name and department.
- **Room**: room identity, optional GPS latitude/longitude, and radius.
- **CourseOffering**: subject, department, term, assigned teacher, and enrolled students.
- **Enrollment**: student-to-course membership.
- **TimetableSlot**: course, day/time, room, recurrence, and effective dates.
- **AttendanceSession**: course, teacher, timetable slot, start/expiry time, and optional QR/GPS settings.
- **AttendanceRecord**: student, session, status, source, submitted location, timestamps, and verification outcome.
- **LeaveRequest**: student, course/session range, reason, evidence, status, reviewer, and decision.
- **CorrectionRequest**: student, original record, requested status/reason, status, reviewer, and audit trail.
- **Alert**: student/course, alert type, threshold result, delivery state, and timestamps.
- **ReportJob**: owner, scope, format, parameters, status, file location, and audit metadata.
- **AIInteraction**: authorized user, prompt summary, provider metadata, and response; no sensitive raw location or credentials persisted unnecessarily.
- **AuditEvent**: actor, action, entity, before/after metadata, and timestamp.

### Storage rules
- Use MySQL for all transactional and report query data.
- Use Django migrations for every schema change.
- Apply foreign keys, uniqueness constraints, indexes for course/session/student/date queries, and immutable audit records where appropriate.
- Store timestamps in UTC and convert to the institutional timezone for display.
- Store report files and optional leave evidence outside the database.
- Use environment variables for database credentials and external integrations.
- Never place QR secrets, AI credentials, email credentials, or GPS trust settings in source control.

## 6. Design System & UI

**Component Library**: Bootstrap 5 with Django template components

- Use Bootstrap 5 cards, tables, forms, modals, badges, alerts, tabs, pagination, offcanvas navigation, and responsive utilities.
- Establish a shared base template, navigation partial, page-header partial, table partial, toast/alert partial, and form field rendering pattern.
- Use an accessible institutional color palette with clear contrast, visible focus states, and status colors that do not rely on color alone.
- Maintain consistent typography and spacing across all role dashboards.
- Dashboard layouts use summary cards, a primary content card/table, chart panels, and a compact alert column on larger screens.
- Mobile layouts collapse navigation, tables into responsive patterns, and action menus into accessible controls.
- Forms include inline validation, explicit required fields, cancellation paths, and success/error feedback.
- Chart labels and legends must include text alternatives and data values where practical.
- QR actions use a high-contrast, unexpired session state and server-generated status messaging.
- All pages must support keyboard navigation and semantic landmarks.

## 7. Security & Access Control

- Require authentication for protected views and APIs.
- Define explicit Student, Teacher, and Admin authorization policies.
- Enforce object-level authorization in Django; do not rely only on hidden UI controls.
- Use Django CSRF protection, secure password validation, and server-side session controls.
- Apply secure cookie, HTTPS, host, and proxy settings for production.
- Validate uploaded evidence and limit file type and size.
- Avoid logging secrets, credentials, coordinates where not operationally required, or complete AI prompts.
- Add Django security middleware and dependency update checks.
- Implement rate limiting for sign-in and QR submission paths.
- Bind QR values to session and expiry; do not accept a token after session close or expected expiry.
- Validate GPS coordinates server-side against the course room/radius setting and reject implausible submissions.
- Record every correction, leave decision, role change, report export, and QR state change in the audit log.
- Use least-privilege MySQL credentials and production secret management.

## 8. Testing Strategy

- Unit tests for attendance calculations, threshold rules, expiry logic, GPS radius validation, QR integrity, role permissions, and leave/correction state transitions.
- Django model and migration tests for constraints and relational behavior.
- View/form tests for authentication, authorization, validation, pagination, and role isolation.
- Integration tests for timetable-to-session creation and attendance submission.
- Report tests for PDF/Excel structure and expected totals.
- Email tests using Django's locmem backend.
- AI adapter tests using deterministic mock providers; no live provider call in ordinary test runs.
- Security tests for CSRF, unauthorized object access, duplicate submission, replayed QR tokens, expired tokens, file upload validation, and role escalation.
- Browser smoke tests for the three dashboards, forms, mobile navigation, and chart rendering.
- Database test configuration with MySQL-compatible behavior.
- CI gates for migrations, test suite, static checks, and secure dependency checks.

## 9. Deployment & Operations

- Provide a local `.env.example` and a settings module that separates local, test, and production configuration.
- Run Django migrations during deployment.
- Serve static assets through Django collectstatic and a production static file strategy.
- Deploy Django behind a supported WSGI/ASGI server and HTTPS reverse proxy or platform service.
- Use managed MySQL or an explicitly provisioned MySQL-compatible service.
- Add application health and readiness endpoints.
- Store logs centrally where the deployment platform supports it.
- Configure database backups and restore verification.
- Configure parent email only when institution-approved settings are present.
- Make AI provider selection and credentials optional; without configuration, the assistant should explain unavailable status rather than fabricate output.
- Document environment variables, database setup, migrations, seed data, tests, reports, and scheduled jobs.

## 10. Implementation Phases

**Phase 1 — Foundation**
- Create Django project structure and MySQL configuration.
- Add custom user/role model or role assignments.
- Add core migrations and seed fixtures for local development.
- Configure settings, authentication, CSRF, security headers, and base templates.
- Deliver login and role-based landing pages.
- Exit criteria: migrations pass, roles are enforced, and MySQL-backed login works.

**Phase 2 — Institutional and timetable data**
- Implement department, subject, course, room, enrollment, and timetable CRUD.
- Implement Admin dashboard and timetable views.
- Add server-side filtering and validation.
- Exit criteria: Admin can configure an academic schedule and assign students/teachers.

**Phase 3 — QR and attendance**
- Implement attendance sessions, QR generation/validation, expiry, GPS validation, and duplicate prevention.
- Implement Student and Teacher attendance views.
- Implement attendance calculations and history.
- Exit criteria: role-authorized attendance sessions create valid records and reject expired/replayed submissions.

**Phase 4 — Workflows and reporting**
- Implement leave requests and approvals.
- Implement attendance corrections and audit trail.
- Implement PDF and Excel exports.
- Implement alert thresholds and optional parent email notifications.
- Exit criteria: workflows update attendance with audit history and reports reconcile to stored records.

**Phase 5 — Analytics and AI assistant**
- Implement Chart.js dashboards and risk summaries.
- Implement configurable AI provider adapter and assistant UI.
- Add safe fallback behavior when provider configuration or service availability is missing.
- Exit criteria: reports and AI summaries derive from approved server-side data and no decision is silently automated.

**Phase 6 — Hardening and deployment**
- Complete test suite and security review.
- Add CI configuration and deployment documentation.
- Configure backups, health checks, static/media handling, and scheduled operations.
- Run migration, smoke, and restore checks.
- Exit criteria: deployable application passes its test and security gates.

## 11. Acceptance Criteria

- A Student can sign in, view assigned timetable and history, submit valid QR/GPS attendance, request leave, and receive alert/risk information.
- A Teacher can sign in, open an assigned timetable session, start an expiring QR session, view class attendance, and review corrections.
- An Admin can manage users, roles, departments, subjects, rooms, courses, enrollments, timetables, leaves, corrections, alerts, and reports.
- QR submissions fail after expiry, replay, or session mismatch.
- GPS submissions fail outside configured room bounds or when required coordinates are absent.
- Duplicate attendance submissions do not create conflicting records.
- Attendance percentages and report totals reconcile to stored attendance state and configurable rules.
- Leave and correction actions enforce role/ownership rules and preserve audit history.
- PDF and Excel exports contain the requested academic scope and totals.
- Optional parent email delivery is disabled safely when not configured.
- AI output is advisory, provider-configurable, traceable to server data, and never performs an unapproved disciplinary action.
- The application passes migration checks, automated tests, security smoke tests, and responsive dashboard smoke tests.
- Local setup, deployment, backups, and rollback steps are documented.

## 12. Risks & Mitigations

- **QR sharing or replay**: bind tokens to session/expiry, rate limit submissions, reject duplicates, and audit anomalies.
- **GPS spoofing or device limitations**: use server-side radius checks, clear permission messaging, session-level fallback policy, and an auditable verification outcome.
- **Attendance rule disputes**: centralize percentage logic, version rule configuration, and preserve correction/audit history.
- **Parent notification errors**: make email provider configuration optional, retry safely, and expose delivery state.
- **AI hallucination or unsafe advice**: use constrained server-side context, configurable provider adapter, citations or source summaries, and explicit advisory wording.
- **MySQL deployment drift**: use migrations, pinned dependencies, environment-specific settings, and migration tests.
- **Scope growth**: deliver in the numbered phases and avoid provider-specific or native-app work until core acceptance criteria pass.

## 13. Integration Validation

- Django migration state is consistent; `makemigrations --check --dry-run` reports no changes.
- Local migrations apply cleanly with no schema seed or fixture execution.
- `python manage.py check` reports no issues.
- The Django test suite passes 27 tests.
- `python manage.py collectstatic --noinput --clear` completes successfully.
- Live smoke checks return HTTP 200 from `/health/`, `/ready/`, and `/accounts/login/`.
