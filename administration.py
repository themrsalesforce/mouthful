"""Session-scoped administration and authentication history."""
import os
from ipaddress import ip_address
from pathlib import Path

from flask import abort, g, jsonify, render_template, request
from werkzeug.security import generate_password_hash


def migrate(conn):
    conn.execute("BEGIN IMMEDIATE")
    for table, columns in {
        "users": {"admin": "INTEGER NOT NULL DEFAULT 0", "suspended": "INTEGER NOT NULL DEFAULT 0",
                  "created_at": "TEXT", "last_login": "TEXT"},
        "sessions": {"elevated": "INTEGER NOT NULL DEFAULT 0", "actor": "TEXT"},
    }.items():
        existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, definition in columns.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
    conn.execute("""CREATE TABLE IF NOT EXISTS auth_events (
        id INTEGER PRIMARY KEY, occurred_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        event TEXT NOT NULL, outcome TEXT NOT NULL, username TEXT, actor TEXT, ip TEXT, browser TEXT
    )""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS stamp_user AFTER INSERT ON users
        BEGIN UPDATE users SET created_at=CURRENT_TIMESTAMP WHERE id=NEW.id; END""")
    conn.execute("CREATE INDEX IF NOT EXISTS auth_events_user ON auth_events(username, occurred_at)")
    conn.commit()


proxy_file = Path(__file__).with_name("trusted-proxy")
TRUSTED_PROXY = os.getenv("TRUSTED_PROXY_IP") or (proxy_file.read_text().strip() if proxy_file.exists() else None)


def client_ip():
    peer = request.remote_addr
    if TRUSTED_PROXY and peer == TRUSTED_PROXY:
        try:
            return str(ip_address(request.headers.get("X-Forwarded-For", "").split(",")[-1].strip()))
        except ValueError:
            pass
    return peer


def record(conn, event, outcome, username=None, actor=None):
    conn.execute("INSERT INTO auth_events(event,outcome,username,actor,ip,browser) VALUES(?,?,?,?,?,?)",
                 (event, outcome, username, actor, client_ip(), request.headers.get("User-Agent", "")[:512]))


def erase_account(conn, user):
    owner = user["id"]
    conn.execute("""DELETE FROM quota WHERE digest IN (SELECT digest FROM revoked WHERE owner=?
        UNION SELECT credential FROM agent_links WHERE owner=?) OR digest=?""", (owner, owner, user["api_hash"]))
    for table in ("photos", "photo_uploads", "replays", "audit", "targets", "meals", "conversations", "sessions", "revoked", "agent_links"):
        conn.execute(f"DELETE FROM {table} WHERE owner=?", (owner,))
    conn.execute("DELETE FROM sessions WHERE actor=?", (user["username"],))
    conn.execute("DELETE FROM users WHERE id=?", (owner,))


# Every authenticated request is recorded; the default view shows only sign-ins and admin changes.
VIEWS = {
    "important": "event NOT IN ('session','api_key','agent')",
    "failures": "outcome<>'success'",
    "all": "1",
}
EVENTS = {
    "login": "signed in", "admin_login": "signed in as administrator", "register": "created an account",
    "session": "used the journal", "api_key": "used an API key", "agent": "used an AI agent connection",
    "impersonate": "opened the journal of", "return_to_admin": "returned to admin from the journal of",
    "password": "reset the password for", "suspend": "suspended", "reactivate": "reactivated", "delete": "deleted",
}
FAILED = {"login": "Failed sign-in", "register": "Failed sign-up", "session": "Rejected browser session",
          "api_key": "Rejected API key", "agent": "Rejected AI agent request", "admin_login": "Failed admin sign-in"}
REASONS = {"denied (401)": "signed out or expired", "denied (403)": "not allowed",
           "denied (429)": "too many attempts", "denied (409)": "conflict", "denied (400)": "bad request"}
FAILED_SIGNIN = {"login", "admin_login", "register"}
ADMIN_ACTIONS = {"impersonate", "password", "suspend", "reactivate", "delete"}


def client_name(ua):
    """A short, human description of a User-Agent string."""
    ua = ua or ""
    low = ua.lower()
    for token, name in (("curl/", "curl"), ("python", "Python script"), ("claude/", "Claude app"),
                        ("edg/", "Edge"), ("firefox/", "Firefox"), ("chrome/", "Chrome"), ("safari/", "Safari")):
        if token in low:
            browser = name
            break
    else:
        browser = "Unknown client" if not ua else ua.split("/")[0][:40]
    for token, name in (("iphone", "iPhone"), ("ipad", "iPad"), ("android", "Android"),
                        ("mac os x", "Mac"), ("windows", "Windows"), ("linux", "Linux")):
        if token in low:
            return f"{browser} on {name}"
    return browser


