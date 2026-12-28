# AttendEase Application Specification

## 1. Purpose

AttendEase is a role-aware campus attendance management application. It enables teachers to collect and finalize attendance, students to submit attendance and view their records, and administrators to manage campus data, review workflows, and monitor activity.

The application is designed for a single institution and supports:

- QR-based attendance sessions
- Optional GPS verification
- Manual attendance entry
- Automatic absence and leave excusal
- Leave and correction approval workflows
- PDF and XLSX report generation
- Low-attendance alerts and optional parent notifications
- Immutable operational audit events
- Optional advisory AI attendance summaries

The system must make attendance status accurate and auditable without relying on browser-side checks as the sole source of truth.

## 2. Technology and Deployment

- Backend: Django 5 with the Django ORM and server-rendered templates
- Frontend: HTML, Bootstrap 5, and JavaScript
- Local database: SQLite
- Deployment database: MySQL 8.4, or SQLite for a small single-server site (explicit `DB_PROVIDER=sqlite`)
- Report formats: PDF and XLSX
- Static files: Django or Whitenoise with collected static assets
- Application server: Gunicorn
- Local deployment: Docker Compose
- Time zone: Institution-configurable through `INSTITUTION_TIME_ZONE`

Production deployments must use HTTPS, MySQL (or explicitly selected SQLite), secure cookies, a strong Django secret, explicit allowed hosts, and a managed environment for credentials.

## 3. Users and Roles

### 3.1 Student

A student:

- Belongs to one or more course offerings
- Submits QR attendance only for courses in which they are enrolled
- Views only their own attendance history
- Creates leave requests for enrolled courses
- Requests corrections for their own attendance records
- Downloads only reports they own
- Can receive low-attendance alerts

### 3.2 Teacher

A teacher:

- Is assigned to one or more course offerings
- Starts sessions only for their assigned courses
- Views, closes, and manually updates sessions only for their assigned courses
- Reviews leave and correction requests for their courses
- Generates reports limited to their assigned courses
- Views course-level and student-attendance activity permitted by their role

### 3.3 Administrator

An administrator:

- Has all teacher-level course access
- Manages campus reference data through Django Admin
- Creates and assigns departments, subjects, rooms, course offerings, enrollments, and timetable slots
- Reviews leave and correction requests across the institution
- Views institution-level dashboards and reports
- Configures institutional settings exposed through Django Admin
- May access the Django Admin interface

Superusers are treated as administrators for authorization purposes.

## 4. Core Campus Model

### 4.1 Department

A department has a unique name and code. Subjects and course offerings belong to a department.

### 4.2 Subject

A subject has a department, unique code, and display name.

### 4.3 Room

A room has a unique name and optional geographic coordinates:

- Latitude: -90 to 90
- Longitude: -180 to 180
- Radius: 10 to 5000 meters

Rooms may be used by timetable slots and attendance sessions.

### 4.4 Course Offering

A course offering represents one subject, term, section, department, and teacher combination.

Rules:

- Department must match the subject department
- Teacher must have the teacher role
- Subject, term, and section must be unique together
- Inactive courses cannot be used for new sessions or requests

### 4.5 Enrollment

An enrollment connects a student to a course offering.

Rules:

- One student can have only one enrollment per course
- Only student accounts may be enrolled
- Attendance and workflow access require a valid enrollment

### 4.6 Timetable Slot

A timetable slot defines a recurring scheduled class:

- Course
- Room
- Day of week
- Start time
- End time
- Effective date range
- Active status

The end time must be after the start time. An optional effective end date cannot precede the effective start date.

## 5. Authentication and Account Access

The application must support:

- Username or email login
- Password reset
- Logout
- Session expiration
- Role-based route protection
- CSRF protection for state-changing requests

Login is rate-limited. Login with email must resolve the associated unique user account.

Only active accounts may access role-protected views. Account roles determine dashboard and operation permissions.

Production sessions must use secure, HTTP-only, same-site cookies and should expire after eight hours or at browser close.

## 6. Dashboards

### 6.1 Role Routing

After login, the application routes users to the dashboard matching their role:

- Student to the student dashboard
- Teacher to the teacher dashboard
- Administrator or superuser to the administrator dashboard

Unauthorized role access must return HTTP 403.

### 6.2 Student Dashboard

The student dashboard shows:

