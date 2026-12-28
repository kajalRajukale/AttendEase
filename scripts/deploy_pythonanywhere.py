"""Commit, push, and deploy the current branch to PythonAnywhere.

    python scripts/deploy_pythonanywhere.py -m "Commit message"

Needs PYTHONANYWHERE_API_TOKEN in .env. Server settings live in .env.pythonanywhere
(created on the first run, never committed) and are uploaded as the server's .env.
"""
import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
USER = "r14r"
SITE = "https://www.pythonanywhere.com"
DOMAIN = f"{USER}.pythonanywhere.com"
REPO = "https://github.com/kajalRajukale/AttendEase.git"
APP_DIR = f"/home/{USER}/AttendEase"
VENV = f"/home/{USER}/.virtualenvs/attendease"
WSGI_FILE = f"/var/www/{DOMAIN.replace('.', '_')}_wsgi.py"
SERVER_ENV = ROOT / ".env.pythonanywhere"
BUILD_TIMEOUT = 20 * 60

SERVER_ENV_TEMPLATE = """\
# Settings of the PythonAnywhere site, uploaded as its .env on every deploy. Do not commit.
DJANGO_SECRET_KEY={secret}
DJANGO_DEBUG=false
DJANGO_ALLOWED_HOSTS={domain}
CSRF_TRUSTED_ORIGINS=https://{domain}
PUBLIC_BASE_URL=https://{domain}
INSTITUTION_TIME_ZONE=Asia/Kolkata
# The data is in db.sqlite3 in the app folder; deploys keep it.
DB_PROVIDER=sqlite
"""

WSGI_CONTENT = f"""\
import sys

sys.path.insert(0, {APP_DIR!r})
from attendease.wsgi import application  # noqa: E402,F401
"""


class ApiError(Exception):
    def __init__(self, status, body):
        super().__init__(f"PythonAnywhere API error {status}: {body[:500]}")
        self.status = status


def api(method, path, data=None, upload=None):
    headers = {"Authorization": f"Token {TOKEN}"}
    body = None
    if upload is not None:
        boundary = secrets.token_hex(16)
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        body = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="content"; filename="content"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n{upload}\r\n--{boundary}--\r\n"
        ).encode()
    elif data is not None:
        body = urllib.parse.urlencode(data).encode()
    request = urllib.request.Request(f"{SITE}/api/v0/user/{USER}/{path}", data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            text = response.read().decode()
    except urllib.error.HTTPError as error:
        raise ApiError(error.code, error.read().decode(errors="replace")) from None
    try:
        return json.loads(text)
    except ValueError:
        return text


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, check=True, text=True, stdout=subprocess.PIPE).stdout.strip()


def ensure_server_env():
    if not SERVER_ENV.exists():
        SERVER_ENV.touch(mode=0o600)
        SERVER_ENV.write_text(SERVER_ENV_TEMPLATE.format(secret=secrets.token_urlsafe(50), domain=DOMAIN))
        print(f"Created {SERVER_ENV.name} with the server settings.")


def find_webapp(replace):
    """Return whether the web app exists; refuse to take over a site that is not AttendEase."""
    webapp = next((app for app in api("GET", "webapps/") if app["domain_name"] == DOMAIN), None)
    if webapp and (webapp.get("source_directory") or "").rstrip("/") != APP_DIR and not replace:
        sys.exit(f"{DOMAIN} already serves {webapp.get('source_directory')!r}. Use --replace to replace that site with AttendEase.")
    return webapp is not None


def commit_and_push(message):
    if changes := git("status", "--porcelain"):
        print(changes)
        if not message:
            sys.exit("There are uncommitted changes. Pass a commit message to commit all of them.")
        git("add", "--all")
        git("commit", "-m", message)
    git("push", "origin", "HEAD")
    return git("rev-parse", "HEAD")


def console_id():
    """Reuse one console: it must be opened in a browser once before it accepts input."""
    id_file = ROOT / git("rev-parse", "--git-path", "pythonanywhere-console")
    if id_file.exists():
        try:
            api("GET", f"consoles/{id_file.read_text()}/")
            return id_file.read_text()
        except ApiError as error:
            if error.status != 404:
                raise
    number = str(api("POST", "consoles/", {"executable": "bash", "arguments": "", "working_directory": f"/home/{USER}"})["id"])
    id_file.write_text(number)
    return number


def wait_for_result(console, marker, deadline):
    """Return (exit code, output) once the marker is printed, or None at the deadline."""
    while time.monotonic() < deadline:
        time.sleep(3)
        output = api("GET", f"consoles/{console}/get_latest_output/")["output"]
        # The typed command shows "$?" after the marker, only the result shows a number.
        if match := re.search(rf"{marker}:(\d+)", output):
            return int(match[1]), output
    return None


