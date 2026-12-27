manage := "python manage.py"
# WEB_PORT from .env, default 49000
web_port := `p=$(sed -n 's/^WEB_PORT=//p' .env 2>/dev/null); echo "${p:-49000}"`
# HTTPS_PORT from .env, default 49001
https_port := `p=$(sed -n 's/^HTTPS_PORT=//p' .env 2>/dev/null); echo "${p:-49001}"`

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

# Create a self-signed certificate for localhost and this computer's LAN address
_cert:
	#!/usr/bin/env bash
	set -euo pipefail
	ip=$(ipconfig getifaddr en0 || ipconfig getifaddr en1 || echo 127.0.0.1)
	if [ -f certs/key.pem ] && openssl x509 -in certs/cert.pem -noout -checkend 86400 >/dev/null 2>&1 \
		&& openssl x509 -in certs/cert.pem -noout -text | grep -qE "IP Address:${ip//./\\.}(,|$)"; then exit 0; fi
	mkdir -p certs
	umask 077
	printf '%s\n' '[req]' 'distinguished_name=dn' 'x509_extensions=ext' 'prompt=no' '[dn]' 'CN=AttendEase local' \
		'[ext]' "subjectAltName=DNS:localhost,IP:127.0.0.1,IP:$ip" 'extendedKeyUsage=serverAuth' > certs/openssl.cnf
	openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 365 -config certs/openssl.cnf \
		-keyout certs/key.pem -out certs/cert.pem 2>/dev/null
	echo "Created certs/cert.pem for localhost and $ip"

# HTTP with runserver, HTTPS with gunicorn; both stop together
_serve host port: _cert
	#!/usr/bin/env bash
	set -euo pipefail
	python -m gunicorn attendease.wsgi:application --bind {{host}}:{{https_port}} --certfile certs/cert.pem --keyfile certs/key.pem \
		--threads 4 --reload $(find templates -name '*.html' | sed 's/^/--reload-extra-file /') --log-level warning &
	https_pid=$!
	trap 'kill $https_pid 2>/dev/null || true' EXIT
	trap 'exit 1' HUP TERM
	echo "HTTPS: https://localhost:{{https_port}} (the browser warns once about the self-signed certificate)"
	{{manage}} runserver {{host}}:{{port}}

# Start the local server: HTTP on WEB_PORT (or e.g. just app-start 8080) and HTTPS on HTTPS_PORT
[group('app')]
app-start port=web_port: (_serve "127.0.0.1" port)

# Start the server for phones on the same Wi-Fi, so they can open scanned QR codes (trusted networks only)
[group('app')]
app-start-lan port=web_port:
	#!/usr/bin/env bash
	set -euo pipefail
	ip=$(ipconfig getifaddr en0 || ipconfig getifaddr en1) || { echo "No Wi-Fi or LAN address found." >&2; exit 1; }
	echo "Open https://$ip:{{https_port}} (also on this computer), or http://$ip:{{port}} without location checks"
	DJANGO_ALLOWED_HOSTS="localhost,127.0.0.1,$ip" PUBLIC_BASE_URL="https://$ip:{{https_port}}" exec just https_port={{https_port}} _serve 0.0.0.0 {{port}}

alias serve := app-start
alias run := app-start
alias app := app-start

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
docker-start: _cert
	docker compose up --detach --wait

# Stop the Docker stack (data volumes are kept)
[group('docker')]
docker-stop:
	docker compose down

# Build and run the Docker stack in the foreground with logs (Ctrl+C stops it)
[group('docker')]
docker-run: _cert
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
alias docker-up := docker-run
alias down := docker-stop
alias docker-down := docker-stop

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