- Today's scheduled classes for enrolled courses
- Overall attendance percentage
- Recent attendance records
- Courses with low attendance
- Unread alerts
- Number of active enrolled courses

Attendance percentage treats present and late as attended and excludes excused records from the denominator.

### 6.3 Teacher Dashboard

The teacher dashboard shows only the teacher's courses:

- Sessions started today
- Present count for each session
- Enrolled student count
- Pending correction requests
- Course attendance percentages
- Total students across assigned courses

### 6.4 Administrator Dashboard

The administrator dashboard shows institution-wide:

- Active student count
- Active teacher count
- Active course count
- Pending leave requests
- Pending correction requests
- Number of sessions started today
- Recent sessions
- Recent audit events

## 7. Attendance Sessions

### 7.1 Creating a Session

Teachers and administrators may create an attendance session. A teacher may select only active courses assigned to them. An administrator may select active courses and may start a session for the course teacher.

A session includes:

- Course
- Teacher
- Room
- Optional timetable slot
- Start time
- Expiry time
- Status
- GPS requirement
- Unique nonce

The requested duration must be from 1 to 60 minutes. The institution QR lifetime setting is the preselected default.

The selected timetable slot, if present, must belong to the selected course.

### 7.2 Session Status

Sessions have three states:

| State | Meaning |
|---|---|
| Open | Accepting check-ins and not past its expiry time |
| Closed | Finalized manually by an authorized teacher or administrator |
| Expired | Reached expiry and finalized by the scheduled expiration process |

The session's displayed open state must also verify that its expiry time is in the future.

### 7.3 Session QR Code

The session detail page displays a PNG QR code containing a signed check-in URL.

The signed token must include:

- Session identifier
- Session nonce
- Exact session expiry timestamp

The token must be cryptographically invalid after signature failure or tampering, and must expire in accordance with session validity.

The application must reject tokens for:

- Unknown sessions
- Changed session nonce
- Changed expiry timestamp
- Expired sessions
- Closed sessions
- Invalid or malformed signatures

### 7.4 Student QR Check-In

The student check-in flow must:

1. Require an authenticated student account
2. Validate the signed token
3. Confirm the session is open
4. Confirm the student is enrolled in the session course
5. Optionally validate browser coordinates against the session room
6. Create exactly one attendance record for the student and session

Successful check-ins create a present record from the QR source.

The browser location is advisory. Server-side distance verification is required whenever GPS is required.

GPS validation must:

- Require both latitude and longitude
- Restrict coordinates to valid geographic ranges
- Require configured room coordinates
- Calculate distance using the room coordinates and radius
- Reject coordinates outside the room radius
- Record whether location verification succeeded

If GPS is not required by the session, optional coordinates may still be recorded and verified when room coordinates are available.

### 7.5 Replay and Duplicate Protection

A student must have at most one attendance record per session. Duplicate, replayed, or concurrent submissions must fail with an existing-record message and must not create a second record.

### 7.6 Manual Entry

Teachers and administrators may manually enter or update initial status while the session is open.

Manual entry allows:

- Present
- Late
- Absent
- Excused

Manual entry is limited to enrolled students. A duplicate manual record must be rejected. Later changes must use the correction workflow rather than direct manual editing.

### 7.7 Closing or Expiring a Session

When a session is closed or expires:

1. The session status becomes closed or expired
2. The closed or expired time is recorded
3. Every enrolled student without a record receives an attendance record
4. Students with approved leave on the session date are marked excused
5. Other students are marked absent
6. An audit event is created

Existing records must not be overwritten during this process.

Closing is authorized for the assigned teacher or an administrator. The scheduled `close_expired_sessions` command performs expiration finalization periodically, for example once per minute.

### 7.8 Deleting a Session

The assigned teacher or an administrator may delete a session from the session overview after confirmation. Deletion permanently removes the session, its attendance records, and their correction requests. An audit event keeps the course, start time, and each student's recorded status.

## 8. Attendance Records

Each record contains:

- Session
- Student
- Status
- Source
- Submission time
- Optional latitude
- Optional longitude
- Location verification status
- Verification note

Statuses:

- Present
- Late
- Absent
- Excused

Sources:

- QR check-in
- Manual teacher entry
- Approved correction
- Approved leave

One record per student per session is mandatory.

## 9. Attendance History and Summaries

Students can filter their own attendance history by course and status.

