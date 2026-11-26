"""School Saathi local office server. Run 'python server.py --help' for setup."""
import argparse
import getpass
import hmac
import http.cookies
import json
import mimetypes
import os
import sqlite3
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from records import Problem, Records, checked_pin, identifier, phone_number, pin_hash
from whatsapp import WhatsApp


HERE = Path(__file__).resolve().parent
WEBHOOK = "/webhooks/whatsapp"


class SchoolServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, host, port, records, static):
        self.records = records
        self.static = Path(static).resolve()
        if records.path.is_relative_to(self.static):
            raise ValueError("Keep the database outside the public directory.")
        self.school_name = os.environ.get("SCHOOL_NAME", "School Saathi")
        self.wa = WhatsApp()
        origin = os.environ.get("SCHOOL_ORIGIN", "").strip().rstrip("/")
        self.secure = bool(origin)
        if origin:
            url = urlsplit(origin)
            if url.scheme != "https" or not url.netloc or url.path or url.query or url.fragment or url.username:
                raise ValueError("SCHOOL_ORIGIN must be the HTTPS origin of your portal.")
        elif host not in ("127.0.0.1", "localhost"):
            raise ValueError("Set SCHOOL_ORIGIN when listening beyond localhost.")
        self.office_password = os.environ.get("SCHOOL_STAFF_PASSWORD") or ""
        if self.office_password and len(self.office_password) < 12:
            raise ValueError("Use a school office password with at least 12 characters.")
        super().__init__((host, port), Handler)
        self.origins = {origin} if origin else {f"http://localhost:{self.server_port}",
                                                f"http://127.0.0.1:{self.server_port}"}
        self.hosts = {urlsplit(x).netloc for x in self.origins}


class Handler(BaseHTTPRequestHandler):
    server_version = "SchoolSaathi"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, fmt, *args):
        # The webhook subscription challenge carries a secret in its query string.
        pass

    def response(self, status, body=b"", kind="application/json; charset=utf-8", cookie=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "object-src 'none'; base-uri 'self'; frame-ancestors 'none'")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json(self, data, status=200, cookie=None):
        self.response(status, json.dumps(data, ensure_ascii=False).encode(), cookie=cookie)

    def body(self, limit=131072):
        length = self.headers.get("Content-Length", "")
        if not length.isascii() or not length.isdigit() or len(length) > 9:
            raise Problem(411, "Request length required.")
        if int(length) > limit:
            raise Problem(413, "Request too large.")
        return self.rfile.read(int(length))

    def check_host(self):
        if self.headers.get("Host", "") not in self.server.hosts:
            raise Problem(403, "Invalid site address.")

    def get_cookie(self):
        jar = http.cookies.SimpleCookie()
        jar.load(self.headers.get("Cookie", ""))
        token = jar.get("school_office")
        return token.value if token else ""

    def office_cookie(self, raw=""):
        secure = "; Secure" if self.server.secure else ""
        return f"school_office={raw}; HttpOnly; Path=/api/staff; SameSite=Strict; Max-Age={28800 if raw else 0}{secure}"

    def dispatch(self):
        self.check_host()
        url = urlsplit(self.path)
        path = url.path
        db = self.server.records
        if self.command in ("GET", "HEAD"):
            if path == WEBHOOK:
                response = self.server.wa.verify(parse_qs(url.query))
                return self.response(200, response.encode(), "text/plain; charset=utf-8")
            if path == "/api/status":
                wa = self.server.wa
                return self.json(dict(live=True, whatsappNumber=wa.number if wa.ready else "",
                                      schoolName=self.server.school_name))
            if path == "/api/notices":
                with db.open() as connection:
                    return self.json(dict(notices=db.notices(connection)))
            if path == "/api/staff/data":
                db.session(self.get_cookie())
                return self.json(db.staff_data())
            if path.startswith("/api/"):
                raise Problem(404, "Page not found.")
            return self.serve_file(path)
        if path == WEBHOOK:
            self.server.wa.receive(self.body(1048576), self.headers.get("X-Hub-Signature-256", ""), db)
            return self.json(dict(ok=True))
        # Requests from browsers must be same-origin. API operations accept only JSON,
        # so a cross-origin HTML form cannot submit them. No cross-origin preflight is granted.
        if self.headers.get("Origin") and self.headers.get("Origin") not in self.server.origins:
            raise Problem(403, "Open this page from the school portal.")
        if self.headers.get_content_type() != "application/json":
            raise Problem(415, "Send a JSON request.")
        try:
            data = json.loads(self.body())
        except (ValueError, UnicodeDecodeError):
            raise Problem(400, "Invalid JSON.")
        if not isinstance(data, dict):
            raise Problem(400, "Invalid request.")
        if path == "/api/parent":
            return self.json(db.parent(data, self.client_address[0]))
        if path == "/api/staff/login":
            return self.login(data)
        if path.startswith("/api/staff/"):
            logout = path == "/api/staff/logout"
            db.session(self.get_cookie(), logout=logout)
            if logout:
                return self.json(dict(ok=True), cookie=self.office_cookie())
            db.add(path[len("/api/staff/"):], data)
            return self.json(dict(ok=True))
        raise Problem(404, "Page not found.")

    def login(self, data):
        db = self.server.records
        password = data.get("password")
        if not isinstance(password, str) or len(password) > 512:
            raise Problem(401, "Check the school office password.")
        gate = db.attempt("staff-ip", self.client_address[0], 12)
        if self.server.office_password:
            ok = hmac.compare_digest(password.encode(), self.server.office_password.encode())
        else:
            with db.open() as connection:
                saved = connection.execute("SELECT salt,hash FROM office_password WHERE id=1").fetchone()
            if not saved:
                raise Problem(503, "Set the school office password on the server first.")
            ok = hmac.compare_digest(pin_hash(password, saved["salt"]), saved["hash"])
        if not ok:
            raise Problem(401, "Check the school office password.")
        db.clear_attempt(gate)
        return self.json(dict(ok=True), cookie=self.office_cookie(db.staff_login()))

    def serve_file(self, path):
        decoded = unquote(path)
        if "\x00" in decoded or "\\" in decoded or ":" in decoded:
            raise Problem(404, "Page not found.")
        public = self.server.static
        target = (public / decoded.lstrip("/")).resolve()
        if not target.is_relative_to(public):
            raise Problem(404, "Page not found.")
        if target.is_dir():
            if not path.endswith("/"):
                self.send_response(308)
                self.send_header("Location", path + "/")
                self.end_headers()
                return
            target = (target / "index.html").resolve()
        if not target.is_relative_to(public) or not target.is_file():
            raise Problem(404, "Page not found.")
        kind = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if kind.startswith("text/"):
            kind += "; charset=utf-8"
        self.response(200, target.read_bytes(), kind)

    def run(self):
        try:
            self.dispatch()
        except Problem as error:
            self.json(dict(error=str(error)), error.status)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except sqlite3.OperationalError:
            self.json(dict(error="The database is unavailable. Please try again."), 503)
        except Exception as error:
            # Avoid logging form bodies, credentials, phone numbers, or webhook query strings.
            print("Request failed:", type(error).__name__, file=sys.stderr)
            self.json(dict(error="The school service could not complete this request."), 500)

    do_GET = do_HEAD = do_POST = run


