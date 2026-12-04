import base64
import binascii
import hashlib
import json
import logging
import os
import secrets
import sqlite3
import time
from datetime import date
from pathlib import Path
from urllib.parse import quote, urlsplit

from flask import Flask, abort, g, jsonify, redirect, render_template, request
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

import administration
import agent_links
import journal
import meal_ai
import operations

app = Flask(__name__)
app.logger.setLevel(logging.INFO)
app.config["MAX_CONTENT_LENGTH"] = 58 * 1024 * 1024
DATA = Path(os.environ.get("DATA_DIR", "data"))
DATA.mkdir(parents=True, exist_ok=True)
DATABASE = DATA / "journal.sqlite3"
SESSION_SECONDS = 365 * 86400
CATEGORIES = ("Breakfast", "Lunch", "Dinner", "Snack")

with sqlite3.connect(DATABASE, timeout=15) as setup:
    setup.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY, username TEXT UNIQUE COLLATE NOCASE,
            password TEXT NOT NULL, api_hash TEXT UNIQUE
        );
        CREATE TABLE IF NOT EXISTS sessions (
            digest TEXT PRIMARY KEY, owner INTEGER NOT NULL, expires INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS conversations (
            id TEXT PRIMARY KEY, owner INTEGER NOT NULL, date TEXT NOT NULL,
            messages TEXT NOT NULL DEFAULT '[]', suggestion TEXT,
            revision INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS drafts_by_owner ON conversations(owner,date);
        CREATE TABLE IF NOT EXISTS meals (
            id TEXT PRIMARY KEY, owner INTEGER NOT NULL, date TEXT NOT NULL,
            title TEXT NOT NULL, category TEXT NOT NULL, calories INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS meals_by_owner ON meals(owner,date);
    """)
    agent_links.migrate(setup)
    journal.migrate(setup)
    administration.migrate(setup)


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DATABASE, timeout=15)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA secure_delete=ON")
    return g.db


@app.teardown_appcontext
def close_db(_error):
    if "db" in g:
        g.db.close()


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def versioned():
    return request.path.startswith("/v1/")


@app.errorhandler(HTTPException)
def http_error(exc):
    if g.get("auth_event"):
        db().rollback()
        administration.record(db(), g.auth_event, f"denied ({exc.code})", g.get("auth_name"))
        db().commit()
    if versioned():
        codes = {
            400: "bad_request",
            401: "unauthorized",
            403: "forbidden",
            404: "not_found",
            409: "conflict",
            413: "photo_too_large",
            415: "unsupported_media_type",
            422: "validation_failed",
            429: "rate_limited",
            500: "server_error",
        }
        code = codes.get(exc.code, "bad_request")
        if exc.code == 409 and "Idempotency" in exc.description:
            code = "idempotency_conflict"
        response = jsonify(
            error=dict(
                code=code, message=exc.description, fields={}, request_id=g.request_id
            )
        )
        if exc.code == 429:
            response.headers["Retry-After"] = str(getattr(g, "retry_after", 60))
        return response, exc.code
    return jsonify(error=exc.description), exc.code


@app.before_request
def authenticate():
    g.request_id = secrets.token_hex(12)
    path = request.path
    if path in (
        "/login",
        "/register",
        "/connect",
        "/static/connect.js",
        "/static/login.html",
        "/static/login.js",
        "/static/journal.css",
        "/static/icon.png",
        "/static/icon-192.png",
        "/static/og-card.png",
        "/static/manifest.webmanifest",
    ):
        return
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("Origin")
        if origin and urlsplit(origin).netloc != request.host:
            abort(403, "Use the app's own address to make changes.")
    if path in ("/agent", "/static/agent.js", "/api/claim-connection"):
        return
    if path in ("/api/register", "/api/login"):
        if request.method == "POST":
            # Share the allowance across workers. Proxies may deliberately group clients.
            g.auth_event = path.rsplit("/", 1)[-1]
            stamp = int(time.time())
            addr = digest(administration.client_ip() or "local")
            db().execute(
                """INSERT INTO login_windows VALUES(?,?,1) ON CONFLICT(address) DO UPDATE SET
                calls=CASE WHEN started<=excluded.started-900 THEN 1 ELSE calls+1 END,
                started=CASE WHEN started<=excluded.started-900 THEN excluded.started ELSE started END""",
                (addr, stamp),
            )
            attempts = (
                db()
                .execute("SELECT calls FROM login_windows WHERE address=?", (addr,))
                .fetchone()[0]
            )
            db().commit()
            if attempts > 40:
                abort(429, "Too many attempts. Try again in 15 minutes.")
        return
    key = request.headers.get("X-API-Key")
    g.auth_event = "api_key" if key is not None or "Authorization" in request.headers else "session"
    if "Authorization" in request.headers:
        scheme, _, key = request.headers["Authorization"].partition(" ")
        if scheme.lower() != "bearer":
            abort(401, "Use a Bearer API key.")
    if "X-Journal-Agent" in request.headers:
        g.auth_event = "agent"
        if not ((request.endpoint == "get_day" and request.method == "GET")
                or (request.endpoint == "create" and request.method == "POST")):
            abort(403)
        g.agent_digest = digest(request.cookies.get(agent_links.COOKIE, ""))
        g.user = db().execute(
            "SELECT users.* FROM users JOIN agent_links ON users.id=agent_links.owner "
            "WHERE credential=? AND expires>unixepoch() AND NOT users.suspended", (g.agent_digest,)
        ).fetchone()
        if g.user is None:
            abort(401, "Your AI agent connection has ended.")
        g.by_key = True
        authenticated(g.user)
        limit_credential(g.agent_digest)
        return
    g.by_key = key is not None
    if g.by_key:
        hashed = digest(key)
        user = (
            db().execute("SELECT * FROM users WHERE api_hash=?", (hashed,)).fetchone()
        )
        if (
            user is None
            and versioned()
            and db()
            .execute("SELECT 1 FROM revoked WHERE digest=?", (hashed,))
            .fetchone()
        ):
            abort(403, "This API key has been revoked.")
    else:
        token = request.cookies.get("journal_session", "")
        user = (
            db()
            .execute(
                """SELECT u.*,s.elevated,s.actor FROM users u JOIN sessions s ON u.id=s.owner
                               WHERE s.digest=? AND s.expires>?""",
                (digest(token), time.time()),
            )
            .fetchone()
        )
    if user is None or user["suspended"]:
        if request.endpoint == "agent_approve" and request.method == "GET" and not g.by_key:
            return redirect("/login?agent=" + quote(request.view_args["code"], safe=""))
        if (
            path in ("/", "/static/index.html", "/static/conversations.html")
            and not g.by_key
        ):
            return redirect("/login")
        abort(401, "Sign in or provide a valid API key.")
    g.user = user
    g.admin_mode = not g.by_key and bool(user["elevated"] and user["admin"])
    authenticated(user, None if g.by_key else user["actor"])
    if not g.by_key and user["actor"] and (
        path in ("/api/key", "/api/account") or request.endpoint in ("agent_approve", "revoke_agent")
    ):
        abort(403, "This action requires the account owner to sign in.")
    if g.by_key:
        scopes = set(json.loads(user["scopes"]))
        if versioned():
            scope = "days:read" if request.method in ("GET", "HEAD") else "meals:write"
            if path != "/v1/health" and scope not in scopes:
                abort(403, "API key lacks the required scope.")
        elif not (
            (path.startswith("/api/conversations") or path == "/api/meals")
            and scopes == journal.SCOPES
        ):
            abort(403, "Sign in through the browser for this action.")
        db().execute(
            "UPDATE users SET key_last_used=? WHERE id=?", (journal.now(), user["id"])
        )
        limit_credential(hashed)


def authenticated(user, actor=None):
    administration.record(db(), g.auth_event, "success", user["username"], actor)
    db().commit()
    g.auth_event = None


def limit_credential(hashed):
    tick = int(time.time())
    db().execute(
        """INSERT INTO quota VALUES(?,?,1) ON CONFLICT(digest) DO UPDATE SET
        calls=CASE WHEN started<=excluded.started-60 THEN 1 ELSE calls+1 END,
        started=CASE WHEN started<=excluded.started-60 THEN excluded.started ELSE started END""",
        (hashed, tick),
    )
    rate = db().execute("SELECT * FROM quota WHERE digest=?", (hashed,)).fetchone()
    db().commit()
    if rate["calls"] > 60:
        g.retry_after = max(1, 60 - tick + rate["started"])
        abort(429, "Wait before sending another request.")


@app.after_request
def private_responses(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    # Native POST navigation needs an Origin; send only the origin, never the approval path.
    response.headers["Referrer-Policy"] = (
        "strict-origin" if request.endpoint in ("agent_home", "agent_approve") else "no-referrer"
    )
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Request-Id"] = getattr(g, "request_id", "")
    if versioned():
        app.logger.info(
            "request_id=%s key_id=%s status=%s",
            g.request_id,
            (getattr(g, "agent_digest", None) or g.user["api_hash"] or "")[:10]
            if getattr(g, "by_key", False) and "user" in g
            else "-",
            response.status_code,
        )
    return response


def registration_open():
    return os.getenv("REGISTRATION_OPEN", "1") == "1"


def public_origin():
    """HTTPS origin for link previews and the served API contract.

    PUBLIC_ORIGIN wins, then PUBLIC_BASE_URL. The final fallback is the
    author's running journal so an existing deploy keeps its preview cards
    when neither variable is set.
    """
    return (
        os.getenv("PUBLIC_ORIGIN")
        or os.getenv("PUBLIC_BASE_URL")
        or "https://eat.mrsalesforce.com"
    ).rstrip("/")


@app.get("/static/login.html")
@app.get("/login")
@app.get("/register")
def login_page():
    enabled = registration_open()
    register = request.path == "/register"
    if register and not enabled:
        return redirect("/login")
    return render_template(
        "login.html",
        register=register,
        registration_open=enabled,
        agent=agent_links.continuation(),
        origin=public_origin(),
    )


@app.get("/connect")
def connect_page():
    return app.send_static_file("connect.html")


@app.post("/api/claim-connection")
def claim_connection():
    # The URL fragment contains a separate client-side decryption key.
    token = body().get("ticket")
    if not isinstance(token, str) or len(token) != 64:
        abort(404)
    item = Path("/dev/shm") / ("journal-handoff-" + digest(token))
    claim = item.with_suffix("." + secrets.token_hex(12))
    try:
        item.rename(claim)
    except FileNotFoundError:
        abort(410, "This link has expired or was already opened.")
    try:
        if time.time() - claim.stat().st_mtime >= 48 * 3600:
            abort(410, "This link has expired.")
        return jsonify(json.loads(claim.read_text()))
    finally:
        claim.unlink(missing_ok=True)


@app.get("/openapi.json")
def openapi():
    document = json.loads((Path(app.root_path) / "openapi.json").read_text())
    document["servers"] = [{
        "url": public_origin(),
        "description": "This journal. Paths include /v1.",
    }]
    return jsonify(document)


def body():
    value = request.get_json()
    if not isinstance(value, dict):
        abort(400, "Send a JSON object.")
    return value


def text_field(data, name, limit):
    value = data.get(name, "")
    if not isinstance(value, str) or len(value) > limit:
        abort(400, f"Check the {name} field (maximum {limit} characters).")
    return value.strip()


@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.post("/api/register")
@app.post("/api/login")
def sign_in():
    data = body()
    name = text_field(data, "username", 48)
    g.auth_name = name
    elevated = False
    db().execute("BEGIN IMMEDIATE")
    password = data.get("password")
    if len(name) < 2 or not isinstance(password, str) or not 8 <= len(password) <= 256:
        abort(
            400, "Use a username of 2–48 characters and a password of 8–256 characters."
        )
    if request.path.endswith("register"):
        if not registration_open():
            abort(403, "New account registration is closed.")
        try:
            owner = (
                db()
                .execute(
                    "INSERT INTO users(username,password) VALUES (?,?)",
                    (name, generate_password_hash(password)),
                )
                .lastrowid
            )
        except sqlite3.IntegrityError:
            abort(409, "That username is already in use.")
    else:
        user = db().execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()
        if user is None or user["suspended"] or not check_password_hash(user["password"], password):
            abort(401, "Check your username and password.")
        owner, name = user["id"], user["username"]
        elevated = bool(user["admin"])
    db().execute("UPDATE users SET last_login=CURRENT_TIMESTAMP WHERE id=?", (owner,))
    administration.record(db(), "admin_login" if elevated else g.auth_event, "success", name)
    g.auth_event = None
    return session_response(owner, name, elevated=elevated)


def session_response(owner, name, elevated=False, actor=None, expires=None):
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    if expires is None:
        expires = now + (3600 if elevated or actor else SESSION_SECONDS)
    lifetime = expires - now
    if lifetime <= 0:
        abort(401, "Your session has expired. Sign in again.")
    db().execute("DELETE FROM sessions WHERE expires<=?", (time.time(),))
    db().execute(
        "INSERT INTO sessions(digest,owner,expires,elevated,actor) VALUES (?,?,?,?,?)",
        (digest(token), owner, expires, elevated, actor),
    )
    db().commit()
    response = jsonify(username=name, admin_mode=elevated)
    response.set_cookie(
        "journal_session",
        token,
        max_age=lifetime,
        httponly=True,
        secure=os.getenv("COOKIE_SECURE", "1") == "1",
        samesite="Lax",
    )
    return response


@app.get("/api/me")
def me():
    info = {
        k: g.user[k]
        for k in ("username", "timezone", "units", "dietary_notes", "key_last_used")
    }
    audit = db().execute(
        "SELECT action,created_at FROM audit WHERE owner=? ORDER BY rowid DESC LIMIT 100",
        (g.user["id"],),
    )
    return jsonify(
        **info, admin_mode=g.admin_mode, acting_as=g.user["actor"], agents=[dict(row) for row in db().execute(
            "SELECT id,approved_at FROM agent_links WHERE owner=? AND expires>unixepoch() ORDER BY id",
            (g.user["id"],)
        )], key_active=bool(g.user["api_hash"]), audit=[dict(x) for x in audit]
    )


@app.post("/api/logout")
def logout():
    db().execute(
        "DELETE FROM sessions WHERE digest=?",
        (digest(request.cookies.get("journal_session", "")),),
    )
    db().commit()
    response = jsonify(ok=True)
    response.delete_cookie("journal_session")
    return response


@app.route("/api/key", methods=["POST", "DELETE"])
def rotate_key():
    data = body() if request.is_json else {}
    scopes = data.get("scopes", sorted(journal.SCOPES))
    if (
        not isinstance(scopes, list)
        or not scopes
        or any(not isinstance(x, str) or x not in journal.SCOPES for x in scopes)
    ):
        abort(422, "Choose valid API key scopes.")
    key = "ml_" + secrets.token_urlsafe(32) if request.method == "POST" else None
    conn = db()
    conn.execute("BEGIN IMMEDIATE")
    old = conn.execute(
        "SELECT api_hash FROM users WHERE id=?", (g.user["id"],)
    ).fetchone()[0]
    if old:
        conn.execute("INSERT OR IGNORE INTO revoked VALUES(?,?)", (g.user["id"], old))
        conn.execute("DELETE FROM quota WHERE digest=?", (old,))
    conn.execute(
        "UPDATE users SET api_hash=?,scopes=?,key_last_used=NULL WHERE id=?",
        (digest(key) if key else None, json.dumps(sorted(set(scopes))), g.user["id"]),
    )
    action = (
        "API key revoked"
        if not key
        else ("API key rotated" if old else "API key created")
    )
    conn.execute(
        "INSERT INTO audit VALUES(?,?,?)", (g.user["id"], action, journal.now())
    )
    conn.commit()
    return jsonify(key=key) if key else jsonify(ok=True)


def valid_date(value):
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except (TypeError, ValueError):
        pass
    abort(400, "Provide a date in YYYY-MM-DD format.")


@app.route("/api/conversations", methods=["GET", "POST"])
def conversations():
    owner = g.user["id"]
    if request.method == "POST":
        when = valid_date(body().get("date"))
        cid = secrets.token_urlsafe(16)
        db().execute(
            "INSERT INTO conversations(id,owner,date) VALUES (?,?,?)",
            (cid, owner, when),
        )
        db().commit()
        return jsonify(snapshot(conversation(cid))), 201
    rows = db().execute(
        """SELECT id,date FROM conversations c WHERE owner=? AND
        NOT EXISTS (SELECT 1 FROM meals WHERE id=c.id) ORDER BY date DESC,rowid DESC""",
        (owner,),
    )
    return jsonify(conversations=[dict(row) for row in rows])


def conversation(cid):
    row = (
        db()
        .execute(
            """SELECT c.*, EXISTS(SELECT 1 FROM meals WHERE id=c.id) AS saved
        FROM conversations c WHERE c.id=? AND owner=? AND NOT EXISTS (SELECT 1 FROM meals WHERE id=c.id AND deleted_at IS NOT NULL)""",
            (cid, g.user["id"]),
        )
        .fetchone()
    )
    if row is None:
        abort(404, "Meal conversation not found.")
    return row


def snapshot(row):
    return dict(
        id=row["id"],
        date=row["date"],
        saved=bool(row["saved"]),
        messages=json.loads(row["messages"]),
        suggestion=json.loads(row["suggestion"] or "null"),
    )


@app.get("/api/conversations/<cid>")
def get_conversation(cid):
    return jsonify(snapshot(conversation(cid)))


def validate_image(value):
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        abort(400, "Send a photo as a base64 data URL.")
    prefix, _, encoded = value.partition(",")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        abort(400, "The photo encoding could not be read.")
    if len(raw) > 4 * 1024 * 1024:
        abort(413, "Choose a photo smaller than 4 MiB.")
    signatures = {
        "data:image/jpeg;base64": raw.startswith(b"\xff\xd8\xff"),
        "data:image/png;base64": raw.startswith(b"\x89PNG\r\n\x1a\n"),
        "data:image/webp;base64": raw.startswith(b"RIFF") and raw[8:12] == b"WEBP",
    }
    if not signatures.get(prefix):
        abort(400, "Choose a JPEG, PNG, or WebP photo.")
    return value


@app.post("/api/conversations/<cid>/messages")
def add_message(cid):
    row = conversation(cid)
    if row["saved"]:
        abort(409, "This meal has already been saved.")
    data = body()
    content = text_field(data, "text", 4000)
    image = validate_image(data.get("image"))
    if not content and not image:
        abort(400, "Add a photo or describe your meal.")
    messages = json.loads(row["messages"])
    if len(messages) >= 40:
        abort(400, "Review and save this meal before starting another conversation.")
    if image:
        journal.charge_photos(db(), [image])
    message = {"role": "user", "content": content}
    if image:
        message["image"] = image
    messages.append(message)
    try:
        reply, suggestion = meal_ai.analyze(messages)
    except meal_ai.MealAIError as exc:
        abort(503, str(exc))
    messages.append({"role": "assistant", "content": reply})
    result = db().execute(
        """UPDATE conversations SET messages=?,suggestion=?,revision=revision+1
        WHERE id=? AND revision=? AND NOT EXISTS (SELECT 1 FROM meals WHERE id=?)""",
        (json.dumps(messages), json.dumps(suggestion), cid, row["revision"], cid),
    )
    if not result.rowcount:
        abort(409, "This conversation changed. Reopen it before continuing.")
    db().commit()
    return jsonify(snapshot(conversation(cid)))


@app.post("/api/estimate")
def estimate_photo():
    try:
        ready = meal_ai.configured()
    except meal_ai.MealAIError as exc:
        abort(503, str(exc))
    if not ready:
        abort(503, "Automatic estimates are waiting for the journal's Grok or OpenAI connection. You can enter the counts and save this photo.")
    uploads = request.files.getlist("photo")
    if not 1 <= len(uploads) <= 4:
        abort(422, "Choose one to four meal photos.")
    note = request.form.get("note", "")[:500]
    inputs = [(f.mimetype,f.read(10*1024**2+1)) for f in uploads]
    journal.charge_photos(db(), [raw for _, raw in inputs])
    messages = []
    for record in journal.prepare_photos(inputs):
        messages.append({"role":"user","content":"","image":"data:image/jpeg;base64," + base64.b64encode(record.data).decode()})
    messages[-1]["content"] = "Give your best estimate for this one meal for my review. The photos are views of the same meal. " + note
    try:
        reply, estimate = meal_ai.analyze(messages)
    except meal_ai.MealAIError as exc:
        abort(503, str(exc))
    return jsonify(reply=reply,suggestion=estimate)


@app.post("/api/conversations/<cid>/save")
def save(cid):
    data = body()
    title = text_field(data, "title", 180)
    category, calories = data.get("category"), data.get("calories")
    if (
        not title
        or category not in CATEGORIES
        or type(calories) is not int
        or not 0 <= calories <= 20000
    ):
        abort(
            400,
            "Enter a meal name, category and whole-number calorie estimate from 0 to 20,000.",
        )
    macros = [journal.numeric(data.get(k,0),k) for k in journal.MACROS]
    row = conversation(cid)
    db().execute(
        """INSERT OR IGNORE INTO meals(id,owner,date,title,category,calories,protein_g,carbs_g,fat_g)
        VALUES (?,?,?,?,?,?,?,?,?)""",
        (cid, g.user["id"], row["date"], title, category, calories,*macros),
    )
    db().commit()
    meal = (
        db()
        .execute("SELECT id,date,title,category,calories FROM meals WHERE id=?", (cid,))
        .fetchone()
    )
    return jsonify(dict(meal))


@app.get("/api/meals")
def meals():
    query = "SELECT id,date,title,category,calories FROM meals WHERE owner=? AND deleted_at IS NULL AND status='confirmed'"
    params = [g.user["id"]]
    if "date" in request.args:
        query += " AND date=?"
        params.append(valid_date(request.args["date"]))
    rows = db().execute(query + " ORDER BY date DESC,rowid DESC", params)
    return jsonify(meals=[dict(row) for row in rows])


administration.register(app, db, session_response, digest)
agent_links.register(app, db)
journal.register(app, db)
operations.install(app, db)

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "8793")))