The system calculates course and overall attendance as:

- Attended count: Present plus Late
- Denominator: All records except Excused
- Percentage: Attended divided by denominator, rounded to one decimal place
- At-risk: Percentage is below the configured low-attendance threshold

No eligible records produce zero percent rather than a misleading division result. The UI may distinguish zero records from zero percent.

## 10. Leave Workflow

### 10.1 Leave Request Creation

Students may submit a leave request for an active course in which they are enrolled.

A request includes:

- Course
- Start date
- End date
- Reason
- Optional evidence file

The end date cannot precede the start date. Evidence is optional.

Evidence files must:

- Be PDF, JPG, JPEG, or PNG
- Be no larger than 5 MB
- Match the declared file type by file signature

Invalid evidence must be rejected.

### 10.2 Leave Review

Authorized teachers review leave requests for their courses. Administrators may review leave requests across courses.

The reviewer may approve or reject with an optional note.

Approval or rejection must:

- Be atomic
- Be usable only once
- Record reviewer and decision time
- Create an immutable audit event

Approval excuses matching existing attendance records in the leave date range. Excused records must use the leave source and verification note.

## 11. Correction Workflow

### 11.1 Correction Request Creation

Students may request a correction only for their own attendance records.

A request includes:

- Attendance record
- Requested status
- Reason

A student cannot have more than one pending correction request for the same record.

### 11.2 Correction Review

Teachers review corrections for their courses. Administrators may review corrections across courses.

On approval:

- The attendance record status is changed
- The record source becomes Correction
- The correction status becomes Approved
- Reviewer and decision time are recorded
- Low-attendance alerts are refreshed
- An audit event is written

On rejection:

- The attendance record remains unchanged
- The correction status becomes Rejected
- Reviewer and decision time are recorded
- An audit event is written

Correction decisions must be atomic and single-use.

## 12. Reports

### 12.1 Report Scope

Students may request only their own records. Teachers may request records only for courses they teach. Administrators may request institution-wide or course-filtered records.

Optional report filters:

- Course
- Start date
- End date

The start date cannot be after the end date.

Reports include only closed or expired sessions.

### 12.2 Report Formats

PDF reports must include:

- Report title
- Student
- Course
- Session date
- Status
- Source
- Summary counts and attendance percentage

XLSX reports must include:

- Student
- Student number
- Course
- Session date
- Status
- Source
- Location-verification status
- Summary counts and attendance percentage

### 12.3 Report Storage and Access

Generated reports must be retained in media storage and associated with an owner. Each report job records owner, scope, format, date range, status, file, and creation time.

Report downloads must be owner-only. Owners receive a download link for their own reports.

Every export and download must create an audit event.

## 13. Alerts and Parent Notifications

The system refreshes low-attendance alerts for a student:

- When a dashboard or course summary is viewed
- When a correction is approved

An alert is created once per student, course, and low-attendance kind unless explicitly deleted or changed. The alert includes the course, threshold, and measured percentage.

Parent email notifications are opt-in and disabled by default. An institution setting or environment value must enable them, the recipient must have a parent email, and SMTP must be configured.

Notification failure must not block the application or attendance workflow.

## 14. Optional AI Assistant

The assistant provides an advisory, supportive attendance summary.

Rules:

- Disabled by default
- Uses aggregate metrics only
- Must not send names or individual attendance records
- Must not recommend disciplinary action
- Must fall back safely if not configured or unavailable
- Must rate-limit requests
- Must record a prompt summary and response summary for audit purposes

The assistant response is informational and cannot change attendance data or workflow decisions.

## 15. Audit and Security Requirements

Audit events must record:

- Actor, when known
- Action
- Entity type
- Entity identifier
- Relevant metadata
- Timestamp

Required audited actions include login, logout, session creation, manual entry, session close or expiry, session deletion, QR submission, leave submission and decision, correction submission and decision, report export and download.

Audit events are immutable:

- Existing audit events cannot be updated
- Existing audit events cannot be deleted

Other security requirements:

- Password validators require a minimum of 10 characters and reject common, similar, and entirely numeric passwords
- Login is rate-limited to 10 attempts per 60 seconds
- QR check-in is rate-limited to 12 attempts per 60 seconds
- AI requests are rate-limited to 10 requests per 60 seconds
- State-changing operations require POST
- Logout requires POST
- CSRF protection is enabled
- X-frame protection is enabled with `DENY`
- MIME sniffing and referrer leakage protections are enabled
- Django Admin and all report evidence storage require appropriate access

