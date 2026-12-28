from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "List all users with their role and status."

    def add_arguments(self, parser):
        parser.add_argument(
            "--with-password", action="store_true",
            help="Also show whether a password is set. Passwords are stored as one-way hashes and cannot be displayed.",
        )

    def handle(self, *args, **options):
        rows = [["USERNAME", "ROLE", "NAME", "EMAIL", "ACTIVE"] + ["PASSWORD"] * options["with_password"]]
        for user in get_user_model().objects.order_by("role", "username"):
            row = [user.username, user.role, user.get_full_name(), user.email, "yes" if user.is_active else "no"]
            if options["with_password"]:
                row.append("set (hashed)" if user.password and user.has_usable_password() else "not set")
            rows.append(row)
        widths = [max(map(len, column)) for column in zip(*rows)]
        for row in rows:
            self.stdout.write("  ".join(value.ljust(width) for value, width in zip(row, widths)).rstrip())
        if options["with_password"]:
            self.stdout.write("Passwords cannot be displayed, only replaced: just change-password <password> --for <user>")
