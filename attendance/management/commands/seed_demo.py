import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from attendance.models import CourseOffering, Department, Enrollment, Room, Subject, TimetableSlot


class Command(BaseCommand):
    help = "Create a small local demo campus dataset with a generated initial password."

    def add_arguments(self, parser):
        parser.add_argument("--password", help="Initial password for all demo accounts (generated if omitted).")

    def handle(self, *args, **options):
        User = get_user_model()
        password = options.get("password") or os.getenv("DEMO_INITIAL_PASSWORD")
        if not password:
            from django.utils.crypto import get_random_string
            password = get_random_string(24)
        department, _ = Department.objects.get_or_create(code="SCI", defaults={"name": "Science"})
        subject, _ = Subject.objects.get_or_create(code="BIO101", defaults={"name": "Foundations of Biology", "department": department})
        room, _ = Room.objects.get_or_create(name="Science Hall 204", defaults={"radius_meters": 150})

        def demo_user(username, email, role, first, last, student_number=None, staff=False):
            user, created = User.objects.get_or_create(username=username, defaults={
                "email": email,
                "role": role,
                "first_name": first,
                "last_name": last,
                "student_number": student_number,
                "is_staff": staff,
                "is_superuser": staff,
            })
            if created:
                user.set_password(password)
                user.save()
            return user

        admin = demo_user("demo-admin", "admin@example.edu", User.Role.ADMIN, "Campus", "Admin", staff=True)
        teacher = demo_user("demo-teacher", "teacher@example.edu", User.Role.TEACHER, "Taylor", "Teacher")
        student = demo_user("demo-student", "student@example.edu", User.Role.STUDENT, "Sam", "Student", "DEMO-1001")
        course, _ = CourseOffering.objects.get_or_create(
            subject=subject, term="Demo Term", section="A",
            defaults={"department": department, "teacher": teacher},
        )
        Enrollment.objects.get_or_create(course=course, student=student)
        today = timezone.localdate()
        TimetableSlot.objects.get_or_create(
            course=course,
            day_of_week=today.weekday(),
            start_time="09:00",
            defaults={"end_time": "10:00", "room": room, "effective_from": today},
        )
        self.stdout.write(self.style.SUCCESS("Demo campus data is ready."))
        self.stdout.write(f"Demo usernames: demo-admin, demo-teacher, demo-student")
        self.stdout.write(f"Initial password: {password}")
