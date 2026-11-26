"""School records and input validation. Money is stored in paisa."""
import contextlib
import datetime
import decimal
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
import unicodedata
from pathlib import Path


class Problem(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def clean_text(value, label, limit=120):
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise Problem(400, f"Enter {label}.")
    value = str(value).strip()
    if not value or len(value) > limit or any(ord(c) < 32 and c not in "\n\r\t" for c in value):
        raise Problem(400, f"Check {label} (up to {limit} characters).")
    return value


def digits(value):
    return "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in str(value))


def identifier(value):
    return digits(clean_text(value, "student ID", 60)).upper()


def phone_number(raw):
    value = re.sub(r"[ +()\-]", "", digits(raw))
    if not re.fullmatch(r"[1-9][0-9]{7,14}", value):
        raise Problem(400, "Use the verified phone number with its country code.")
    return value


def number(value, label, positive=True):
    try:
        n = decimal.Decimal(digits(value))
        if not n.is_finite() or not (0 <= n <= 100000000) or (positive and n == 0):
            raise ValueError()
        if n != n.quantize(decimal.Decimal("0.01")):
            raise ValueError()
    except (ValueError, decimal.InvalidOperation):
        raise Problem(400, f"Enter a valid {label} with at most two decimal places.")
    return n


def date_field(value):
    try:
        return datetime.date.fromisoformat(digits(value)).isoformat()
    except (ValueError, TypeError):
        raise Problem(400, "Enter a date as YYYY-MM-DD.")


def pin_hash(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, 260000)


def money(paisa):
    return paisa / 100


def checked_pin(pin):
    pin = digits(pin)
    if not re.fullmatch(r"[0-9]{4,12}", pin):
        raise Problem(400, "Enter a PIN of 4 to 12 digits.")
    return pin


DB_SCHEMA = """
CREATE TABLE IF NOT EXISTS students (
    student_id TEXT PRIMARY KEY, name TEXT NOT NULL, class_name TEXT NOT NULL, roll TEXT NOT NULL,
    pin_salt BLOB NOT NULL, pin_hash BLOB NOT NULL, verified_phone TEXT
);
CREATE INDEX IF NOT EXISTS guardian_phone ON students(verified_phone);
CREATE TABLE IF NOT EXISTS fees (
    id INTEGER PRIMARY KEY, student_id TEXT NOT NULL REFERENCES students(student_id),
    title TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount > 0)
);
CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY, fee_id INTEGER NOT NULL REFERENCES fees(id),
    amount INTEGER NOT NULL CHECK(amount > 0), date TEXT NOT NULL, request_id TEXT UNIQUE NOT NULL
);
CREATE INDEX IF NOT EXISTS payments_by_fee ON payments(fee_id);
CREATE TABLE IF NOT EXISTS notices (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL, date TEXT NOT NULL, category TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS results (
    id INTEGER PRIMARY KEY, student_id TEXT NOT NULL REFERENCES students(student_id), exam TEXT NOT NULL, date TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS subjects (
    id INTEGER PRIMARY KEY, result_id INTEGER NOT NULL REFERENCES results(id), name TEXT NOT NULL, score REAL NOT NULL, max REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS office_password (id INTEGER PRIMARY KEY CHECK (id=1), salt BLOB NOT NULL, hash BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS attempts (key TEXT PRIMARY KEY, count INTEGER NOT NULL, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS wa_events (message_id TEXT PRIMARY KEY, state TEXT NOT NULL, stamp INTEGER NOT NULL);
"""


class Records:
    def __init__(self, path):
        path = Path(path).resolve()
        path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
        self.path = path
        with self.open() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(DB_SCHEMA)

    @contextlib.contextmanager
    def open(self):
        db = sqlite3.connect(self.path, timeout=12)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def attempt(self, group, key, limit, seconds=900):
        # Reserve an attempt before expensive verification so concurrent guesses count.
        digest = hashlib.sha256(f"{group}|{key}".encode()).hexdigest()
        now = int(time.time())
        with self.open() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM attempts WHERE expires<=?", (now,))
            item = db.execute("SELECT count FROM attempts WHERE key=?", (digest,)).fetchone()
            if item and item["count"] >= limit:
                raise Problem(429, "Too many attempts. Please try again in 15 minutes.")
            db.execute("""INSERT INTO attempts VALUES (?,1,?)
                ON CONFLICT(key) DO UPDATE SET count=count+1""", (digest, now + seconds))
        return digest

    def clear_attempt(self, digest):
        with self.open() as db:
            db.execute("DELETE FROM attempts WHERE key=?", (digest,))

    def staff_login(self):
        raw = secrets.token_urlsafe(32)
        key = hashlib.sha256(raw.encode()).hexdigest()
        with self.open() as db:
            now = int(time.time())
            db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
            db.execute("INSERT INTO sessions VALUES (?,?)", (key, now + 8 * 3600))
        return raw

    def session(self, raw, logout=False):
        key = hashlib.sha256(raw.encode()).hexdigest()
        with self.open() as db:
            row = db.execute("SELECT expires FROM sessions WHERE token=?", (key,)).fetchone()
            if not row or row["expires"] <= time.time():
                raise Problem(401, "Sign in to the school office.")
            if logout:
                db.execute("DELETE FROM sessions WHERE token=?", (key,))

    @staticmethod
    def students(db):
        return [dict(row) for row in db.execute("""SELECT student_id AS studentId,name,
            class_name AS className,roll FROM students ORDER BY class_name,name,student_id""")]

    @staticmethod
    def fees(db, student_id=None):
        where, args = ("WHERE f.student_id=?", (student_id,)) if student_id else ("", ())
        rows = db.execute(f"""SELECT f.id,f.student_id AS studentId,f.title,f.amount,
            COALESCE(SUM(p.amount),0) AS paid FROM fees f LEFT JOIN payments p ON p.fee_id=f.id
            {where} GROUP BY f.id ORDER BY f.id""", args)
        return [dict(dict(r), amount=money(r["amount"]), paid=money(r["paid"])) for r in rows]

    @staticmethod
    def results(db, student_id=None):
        where, args = ("WHERE r.student_id=?", (student_id,)) if student_id else ("", ())
        rows = db.execute(f"""SELECT r.id,r.student_id,r.exam,r.date,s.name,s.score,s.max
            FROM results r JOIN subjects s ON s.result_id=r.id {where}
            ORDER BY r.date DESC,r.id DESC,s.id""", args)
        grouped = {}
        for r in rows:
            result = grouped.setdefault(r["id"], dict(id=r["id"], studentId=r["student_id"],
                                                        exam=r["exam"], date=r["date"], subjects=[]))
            result["subjects"].append({key: r[key] for key in ("name", "score", "max")})
        return list(grouped.values())

    @staticmethod
    def notices(db):
        return [dict(row) for row in db.execute("SELECT * FROM notices ORDER BY date DESC,id DESC")]

    def staff_data(self):
        with self.open() as db:
            db.execute("BEGIN")
            rows = db.execute("""SELECT p.id,f.student_id AS studentId,p.fee_id AS feeId,
                p.amount,p.date FROM payments p JOIN fees f ON f.id=p.fee_id ORDER BY p.date DESC,p.id DESC""")
            payments = [dict(dict(r), amount=money(r["amount"])) for r in rows]
            return dict(students=self.students(db), fees=self.fees(db), results=self.results(db),
                        notices=self.notices(db), payments=payments)

    def parent(self, data, client):
        sid = identifier(data.get("studentId"))
        pin = digits(data.get("pin", ""))
        ipkey = self.attempt("parent-ip", client, 65)
        studentkey = self.attempt("parent-id", sid, 8)
        with self.open() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT * FROM students WHERE student_id=?", (sid,)).fetchone()
            computed = pin_hash(pin[:64], row["pin_salt"] if row else bytes(16))
            correct = hmac.compare_digest(computed, row["pin_hash"] if row else bytes(32))
            if not correct or not row:
                raise Problem(401, "Check the student ID and PIN.")
            result = dict(student=dict(name=row["name"], className=row["class_name"],
                                       roll=row["roll"], studentId=sid),
                          fees=self.fees(db, sid), results=self.results(db, sid))
        self.clear_attempt(ipkey)
        self.clear_attempt(studentkey)
        return result

    def add(self, collection, data):
        with self.open() as db:
            db.execute("BEGIN IMMEDIATE")
            if collection == "students":
                sid = identifier(data.get("studentId"))
                salt = os.urandom(16)
                raw = data.get("guardianPhone")
                guardian = phone_number(raw) if raw else None
                if db.execute("SELECT 1 FROM students WHERE student_id=?", (sid,)).fetchone():
                    raise Problem(409, "This student ID already exists.")
                db.execute("INSERT INTO students VALUES (?,?,?,?,?,?,?)",
                           (sid, clean_text(data.get("name"), "student name"),
                            clean_text(data.get("className"), "class", 60),
                            clean_text(data.get("roll"), "roll number", 40),
                            salt, pin_hash(checked_pin(data.get("pin")), salt), guardian))
            elif collection in ("fees", "results"):
                sid = identifier(data.get("studentId"))
                if not db.execute("SELECT 1 FROM students WHERE student_id=?", (sid,)).fetchone():
                    raise Problem(404, "Student not found.")
                if collection == "fees":
                    db.execute("INSERT INTO fees(student_id,title,amount) VALUES (?,?,?)",
                               (sid, clean_text(data.get("title"), "fee title"),
                                int(number(data.get("amount"), "fee") * 100)))
                else:
                    self.add_result(db, sid, data)
            elif collection == "payments":
                self.add_payment(db, data)
            elif collection == "notices":
                db.execute("INSERT INTO notices(title,body,date,category) VALUES (?,?,?,?)",
                           (clean_text(data.get("title"), "notice title", 200),
                            clean_text(data.get("body"), "notice text", 5000),
                            date_field(data.get("date")), clean_text(data.get("category"), "category", 50)))
            else:
                raise Problem(404, "Page not found.")

    @staticmethod
    def add_result(db, sid, data):
        rows = data.get("subjects")
        if not isinstance(rows, list) or not 1 <= len(rows) <= 30:
            raise Problem(400, "Add between 1 and 30 subjects.")
        result_id = db.execute("INSERT INTO results(student_id,exam,date) VALUES (?,?,?)",
                               (sid, clean_text(data.get("exam"), "exam name"), date_field(data.get("date")))).lastrowid
        for row in rows:
            if not isinstance(row, dict):
                raise Problem(400, "Check the subject and marks.")
            score = number(row.get("score"), "score", positive=False)
            maximum = number(row.get("max"), "maximum mark")
            if score > maximum:
                raise Problem(400, "A score cannot exceed the maximum mark.")
            db.execute("INSERT INTO subjects(result_id,name,score,max) VALUES (?,?,?,?)",
                       (result_id, clean_text(row.get("name"), "subject"), float(score), float(maximum)))

    @staticmethod
    def add_payment(db, data):
        fid = data.get("feeId")
        if not str(fid).isascii() or not str(fid).isdigit() or len(str(fid)) > 16:
            raise Problem(400, "Choose a fee first.")
        fid = int(fid)
        amount = int(number(data.get("amount"), "payment") * 100)
        date = date_field(data.get("date"))
        request = clean_text(data.get("requestId"), "payment reference", 120)
        previous = db.execute("SELECT fee_id,amount,date FROM payments WHERE request_id=?", (request,)).fetchone()
        if previous:
            if tuple(previous) == (fid, amount, date):
                return
            raise Problem(409, "This payment reference was already used.")
        remaining = db.execute("""SELECT f.amount-COALESCE(SUM(p.amount),0) AS due
            FROM fees f LEFT JOIN payments p ON p.fee_id=f.id WHERE f.id=? GROUP BY f.id""", (fid,)).fetchone()
        if not remaining:
            raise Problem(404, "Fee not found.")
        if amount > remaining["due"]:
            raise Problem(409, "This payment exceeds the remaining balance.")
        db.execute("INSERT INTO payments(fee_id,amount,date,request_id) VALUES (?,?,?,?)",
                   (fid, amount, date, request))