## 16. Operational Configuration

Supported environment settings include:

| Setting | Purpose | Default |
|---|---|---|
| `DJANGO_DEBUG` | Enables local development behavior | `true` |
| `DJANGO_SECRET_KEY` | Django signing and cryptographic secret | Local-only placeholder |
| `DJANGO_ALLOWED_HOSTS` | Host validation | `localhost,127.0.0.1` |
| `CSRF_TRUSTED_ORIGINS` | Trusted HTTPS origins | Empty |
| `INSTITUTION_TIME_ZONE` | Institutional timezone | `UTC` |
| `MYSQL_HOST` | Selects MySQL when configured | Empty |
| `MYSQL_DATABASE` | Database name | `attendease` |
| `MYSQL_USER` | Database user | `attendease` |
| `MYSQL_PASSWORD` | Database password | Required in production with MySQL |
| `QR_SESSION_TTL_SECONDS` | Default QR lifetime | `300` |
| `ATTENDANCE_GPS_REQUIRED` | GPS default for new sessions | `false` |
| `LOW_ATTENDANCE_THRESHOLD` | Low-attendance warning percentage | `75` |
| `PARENT_EMAIL_NOTIFICATIONS` | Parent email opt-in | `false` |
| `EMAIL_BACKEND` | Django email backend | Console backend |
| `AI_PROVIDER` | Optional AI provider | `none` |
| `AI_ENDPOINT` | OpenAI-compatible API endpoint | Empty |
| `AI_API_KEY` | AI provider credential | Empty |
| `AI_MODEL` | AI model identifier | `configured-model` |

Database-backed system settings may override the low-attendance threshold, QR lifetime, default GPS requirement, parent email opt-in, and AI provider.

Validation ranges:

- QR lifetime: 60 to 3600 seconds
- Low-attendance threshold: 0 to 100 percent
- GPS and parent-email settings: boolean values
- AI provider: `none` or `openai-compatible`

## 17. Health and Readiness

The application must expose:

- `GET /health/`: application liveness
- `GET /ready/`: database readiness

Health must report service and timestamp. Readiness must execute a database query and return HTTP 503 when the database is unavailable.

## 18. Scheduled Operations

The deployment must run `close_expired_sessions` periodically, at most every few minutes.

The command must:

- Find open sessions whose expiry time has passed
- Lock each session before processing
- Avoid double-processing concurrent runs
- Mark missing enrolled students absent or excused
- Mark the session expired
- Create an immutable audit event
- Report the number of expired sessions

Database migrations and the cache table must be initialized before routing production traffic.

## 19. Reliability and Error Handling

- Workflow decisions must use transactions
- Database uniqueness constraints must prevent duplicate attendance records and enrollments
- Record creation must handle concurrent submissions safely
- Session closing and expiry must handle concurrent workers safely
- Configuration overrides must fall back safely to environment defaults
- AI and parent-email failures must not block core attendance operations
- Invalid signatures, roles, scopes, dates, evidence, and coordinates must produce clear validation messages
- Export failures must not expose unrelated records

## 20. Data Retention

MySQL and media storage must be backed up independently. Restoration procedures must be tested before release.

Database migrations must be deployed as a single release step before traffic is routed to the updated application.

Production secrets must not be stored in source control. Evidence files and report files must be retained with appropriate storage permissions.

## 21. Acceptance Criteria

The implementation is acceptable when:

1. Users can only access functionality permitted by their role
2. A teacher can create a QR session and close it
3. An enrolled student can submit attendance exactly once
4. GPS-required sessions reject missing or out-of-radius coordinates
5. Closing or expiry marks missing students absent or excused where leave is approved
6. Leave and correction decisions are transactionally single-use and audited
7. Approved leave changes matching existing attendance records
8. Approved correction changes the target record and source
9. Student, teacher, and administrator reports respect role scope
10. Report downloads are accessible only to the owner
11. Attendance percentages and low-attendance alerts use the specified status rules
12. Audit events cannot be modified or deleted
13. Health and readiness endpoints respond correctly
14. Evidence, passwords, secrets, sessions, QR tokens, and state-changing routes meet the security rules
15. The application passes its automated test suite and Django system checks
