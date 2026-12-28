import uuid
from pathlib import Path

from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


def validate_evidence_file(file_obj):
    if file_obj.size > 5 * 1024 * 1024:
        raise ValidationError("Evidence files must be 5 MB or smaller.")
    suffix = Path(file_obj.name).suffix.lower()
    allowed_signatures = {
        ".pdf": (b"%PDF-",),
        ".jpg": (b"\xff\xd8\xff",),
        ".jpeg": (b"\xff\xd8\xff",),
        ".png": (b"\x89PNG\r\n\x1a\n",),
    }
    if suffix not in allowed_signatures:
        raise ValidationError("Upload a PDF, JPG, or PNG file.")
    position = file_obj.tell()
    header = file_obj.read(8)
    file_obj.seek(position)
    if not any(header.startswith(signature) for signature in allowed_signatures[suffix]):
        raise ValidationError("The uploaded file content does not match its file type.")


class User(AbstractUser):
    class Role(models.TextChoices):
        STUDENT = "student", "Student"
        TEACHER = "teacher", "Teacher"
        ADMIN = "admin", "Admin"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(unique=True)
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.STUDENT, db_index=True)
    phone = models.CharField(max_length=32, blank=True)
    parent_email = models.EmailField(blank=True)
    student_number = models.CharField(max_length=32, blank=True, unique=True, null=True)

    def save(self, *args, **kwargs):
        if self.is_superuser and self.role == self.Role.STUDENT:
            self.role = self.Role.ADMIN
        if self.role == self.Role.ADMIN:
            self.is_staff = True
        elif not self.is_superuser:
            self.is_staff = False
        super().save(*args, **kwargs)

    def __str__(self):
        return self.get_full_name() or self.username


class Department(models.Model):
    name = models.CharField(max_length=120, unique=True)
    code = models.CharField(max_length=20, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Subject(models.Model):
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="subjects")
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=160)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.code} — {self.name}"


class Room(models.Model):
    name = models.CharField(max_length=100, unique=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, validators=[MinValueValidator(-90), MaxValueValidator(90)])
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, validators=[MinValueValidator(-180), MaxValueValidator(180)])
    radius_meters = models.PositiveIntegerField(default=150, validators=[MinValueValidator(10), MaxValueValidator(5000)])

    def __str__(self):
        return self.name


class CourseOffering(models.Model):
    subject = models.ForeignKey(Subject, on_delete=models.PROTECT, related_name="offerings")
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="offerings")
    term = models.CharField(max_length=80)
    section = models.CharField(max_length=30, default="A")
    teacher = models.ForeignKey(User, on_delete=models.PROTECT, related_name="teaching_courses")
    is_active = models.BooleanField(default=True)
    students = models.ManyToManyField(User, through="Enrollment", related_name="courses")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["subject__name", "section"]
        constraints = [
            models.UniqueConstraint(fields=["subject", "term", "section"], name="unique_course_offering"),
        ]

    def __str__(self):
        return f"{self.subject.code} · {self.section} ({self.term})"

    def clean(self):
        errors = {}
        if self.subject_id and self.department_id and self.subject.department_id != self.department_id:
            errors["department"] = "Course department must match the subject department."
        if self.teacher_id and self.teacher.role != User.Role.TEACHER:
            errors["teacher"] = "Assign a teacher account to teach this course."
        if errors:
            raise ValidationError(errors)


class Enrollment(models.Model):
    course = models.ForeignKey(CourseOffering, on_delete=models.CASCADE, related_name="enrollments")
    student = models.ForeignKey(User, on_delete=models.CASCADE, related_name="enrollments")
    enrolled_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["course", "student"], name="unique_course_enrollment")]
        indexes = [models.Index(fields=["student", "course"])]

    def __str__(self):
        return f"{self.student} — {self.course}"

    def clean(self):
        if self.student_id and self.student.role != User.Role.STUDENT:
            raise ValidationError({"student": "Only student accounts can be enrolled in a course."})


class TimetableSlot(models.Model):
    class Day(models.IntegerChoices):
        MONDAY = 0, "Monday"
        TUESDAY = 1, "Tuesday"
        WEDNESDAY = 2, "Wednesday"
        THURSDAY = 3, "Thursday"
        FRIDAY = 4, "Friday"
        SATURDAY = 5, "Saturday"
        SUNDAY = 6, "Sunday"

    course = models.ForeignKey(CourseOffering, on_delete=models.CASCADE, related_name="timetable_slots")
    room = models.ForeignKey(Room, on_delete=models.PROTECT, related_name="timetable_slots")
    day_of_week = models.PositiveSmallIntegerField(choices=Day.choices)
    start_time = models.TimeField()
    end_time = models.TimeField()
    effective_from = models.DateField()
    effective_until = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["day_of_week", "start_time"]
        constraints = [models.CheckConstraint(check=models.Q(end_time__gt=models.F("start_time")), name="timetable_end_after_start")]

    def clean(self):
        if self.effective_from and self.effective_until and self.effective_until < self.effective_from:
            raise ValidationError({"effective_until": "End date must be on or after the start date."})

    def __str__(self):
        return f"{self.course} · {self.get_day_of_week_display()} {self.start_time}"


