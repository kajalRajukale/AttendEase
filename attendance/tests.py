from datetime import timedelta
from io import StringIO
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.core.exceptions import ValidationError
from django.db.models import ProtectedError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from attendance.models import (
    AttendanceRecord,
    AttendanceSession,
    AuditEvent,
    CourseOffering,
    CorrectionRequest,
    Department,
    Enrollment,
    LeaveRequest,
    Room,
    SystemSetting,
    Subject,
    validate_evidence_file,
)
from attendance.services.attendance import attendance_summary, close_session, submit_attendance, verify_location
from attendance.services.configuration import gps_required_by_default, low_attendance_threshold, qr_ttl_seconds
from attendance.services.qr import create_session_token, verify_session_token
from attendance.services.reports import build_excel, build_pdf, report_totals
from attendance.services.workflows import decide_correction, decide_leave

User = get_user_model()


class CampusFixtureMixin:
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_user(username="admin", email="admin@example.edu", password="StrongPass123!", role=User.Role.ADMIN, is_staff=True, is_superuser=True)
        self.teacher = User.objects.create_user(username="teacher", email="teacher@example.edu", password="StrongPass123!", role=User.Role.TEACHER)
        self.student = User.objects.create_user(username="student", email="student@example.edu", password="StrongPass123!", role=User.Role.STUDENT, student_number="S-1")
        self.other_student = User.objects.create_user(username="student2", email="student2@example.edu", password="StrongPass123!", role=User.Role.STUDENT, student_number="S-2")
        self.department = Department.objects.create(name="Science", code="SCI")
        self.subject = Subject.objects.create(department=self.department, name="Biology", code="BIO101")
        self.room = Room.objects.create(name="Room 1", latitude=12.971600, longitude=77.594600, radius_meters=150)
        self.course = CourseOffering.objects.create(subject=self.subject, department=self.department, term="2026", section="A", teacher=self.teacher)
        Enrollment.objects.create(course=self.course, student=self.student)
        Enrollment.objects.create(course=self.course, student=self.other_student)
        self.session = AttendanceSession.objects.create(
            course=self.course,
            teacher=self.teacher,
            room=self.room,
            started_at=timezone.now(),
            expires_at=timezone.now() + timedelta(minutes=5),
            requires_location=True,
        )