def office_setup(records):
    password = getpass.getpass("New school office password (12 or more characters): ")
    if not 12 <= len(password) <= 512 or getpass.getpass("Repeat password: ") != password:
        raise ValueError("The passwords must match and contain 12 to 512 characters.")
    salt = os.urandom(16)
    with records.open() as db:
        db.execute("INSERT OR REPLACE INTO office_password VALUES (1,?,?)", (salt, pin_hash(password, salt)))
        db.execute("DELETE FROM sessions")
    print("School office password saved. Existing office sessions have been signed out.")


def student_access(records, student_id):
    student_id = identifier(student_id)
    with records.open() as db:
        if not db.execute("SELECT 1 FROM students WHERE student_id=?", (student_id,)).fetchone():
            raise ValueError("Student not found.")
    pin = getpass.getpass("New student PIN (Enter to keep): ")
    raw = input("Verified guardian number with country code (Enter to keep, '-' to remove): ").strip()
    guardian = phone_number(raw) if raw and raw != "-" else None
    with records.open() as db:
        if pin:
            salt = os.urandom(16)
            db.execute("UPDATE students SET pin_salt=?,pin_hash=? WHERE student_id=?",
                       (salt, pin_hash(checked_pin(pin), salt), student_id))
        if raw:
            db.execute("UPDATE students SET verified_phone=? WHERE student_id=?", (guardian, student_id))
    print("Student access saved.")


def main():
    parser = argparse.ArgumentParser(description="School Saathi parent portal and office")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--set-office-password", action="store_true", help="set or change the office password")
    actions.add_argument("--student-access", metavar="STUDENT_ID", help="reset a PIN or change a verified guardian number")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--office", action="store_true",
                        help="launch the local school office and set its password on first use")
    args = parser.parse_args()
    data = Path(os.environ.get("SCHOOL_DB") or HERE / "data" / "school.sqlite3")
    public = HERE / "public"
    if data.resolve().is_relative_to(public.resolve()):
        raise ValueError("Keep the database outside the public directory.")
    records = Records(data)
    if args.set_office_password:
        return office_setup(records)
    if args.student_access:
        return student_access(records, args.student_access)
    if args.office and not os.environ.get("SCHOOL_STAFF_PASSWORD"):
        with records.open() as db:
            configured = db.execute("SELECT 1 FROM office_password WHERE id=1").fetchone()
        if not configured:
            office_setup(records)
    with SchoolServer(args.host, args.port, records, public) as server:
        print(f"School Saathi is running on http://{args.host}:{server.server_port}/", flush=True)
        if args.office:
            import webbrowser
            webbrowser.open(f"http://{args.host}:{server.server_port}/staff/")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    try:
        main()
    except (ValueError, Problem) as exc:
        sys.exit(str(exc))