class AttendanceSession(models.Model):
    class State(models.TextChoices):
        OPEN = "open", "Open"
        CLOSED = "closed", "Closed"
        EXPIRED = "expired", "Expired"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    course = models.ForeignKey(CourseOffering, on_delete=models.CASCADE, related_name="sessions")
    teacher = models.ForeignKey(User, on_delete=models.PROTECT, related_name="attendance_sessions")
    timetable_slot = models.ForeignKey(TimetableSlot, on_delete=models.SET_NULL, null=True, blank=True, related_name="sessions")
    room = models.ForeignKey(Room, on_delete=models.PROTECT, related_name="sessions")
    started_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(db_index=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=State.choices, default=State.OPEN, db_index=True)
    requires_location = models.BooleanField(default=False)
    qr_sent_at = models.DateTimeField(null=True, blank=True, editable=False)
    nonce = models.UUIDField(default=uuid.uuid4, editable=False)

    class Meta:
        ordering = ["-started_at"]
        indexes = [models.Index(fields=["course", "started_at"]), models.Index(fields=["status", "expires_at"])]

    @property
    def is_open(self):
        return self.status == self.State.OPEN and self.expires_at > timezone.now()

    def __str__(self):
        return f"{self.course} · {self.started_at:%Y-%m-%d %H:%M}"

    def clean(self):
        if self.course_id and self.teacher_id and self.course.teacher_id != self.teacher_id:
            raise ValidationError({"teacher": "The session teacher must be assigned to this course."})
        if self.timetable_slot_id and self.course_id and self.timetable_slot.course_id != self.course_id:
            raise ValidationError({"timetable_slot": "The timetable slot must belong to this course."})


class AttendanceRecord(models.Model):
    class Status(models.TextChoices):
        PRESENT = "present", "Present"
        LATE = "late", "Late"
        ABSENT = "absent", "Absent"
        EXCUSED = "excused", "Excused"

    class Source(models.TextChoices):
        QR = "qr", "QR check-in"
        MANUAL = "manual", "Teacher entry"
        CORRECTION = "correction", "Approved correction"
        LEAVE = "leave", "Approved leave"

    session = models.ForeignKey(AttendanceSession, on_delete=models.CASCADE, related_name="records")
    student = models.ForeignKey(User, on_delete=models.PROTECT, related_name="attendance_records")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PRESENT, db_index=True)
    source = models.CharField(max_length=12, choices=Source.choices, default=Source.QR)
    submitted_at = models.DateTimeField(default=timezone.now, db_index=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    location_verified = models.BooleanField(default=False)
    verification_note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-submitted_at"]
        constraints = [models.UniqueConstraint(fields=["session", "student"], name="unique_attendance_per_session")]
        indexes = [models.Index(fields=["student", "submitted_at"]), models.Index(fields=["session", "status"])]

    @property
    def status_class(self):
        return {"present": "success", "late": "warning", "absent": "danger"}.get(self.status, "secondary")

    @property
    def correction_status(self):
        latest = next(iter(self.correction_requests.all()), None)
        return latest.get_status_display() if latest else ""

    def __str__(self):
        return f"{self.student} · {self.session} · {self.get_status_display()}"


class LeaveRequest(models.Model):
    class State(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Declined"

    student = models.ForeignKey(User, on_delete=models.CASCADE, related_name="leave_requests")
    course = models.ForeignKey(CourseOffering, on_delete=models.CASCADE, related_name="leave_requests")
    start_date = models.DateField()
    end_date = models.DateField()
    reason = models.TextField(max_length=2000)
    evidence = models.FileField(upload_to="leave-evidence/%Y/%m/", blank=True, validators=[validate_evidence_file, FileExtensionValidator(["pdf", "jpg", "jpeg", "png"])])
    status = models.CharField(max_length=12, choices=State.choices, default=State.PENDING, db_index=True)
    reviewer = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="reviewed_leave_requests")
    reviewer_note = models.CharField(max_length=1000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["student", "status"])]

    def clean(self):
        if self.student_id and self.course_id and not Enrollment.objects.filter(student_id=self.student_id, course_id=self.course_id).exists():
            raise ValidationError({"course": "You must be enrolled in the selected course."})
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "End date must be on or after the start date."})

    def __str__(self):
        return f"Leave · {self.student} · {self.start_date}"