class AttendanceServiceTests(CampusFixtureMixin, TestCase):
    def test_summary_excludes_excused_and_calculates_risk(self):
        summary = attendance_summary(["present", "late", "absent", "excused"], threshold=75)
        self.assertEqual(summary, {"attended": 2, "total": 3, "percentage": 66.7, "at_risk": True})

    def test_gps_coordinates_are_checked_against_room_radius(self):
        self.assertTrue(verify_location(self.room, 12.97161, 77.59461))
        with self.assertRaises(ValidationError):
            verify_location(self.room, 13.01, 77.59)
        with self.assertRaises(ValidationError):
            verify_location(self.room, 121, 190)
        with self.assertRaises(ValidationError):
            verify_location(self.room, None, None)

    def test_qr_token_is_signed_session_bound_and_expiring(self):
        token = create_session_token(self.session)
        self.assertEqual(verify_session_token(token).pk, self.session.pk)
        with self.assertRaises(ValidationError):
            verify_session_token(token + "tampered")
        self.session.status = AttendanceSession.State.CLOSED
        self.session.save(update_fields=["status"])
        with self.assertRaises(ValidationError):
            verify_session_token(token)

    def test_expired_session_qr_is_rejected(self):
        token = create_session_token(self.session)
        self.session.expires_at = timezone.now() - timedelta(seconds=1)
        self.session.save(update_fields=["expires_at"])
        with self.assertRaises(ValidationError):
            verify_session_token(token)

    def test_checkin_requires_enrollment_location_and_prevents_replay(self):
        token = create_session_token(self.session)
        record = submit_attendance(
            student=self.student,
            token=token,
            latitude="12.97161",
            longitude="77.59461",
        )
        self.assertEqual(record.status, AttendanceRecord.Status.PRESENT)
        self.assertTrue(record.location_verified)
        with self.assertRaises(ValidationError):
            submit_attendance(student=self.student, token=token, latitude="12.97161", longitude="77.59461")
        outsider = User.objects.create_user(username="outsider", password="StrongPass123!", role=User.Role.STUDENT)
        with self.assertRaises(ValidationError):
            submit_attendance(student=outsider, token=token, latitude="12.97161", longitude="77.59461")

    def test_close_session_marks_remaining_enrolled_students_absent_and_audits(self):
        submit_attendance(student=self.student, token=create_session_token(self.session), latitude="12.97161", longitude="77.59461")
        close_session(self.session, self.teacher)
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, AttendanceSession.State.CLOSED)
        self.assertEqual(self.session.records.get(student=self.other_student).status, AttendanceRecord.Status.ABSENT)
        self.assertTrue(AuditEvent.objects.filter(action="attendance.session_closed").exists())

    def test_approved_leave_excuses_existing_and_future_session_records(self):
        record = AttendanceRecord.objects.create(session=self.session, student=self.student, status=AttendanceRecord.Status.ABSENT)
        leave = LeaveRequest.objects.create(
            student=self.student,
            course=self.course,
            start_date=timezone.localtime(self.session.started_at).date(),
            end_date=timezone.localtime(self.session.started_at).date(),
            reason="Approved leave",
        )
        decide_leave(leave_request=leave, reviewer=self.teacher, approve=True)
        record.refresh_from_db()
        self.assertEqual(record.status, AttendanceRecord.Status.EXCUSED)
        self.assertEqual(record.source, AttendanceRecord.Source.LEAVE)
        close_session(self.session, self.teacher)
        self.assertEqual(self.session.records.get(student=self.student).status, AttendanceRecord.Status.EXCUSED)
        self.assertTrue(AuditEvent.objects.filter(action="attendance.excused_by_leave").exists())

    def test_teacher_cannot_close_another_teachers_session(self):
        other_teacher = User.objects.create_user(username="other", password="StrongPass123!", role=User.Role.TEACHER)
        with self.assertRaises(ValidationError):
            close_session(self.session, other_teacher)


class WorkflowTests(CampusFixtureMixin, TestCase):
    def test_leave_decision_is_single_use_and_audited(self):
        leave = LeaveRequest.objects.create(student=self.student, course=self.course, start_date=timezone.localdate(), end_date=timezone.localdate(), reason="Medical appointment")
        decide_leave(leave_request=leave, reviewer=self.teacher, approve=True, note="Approved")
        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveRequest.State.APPROVED)
        self.assertEqual(leave.reviewer, self.teacher)
        self.assertTrue(AuditEvent.objects.filter(action="leave.approved", entity_id=str(leave.pk)).exists())
        with self.assertRaises(ValidationError):
            decide_leave(leave_request=leave, reviewer=self.teacher, approve=False)

    def test_correction_approval_updates_record_and_preserves_audit(self):
        record = AttendanceRecord.objects.create(session=self.session, student=self.student, status=AttendanceRecord.Status.ABSENT, source=AttendanceRecord.Source.MANUAL)
        correction = CorrectionRequest.objects.create(student=self.student, record=record, requested_status=AttendanceRecord.Status.PRESENT, reason="Was in class")
        decide_correction(correction=correction, reviewer=self.teacher, approve=True)
        record.refresh_from_db()
        correction.refresh_from_db()
        self.assertEqual(record.status, AttendanceRecord.Status.PRESENT)
        self.assertEqual(record.source, AttendanceRecord.Source.CORRECTION)
        self.assertEqual(correction.status, CorrectionRequest.State.APPROVED)
        audit = AuditEvent.objects.get(action="attendance.correction_approved")
        self.assertEqual(audit.metadata["before"], AttendanceRecord.Status.ABSENT)
        with self.assertRaises(ValidationError):
            audit.delete()

    def test_report_outputs_have_valid_headers_and_nonempty_content(self):
        AttendanceRecord.objects.create(session=self.session, student=self.student, status=AttendanceRecord.Status.PRESENT)
        rows = list(AttendanceRecord.objects.select_related("student", "session__course__subject"))
        spreadsheet = build_excel(rows)
        self.assertTrue(spreadsheet.getvalue().startswith(b"PK"))
        pdf = build_pdf(rows)
        self.assertTrue(pdf.getvalue().startswith(b"%PDF"))
        self.assertEqual(report_totals(rows)["attendance_percentage"], 100)


