# Installing AttendEase

There are two ways to run the app. Both use the same ports, so run only one at a time.

- **[Local](#local-installation)**: Python virtual environment with SQLite (or your own MySQL). Best for development.
- **[Docker](#docker-installation)**: app, MySQL, and scheduler in containers. No Python or MySQL needed on your computer.

The commands are written for macOS. Run them from the project folder.

## Requirements

| Tool | Local | Docker | Install (Homebrew) |
| --- | --- | --- | --- |
| [just](https://just.systems) | yes | yes | `brew install just` |
| OpenSSL | yes | yes | included in macOS |
| Python 3.12 (3.14 does not work) | yes | | `brew install python@3.12` |
| MySQL client libraries and `pkg-config` | yes, also with SQLite | | see below |
| Docker with Compose | | yes | `brew install --cask docker` |
| mkcert (certificates without browser warnings) | optional | optional | `brew install mkcert` |

`requirements.txt` includes `mysqlclient`, which is compiled during installation. It therefore needs the MySQL libraries even if you use SQLite. `just install-requirements` looks for them in `/usr/local/mysql`, where the [MySQL installer for macOS](https://dev.mysql.com/downloads/mysql/) puts them. Install `pkg-config` with `brew install pkg-config`.

## Configuration

Create your `.env` file. Skip this if you already have one, because the command overwrites it:

```bash
cp .env.example .env
```

Generate a secret key and put it in `.env` as `DJANGO_SECRET_KEY`:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(50))"
```

The most important settings:

| Setting | Meaning |
| --- | --- |
| `WEB_PORT`, `HTTPS_PORT` | Ports of the app, `49000` and `49001` by default |
| `DB_PROVIDER` | `sqlite` (default) or `mysql`; Docker always uses its own MySQL |
| `MYSQL_*` | MySQL connection. Change both passwords before using Docker |
| `INSTITUTION_TIME_ZONE` | Time zone of the timetable, e.g. `Europe/Berlin` |

Never commit `.env`.

## Local installation

1. Create and activate the virtual environment. Activate it again in every new terminal.

   ```bash
   just setup
   source .venv/python/bin/activate
   ```

2. Install the dependencies and create the database tables. For MySQL, first follow [Using MySQL locally](#using-mysql-locally).

   ```bash
   just app-build
   ```

3. Create accounts, either with demo data or with your own admin only:

   ```bash
   just seed --password '<password>'   # demo people and courses
   just superuser                      # or: one admin account
   ```

   The demo logins include `demo-admin`, `demo-teacher`, and `demo-student`. Do not use demo data in production.

4. Start the app, and stop it with Ctrl+C:

   ```bash
   just app-start
   ```

5. Open <http://localhost:49000> or <https://localhost:49001> (use your own ports if you changed them). The browser warns about the self-signed certificate; this is expected on your own computer.

### Using MySQL locally

1. Create the database and user in MySQL 8, with the same values as in `.env`:

   ```sql
   CREATE DATABASE attendease CHARACTER SET utf8mb4;
   CREATE USER 'attendease'@'%' IDENTIFIED BY '<MYSQL_PASSWORD>';
   GRANT ALL PRIVILEGES ON attendease.* TO 'attendease'@'%';
   ```

2. Set `DB_PROVIDER=mysql` in `.env`.
3. Load the time zone tables once per server with `just mysql-timezones`. Without them, date filters find nothing.
4. Run `just migrate`. SQLite and MySQL hold separate data, so create the accounts again.

## Docker installation

1. Start Docker, then build and start the app:

   ```bash
   just docker-build
   just docker-start
   ```

   Migrations run automatically. Use `just docker-run` instead to see the logs in the terminal.

2. Create accounts:

   ```bash
   just docker-seed --password '<password>'                      # demo people and courses
   docker compose exec web python manage.py createsuperuser      # or: one admin account
   ```

3. Open the app with `just docker-open`.
4. Stop it with `just docker-stop`. The data is kept.

## Using phones on the same Wi-Fi

Phones cannot open `localhost`. Start the local app with:

```bash
just app-start-lan
```

Open the `https://<address>:<port>` URL it prints, on this computer too. Do not use `0.0.0.0`. Location checks need HTTPS. Use this only on networks you trust.

For Docker, set `PUBLIC_BASE_URL` to `https://<your-LAN-address>:49001` and add that address to `DJANGO_ALLOWED_HOSTS` in `.env`, then run `just docker-start` again.

## Managing users

```bash
just list-users                                  # add --with-password to see who has a password set
just change-password '<password>' --for <user>   # one user
just change-password '<password>'                # ALL users, including admins
```

Passwords are stored as one-way hashes, so nobody can display them. New passwords need at least 10 characters and must not be common or only digits.

## Deploying to PythonAnywhere

`just deploy` commits and pushes the current branch, checks out that commit on PythonAnywhere, rebuilds the app there, and reloads <https://r14r.pythonanywhere.com/>. Activate the virtual environment first.

Set up once: create an API token on the **Account** page and add it to your `.env` as `PYTHONANYWHERE_API_TOKEN`.

The first deployment creates `.env.pythonanywhere` with the server settings, including a random secret key. Edit it to change e.g. `INSTITUTION_TIME_ZONE`, then deploy again.

The site uses SQLite. Its data is in `~/AttendEase/db.sqlite3` on PythonAnywhere; deployments keep it, but there is no backup. Download a copy from the **Files** tab regularly.

Then deploy, now and for every update:

```bash
just deploy -m "Commit message"   # commits ALL local changes, then deploys
just deploy                       # nothing to commit, only deploy
```

The first time, a PythonAnywhere console opens in your browser. Log in and leave the page open until it starts; the script then continues by itself. If the address already serves another site, the script stops; `--replace` replaces that site.

After the first deployment, create an admin in a PythonAnywhere console:

```bash
cd ~/AttendEase && ~/.virtualenvs/attendease/bin/python manage.py createsuperuser
```

To use the `just` recipes there (optional, e.g. `just seed`), run `bash ~/AttendEase/scripts/install-just.sh` once.

To close expired attendance sessions, add a scheduled task on the **Tasks** tab that runs `~/.virtualenvs/attendease/bin/python ~/AttendEase/manage.py close_expired_sessions`.

## Checking the installation

```bash
just check   # configuration and migrations
just test    # test suite on in-memory SQLite
```

While the app runs, `/health/` and `/ready/` report its status.

Expired attendance sessions are closed automatically only in Docker. Locally, run `just close-sessions` when needed.

## Troubleshooting

| Problem | Solution |
| --- | --- |
| `Invalid HTTP_HOST header` | Open the app at `localhost`, or add the host to `DJANGO_ALLOWED_HOSTS` in `.env` and restart |
| `mysqlclient` fails to build | Install MySQL and `pkg-config`, see [Requirements](#requirements) |
| `No module named django` or `uv: command not found` | Activate the virtual environment |
| `python3.12: command not found` | `brew install python@3.12` |
| `Address already in use` | Stop the other instance (local or Docker), or change the ports in `.env` |
| `no such table` | `just migrate` |
| `No Wi-Fi or LAN address found` | Connect to a network, then run `just app-start-lan` again |

For production settings, see [README.md](README.md#configuration).