def wait_for_console(console, deadline):
    """Input sent while Bash is still starting is lost, so repeat a harmless echo until it answers."""
    url = f"{SITE}/user/{USER}/consoles/{console}/"
    marker = f"READY-{secrets.token_hex(4)}"
    opened = False
    while time.monotonic() < deadline:
        try:
            api("POST", f"consoles/{console}/send_input/", {"input": f'echo "{marker}:$?"\n'})
            if wait_for_result(console, marker, min(deadline, time.monotonic() + 10)):
                return
        except ApiError as error:
            if error.status != 412:  # 412: console not started yet
                raise
            time.sleep(5)
        if not opened:
            print(f"Waiting for the console. Log in, open {url} and leave it at an empty prompt.")
            webbrowser.open(url)
            opened = True
    sys.exit(f"The console did not answer. See {url}")


def run_remote(command):
    console = console_id()
    deadline = time.monotonic() + BUILD_TIMEOUT
    wait_for_console(console, deadline)
    marker = f"DEPLOY-{secrets.token_hex(4)}"
    api("POST", f"consoles/{console}/send_input/", {"input": f'{command}; echo "{marker}:$?"\n'})
    print("Building on PythonAnywhere, this takes a few minutes. Do not type in the console ...")
    result = wait_for_result(console, marker, deadline)
    url = f"{SITE}/user/{USER}/consoles/{console}/"
    if result is None:
        sys.exit(f"Build did not finish in time. See {url}")
    code, output = result
    print(output)
    if code:
        sys.exit(f"Build failed; the site was not reloaded. Details: {url}")


def main():
    global TOKEN
    parser = argparse.ArgumentParser(description="Commit, push, and deploy to PythonAnywhere.")
    parser.add_argument("-m", "--message", help="commit all local changes with this message")
    parser.add_argument("--python", default="3.12", help="Python version on PythonAnywhere (default: %(default)s)")
    parser.add_argument("--replace", action="store_true", help=f"replace another site already served at {DOMAIN}")
    args = parser.parse_args()
    if not re.fullmatch(r"3\.\d+", args.python):
        parser.error("--python must look like 3.12")

    TOKEN = os.getenv("PYTHONANYWHERE_API_TOKEN") or dotenv_values(ROOT / ".env").get("PYTHONANYWHERE_API_TOKEN")
    if not TOKEN:
        sys.exit(f"Set PYTHONANYWHERE_API_TOKEN in .env. Create a token at {SITE}/user/{USER}/account/#api_token")
    ensure_server_env()
    exists = find_webapp(args.replace)

    commit = commit_and_push(args.message)
    print(f"Pushed {commit[:8]}")

    api("POST", f"files/path{APP_DIR}/.env", upload=SERVER_ENV.read_text())
    # init + fetch instead of clone: also works for updates and in the folder that already holds .env
    run_remote(
        f"git init -q {APP_DIR} && git -C {APP_DIR} fetch -q --depth 1 {REPO} {commit}"
        f" && git -C {APP_DIR} checkout -q -f FETCH_HEAD && bash {APP_DIR}/scripts/pythonanywhere_build.sh {args.python}"
    )

    if not exists:
        # Creating expects "python312", updating expects "3.12".
        api("POST", "webapps/", {"domain_name": DOMAIN, "python_version": "python" + args.python.replace(".", "")})
    api("PATCH", f"webapps/{DOMAIN}/", {
        "python_version": args.python, "source_directory": APP_DIR, "virtualenv_path": VENV, "force_https": "true",
    })
    # Django serves static files itself, and a public /media/ mapping would expose private reports.
    for mapping in api("GET", f"webapps/{DOMAIN}/static_files/"):
        if mapping["path"].startswith(APP_DIR):
            api("DELETE", f"webapps/{DOMAIN}/static_files/{mapping['id']}/")
    api("POST", f"files/path{WSGI_FILE}", upload=WSGI_CONTENT)
    api("POST", f"webapps/{DOMAIN}/reload/")

    try:
        with urllib.request.urlopen(f"https://{DOMAIN}/ready/", timeout=60) as response:
            response.read()
    except OSError as error:
        sys.exit(f"Deployed, but https://{DOMAIN}/ready/ failed ({error}). See the error log at {SITE}/user/{USER}/webapps/")
    print(f"Deployed: https://{DOMAIN}/")


if __name__ == "__main__":
    try:
        main()
    except ApiError as error:
        sys.exit(str(error))
    except subprocess.CalledProcessError as error:
        sys.exit(f"{' '.join(error.cmd[:2])} failed.")
