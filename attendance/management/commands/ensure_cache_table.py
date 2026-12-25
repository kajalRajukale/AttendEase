from django.core.cache import caches
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.conf import settings
from django.db import connections


class Command(BaseCommand):
    help = "Create the shared database cache table when configured and not already present."

    def handle(self, *args, **options):
        cache = caches["default"]
        if cache.__class__.__name__ != "DatabaseCache":
            self.stdout.write("Database cache table is not required for this environment.")
            return
        table = settings.CACHES["default"]["LOCATION"]
        connection = connections["default"]
        if table not in connection.introspection.table_names():
            call_command("createcachetable", table, database="default", verbosity=0)
            self.stdout.write(self.style.SUCCESS(f"Created cache table {table}."))
        else:
            self.stdout.write(f"Cache table {table} already exists.")
