"""Agent village: serves the page and keeps its records in one SQLite file. Python standard library only.

Browser:  GET /api/state · PUT, PATCH or DELETE /api/doc/<collection>/<id>  (needs the X-Village header)
Agents:   POST /api/report  (needs "Authorization: Bearer <token>") · GET /api/paused/<agent>
There is no login: keep this on your home network or Tailscale.
"""
import hmac, json, os, re, secrets, sqlite3, threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).parent
DATA = Path(os.environ.get("VILLAGE_DATA", "/data"))
COLLECTIONS = {"agents", "todos", "controls", "log"}
ID = re.compile(r"[A-Za-z0-9_-]{1,80}\Z")
MAX_BODY, KEEP_LOG = 64_000, 1000
lock = threading.Lock()
DATA.mkdir(parents=True, exist_ok=True)
db = sqlite3.connect(DATA / "village.db", check_same_thread=False)
db.execute("CREATE TABLE IF NOT EXISTS docs(col TEXT, id TEXT, body TEXT, PRIMARY KEY(col, id))")


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def get(col, key):
    row = db.execute("SELECT body FROM docs WHERE col=? AND id=?", (col, key)).fetchone()
    return json.loads(row[0]) if row else None


def put(col, key, body):
    db.execute("INSERT OR REPLACE INTO docs VALUES(?,?,?)", (col, key, json.dumps(body)))


def token():
    path = DATA / "token.txt"
    if not path.exists():
        path.write_text(secrets.token_urlsafe(32))
        path.chmod(0o600)
    return path.read_text().strip()


def seed():
    if not db.execute("SELECT 1 FROM docs LIMIT 1").fetchone() and (HERE / "seed.json").exists():
        for path, body in json.loads((HERE / "seed.json").read_text("utf-8")).items():
            put(*path.split("/"), body)
    db.commit()


def report(r):
    key = r.get("agent")
    if not isinstance(key, str) or not ID.match(key):
        raise ValueError("agent must be a short id such as mailbot")
    at = now()
    agent = get("agents", key) or {"name": key, "role": "", "order": datetime.now().timestamp() * 1000, "custom": True}
    agent.update(state="active", connected=True, lastRun=at)
    for f in ("name", "role", "schedule"):
        if isinstance(r.get(f), str):
            agent[f] = r[f][:200]
    if isinstance(r.get("everyHours"), (int, float)):
        agent["everyHours"] = r["everyHours"]
    if isinstance(r.get("stats"), list):
        agent["stats"] = [{"label": str(s["label"])[:40], "value": str(s["value"])[:40]} for s in r["stats"][:6]]
    put("agents", key, agent)
    if r.get("text"):
        put("log", f"{key[:40]}-{secrets.token_hex(6)}", {"agent": key, "at": at, "text": str(r["text"])[:1000]})
    for t in (r.get("todos") or [])[:20]:
        tid = f"{key[:30]}-" + re.sub(r"[^A-Za-z0-9_-]+", "-", str(t["id"]))[:45]
        if not get("todos", tid):  # one you already ticked off stays done
            put("todos", tid, {"agent": key, "text": str(t["text"])[:300], "done": False, "at": at})
    db.execute("DELETE FROM docs WHERE col='log' AND id NOT IN (SELECT id FROM docs WHERE col='log' "
               "ORDER BY json_extract(body,'$.at') DESC LIMIT ?)", (KEEP_LOG,))


class Handler(BaseHTTPRequestHandler):
    server_version = "village"
    sys_version = ""

    def send(self, code, body, kind="application/json"):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        for k, v in (("Content-Type", kind), ("Content-Length", len(raw)), ("Cache-Control", "no-store"),
                     ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "SAMEORIGIN")):
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(raw)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 < n <= MAX_BODY:
            raise ValueError("empty or too large")
        data = json.loads(self.rfile.read(n))
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        return data

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            return self.send(200, (HERE / "public/index.html").read_bytes(), "text/html; charset=utf-8")
        if self.path == "/health":
            return self.send(200, {"ok": True})
        with lock:
            if self.path == "/api/state":
                out = {c: [] for c in COLLECTIONS}
                for col, key, body in db.execute("SELECT col, id, body FROM docs"):
                    out[col].append({"id": key, "data": json.loads(body)})
                return self.send(200, out)
            if self.path.startswith("/api/paused/"):
                return self.send(200, {"paused": bool((get("controls", self.path[12:]) or {}).get("paused"))})
        self.send(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/api/report":
            return self.send(404, {"error": "not found"})
        if not hmac.compare_digest((self.headers.get("Authorization") or "").encode(), f"Bearer {TOKEN}".encode()):
            return self.send(401, {"error": "wrong or missing token"})
        self.change(lambda: report(self.body()))

    def edit(self):
        parts = self.path.split("/")
        # Other websites can't send this header, so they can't change your village through your browser.
        if self.headers.get("X-Village") != "1":
            return self.send(403, {"error": "missing X-Village header"})
        if len(parts) != 5 or parts[1:3] != ["api", "doc"] or parts[3] not in COLLECTIONS or not ID.match(parts[4]):
            return self.send(404, {"error": "not found"})
        col, key = parts[3:]

        def run():
            if self.command == "DELETE":
                db.execute("DELETE FROM docs WHERE col=? AND id=?", (col, key))
            elif self.command == "PUT":
                put(col, key, self.body())
            else:
                old = get(col, key)
                if old is None:
                    raise ValueError("no such record")
                put(col, key, {**old, **self.body()})
        self.change(run)

    do_PUT = do_PATCH = do_DELETE = edit

    def change(self, fn):
        try:
            with lock, db:
                fn()
        except (ValueError, KeyError, TypeError) as e:
            return self.send(400, {"error": str(e)})
        self.send(200, {"ok": True})

    def log_message(self, fmt, *args):
        if self.command != "GET":
            super().log_message(fmt, *args)


if __name__ == "__main__":
    TOKEN = token()
    seed()
    print("Agent village is open on port 8095", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8095), Handler).serve_forever()
