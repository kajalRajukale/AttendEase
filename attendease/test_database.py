from pathlib import Path

from django.test import SimpleTestCase

from attendease.database import database_config


def engine(debug=True, **env):
    return database_config(env, Path("/app"), debug)["ENGINE"].rsplit(".", 1)[-1]


class DatabaseConfigTests(SimpleTestCase):
    def test_provider_wins_over_mysql_host(self):
        self.assertEqual(engine(DB_PROVIDER="sqlite", MYSQL_HOST="db"), "sqlite3")
        self.assertEqual(engine(DB_PROVIDER=" MySQL "), "mysql")

    def test_unset_provider_falls_back_to_mysql_host(self):
        self.assertEqual(engine(), "sqlite3")
        self.assertEqual(engine(DB_PROVIDER="", MYSQL_HOST="db"), "mysql")

    def test_unknown_provider_is_rejected(self):
        with self.assertRaisesMessage(RuntimeError, "Unknown DB_PROVIDER 'postgres'"):
            engine(DB_PROVIDER="postgres")

    def test_production_requires_configured_mysql_or_explicit_sqlite(self):
        for env in (
            {},
            {"DB_PROVIDER": "mysql", "MYSQL_PASSWORD": "x"},
            {"DB_PROVIDER": "mysql", "MYSQL_HOST": "db"},
        ):
            with self.subTest(env=env), self.assertRaises(RuntimeError):
                engine(debug=False, **env)
        self.assertEqual(engine(debug=False, MYSQL_HOST="db", MYSQL_PASSWORD="x"), "mysql")
        self.assertEqual(engine(debug=False, DB_PROVIDER="sqlite"), "sqlite3")
