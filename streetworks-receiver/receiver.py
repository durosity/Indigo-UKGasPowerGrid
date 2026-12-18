#!/usr/bin/env python3
"""
Street Manager Open Data receiver (Amazon SNS HTTP subscriber).

Listens on 0.0.0.0:8799, path /sns, reached publicly as
https://your-host.example.com/sns through the Cloudflare tunnel.

- Only accepts POSTs that look like SNS messages, and verifies every message's
  signature against Amazon's certificate (must be served from sns.*.amazonaws.com).
- Confirms subscriptions automatically (SubscribeURL must be sns.*.amazonaws.com).
- Stores the latest state of each gas / electricity works permit in
  streetworks.db (see store.py) for the UK Gas & Power Grid Indigo plugin.
- Keeps the raw notifications for RAW_DAYS days for troubleshooting.
"""
import base64, datetime, glob, json, os, re, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding

import store

PORT = 8799
DATA = os.path.expanduser("~/Library/Application Support/StreetworksReceiver")
DB_PATH = os.path.join(DATA, "streetworks.db")
RAW_DAYS = 3
SNS_HOST = re.compile(r"^https://sns\.[a-z0-9-]+\.amazonaws\.com/")
MAX_BODY = 256 * 1024
_certs = {}
_db_lock = threading.Lock()
_stats = {"received": 0, "kept": 0}
os.makedirs(DATA, exist_ok=True)


def log(msg):
    line = f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(line, flush=True)
    with open(os.path.join(DATA, "receiver.log"), "a") as f:
        f.write(line + "\n")


def verify(msg):
    url = msg.get("SigningCertURL", "")
    if not SNS_HOST.match(url) or not url.endswith(".pem"):
        return False
    if url not in _certs:
        with urllib.request.urlopen(url, timeout=15) as r:
            _certs[url] = x509.load_pem_x509_certificate(r.read())
    if msg.get("Type") == "Notification":
        keys = ["Message", "MessageId", "Subject", "Timestamp", "TopicArn", "Type"]
    else:
        keys = ["Message", "MessageId", "SubscribeURL", "Timestamp", "Token", "TopicArn", "Type"]
    text = "".join(f"{k}\n{msg[k]}\n" for k in keys if k in msg)
    algo = hashes.SHA256() if msg.get("SignatureVersion") == "2" else hashes.SHA1()
    try:
        _certs[url].public_key().verify(base64.b64decode(msg["Signature"]), text.encode(),
                                        padding.PKCS1v15(), algo)
        return True
    except Exception:
        return False


def record(message_text):
    """Raw log (kept briefly) + the permit store."""
    day = datetime.date.today().isoformat()
    with open(os.path.join(DATA, f"notifications-{day}.jsonl"), "a") as f:
        f.write(json.dumps({"received": datetime.datetime.now().isoformat(), "message": message_text}) + "\n")
    _stats["received"] += 1
    try:
        event = json.loads(message_text)
    except ValueError:
        return
    with _db_lock:
        db = store.open_db(DB_PATH)
        try:
            if store.store_event(db, event):
                _stats["kept"] += 1
        finally:
            db.close()


def housekeeping():
    """Hourly: prune the store, delete old raw logs, log a summary."""
    while True:
        time.sleep(3600)
        try:
            with _db_lock:
                db = store.open_db(DB_PATH)
                removed = store.prune(db)
                total = db.execute("SELECT COUNT(*) FROM permits").fetchone()[0]
                db.close()
            cutoff = (datetime.date.today() - datetime.timedelta(days=RAW_DAYS)).isoformat()
            for f in glob.glob(os.path.join(DATA, "notifications-*.jsonl")):
                if os.path.basename(f)[14:24] < cutoff:
                    os.remove(f)
            log(f"hourly: {_stats['received']} received, {_stats['kept']} energy permits stored, "
                f"{removed} pruned, {total} in store")
            _stats.update(received=0, kept=0)
        except Exception as exc:
            log(f"housekeeping error: {exc}")


def backfill():
    """First run with the store: load the raw notifications already received."""
    if os.path.exists(DB_PATH):
        return
    n = 0
    db = store.open_db(DB_PATH)
    for f in sorted(glob.glob(os.path.join(DATA, "notifications-*.jsonl"))):
        for line in open(f):
            try:
                if store.store_event(db, json.loads(json.loads(line)["message"])):
                    n += 1
            except (ValueError, KeyError):
                continue
    total = db.execute("SELECT COUNT(*) FROM permits").fetchone()[0]
    db.close()
    log(f"backfilled store from raw logs: {n} energy events, {total} permits")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _reply(self, code):
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        self._reply(404)

    def do_POST(self):
        kind = self.headers.get("x-amz-sns-message-type", "")
        length = int(self.headers.get("Content-Length", 0) or 0)
        if self.path != "/sns" or not kind or length <= 0 or length > MAX_BODY:
            return self._reply(400)
        try:
            msg = json.loads(self.rfile.read(length))
        except ValueError:
            return self._reply(400)
        if not verify(msg):
            log(f"rejected {kind}: signature check failed")
            return self._reply(403)
        if kind == "SubscriptionConfirmation":
            sub = msg.get("SubscribeURL", "")
            if SNS_HOST.match(sub):
                with urllib.request.urlopen(sub, timeout=15) as r:
                    log(f"subscription confirmed for {msg.get('TopicArn')} (HTTP {r.status})")
            return self._reply(200)
        if kind == "Notification":
            try:
                record(msg.get("Message", ""))
            except Exception as exc:
                log(f"store error: {exc}")
            return self._reply(200)
        log(f"other message type: {kind}")
        return self._reply(200)


if __name__ == "__main__":
    backfill()
    threading.Thread(target=housekeeping, daemon=True).start()
    log(f"listening on 0.0.0.0:{PORT}/sns (store: {DB_PATH})")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
