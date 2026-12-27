from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError
from django.utils import timezone

from attendance.models import (
    AttendanceRecord,
    AttendanceSession,
    CorrectionRequest,
    CourseOffering,
    LeaveRequest,
    ReportJob,
    Room,
    User,
)


def style_form(form):
    for field in form.fields.values():
        if isinstance(field.widget, (forms.CheckboxInput, forms.RadioSelect, forms.SelectMultiple)):
            field.widget.attrs.setdefault("class", "form-check-input" if isinstance(field.widget, forms.CheckboxInput) else "form-select")
        else:
            field.widget.attrs.setdefault("class", "form-select" if isinstance(field.widget, forms.Select) else "form-control")
        if field.required:
            field.widget.attrs.setdefault("required", True)


class UserLoginForm(AuthenticationForm):
    username = forms.CharField(label="Username or email", widget=forms.TextInput(attrs={"autocomplete": "username", "autofocus": True}))
    password = forms.CharField(strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_form(self)

    def clean_username(self):
        value = self.cleaned_data["username"].strip()
        if "@" in value:
            user = User.objects.filter(email__iexact=value).only("username").first()
            return user.username if user else value
        return value


class AttendanceSessionForm(forms.ModelForm):
    class Meta:
        model = AttendanceSession
        fields = ["course", "room", "timetable_slot", "requires_location"]
        widgets = {
            "timetable_slot": forms.Select(attrs={"required": False}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        from attendance.services.configuration import gps_required_by_default, qr_ttl_seconds
        max_minutes = qr_ttl_seconds() // 60
        self.fields["duration_minutes"] = forms.IntegerField(
            min_value=1,
            max_value=max_minutes,
            initial=max_minutes,
            help_text=f"QR expires after this many minutes. The maximum set by your institution is {max_minutes}.",
        )
        self.fields["requires_location"].initial = gps_required_by_default()
        courses = CourseOffering.objects.filter(is_active=True)
        if user and user.role == User.Role.TEACHER and not user.is_superuser:
            courses = courses.filter(teacher=user)
        self.fields["course"].queryset = courses.select_related("subject")
        self.fields["room"].queryset = Room.objects.order_by("name")
        self.fields["timetable_slot"].queryset = self.fields["timetable_slot"].queryset.filter(course__in=courses, is_active=True).select_related("course__subject")
        style_form(self)

    def clean(self):
        cleaned = super().clean()
        room = cleaned.get("room")
        if cleaned.get("requires_location") and room and (room.latitude is None or room.longitude is None):
            self.add_error("room", "This room has no configured location, so it cannot be used for a location check.")
        return cleaned


class AttendanceSubmitForm(forms.Form):
    token = forms.CharField(widget=forms.HiddenInput())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_form(self)


class ManualAttendanceForm(forms.Form):
    student = forms.ModelChoiceField(queryset=User.objects.none())
    status = forms.ChoiceField(choices=[(AttendanceRecord.Status.PRESENT, "Present"), (AttendanceRecord.Status.LATE, "Late"), (AttendanceRecord.Status.ABSENT, "Absent"), (AttendanceRecord.Status.EXCUSED, "Excused")])

    def __init__(self, *args, session=None, **kwargs):
        super().__init__(*args, **kwargs)
        if session:
            self.fields["student"].queryset = User.objects.filter(enrollments__course=session.course).order_by("last_name", "first_name")
        style_form(self)


class LeaveRequestForm(forms.ModelForm):
    class Meta:
        model = LeaveRequest
        fields = ["course", "start_date", "end_date", "reason", "evidence"]
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
            "reason": forms.Textarea(attrs={"rows": 4}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["course"].queryset = CourseOffering.objects.filter(enrollments__student=user, is_active=True).select_related("subject").distinct()
        self.fields["evidence"].required = False
        self.fields["evidence"].help_text = "Optional PDF, JPG, or PNG (maximum 5 MB)."
        style_form(self)

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("start_date"), cleaned.get("end_date")
        if start and end and end < start:
            self.add_error("end_date", "End date must be on or after the start date.")
        return cleaned


class CorrectionRequestForm(forms.ModelForm):
    class Meta:
        model = CorrectionRequest
        fields = ["record", "requested_status", "reason"]
        widgets = {"reason": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        records = AttendanceRecord.objects.filter(session__course__is_active=True).select_related("session__course__subject")
        if user and user.role == User.Role.STUDENT:
            records = records.filter(student=user)
        self.fields["record"].queryset = records.order_by("-submitted_at")
        self.fields["record"].label_from_instance = lambda record: f"{record.session.course.subject.code} · {record.session.started_at:%d %b %Y} · {record.get_status_display()}"
        style_form(self)


class ReviewNoteForm(forms.Form):
    reviewer_note = forms.CharField(required=False, max_length=1000, widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Optional note for the student"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_form(self)


class ReportForm(forms.Form):
    course = forms.ModelChoiceField(queryset=CourseOffering.objects.none(), required=False)
    start_date = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    end_date = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    format = forms.ChoiceField(choices=ReportJob.Format.choices)

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        courses = CourseOffering.objects.filter(is_active=True)
        if user and user.role == User.Role.STUDENT:
            courses = courses.filter(enrollments__student=user)
        elif user and user.role == User.Role.TEACHER and not user.is_superuser:
            courses = courses.filter(teacher=user)
        self.fields["course"].queryset = courses.select_related("subject").distinct()
        style_form(self)

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("start_date"), cleaned.get("end_date")
        if start and end and end < start:
            self.add_error("end_date", "End date must be on or after the start date.")
        return cleaned