class AccessAndViewTests(CampusFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.client = Client()

    def test_dashboard_redirects_to_role_and_isolates_roles(self):
        response = self.client.get(reverse("student_dashboard"))
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse("student_dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("teacher_dashboard")).status_code, 403)
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(reverse("teacher_dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("student_dashboard")).status_code, 403)

    def test_login_accepts_email_and_records_audit(self):
        response = self.client.post(reverse("login"), {"username": self.student.email, "password": "StrongPass123!"})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(AuditEvent.objects.filter(action="auth.login", actor=self.student).exists())

    def test_student_cannot_review_another_students_attendance(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse("attendance_history")).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 403)

    def test_role_pages_and_open_session_render(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("leave_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("correction_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("report_list")).status_code, 200)
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(reverse("attendance_session_create")).status_code, 200)
        response = self.client.get(reverse("attendance_session_detail", args=[self.session.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertIn("data:image/png;base64,", response.content.decode())

    def test_password_reset_page_and_csrf_protected_logout(self):
        self.assertEqual(self.client.get(reverse("password_reset")).status_code, 200)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.student)
        self.assertEqual(csrf_client.post(reverse("logout")).status_code, 403)

    def test_health_and_readiness_are_live(self):
        self.assertEqual(self.client.get(reverse("health")).json()["status"], "healthy")
        self.assertEqual(self.client.get(reverse("readiness")).json()["status"], "ready")

    def test_report_download_is_owner_only(self):
        from attendance.models import ReportJob
        job = ReportJob.objects.create(owner=self.student, format=ReportJob.Format.PDF)
        self.client.force_login(self.other_student)
        self.assertEqual(self.client.get(reverse("report_download", args=[job.pk])).status_code, 404)

    def test_qr_checkin_view_records_attendance_and_rejects_replay(self):
        self.client.force_login(self.student)
        token = create_session_token(self.session)
        response = self.client.get(reverse("attendance_submit"), {"token": token})
        self.assertContains(response, "data-location-form")
        self.assertContains(response, "data-latitude")
        response = self.client.post(reverse("attendance_submit"), {
            "token": token,
            "latitude": "12.97161",
            "longitude": "77.59461",
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(AttendanceRecord.objects.filter(session=self.session, student=self.student).exists())
        response = self.client.post(reverse("attendance_submit"), {
            "token": token,
            "latitude": "12.97161",
            "longitude": "77.59461",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(AttendanceRecord.objects.filter(session=self.session, student=self.student).count(), 1)

    def test_student_leave_request_and_teacher_review_flow(self):
        self.client.force_login(self.student)
        date_text = timezone.localdate().isoformat()
        response = self.client.post(reverse("leave_create"), {
            "course": self.course.pk,
            "start_date": date_text,
            "end_date": date_text,
            "reason": "Family commitment",
        })
        self.assertEqual(response.status_code, 302)
        leave = LeaveRequest.objects.get(student=self.student)
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(reverse("leave_review", args=[leave.pk])).status_code, 200)
        response = self.client.post(reverse("leave_review", args=[leave.pk]), {"decision": "approve", "reviewer_note": "Approved"})
        self.assertEqual(response.status_code, 302)
        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveRequest.State.APPROVED)

    def test_student_correction_request_and_teacher_review_flow(self):
        record = AttendanceRecord.objects.create(session=self.session, student=self.student, status=AttendanceRecord.Status.ABSENT)
        self.client.force_login(self.student)
        response = self.client.post(reverse("correction_create"), {
            "record": record.pk,
            "requested_status": AttendanceRecord.Status.PRESENT,
            "reason": "I attended the full class",
        })
        self.assertEqual(response.status_code, 302)
        correction = CorrectionRequest.objects.get(record=record)
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(reverse("correction_review", args=[correction.pk])).status_code, 200)
        response = self.client.post(reverse("correction_review", args=[correction.pk]), {"decision": "approve", "reviewer_note": ""})
        self.assertEqual(response.status_code, 302)
        record.refresh_from_db()
        self.assertEqual(record.status, AttendanceRecord.Status.PRESENT)

    def test_report_export_and_owner_download(self):
        AttendanceRecord.objects.create(session=self.session, student=self.student, status=AttendanceRecord.Status.PRESENT)
        self.client.force_login(self.student)
        with TemporaryDirectory() as media_dir, override_settings(MEDIA_ROOT=media_dir):
            response = self.client.post(reverse("report_create"), {"course": self.course.pk, "format": "xlsx"})
            self.assertEqual(response.status_code, 200)
            self.assertIn("spreadsheetml", response["Content-Type"])
            job = self.student.report_jobs.get()
            download = self.client.get(reverse("report_download", args=[job.pk]))
            self.assertEqual(download.status_code, 200)
            self.assertTrue(download.content.startswith(b"PK"))

    def test_admin_role_can_access_django_admin(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)


class EmailAndUploadTests(CampusFixtureMixin, TestCase):
    def test_locmem_email_backend_does_not_send_without_opt_in(self):
        from django.test import override_settings
        from attendance.services.integrations import send_parent_notification

        with override_settings(PARENT_EMAIL_NOTIFICATIONS=False):
            self.student.parent_email = "parent@example.edu"
            self.assertFalse(send_parent_notification(self.student, "Test", "Test message"))

    def test_evidence_file_validation_rejects_large_files(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        invalid = SimpleUploadedFile("proof.pdf", b"x" * (5 * 1024 * 1024 + 1), content_type="application/pdf")
        with self.assertRaises(ValidationError):
            validate_evidence_file(invalid)
        mismatched = SimpleUploadedFile("proof.pdf", b"not a pdf")
        with self.assertRaises(ValidationError):
            validate_evidence_file(mismatched)

    def test_database_settings_override_safe_environment_defaults(self):
        SystemSetting.objects.create(key=SystemSetting.Key.ATTENDANCE_THRESHOLD, value="68")
        SystemSetting.objects.create(key=SystemSetting.Key.QR_TTL, value="120")
        self.assertEqual(low_attendance_threshold(), 68)
        self.assertEqual(qr_ttl_seconds(), 120)

    def test_system_setting_validates_threshold_and_qr_expiry(self):
        setting = SystemSetting(key=SystemSetting.Key.QR_TTL, value="30")
        with self.assertRaises(ValidationError):
            setting.full_clean()


class QrDeliveryTests(CampusFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.session.requires_location = False
        self.session.save()
        self.send_url = reverse("attendance_session_send", args=[self.session.pk])

    @override_settings(PUBLIC_BASE_URL="http://campus.test:8000")
    def test_teacher_sends_qr_and_student_attends(self):
        self.client.force_login(self.student)
        self.assertNotContains(self.client.get(reverse("student_dashboard")), "Check-in is open")
        self.client.force_login(self.teacher)
        self.assertRedirects(self.client.post(self.send_url), reverse("attendance_session_detail", args=[self.session.pk]))
        self.assertEqual({m.to[0] for m in mail.outbox}, {self.student.email, self.other_student.email})
        self.assertIn("http://campus.test:8000/attendance/check-in/?token=", mail.outbox[0].body)
        self.assertIn("Content-ID: <qr>", mail.outbox[0].message().as_string())

        # The scanned link sends a signed-out student to the login page and back.
        link = next(line for line in mail.outbox[0].body.splitlines() if line.startswith("http")).removeprefix("http://campus.test:8000")
        self.client.logout()
        login = self.client.get(link)
        response = self.client.post(login.url, {"username": "student", "password": "StrongPass123!", "next": link})
        self.assertRedirects(response, link)
        page = self.client.get(link)
        self.assertContains(page, "ATTEND</button>")
        # app.js holds back forms with this attribute until it has a location.
        self.assertNotContains(page, "data-location-form")
        self.assertNotContains(page, ">Token<")
        self.assertContains(self.client.get(reverse("student_dashboard")), "Check-in is open")
        token = page.context["form"].initial["token"]
        self.assertRedirects(self.client.post(reverse("attendance_submit"), {"token": token}), reverse("attendance_history"))
        self.assertEqual(self.session.records.get(student=self.student).status, AttendanceRecord.Status.PRESENT)
        self.assertNotContains(self.client.get(reverse("student_dashboard")), "Check-in is open")
        self.assertRedirects(self.client.get(link), reverse("attendance_history"))

        # Sending again only reaches the student who is still missing.
        mail.outbox.clear()
        self.client.force_login(self.teacher)
        self.client.post(self.send_url)
        self.assertEqual([m.to for m in mail.outbox], [[self.other_student.email]])

    def test_only_the_course_teacher_can_send_and_only_while_open(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.post(self.send_url).status_code, 403)
        self.client.force_login(User.objects.create_user(username="other", email="other@example.edu", password="x", role=User.Role.TEACHER))
        self.assertEqual(self.client.post(self.send_url).status_code, 403)
        close_session(self.session, self.teacher)
        self.client.force_login(self.teacher)
        self.client.post(self.send_url)
        self.session.refresh_from_db()
        self.assertIsNone(self.session.qr_sent_at)
        self.assertEqual(mail.outbox, [])

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.console.EmailBackend")
    def test_send_without_email_configuration_says_so(self):
        self.client.force_login(self.teacher)
        self.assertContains(self.client.post(self.send_url, follow=True), "email is not configured")
        self.session.refresh_from_db()
        self.assertIsNotNone(self.session.qr_sent_at)

    def test_session_page_shows_real_status_of_absent_students(self):
        close_session(self.session, self.teacher)
        self.client.force_login(self.teacher)
        page = self.client.get(reverse("attendance_session_detail", args=[self.session.pk]))
        self.assertContains(page, ">Absent</span>", count=2)
        self.assertNotContains(page, ">Present</span>")

    def test_rate_limit_counts_students_not_the_shared_campus_ip(self):
        for _ in range(12):
            self.client.force_login(self.student)
            self.assertEqual(self.client.post(reverse("attendance_submit"), {"token": "bad"}).status_code, 302)
        self.assertEqual(self.client.post(reverse("attendance_submit"), {"token": "bad"}).status_code, 429)
        self.client.force_login(self.other_student)
        self.assertEqual(self.client.post(reverse("attendance_submit"), {"token": "bad"}).status_code, 302)

    def test_login_is_limited_per_account(self):
        for _ in range(10):
            self.assertEqual(self.client.post(reverse("login"), {"username": "student", "password": "bad"}).status_code, 200)
        self.assertEqual(self.client.post(reverse("login"), {"username": "Student", "password": "bad"}).status_code, 429)
        self.assertEqual(self.client.post(reverse("login"), {"username": "student2", "password": "bad"}).status_code, 200)


class CampusSetupTests(CampusFixtureMixin, TestCase):
    def test_admin_without_superuser_can_add_people_and_enroll_students(self):
        registrar = User.objects.create_user(username="registrar", email="registrar@example.edu", password="x", role=User.Role.ADMIN)
        self.client.force_login(registrar)
        self.assertContains(self.client.get(reverse("admin_dashboard")), "Add teacher")
        form = self.client.get(reverse("admin:attendance_user_add") + "?role=teacher")
        self.assertContains(form, '<option value="teacher" selected>')
        response = self.client.post(reverse("admin:attendance_user_add"), {
            "username": "newteacher", "usable_password": "true", "password1": "StrongPass123!", "password2": "StrongPass123!",
            "email": "newteacher@example.edu", "first_name": "New", "last_name": "Teacher", "role": "teacher",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(User.objects.get(username="newteacher").role, User.Role.TEACHER)
        self.assertContains(self.client.get(reverse("admin:attendance_courseoffering_change", args=[self.course.pk])), "enrollments-0-student")

    def test_leave_evidence_is_limited_to_student_and_reviewers(self):
        from django.core.files.base import ContentFile

        with TemporaryDirectory() as media_dir, override_settings(MEDIA_ROOT=media_dir):
            today = timezone.localdate()
            leave = LeaveRequest(student=self.student, course=self.course, start_date=today, end_date=today, reason="Ill")
            leave.evidence.save("note.pdf", ContentFile(b"%PDF-1.4"))
            url = reverse("leave_evidence", args=[leave.pk])
            for user, status in ((self.student, 200), (self.teacher, 200), (self.other_student, 403)):
                self.client.force_login(user)
                response = self.client.get(url)
                self.assertEqual(response.status_code, status)
                response.close()


class SpecificationTests(CampusFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()

    def test_optional_location_is_recorded_but_never_blocks_checkin(self):
        self.session.requires_location = False
        self.session.save()
        token = create_session_token(self.session)
        with self.assertRaises(ValidationError):
            submit_attendance(student=self.student, token=token, latitude="nan", longitude="10")
        record = submit_attendance(student=self.student, token=token, latitude="13.01", longitude="77.59")
        self.assertFalse(record.location_verified)
        self.assertEqual(float(record.latitude), 13.01)

    def test_sessions_are_finalized_only_once(self):
        self.session.expires_at = timezone.now() - timedelta(seconds=1)
        self.session.save()
        LeaveRequest.objects.create(student=self.student, course=self.course, start_date=timezone.localdate(), end_date=timezone.localdate(), reason="Ill", status=LeaveRequest.State.APPROVED)
        output = StringIO()
        call_command("close_expired_sessions", stdout=output)
        call_command("close_expired_sessions", stdout=output)
        self.assertIn("Expired 1 ", output.getvalue())
        self.assertIn("Expired 0 ", output.getvalue())
        close_session(self.session, self.teacher)  # self.session is stale and still says "open"
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, AttendanceSession.State.EXPIRED)
        self.assertEqual(self.session.records.get(student=self.student).status, AttendanceRecord.Status.EXCUSED)
        self.assertEqual(self.session.records.get(student=self.other_student).status, AttendanceRecord.Status.ABSENT)
        self.assertEqual(AuditEvent.objects.filter(entity_id=str(self.session.pk)).count(), 1)

    def test_audit_events_resist_bulk_changes_and_account_deletion(self):
        AuditEvent.objects.create(actor=self.student, action="x", entity_type="User")
        with self.assertRaises(ValidationError):
            AuditEvent.objects.all().delete()
        with self.assertRaises(ValidationError):
            AuditEvent.objects.update(action="y")
        with self.assertRaises(ProtectedError):
            self.student.delete()

    def test_admin_login_uses_the_rate_limited_page_and_is_audited(self):
        response = self.client.get("/admin/login/?next=/admin/")
        self.assertRedirects(response, reverse("login") + "?next=/admin/")
        self.client.post(reverse("login"), {"username": "admin", "password": "StrongPass123!"})
        self.client.post(reverse("admin:logout"))
        self.assertEqual(list(AuditEvent.objects.filter(actor=self.admin).order_by("pk").values_list("action", flat=True)), ["auth.login", "auth.logout"])

    def test_admin_cannot_edit_attendance_outside_the_workflows(self):
        record = AttendanceRecord.objects.create(session=self.session, student=self.student)
        self.client.force_login(self.admin)
        url = reverse("admin:attendance_attendancerecord_change", args=[record.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url, {"status": "absent"}).status_code, 403)
        for model in ("attendancesession", "leaverequest", "correctionrequest", "reportjob", "auditevent", "aiinteraction"):
            self.assertEqual(self.client.get(reverse(f"admin:attendance_{model}_changelist")).status_code, 200)
            self.assertEqual(self.client.get(reverse(f"admin:attendance_{model}_add")).status_code, 403)

    def test_student_sees_course_summary_and_can_dismiss_alert(self):
        close_session(self.session, self.teacher)
        self.client.force_login(self.student)
        self.assertContains(self.client.get(reverse("attendance_history")), "Low attendance")
        self.client.get(reverse("student_dashboard"))
        alert = self.student.alerts.get()
        self.assertContains(self.client.get(reverse("student_dashboard")), alert.message)
        url = reverse("alert_read", args=[alert.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.post(url)
        self.assertNotContains(self.client.get(reverse("student_dashboard")), alert.message)
        self.client.force_login(self.other_student)
        self.assertEqual(self.client.post(url).status_code, 404)

    def test_dashboards_count_all_pending_requests_and_show_audit(self):
        for _ in range(9):
            LeaveRequest.objects.create(student=self.student, course=self.course, start_date=timezone.localdate(), end_date=timezone.localdate(), reason="Ill")
        self.client.force_login(self.admin)
        page = self.client.get(reverse("admin_dashboard"))
        self.assertContains(page, "<strong>9</strong>")
        self.assertContains(page, "auth.login")
        self.client.force_login(self.teacher)
        self.assertContains(self.client.get(reverse("teacher_dashboard")), "2 students in total")

    def test_gps_default_can_be_switched_off_and_needs_a_located_room(self):
        SystemSetting.objects.create(key=SystemSetting.Key.GPS_REQUIRED, value="true")
        self.client.force_login(self.teacher)
        url = reverse("attendance_session_create")
        self.assertTrue(self.client.get(url).context["form"]["requires_location"].value())
        room = Room.objects.create(name="No location")
        data = {"course": self.course.pk, "room": room.pk, "duration_minutes": 5}
        self.assertContains(self.client.post(url, {**data, "requires_location": "on"}), "no configured location")
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertFalse(AttendanceSession.objects.get(room=room).requires_location)

    def test_session_can_be_closed_and_deleted_from_the_overview(self):
        close, delete = (reverse(f"attendance_session_{name}", args=[self.session.pk]) for name in ("close", "delete"))
        overview = reverse("attendance_session_list")
        other = User.objects.create_user(username="other", email="other@example.edu", password="x", role=User.Role.TEACHER)
        for user in (self.student, other):
            self.client.force_login(user)
            self.assertEqual(self.client.post(delete).status_code, 403)
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(delete).status_code, 405)
        self.assertContains(self.client.get(overview), close)
        self.assertRedirects(self.client.post(close, {"page": "1"}), f"{overview}?page=1")
        detail = self.client.get(reverse("attendance_session_detail", args=[self.session.pk]))
        self.assertNotContains(detail, close)
        self.assertContains(detail, delete)
        page = self.client.get(overview)
        self.assertNotContains(page, close)
        self.assertContains(page, "its 2 attendance records")
        for user, dashboard in ((self.admin, "admin_dashboard"), (self.teacher, "teacher_dashboard")):
            self.client.force_login(user)
            page = self.client.get(reverse(dashboard))
            self.assertContains(page, delete)
            self.assertContains(page, "its 2 attendance records")
        self.assertRedirects(self.client.post(delete, {"page": "//evil.example"}), overview)
        self.assertFalse(AttendanceSession.objects.exists())
        self.assertFalse(AttendanceRecord.objects.exists())
        event = AuditEvent.objects.get(action="attendance.session_deleted")
        self.assertEqual(event.metadata["records"], {str(self.student.pk): "absent", str(self.other_student.pk): "absent"})

    def test_session_duration_can_be_up_to_60_minutes(self):
        SystemSetting.objects.create(key=SystemSetting.Key.QR_TTL, value="120")
        self.client.force_login(self.teacher)
        url = reverse("attendance_session_create")
        self.assertEqual(self.client.get(url).context["form"]["duration_minutes"].value(), 2)
        room = Room.objects.create(name="Long lecture")
        data = {"course": self.course.pk, "room": room.pk}
        for minutes in (0, 61):
            self.assertEqual(self.client.post(url, {**data, "duration_minutes": minutes}).status_code, 200)
        self.assertEqual(self.client.post(url, {**data, "duration_minutes": 60}).status_code, 302)
        session = AttendanceSession.objects.get(room=room)
        self.assertAlmostEqual((session.expires_at - session.started_at).total_seconds(), 3600, delta=5)

    def test_session_overview_lists_own_sessions_and_links_to_details(self):
        AttendanceRecord.objects.create(session=self.session, student=self.student)
        url, detail = reverse("attendance_session_list"), reverse("attendance_session_detail", args=[self.session.pk])
        for user in (self.teacher, self.admin):
            self.client.force_login(user)
            page = self.client.get(url)
            self.assertContains(page, detail)
            self.assertContains(page, "1 / 2")
        page = self.client.get(detail)
        self.assertContains(page, "Attended (1)")
        self.assertContains(page, "Not attended (1)")
        close_session(self.session, self.teacher)
        page = self.client.get(detail)
        self.assertEqual([r.student for r in page.context["attended"]], [self.student])
        self.assertEqual([r.student for r in page.context["not_attended"]], [self.other_student])
        self.assertContains(page, "Not attended (1)")
        self.client.force_login(User.objects.create_user(username="other", email="other@example.edu", password="x", role=User.Role.TEACHER))
        self.assertNotContains(self.client.get(url), detail)
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_invalid_boolean_override_falls_back_to_environment(self):
        SystemSetting.objects.create(key=SystemSetting.Key.GPS_REQUIRED, value="maybe")
        with override_settings(ATTENDANCE_GPS_REQUIRED=True):
            self.assertTrue(gps_required_by_default())

    def test_inactive_course_records_cannot_be_corrected(self):
        record = AttendanceRecord.objects.create(session=self.session, student=self.student)
        CourseOffering.objects.update(is_active=False)
        self.client.force_login(self.student)
        self.client.post(reverse("correction_create"), {"record": record.pk, "requested_status": "late", "reason": "x"})
        self.assertFalse(CorrectionRequest.objects.exists())

    def test_failed_report_is_recorded(self):
        self.client.force_login(self.student)
        with patch("attendance.views.build_pdf", side_effect=RuntimeError("boom")), self.assertLogs("django.request", "ERROR"):
            self.assertRedirects(self.client.post(reverse("report_create"), {"format": "pdf"}), reverse("report_list"))
        self.assertEqual(self.student.report_jobs.get().status, "failed")

    @override_settings(PARENT_EMAIL_NOTIFICATIONS=True, EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend", EMAIL_HOST="smtp.test")
    def test_parent_email_failure_does_not_block_the_dashboard(self):
        self.student.parent_email = "parent@example.edu"
        self.student.save()
        close_session(self.session, self.teacher)
        self.client.force_login(self.student)
        with patch("attendance.services.integrations.send_mail", side_effect=OSError("down")) as send:
            self.assertEqual(self.client.get(reverse("student_dashboard")).status_code, 200)
        send.assert_called_once()
        self.assertIsNone(self.student.alerts.get().delivered_at)


class SeedDemoTests(TestCase):
    def test_seed_demo_is_repeatable_and_gives_each_teacher_a_class_today(self):
        call_command("seed_demo", password="DemoPass-12345", stdout=StringIO())
        call_command("seed_demo", password="Another-12345", stdout=StringIO())
        demo = User.objects.filter(username__startswith="demo-")
        self.assertEqual([demo.filter(role=role).count() for role in ("admin", "teacher", "student")], [2, 3, 10])
        teacher = demo.get(username="demo-teacher2")
        self.assertTrue(teacher.check_password("DemoPass-12345"))
        self.client.force_login(teacher)
        page = self.client.get(reverse("teacher_dashboard"))
        self.assertContains(page, "Take attendance")
        slot = page.context["today_slots"][0]
        self.assertContains(self.client.get(reverse("attendance_session_create"), {"slot": slot.pk}), f'<option value="{slot.pk}" selected>')


class UserCommandTests(TestCase):
    def setUp(self):
        for name in ("anna", "bert"):
            User.objects.create_user(name, f"{name}@example.edu", "Original-12345")

    def passwords(self, password):
        return [user.username for user in User.objects.order_by("username") if user.check_password(password)]

    def test_change_password_for_one_or_all_users(self):
        call_command("change_password", "Changed-12345", "--for", "anna", stdout=StringIO())
        self.assertEqual(self.passwords("Changed-12345"), ["anna"])
        for args in (["Other-12345", "--for", "nobody"], ["Other-12345", "--for", ""], ["short"]):
            with self.subTest(args=args), self.assertRaises(CommandError):
                call_command("change_password", *args, stdout=StringIO())
        self.assertEqual(self.passwords("Original-12345"), ["bert"])
        call_command("change_password", "Everyone-12345", stdout=StringIO())
        self.assertEqual(self.passwords("Everyone-12345"), ["anna", "bert"])

    def test_list_users_never_shows_hashes(self):
        output = StringIO()
        call_command("list_users", "--with-password", stdout=output)
        self.assertIn("anna@example.edu", output.getvalue())
        self.assertIn("set (hashed)", output.getvalue())
        self.assertNotIn(User.objects.get(username="anna").password, output.getvalue())
