import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from attendance.models import CourseOffering, Department, Enrollment, Room, Subject, TimetableSlot

ADMINS = [("demo-admin", "Campus", "Admin"), ("demo-admin2", "Asha", "Registrar")]
TEACHERS = [("demo-teacher", "Taylor", "Teacher"), ("demo-teacher2", "Meera", "Joshi"), ("demo-teacher3", "Daniel", "Brandt")]
STUDENTS = [
    ("Sam", "Student"), ("Anika", "Rao"), ("Ben", "Fischer"), ("Chitra", "Nair"), ("David", "Okafor"),
    ("Elena", "Rossi"), ("Farhan", "Shaikh"), ("Grace", "Kim"), ("Hugo", "Martin"), ("Isha", "Patil"),
]
# department code, department, subject code, subject, room, start, end; taught by the teacher at the same position
COURSES = [
    ("SCI", "Science", "BIO101", "Foundations of Biology", "Science Hall 204", "09:00", "10:00"),
    ("CS", "Computer Science", "CS101", "Introduction to Programming", "Computer Lab 1", "11:00", "12:30"),
    ("MATH", "Mathematics", "MATH101", "Calculus I", "Lecture Hall A", "14:00", "15:30"),
]


class Command(BaseCommand):
    help = "Create a small local demo campus dataset with a generated initial password."

    def add_arguments(self, parser):
        parser.add_argument("--password", help="Initial password for all demo accounts (generated if omitted).")
        parser.add_argument("--reset-passwords", action="store_true", help="Also set the password of demo accounts that already exist.")

    def handle(self, *args, **options):
        User = get_user_model()
        password = options.get("password") or os.getenv("DEMO_INITIAL_PASSWORD")
        if not password:
            from django.utils.crypto import get_random_string
            password = get_random_string(24)
        created_users = []

        def demo_user(username, role, first, last, student_number=None):
            is_admin = role == User.Role.ADMIN
            user, created = User.objects.get_or_create(username=username, defaults={
                "email": f"{username.removeprefix('demo-')}@example.edu",
                "role": role,
                "first_name": first,
                "last_name": last,
                "student_number": student_number,
                "is_staff": is_admin,
                "is_superuser": is_admin,
            })
            if created or options["reset_passwords"]:
                user.set_password(password)
                user.save()
                created_users.append(username)
            return user

        for username, first, last in ADMINS:
            demo_user(username, User.Role.ADMIN, first, last)
        teachers = [demo_user(username, User.Role.TEACHER, first, last) for username, first, last in TEACHERS]
        students = [
            demo_user("demo-student" if number == 1 else f"demo-student{number}", User.Role.STUDENT, first, last, f"DEMO-{1000 + number}")
            for number, (first, last) in enumerate(STUDENTS, start=1)
        ]

        today = timezone.localdate()
        for index, (dept_code, dept_name, code, name, room_name, start, end) in enumerate(COURSES):
            department, _ = Department.objects.get_or_create(code=dept_code, defaults={"name": dept_name})
            subject, _ = Subject.objects.get_or_create(code=code, defaults={"name": name, "department": department})
            room, _ = Room.objects.get_or_create(name=room_name, defaults={"radius_meters": 150})
            course, _ = CourseOffering.objects.get_or_create(
                subject=subject, term="Demo Term", section="A",
                defaults={"department": subject.department, "teacher": teachers[index]},
            )
            # The first student takes every course, the others two of the three.
            for number, student in enumerate(students):
                if number == 0 or number % len(COURSES) != index:
                    Enrollment.objects.get_or_create(course=course, student=student)
            # Every day of the week, so the demo always has classes today.
            for day in TimetableSlot.Day.values:
                TimetableSlot.objects.get_or_create(
                    course=course, day_of_week=day, start_time=start,
                    defaults={"end_time": end, "room": room, "effective_from": today},
                )
        self.stdout.write(self.style.SUCCESS("Demo campus data is ready."))
        self.stdout.write("Admins: " + ", ".join(row[0] for row in ADMINS))
        self.stdout.write("Teachers: " + ", ".join(row[0] for row in TEACHERS))
        self.stdout.write(f"Students: demo-student, demo-student2 to demo-student{len(STUDENTS)}")
        if created_users:
            self.stdout.write(f"Password for {', '.join(created_users)}: {password}")
        else:
            self.stdout.write("All accounts already existed; passwords are unchanged (use --reset-passwords to set them).")