class CorrectionRequest(models.Model):
    class State(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Declined"

    student = models.ForeignKey(User, on_delete=models.CASCADE, related_name="correction_requests")
    record = models.ForeignKey(AttendanceRecord, on_delete=models.CASCADE, related_name="correction_requests")
    requested_status = models.CharField(max_length=12, choices=AttendanceRecord.Status.choices)
    reason = models.TextField(max_length=2000)
    status = models.CharField(max_length=12, choices=State.choices, default=State.PENDING, db_index=True)
    reviewer = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="reviewed_corrections")
    reviewer_note = models.CharField(max_length=1000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def clean(self):
        if self.student_id and self.record_id and self.record.student_id != self.student_id:
            raise ValidationError({"record": "A correction can only be requested for your own attendance record."})

    def __str__(self):
        return f"Correction · {self.student} · {self.record_id}"


class Alert(models.Model):
    class Kind(models.TextChoices):
        LOW_ATTENDANCE = "low_attendance", "Low attendance"
        SESSION = "session", "Session update"
        LEAVE = "leave", "Leave update"

    student = models.ForeignKey(User, on_delete=models.CASCADE, related_name="alerts")
    course = models.ForeignKey(CourseOffering, on_delete=models.CASCADE, related_name="alerts", null=True, blank=True)
    kind = models.CharField(max_length=24, choices=Kind.choices)
    message = models.CharField(max_length=500)
    threshold = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    is_read = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]


class ReportJob(models.Model):
    class Format(models.TextChoices):
        PDF = "pdf", "PDF"
        XLSX = "xlsx", "Excel"

    class State(models.TextChoices):
        COMPLETE = "complete", "Complete"
        FAILED = "failed", "Failed"

    owner = models.ForeignKey(User, on_delete=models.PROTECT, related_name="report_jobs")
    course = models.ForeignKey(CourseOffering, on_delete=models.SET_NULL, null=True, blank=True, related_name="report_jobs")
    format = models.CharField(max_length=8, choices=Format.choices)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=State.choices, default=State.COMPLETE)
    file = models.FileField(upload_to="reports/%Y/%m/", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class AIInteraction(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="ai_interactions")
    provider = models.CharField(max_length=40)
    prompt_summary = models.CharField(max_length=300)
    response_summary = models.TextField(max_length=4000)
    created_at = models.DateTimeField(auto_now_add=True)


class AuditEventQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Audit events are immutable.")

    def delete(self):
        raise ValidationError("Audit events are immutable.")


class AuditEvent(models.Model):
    # PROTECT: deleting an account must not rewrite its audit trail. Deactivate the account instead.
    actor = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name="audit_events")
    action = models.CharField(max_length=80, db_index=True)
    entity_type = models.CharField(max_length=80)
    entity_id = models.CharField(max_length=80, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    objects = AuditEventQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise ValidationError("Audit events are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Audit events are immutable.")


class SystemSetting(models.Model):
    class Key(models.TextChoices):
        ATTENDANCE_THRESHOLD = "low_attendance_threshold", "Low attendance threshold (%)"
        QR_TTL = "qr_ttl_seconds", "QR session lifetime (seconds)"
        GPS_REQUIRED = "gps_required", "Require GPS by default"
        EMAIL_ENABLED = "parent_email_enabled", "Enable parent email notifications"
        AI_PROVIDER = "ai_provider", "AI provider"

    key = models.CharField(max_length=80, choices=Key.choices, unique=True)
    value = models.CharField(max_length=500)
    description = models.CharField(max_length=250, blank=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def clean(self):
        value = str(self.value).strip()
        if self.key == self.Key.ATTENDANCE_THRESHOLD:
            try:
                number = float(value)
            except ValueError as exc:
                raise ValidationError({"value": "Enter a percentage between 0 and 100."}) from exc
            if not 0 <= number <= 100:
                raise ValidationError({"value": "Enter a percentage between 0 and 100."})
        elif self.key == self.Key.QR_TTL:
            try:
                seconds = int(value)
            except ValueError as exc:
                raise ValidationError({"value": "Enter a duration between 60 and 3600 seconds."}) from exc
            if not 60 <= seconds <= 3600:
                raise ValidationError({"value": "Enter a duration between 60 and 3600 seconds."})
        elif self.key == self.Key.GPS_REQUIRED and value.lower() not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
            raise ValidationError({"value": "Use true or false."})
        elif self.key == self.Key.EMAIL_ENABLED and value.lower() not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
            raise ValidationError({"value": "Use true or false."})
        elif self.key == self.Key.AI_PROVIDER and value.lower() not in {"none", "openai-compatible"}:
            raise ValidationError({"value": "Select none or openai-compatible."})

    def __str__(self):
        return self.key
