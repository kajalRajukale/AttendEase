"""Database providers. DB_PROVIDER in .env selects which one Django uses."""


def _sqlite(env, base_dir):
    return {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": base_dir / "db.sqlite3",
        # SQLite ignores select_for_update(); taking the write lock when a
        # transaction starts keeps read-then-write workflows safe.
        "OPTIONS": {"transaction_mode": "IMMEDIATE", "timeout": 10},
    }


def _mysql(env, base_dir):
    return {
        "ENGINE": "django.db.backends.mysql",
        "NAME": env.get("MYSQL_DATABASE", "attendease"),
        "USER": env.get("MYSQL_USER", "attendease"),
        "PASSWORD": env.get("MYSQL_PASSWORD", ""),
        "HOST": env.get("MYSQL_HOST") or "127.0.0.1",
        "PORT": env.get("MYSQL_PORT", "3306"),
        "OPTIONS": {"charset": "utf8mb4", "connect_timeout": 10},
        "CONN_MAX_AGE": int(env.get("DB_CONN_MAX_AGE", "60")),
    }


PROVIDERS = {"sqlite": _sqlite, "mysql": _mysql}


def database_config(env, base_dir, debug):
    """Return the settings for Django's default database."""
    # Without DB_PROVIDER, a configured MYSQL_HOST still means MySQL.
    provider = env.get("DB_PROVIDER", "").strip().lower() or ("mysql" if env.get("MYSQL_HOST") else "sqlite")
    if provider not in PROVIDERS:
        raise RuntimeError(f"Unknown DB_PROVIDER {provider!r}. Use one of: {', '.join(PROVIDERS)}.")
    if not debug:
        if provider != "mysql" or not env.get("MYSQL_HOST"):
            raise RuntimeError("Production requires MySQL. Configure MYSQL_HOST and database credentials.")
        if not env.get("MYSQL_PASSWORD"):
            raise RuntimeError("Production requires MYSQL_PASSWORD from the deployment secret store.")
    return PROVIDERS[provider](env, base_dir)