def describe(event):
    failed = event["outcome"] != "success"
    action = EVENTS.get(event["event"], (event["event"] or "event").replace("_", " "))
    if event["event"] in ADMIN_ACTIONS or event["event"] == "return_to_admin":
        who, subject = event["actor"] or event["username"], event["username"]
    else:
        who, subject = event["username"] or ("" if failed else "Someone"), None
        if event["actor"]:
            subject = f"on behalf of {event['actor']}"
    tone = "fail" if failed else ("admin" if event["event"] in ADMIN_ACTIONS | {"admin_login", "return_to_admin"} else "ok")
    if failed:
        action = FAILED.get(event["event"], "Blocked " + action)
    return {"who": who, "action": action, "subject": subject, "tone": tone,
            "client": client_name(event["browser"]),
            "reason": ("wrong username or password" if event["outcome"] == "denied (401)" and event["event"] in FAILED_SIGNIN
                       else REASONS.get(event["outcome"], event["outcome"])) if failed else None}


def register(app, db, session_response, digest):
    def require_admin():
        if not g.get("admin_mode"):
            abort(403, "Administrator access is required.")

    @app.get("/admin")
    def admin_home():
        require_admin()
        conn = db()
        view = request.args.get("view") if request.args.get("view") in VIEWS else "important"
        users = [dict(u) for u in conn.execute("""SELECT u.id,u.username,u.suspended,u.admin,u.created_at,u.last_login,
            (SELECT MAX(occurred_at) FROM auth_events e WHERE e.username=u.username AND e.outcome='success') AS last_active
            FROM users u ORDER BY u.admin DESC, u.suspended, u.username COLLATE NOCASE""")]
        before = request.args.get("before", type=int)
        events = [dict(e, **describe(e)) for e in conn.execute(
            f"SELECT * FROM auth_events WHERE id<? AND {VIEWS[view]} ORDER BY id DESC LIMIT 51",
            (before if before is not None else 2**63-1,))]
        week = "occurred_at>=datetime('now','-7 days')"
        stats = {
            "members": len(users),
            "active": sum(not u["suspended"] for u in users),
            "suspended": sum(bool(u["suspended"]) for u in users),
            "signins": conn.execute(f"SELECT COUNT(*) FROM auth_events WHERE {week} AND outcome='success' "
                                    "AND event IN ('login','admin_login','register')").fetchone()[0],
            "failures": conn.execute(f"SELECT COUNT(*) FROM auth_events WHERE {week} AND outcome<>'success' "
                                     "AND event IN ('login','admin_login','register')").fetchone()[0],
        }
        expires = conn.execute("SELECT expires FROM sessions WHERE digest=?",
                               (digest(request.cookies.get("journal_session", "")),)).fetchone()
        return render_template("admin.html", users=users, events=events[:50], stats=stats, view=view,
                               me=g.user["username"], expires=expires["expires"] if expires else None,
                               older=events[49]["id"] if len(events) > 50 else None)

    @app.post("/api/admin/return")
    def return_to_admin():
        if g.by_key or not g.user["actor"]:
            abort(403, "An active impersonation session is required.")
        conn = db()
        conn.execute("BEGIN IMMEDIATE")
        sid = digest(request.cookies.get("journal_session", ""))
        original = conn.execute("""SELECT a.id,a.username,s.expires FROM sessions s
            JOIN users a ON a.username=s.actor
            WHERE s.digest=? AND s.owner=? AND NOT s.elevated AND s.expires>unixepoch()
            AND a.admin AND NOT a.suspended""", (sid, g.user["id"])).fetchone()
        if original is None:
            abort(403, "Your administrator session is unavailable.")
        conn.execute("DELETE FROM sessions WHERE digest=?", (sid,))
        record(conn, "return_to_admin", "success", g.user["username"], original["username"])
        return session_response(original["id"], original["username"], elevated=True, expires=original["expires"])

    @app.post("/api/admin/users/<int:uid>/<action>")
    def admin_action(uid, action):
        require_admin()
        data = request.get_json()
        if not isinstance(data, dict):
            abort(400)
        conn = db()
        conn.execute("BEGIN IMMEDIATE")
        sid = digest(request.cookies.get("journal_session", ""))
        session = conn.execute("""SELECT s.expires FROM sessions s JOIN users u ON u.id=s.owner
            WHERE s.digest=? AND s.elevated AND u.admin AND NOT u.suspended AND s.expires>unixepoch()""", (sid,)).fetchone()
        if session is None:
            abort(403)
        user = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not user or data.get("username") != user["username"]:
            abort(409, "The user list has changed. Reload the page.")
        if user["admin"]:
            abort(403, "Administrator accounts are protected.")
        name, actor = user["username"], g.user["username"]
        if action == "impersonate":
            if user["suspended"]:
                abort(409, "Reactivate this account first.")
            conn.execute("DELETE FROM sessions WHERE digest=?", (sid,))
            record(conn, action, "success", name, actor)
            return session_response(uid, name, actor=actor, expires=session["expires"])
        if action == "password":
            password = data.get("password")
            if not isinstance(password, str) or not 8 <= len(password) <= 256:
                abort(400, "Use a password of 8–256 characters.")
            conn.execute("UPDATE users SET password=? WHERE id=?", (generate_password_hash(password), uid))
        elif action in ("suspend", "reactivate"):
            conn.execute("UPDATE users SET suspended=? WHERE id=?", (action == "suspend", uid))
        elif action == "delete":
            erase_account(conn, user)
        else:
            abort(404)
        if action in ("suspend", "password"):
            conn.execute("DELETE FROM sessions WHERE owner=?", (uid,))
        record(conn, action, "success", name, actor)
        conn.commit()
        return jsonify(ok=True)
