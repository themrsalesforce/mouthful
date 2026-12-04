"""Browser-based, user-approved journal access for AI agents."""
import hashlib
import os
import re
import secrets
import time

from flask import abort, g, jsonify, redirect, render_template, request

from journal import now

COOKIE = "journal_agent"
PENDING = 600
LIFETIME = 90 * 86400


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def approval_code(secret):
    return digest("approve:" + secret)


def migrate(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS agent_links (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            credential TEXT NOT NULL UNIQUE,
            approval TEXT UNIQUE,
            owner INTEGER,
            approved_at INTEGER,
            expires INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS agent_links_owner ON agent_links(owner);
    """)


def continuation():
    code = request.args.get("agent", "")
    return code if re.fullmatch("[0-9a-f]{64}", code) else ""


def register(app, db):
    @app.route("/agent", methods=["GET", "POST"])
    def agent_home():
        conn = db()
        secret = request.cookies.get(COOKIE, "")
        if request.method == "POST":
            conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM agent_links WHERE credential=? AND expires>unixepoch()",
            (digest(secret),),
        ).fetchone()
        if row:
            mode = "connected" if row["owner"] else "waiting"
            return render_template("agent.html", mode=mode, code=approval_code(secret))
        if request.method != "POST":
            return render_template("agent.html", mode="start")

        conn.execute("DELETE FROM agent_links WHERE expires<=unixepoch()")
        if conn.execute("SELECT count(*) FROM agent_links WHERE owner IS NULL").fetchone()[0] >= 1000:
            abort(429, "Too many pending connections. Try again later.")
        secret = secrets.token_urlsafe(32)
        conn.execute(
            "INSERT INTO agent_links(credential,approval,expires) VALUES(?,?,?)",
            (digest(secret), digest(approval_code(secret)), int(time.time()) + PENDING),
        )
        conn.commit()
        response = redirect("/agent", 303)
        response.set_cookie(COOKIE, secret, max_age=LIFETIME, httponly=True,
                            secure=os.getenv("COOKIE_SECURE", "1") == "1", samesite="Lax")
        return response

    @app.route("/agent/approve/<code>", methods=["GET", "POST"])
    def agent_approve(code):
        conn = db()
        if request.method == "POST":
            conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT id FROM agent_links WHERE approval=? AND owner IS NULL AND expires>unixepoch()",
            (digest(code),),
        ).fetchone()
        if not row:
            return render_template("agent.html", mode="expired"), 410
        if request.method != "POST":
            return render_template("agent.html", mode="approve", username=g.user["username"])
        conn.execute("UPDATE agent_links SET owner=?, approval=NULL, approved_at=unixepoch(), "
                     "expires=unixepoch()+? WHERE id=?", (g.user["id"], LIFETIME, row["id"]))
        conn.execute("INSERT INTO audit VALUES(?,?,?)", (g.user["id"], "AI agent connected", now()))
        conn.commit()
        return render_template("agent.html", mode="done")

    @app.delete("/api/agents/<int:link_id>")
    def revoke_agent(link_id):
        conn = db()
        conn.execute("BEGIN IMMEDIATE")
        result = conn.execute("DELETE FROM agent_links WHERE id=? AND owner=?", (link_id, g.user["id"]))
        if not result.rowcount:
            abort(404)
        conn.execute("INSERT INTO audit VALUES(?,?,?)", (g.user["id"], "AI agent disconnected", now()))
        conn.commit()
        return jsonify(ok=True)
