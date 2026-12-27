"""Agent village: serves the page and keeps its records in one SQLite file. Python standard library only.

Browser:  GET /api/state · PUT, PATCH or DELETE /api/doc/<collection>/<id>  (needs the X-Village header)
Agents:   POST /api/report and /api/battery  (needs "Authorization: Bearer <token>") · GET /api/paused/<agent>
          GET /api/tasks/<agent>  (needs the token too). Send finished task ids along in the report as "done".
Start keys: python server.py key <agent>  lets the village start that agent when it has work.
There is no login: keep this on your home network or put a login in front of it.
"""
import getpass, hmac, json, os, re, secrets, sqlite3, sys, threading, time, urllib.error, urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).parent
DATA = Path(os.environ.get("VILLAGE_DATA", "/data"))
COLLECTIONS = {"agents", "todos", "tasks", "plans", "battery", "controls", "log"}
ID = re.compile(r"[A-Za-z0-9_-]{1,80}\Z")
FILES = {"/icon.png": "image/png", "/manifest.webmanifest": "application/manifest+json"}
MAX_BODY, KEEP_LOG = 64_000, 1000
MAX_TALK = 20  # messages an agent may send other agents per day, so two of them can't keep each other busy
LEASE = 3600  # seconds that fetched work is kept from other runs of the same agent, so nothing is done twice
GAP, TRIES = 60, 5  # seconds between two start signals to one agent, and attempts before giving up
lock = threading.Lock()
pending, started = {}, {}  # agents to start, and how the last start went. ponytail: in memory; a restart queues everyone again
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


def starters():
    """Agents the village can start, with their secret address and key. Kept out of the database, which the page can read."""
    try:
        return json.loads((DATA / "start.json").read_text())
    except FileNotFoundError:
        return {}
    except ValueError:
        print("start.json can't be read; add the start keys again", flush=True)
        return {}


def waiting(key, col, take=False):
    """Work for an agent that no run has fetched yet."""
    out = []
    for i, body in db.execute("SELECT id, body FROM docs WHERE col=? ORDER BY json_extract(body,'$.at')", (col,)).fetchall():
        d = json.loads(body)
        mine = {"tasks": d.get("agent") == key and not d.get("done") and not d.get("idea"),
                "todos": d.get("agent") == key and d.get("answer") and not d.get("read"),
                "log": d.get("to") == key and not d.get("read")}[col]
        if mine and time.time() - d.get("taken", 0) > LEASE:
            out.append({"id": i, **d})
            if take:
                put(col, i, {**d, "taken": int(time.time())})
    return out


def wake(key):
    pending[key] = {"after": 0, "tries": 0}


def start_agents():
    """Tells Claude to start each agent that has new work. The agent then fetches that work itself."""
    keys = starters()
    with lock:
        ready = [k for k, p in pending.items() if p["after"] <= time.time() and time.time() - started.get(k, {}).get("sent", 0) >= GAP
                 and not (get("controls", k) or {}).get("paused")]
        ready = [(k, pending.pop(k)) for k in ready]
        ready = [(k, p) for k, p in ready if k in keys and (waiting(k, "tasks") or waiting(k, "todos"))]
    for k, p in ready:
        error, again = None, False
        try:
            urllib.request.urlopen(urllib.request.Request(
                keys[k]["url"], json.dumps({"text": "The village has new work for you."}).encode(),
                {"Authorization": "Bearer " + keys[k]["token"], "Content-Type": "application/json",
                 "anthropic-version": "2023-06-01", "anthropic-beta": "experimental-cc-routine-2026-04-01"}), timeout=20).close()
        except urllib.error.HTTPError as e:
            error, again = f"Claude answered {e.code}", e.code == 429 or e.code >= 500
        except Exception as e:  # this thread also hands out scheduled tasks, so it must survive
            error, again = "Claude can't be reached", True
            print(f"Start of {k} failed: {type(e).__name__}", flush=True)
        with lock:
            started[k] = {"at": now(), "sent": 0 if error else time.time(), "error": error}
            if again and p["tries"] + 1 < TRIES:
                pending.setdefault(k, {"after": time.time() + GAP * 2 ** p["tries"], "tries": p["tries"] + 1})


def add_key(agent):
    if not ID.match(agent):
        sys.exit("Use the agent's id, such as mailbot")
    url, key = input("Fire URL: ").strip(), getpass.getpass("Token (stays invisible): ").strip()
    if not url.startswith("https://") or not key:
        sys.exit("Nothing saved: the URL must start with https:// and the token can't be empty")
    path = DATA / "start.json"
    text = json.dumps({**starters(), agent: {"url": url, "token": key}})
    path.touch(0o600)
    path.write_text(text)
    print(f"Saved. The village can now start {agent}.")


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
    if key in ("taskmaster", "power"):
        raise ValueError(f"{key} is part of the village itself; use another id")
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
    said = [json.loads(b) for (b,) in db.execute("SELECT body FROM docs WHERE col='log'")]
    talk = (r.get("messages") or [])[:5]
    if talk and len(talk) + sum(l["agent"] == key and "to" in l and l["at"][:10] == at[:10] for l in said) > MAX_TALK:
        raise ValueError(f"no more than {MAX_TALK} messages to other agents a day")
    for msg in talk:
        if msg["to"] == key or not get("agents", str(msg["to"])):
            raise ValueError(f"can't send a message to {msg['to']}")
        put("log", f"{key[:40]}-{secrets.token_hex(6)}", {"agent": key, "to": msg["to"], "at": at, "text": str(msg["text"])[:1000]})
    asked = [{**q, "question": True} for q in (r.get("questions") or [])[:5]]
    for t in (r.get("todos") or [])[:20] + asked:
        tid = f"{key[:30]}-" + re.sub(r"[^A-Za-z0-9_-]+", "-", str(t["id"]))[:45]
        if not get("todos", tid):  # one you already ticked off stays done
            put("todos", tid, {"agent": key, "text": str(t["text"])[:300], "done": False, "at": at, **(
                {"question": True, "options": [str(o)[:40] for o in (t.get("options") or [])[:4]]} if t.get("question") else {})})
    idea = get("tasks", str(r.get("idea")))
    if idea and idea.get("agent") == key and idea.get("idea"):
        put("tasks", str(r["idea"]), {**idea, "picked": at})  # the page writes the last picked one on the board
    for tid in (r.get("done") or [])[:20]:
        task = get("tasks", str(tid))
        if task and task.get("agent") == key:
            put("tasks", str(tid), {**task, "done": True, "doneAt": at})
        answer = get("todos", str(tid))
        if answer and answer.get("agent") == key and answer.get("answer"):
            put("todos", str(tid), {**answer, "read": True})
        letter = get("log", str(tid))
        if letter and letter.get("to") == key:
            put("log", str(tid), {**letter, "read": True})
    db.execute("DELETE FROM docs WHERE col='log' AND id NOT IN (SELECT id FROM docs WHERE col='log' "
               "ORDER BY json_extract(body,'$.at') DESC LIMIT ?)", (KEEP_LOG,))


