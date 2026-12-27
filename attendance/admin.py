from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from attendance.models import (
    AIInteraction,
    Alert,
    AttendanceRecord,
    AttendanceSession,
    AuditEvent,
    CourseOffering,
    CorrectionRequest,
    Department,
    Enrollment,
    LeaveRequest,
    ReportJob,
    Room,
    Subject,
    SystemSetting,
    TimetableSlot,
    User,
)


class AttendEaseModelAdmin(admin.ModelAdmin):
    def has_module_permission(self, request):
        return request.user.is_active and (request.user.is_superuser or request.user.role == User.Role.ADMIN)

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return self.has_module_permission(request)

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_delete_permission(self, request, obj=None):
        return self.has_module_permission(request)


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    fieldsets = DjangoUserAdmin.fieldsets + (
        ("AttendEase profile", {"fields": ("role", "phone", "parent_email", "student_number")}),
    )
    add_fieldsets = DjangoUserAdmin.add_fieldsets + (
        ("AttendEase profile", {"fields": ("email", "first_name", "last_name", "role", "phone", "parent_email", "student_number")}),
    )
    list_display = ("username", "email", "first_name", "last_name", "role", "is_active")
    list_filter = ("role", "is_active", "is_staff")
    search_fields = ("username", "email", "first_name", "last_name", "student_number")

    def has_module_permission(self, request):
        return request.user.is_active and (request.user.is_superuser or request.user.role == User.Role.ADMIN)

    has_view_permission = AttendEaseModelAdmin.has_view_permission
    has_add_permission = AttendEaseModelAdmin.has_add_permission
    has_change_permission = AttendEaseModelAdmin.has_change_permission
    has_delete_permission = AttendEaseModelAdmin.has_delete_permission

    def save_model(self, request, obj, form, change):
        previous_role = User.objects.filter(pk=obj.pk).values_list("role", flat=True).first() if obj.pk else None
        super().save_model(request, obj, form, change)
        if previous_role != obj.role:
            AuditEvent.objects.create(
                actor=request.user,
                action="user.role_changed" if previous_role else "user.role_assigned",
                entity_type="User",
                entity_id=str(obj.pk),
                metadata={"before": previous_role, "after": obj.role},
            )


@admin.register(Department)
class DepartmentAdmin(AttendEaseModelAdmin):
    search_fields = ("name", "code")
    list_display = ("code", "name")


@admin.register(Subject)
class SubjectAdmin(AttendEaseModelAdmin):
    search_fields = ("name", "code")
    list_display = ("code", "name", "department")
    list_filter = ("department",)


@admin.register(Room)
class RoomAdmin(AttendEaseModelAdmin):
    list_display = ("name", "latitude", "longitude", "radius_meters")


@admin.register(CourseOffering)
class CourseOfferingAdmin(AttendEaseModelAdmin):
    list_display = ("subject", "section", "term", "teacher", "is_active")
    list_filter = ("department", "term", "is_active")
    search_fields = ("subject__name", "subject__code", "teacher__username")

    class EnrollmentInline(admin.TabularInline):
        model = Enrollment
        extra = 3

        # Without these, admins who are not superusers do not see the enrollment rows.
        def has_view_permission(self, request, obj=None):
            return request.user.is_active and (request.user.is_superuser or request.user.role == User.Role.ADMIN)

        has_add_permission = has_change_permission = has_delete_permission = has_view_permission

        def formfield_for_foreignkey(self, db_field, request, **kwargs):
            if db_field.name == "student":
                kwargs["queryset"] = User.objects.filter(role=User.Role.STUDENT).order_by("last_name", "first_name")
            return super().formfield_for_foreignkey(db_field, request, **kwargs)

    inlines = [EnrollmentInline]

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "teacher":
            kwargs["queryset"] = User.objects.filter(role=User.Role.TEACHER).order_by("last_name", "first_name")
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


@admin.register(TimetableSlot)
class TimetableSlotAdmin(AttendEaseModelAdmin):
    list_display = ("course", "day_of_week", "start_time", "end_time", "room", "is_active")
    list_filter = ("day_of_week", "is_active", "room")


@admin.register(AttendanceSession)
class AttendanceSessionAdmin(AttendEaseModelAdmin):
    list_display = ("course", "teacher", "started_at", "expires_at", "status")
    list_filter = ("status", "course")
    readonly_fields = ("nonce", "started_at", "closed_at")


@admin.register(AttendanceRecord)
class AttendanceRecordAdmin(AttendEaseModelAdmin):
    list_display = ("student", "session", "status", "source", "submitted_at", "location_verified")
    list_filter = ("status", "source", "location_verified")
    search_fields = ("student__username", "student__student_number", "session__course__subject__name")


@admin.register(LeaveRequest)
class LeaveRequestAdmin(AttendEaseModelAdmin):
    list_display = ("student", "course", "start_date", "end_date", "status", "created_at")
    list_filter = ("status", "course")
    readonly_fields = ("created_at", "decided_at")


@admin.register(CorrectionRequest)
class CorrectionRequestAdmin(AttendEaseModelAdmin):
    list_display = ("student", "record", "requested_status", "status", "created_at")
    list_filter = ("status", "requested_status")
    readonly_fields = ("created_at", "decided_at")


@admin.register(Alert)
class AlertAdmin(AttendEaseModelAdmin):
    list_display = ("student", "course", "kind", "threshold", "is_read", "created_at")
    list_filter = ("kind", "is_read")


@admin.register(ReportJob)
class ReportJobAdmin(AttendEaseModelAdmin):
    list_display = ("owner", "course", "format", "status", "created_at")
    readonly_fields = ("created_at",)


@admin.register(AuditEvent)
class AuditEventAdmin(AttendEaseModelAdmin):
    list_display = ("created_at", "actor", "action", "entity_type", "entity_id")
    list_filter = ("action", "entity_type")
    search_fields = ("actor__username", "entity_id")
    readonly_fields = ("actor", "action", "entity_type", "entity_id", "metadata", "created_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(Enrollment, AttendEaseModelAdmin)
admin.site.register(SystemSetting, AttendEaseModelAdmin)
admin.site.register(AIInteraction, AttendEaseModelAdmin)
