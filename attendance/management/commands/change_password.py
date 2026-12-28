from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction


class Command(BaseCommand):
    help = "Set the password of one user, or of ALL users (including admins) without --for."

    def add_arguments(self, parser):
        parser.add_argument("password")
        parser.add_argument("--for", dest="username", help="Username; if omitted, the password of all users is changed.")

    @transaction.atomic
    def handle(self, *args, **options):
        users = get_user_model().objects.order_by("username")
        # "is not None": an empty --for "" must not change everyone.
        if options["username"] is not None:
            users = users.filter(username=options["username"])
        users = list(users)
        if not users:
            raise CommandError("No matching user. See: just list-users")
        for user in users:
            try:
                validate_password(options["password"], user)
            except ValidationError as error:
                raise CommandError(f"Nothing changed. Password rejected for {user.username}: {' '.join(error.messages)}")
            user.set_password(options["password"])
            user.save(update_fields=["password"])
        self.stdout.write(self.style.SUCCESS(f"Password changed for {len(users)} user(s): {', '.join(u.username for u in users)}"))
