manage := "python manage.py"
# WEB_PORT from .env, default 8000
web_port := `p=$(sed -n 's/^WEB_PORT=//p' .env 2>/dev/null); echo "${p:-8000}"`

# List available recipes
default:
	@just --list

# Create the virtual environment (Django 5.1 does not support Python 3.14)
[group('setup')]
setup:
	python3.12 -m venv .venv/python
	.venv/python/bin/python -m pip install --upgrade pip uv

# Install dependencies (the flags let mysqlclient find the local MySQL install)
[group('setup')]
install-requirements:
	PKG_CONFIG_PATH=/usr/local/mysql/lib/pkgconfig LDFLAGS="-Wl,-rpath,/usr/local/mysql/lib" uv pip install -r requirements.txt

# Load timezone data into the local MySQL server (once per server, asks for its root password)
[group('setup')]
mysql-timezones:
	/usr/local/mysql/bin/mysql_tzinfo_to_sql /usr/share/zoneinfo | /usr/local/mysql/bin/mysql -h 127.0.0.1 -u root -p mysql

# Install dependencies and apply migrations for local use
[group('app')]
app-build: install-requirements migrate

# Start the local development server on WEB_PORT, or e.g. just app-start 8080
[group('app')]
app-start port=web_port:
	{{manage}} runserver {{port}}

# Start the server for phones on the same Wi-Fi, so they can open scanned QR codes (trusted networks only)
[group('app')]
app-start-lan port=web_port:
	#!/usr/bin/env bash
	set -euo pipefail
	ip=$(ipconfig getifaddr en0 || ipconfig getifaddr en1) || { echo "No Wi-Fi or LAN address found." >&2; exit 1; }
	echo "Open http://$ip:{{port}} (also on this computer)"
	DJANGO_ALLOWED_HOSTS="localhost,127.0.0.1,$ip" PUBLIC_BASE_URL="http://$ip:{{port}}" {{manage}} runserver 0.0.0.0:{{port}}

alias serve := app-start
alias run := app-start

# Add demo admins, teachers, students and courses, e.g. just seed --password <password>
[group('app')]
seed *args:
	{{manage}} seed_demo {{args}}

# Finalize expired attendance sessions
[group('app')]
close-sessions:
	{{manage}} close_expired_sessions

# Create the shared cache table (production mode only)
[group('app')]
cache-table:
	{{manage}} ensure_cache_table

# Build the Docker image
[group('docker')]
docker-build:
	docker compose build

# Start the app with MySQL in the background and wait until it is healthy
[group('docker')]
docker-start:
	docker compose up --detach --wait

# Stop the Docker stack (data volumes are kept)
[group('docker')]
docker-stop:
	docker compose down

# Build and run the Docker stack in the foreground with logs (Ctrl+C stops it)
[group('docker')]
docker-run:
	docker compose up --build

# Add the demo campus to the running Docker stack, e.g. just docker-seed --password <password>
[group('docker')]
docker-seed *args:
	docker compose exec web python manage.py seed_demo {{args}}

# Open the Docker app in the browser
[group('docker')]
docker-open:
	open http://localhost:{{web_port}}

# Rebuild the image without cache and restart the stack (data volumes are kept)
[group('docker')]
docker-rebuild: && docker-start
	docker compose build --no-cache

alias up := docker-run
alias down := docker-stop

# Create migrations
[group('database')]
makemigrations *args:
	{{manage}} makemigrations {{args}}

# Apply migrations to the database selected by DB_PROVIDER
[group('database')]
migrate *args:
	{{manage}} migrate {{args}}

# Check the project and look for missing migrations
[group('test')]
check:
	{{manage}} check
	{{manage}} makemigrations --check --dry-run

# Run tests on in-memory SQLite, e.g. just test attendance
[group('test')]
test *args:
	DB_PROVIDER=sqlite {{manage}} test {{args}}

# Run tests on the MySQL server from .env (user must be allowed to create databases)
[group('test')]
test-mysql *args:
	DB_PROVIDER=mysql {{manage}} test {{args}}

# Run any manage.py command, e.g. just manage showmigrations
[group('django')]
manage *args:
	{{manage}} {{args}}

# Create an admin user
[group('django')]
superuser:
	{{manage}} createsuperuser

# Open the Django shell
[group('django')]
shell:
	{{manage}} shell

# Collect static files
[group('django')]
collectstatic:
	{{manage}} collectstatic --noinput