def battery(r):
    """How much of the token limit is left. Not a report, so nobody walks to the taskmaster for it."""
    level = lambda v: v and {"left": max(0, min(100, int(v["left"]))), "resets": str(v.get("resets", ""))[:40]}
    put("battery", "claude", {"week": level(r["week"]), "session": level(r.get("session")), "at": now()})


def hand_out(t):
    """Turns each plan that is due at time t into a task, once a day. Skips it while the last one is still open."""
    rows = db.execute("SELECT id, body FROM docs WHERE col='plans'").fetchall()
    tasks = [json.loads(b) for (b,) in db.execute("SELECT body FROM docs WHERE col='tasks'")]
    for key, body in rows:
        try:
            p, today = json.loads(body), t.date().isoformat()
            h, m = map(int, p["time"].split(":"))
            due = t.replace(hour=h, minute=m, second=0, microsecond=0)
            if p.get("last") == today or str(t.weekday()) not in p["days"] or not datetime.fromisoformat(p["at"]) < due <= t:
                continue
            if not any(x.get("plan") == key and not x.get("done") for x in tasks):
                put("tasks", f"{key[:60]}-{today}", {"agent": p["agent"], "text": p["text"], "plan": key, "done": False,
                                                     "at": t.isoformat(timespec="seconds")})
            wake(p["agent"])  # also when the last one is still open: the agent may have skipped it
            put("plans", key, {**p, "last": today})
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            print(f"Skipped plan {key}: {e!r}", flush=True)


def clock():
    while True:
        with lock, db:
            hand_out(datetime.now().astimezone())
        start_agents()
        time.sleep(5)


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
        if self.path in FILES:
            return self.send(200, (HERE / "public" / self.path[1:]).read_bytes(), FILES[self.path])
        if self.path == "/health":
            return self.send(200, {"ok": True})
        with lock, db:
            if self.path == "/api/state":
                out = {c: [] for c in COLLECTIONS}
                for col, key, body in db.execute("SELECT col, id, body FROM docs"):
                    out[col].append({"id": key, "data": json.loads(body)})
                out["starts"] = [{"id": k, "data": {f: v for f, v in started.get(k, {}).items() if f != "sent"}} for k in starters()]
                return self.send(200, out)
            if self.path.startswith("/api/tasks/"):
                if not self.is_agent():
                    return self.send(401, {"error": "wrong or missing token"})
                key = self.path[11:]
                return self.send(200, {
                    "power": get("battery", "claude"),
                    "ideas": [{"id": i, "text": d.get("text")} for i, d in ((i, json.loads(b)) for i, b in db.execute(
                        "SELECT id, body FROM docs WHERE col='tasks' ORDER BY json_extract(body,'$.at')").fetchall())
                        if d.get("agent") == key and d.get("idea") and not d.get("done")],
                    "messages": [{"id": m["id"], "from": m["agent"], "text": m["text"]} for m in waiting(key, "log", True)],
                    "tasks": [{"id": t["id"], "text": t.get("text")} for t in waiting(key, "tasks", True)],
                    "answers": [{"id": t["id"], "question": t.get("text"), "answer": t["answer"]} for t in waiting(key, "todos", True)]})
            if self.path.startswith("/api/paused/"):
                return self.send(200, {"paused": bool((get("controls", self.path[12:]) or {}).get("paused"))})
        self.send(404, {"error": "not found"})

    def is_agent(self):
        return hmac.compare_digest((self.headers.get("Authorization") or "").encode(), f"Bearer {TOKEN}".encode())

    def do_POST(self):
        action = {"/api/report": report, "/api/battery": battery}.get(self.path)
        if not action:
            return self.send(404, {"error": "not found"})
        if not self.is_agent():
            return self.send(401, {"error": "wrong or missing token"})
        self.change(lambda: action(self.body()))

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
            new = get(col, key) or {}
            if isinstance(new.get("agent"), str) and not new.get("read") and (
                    col == "tasks" and not new.get("done") and not new.get("idea") or col == "todos" and new.get("answer")):
                wake(new["agent"])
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
    if sys.argv[1:2] == ["key"]:
        sys.exit(add_key((sys.argv + [""])[2]))
    TOKEN = token()
    seed()
    for k in starters():
        wake(k)
    threading.Thread(target=clock, daemon=True).start()
    print("Agent village is open on port 8095", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8095), Handler).serve_forever()
