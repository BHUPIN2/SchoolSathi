"""Receive a signed, parent-initiated WhatsApp message and reply to its sender."""
import hashlib
import hmac
import json
import os
import re
import time
import urllib.error
import urllib.request

from records import Problem, phone_number


class WhatsApp:
    def __init__(self):
        self.verify_token = os.environ.get("WA_VERIFY_TOKEN", "")
        self.app_secret = os.environ.get("WA_APP_SECRET", "")
        self.access_token = os.environ.get("WA_ACCESS_TOKEN", "")
        self.phone_id = os.environ.get("WA_PHONE_NUMBER_ID", "")
        self.version = os.environ.get("WA_GRAPH_VERSION", "")
        raw = os.environ.get("WA_PHONE_NUMBER", "")
        self.number = phone_number(raw) if raw else ""
        self.ready = bool(self.verify_token and self.app_secret and self.access_token and self.number
                          and re.fullmatch(r"[0-9]+", self.phone_id)
                          and re.fullmatch(r"v[0-9]+\.[0-9]+", self.version))

    def verify(self, query):
        if not self.ready:
            raise Problem(503, "WhatsApp is not configured.")
        supplied = query.get("hub.verify_token", [""])[0]
        if (query.get("hub.mode") != ["subscribe"] or not hmac.compare_digest(
                supplied.encode(), self.verify_token.encode())):
            raise Problem(403, "Webhook verification failed.")
        return query.get("hub.challenge", [""])[0]

    def receive(self, raw, signature, records):
        if not self.ready:
            raise Problem(503, "WhatsApp is not configured.")
        expected = "sha256=" + hmac.new(self.app_secret.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature.encode(), expected.encode()):
            raise Problem(403, "Invalid signature.")
        try:
            body = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            raise Problem(400, "Invalid webhook body.")
        if not isinstance(body, dict) or body.get("object") != "whatsapp_business_account":
            raise Problem(400, "Invalid webhook object.")
        for entry in body.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                if change.get("field") != "messages" or value.get("metadata", {}).get("phone_number_id") != self.phone_id:
                    continue
                for message in value.get("messages", []):
                    self.handle_message(message, records)

    def handle_message(self, message, records):
        mid = message.get("id", "")
        sender = message.get("from", "")
        timestamp = message.get("timestamp", "")
        if not (isinstance(mid, str) and 0 < len(mid) <= 512
                and re.fullmatch(r"[1-9][0-9]{7,14}", str(sender))
                and re.fullmatch(r"[0-9]{1,12}", str(timestamp))):
            return
        now = int(time.time())
        if not 0 <= now - int(timestamp) < 24 * 3600 - 60:
            return
        if message.get("type") in ("reaction", "system"):
            return
        with records.open() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM wa_events WHERE stamp<?", (now - 8 * 86400,))
            item = db.execute("SELECT state,stamp FROM wa_events WHERE message_id=?", (mid,)).fetchone()
            if item and item["state"] == "sent":
                return
            if item and now - item["stamp"] < 60:
                raise Problem(503, "Message is already being processed.")
            db.execute("INSERT OR REPLACE INTO wa_events VALUES (?,'processing',?)", (mid, now))
        try:
            body = str(message.get("text", {}).get("body", "")).casefold()
            reply = self.reply(body, sender, records)
            self.send(sender, reply)
        except Exception:
            with records.open() as db:
                db.execute("DELETE FROM wa_events WHERE message_id=? AND state='processing'", (mid,))
            raise
        with records.open() as db:
            db.execute("UPDATE wa_events SET state='sent',stamp=? WHERE message_id=?", (int(time.time()), mid))

    @staticmethod
    def reply(text, sender, records):
        if not any(term in text for term in ("fee", "शुल्क", "फी", "फिस", "फीस", "बाँकी", "balance", "due")):
            return "शुल्क हेर्न ‘शुल्क’ लेखेर पठाउनुहोस्।\nSend FEE to see your child's school balance."
        with records.open() as db:
            db.execute("BEGIN")
            students = db.execute("SELECT student_id,name FROM students WHERE verified_phone=? ORDER BY name",
                                  (sender,)).fetchall()
            if not students:
                return ("यो नम्बर विद्यालयमा दर्ता छैन। कृपया विद्यालयको कार्यालयमा सम्पर्क गर्नुहोस्।\n"
                        "Please contact the school office to verify your WhatsApp number.")
            response = ["विद्यालय शुल्क • School fees"]
            for student in students:
                fees = records.fees(db, student["student_id"])
                total = round(sum(f["amount"] for f in fees), 2)
                paid = round(sum(f["paid"] for f in fees), 2)
                if fees:
                    response.append(f"{student['name']}\nजम्मा / Total: रु {total:,.2f}\n"
                                    f"तिरेको / Paid: रु {paid:,.2f}\nबाँकी / Due: रु {total - paid:,.2f}")
                else:
                    response.append(f"{student['name']}\nशुल्क प्रविष्ट भएको छैन। / No fees recorded.")
            answer = "\n\n".join(response)
            if len(answer) > 4000:
                return "विस्तृत शुल्कका लागि विद्यालयमा सम्पर्क गर्नुहोस्।\nPlease call the office for your full family statement."
            return answer

    def send(self, recipient, text):
        data = json.dumps(dict(messaging_product="whatsapp", to=recipient, type="text",
                               text=dict(body=text, preview_url=False)), ensure_ascii=False).encode()
        req = urllib.request.Request(f"https://graph.facebook.com/{self.version}/{self.phone_id}/messages",
                                     data=data, headers={"Authorization": "Bearer " + self.access_token,
                                                         "Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=8) as response:
                result = json.load(response)
                if not result.get("messages"):
                    raise Problem(503, "WhatsApp did not accept the reply.")
        except (OSError, ValueError, urllib.error.URLError):
            raise Problem(503, "WhatsApp delivery is temporarily unavailable.")
