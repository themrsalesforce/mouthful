"""Versioned food journal shared by the browser and the assistant."""

import base64
import binascii
import hashlib
import json
import math
import secrets
import zipfile
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import abort, g, jsonify, request, send_file
from werkzeug.security import check_password_hash

from photos import PHOTO_COLUMNS, install_photos, photo_list, photo_schema, prepare_photos, save_photos

MACROS = ("protein_g", "carbs_g", "fat_g")
TARGETS = ("goal_kcal", "expenditure_kcal", *MACROS)
SCOPES = {"days:read", "meals:write"}
FIELDS = {
    "date",
    "meal_type",
    "eaten_at",
    "name",
    "kcal",
    *MACROS,
    "estimate_confidence",
    "source",
    "note",
    "status",
}
ENUMS = {
    "meal_type": ("breakfast", "lunch", "dinner", "snack"),
    "estimate_confidence": ("low", "medium", "high"),
    "source": ("photo", "menu", "text", "manual"),
    "status": ("confirmed", "pending"),
}


def migrate(conn):
    additions = {
        "users": {
            "timezone": "TEXT DEFAULT 'America/New_York'",
            "units": "TEXT DEFAULT 'us'",
            "dietary_notes": "TEXT DEFAULT ''",
            "key_last_used": "TEXT",
            "scopes": """TEXT DEFAULT '["days:read","meals:write"]'""",
        },
        "meals": {
            **{k: "REAL DEFAULT 0" for k in MACROS},
            "eaten_at": "TEXT",
            "estimate_confidence": "TEXT DEFAULT 'medium'",
            "note": "TEXT DEFAULT ''",
            "status": "TEXT DEFAULT 'confirmed'",
            "source": "TEXT DEFAULT 'text'",
            "created_by": "TEXT DEFAULT 'user'",
            "created_at": "TEXT",
            "updated_at": "TEXT",
            "deleted_at": "TEXT",
            "user_edited": "INTEGER DEFAULT 0",
        },
    }
    for table, cols in additions.items():
        existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, definition in cols.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS login_windows(address TEXT PRIMARY KEY, started INTEGER, calls INTEGER);
        CREATE TABLE IF NOT EXISTS targets(owner INTEGER, effective_from TEXT, goal_kcal INTEGER,
            expenditure_kcal INTEGER, protein_g REAL, carbs_g REAL, fat_g REAL,
            PRIMARY KEY(owner,effective_from));
        CREATE TABLE IF NOT EXISTS replays(owner INTEGER, token TEXT, signature TEXT, result TEXT, created_at TEXT,
            PRIMARY KEY(owner,token));
        CREATE TABLE IF NOT EXISTS audit(owner INTEGER, action TEXT, created_at TEXT);
        CREATE TABLE IF NOT EXISTS quota(digest TEXT PRIMARY KEY, started INTEGER, calls INTEGER);
        CREATE TABLE IF NOT EXISTS revoked(owner INTEGER, digest TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS photo_uploads(owner INTEGER, day TEXT, digest TEXT,
            PRIMARY KEY(owner,day,digest));
    """
        + photo_schema
    )
    existing = {r[1] for r in conn.execute("PRAGMA table_info(photos)")}
    for name, definition in PHOTO_COLUMNS.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE photos ADD COLUMN {name} {definition}")


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def today():
    return datetime.now(ZoneInfo(g.user["timezone"])).date().isoformat()


DAILY_PHOTOS = 20


def charge_photos(conn, items):
    """Count distinct photos per account per local day. The same photo sent for an
    estimate, a re-estimate and the save counts once."""
    digests = {hashlib.sha256(raw if isinstance(raw, bytes) else str(raw).encode()).hexdigest()
               for raw in items}
    if not digests:
        return
    zone = ZoneInfo(g.user["timezone"])
    local = datetime.now(zone)
    day = local.date().isoformat()
    owner = g.user["id"]
    began = not conn.in_transaction
    if began:
        conn.execute("BEGIN IMMEDIATE")
    seen = {r[0] for r in conn.execute(
        "SELECT digest FROM photo_uploads WHERE owner=? AND day=?", (owner, day))}
    if len(seen | digests) > DAILY_PHOTOS:
        if began:
            conn.rollback()
        midnight = datetime.combine(local.date() + timedelta(days=1), datetime.min.time(), zone)
        g.retry_after = max(60, int((midnight - local).total_seconds()))
        abort(429, f"You've reached today's limit of {DAILY_PHOTOS} photos. "
                   "You can still log meals without a photo.")
    conn.executemany("INSERT OR IGNORE INTO photo_uploads VALUES(?,?,?)",
                     [(owner, day, d) for d in digests - seen])
    if began:
        conn.commit()


def iso_day(value):
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except (ValueError, TypeError):
        pass
    abort(422, "Use a date in YYYY-MM-DD format.")


def obj(value):
    if not isinstance(value, dict):
        abort(422, "Expected a JSON object.")
    return value


def numeric(value, key):
    if (
        type(value) not in (int, float)
        or not 0 <= value <= 1000000
        or not math.isfinite(value)
    ):
        abort(422, f"{key} must be a number between 0 and 1,000,000.")
    return round(value, 1) if key in MACROS else round(value)


def fields(data, creating):
    extra = data.keys() - FIELDS
    if extra:
        abort(422, "Unknown meal field: " + min(extra))
    if creating:
        missing = {"name", "kcal", "meal_type", *MACROS} - data.keys()
        if missing:
            abort(422, "Missing meal field: " + min(missing))
        data = {
            "status": "pending",
            "estimate_confidence": "medium",
            "source": "text" if g.by_key else "manual",
            "note": "",
            **data,
        }
    result = dict(data)
    for key, value in data.items():
        if key in ENUMS and value not in ENUMS[key]:
            abort(422, f"Invalid {key}.")
        if key in ("name", "note"):
            if not isinstance(value, str) or len(value) > (
                200 if key == "name" else 500
            ):
                abort(422, f"Invalid {key}.")
            result[key] = value.strip()
            if key == "name" and not result[key]:
                abort(422, "Enter a meal name.")
        if key in (*MACROS, "kcal"):
            result[key] = numeric(value, key)
        if key == "eaten_at" and value is not None:
            try:
                stamp = datetime.fromisoformat(value)
                if stamp.utcoffset() is None:
                    raise ValueError
                result[key] = stamp.astimezone(UTC).isoformat()
            except (TypeError, ValueError, OverflowError):
                abort(422, "Use a timestamp with a timezone offset.")
    if "date" in data:
        result["date"] = iso_day(data["date"])
    elif creating or result.get("eaten_at"):
        stamp = result.get("eaten_at")
        result["date"] = (
            datetime.fromisoformat(stamp)
            .astimezone(ZoneInfo(g.user["timezone"]))
            .date()
            .isoformat()
            if stamp
            else today()
        )
    for public, internal in (
        ("name", "title"),
        ("kcal", "calories"),
        ("meal_type", "category"),
    ):
        if public in result:
            value = result.pop(public)
            result[internal] = value.title() if public == "meal_type" else value
    return result


def read_input(with_images=False, attachment=False):
    blobs = []
    if with_images and request.mimetype == "multipart/form-data":
        if (
            set(request.files) - {"meal", "photo"}
            or set(request.form) - {"meal"}
            or len(request.form.getlist("meal")) + len(request.files.getlist("meal"))
            > 1
            or len(request.files.getlist("photo")) > 4
        ):
            abort(422, "Use one meal part and up to four photo parts.")
        part = request.files.get("meal")
        try:
            data = obj(
                json.loads(
                    part.read() if part is not None else request.form.get("meal", "{}")
                )
            )
        except (ValueError, UnicodeError):
            abort(400, "Malformed meal JSON.")
        blobs = [
            (f.mimetype, f.read(10 * 1024**2 + 1))
            for f in request.files.getlist("photo")
        ]
    else:
        data = dict(obj(request.get_json()))
    url = None
    if with_images:
        encoded = data.pop("photos", [])
        url = data.pop("photo_url", None)
        if (
            not isinstance(encoded, list)
            or len(encoded) + len(blobs) + (url is not None) > 4
        ):
            abort(422, "Attach up to four photos.")
        for item in encoded:
            try:
                blobs.append(
                    (
                        obj(item)["content_type"],
                        base64.b64decode(item["data_base64"], validate=True),
                    )
                )
            except (binascii.Error, ValueError, KeyError, TypeError):
                abort(400, "Invalid base64 photo.")
        if attachment and (data or not (blobs or url)):
            abort(422, "Supply photos to attach.")
    return data, blobs, url


def register(app, db):
    install_photos(app, db)

    def owner():
        return g.user["id"]

    def target(day):
        row = (
            db()
            .execute(
                "SELECT effective_from,goal_kcal,expenditure_kcal,protein_g,carbs_g,fat_g FROM targets WHERE owner=? AND effective_from<=? ORDER BY effective_from DESC LIMIT 1",
                (owner(), day),
            )
            .fetchone()
        )
        return dict(row) if row else None

    def summary(day):
        sums = (
            db()
            .execute(
                """SELECT coalesce(sum(calories),0) eaten_kcal, round(coalesce(sum(protein_g),0),1) protein_g,
            round(coalesce(sum(carbs_g),0),1) carbs_g, round(coalesce(sum(fat_g),0),1) fat_g FROM meals
            WHERE owner=? AND date=? AND deleted_at IS NULL AND status='confirmed'""",
                (owner(), day),
            )
            .fetchone()
        )
        totals = dict(sums)
        goal = target(day)
        for key, source in (
            ("remaining_kcal", "goal_kcal"),
            ("deficit_kcal", "expenditure_kcal"),
        ):
            totals[key] = goal[source] - totals["eaten_kcal"] if goal else None
        return dict(date=day, targets=goal, totals=totals)

    def lookup(mid):
        row = (
            db()
            .execute(
                "SELECT * FROM meals WHERE owner=? AND id=? AND deleted_at IS NULL",
                (owner(), mid),
            )
            .fetchone()
        )
        if row is None:
            abort(404, "Meal not found.")
        return row

    def present(row):
        result = {
            k: row[k]
            for k in (
                "id",
                "date",
                "eaten_at",
                *MACROS,
                "note",
                "status",
                "source",
                "estimate_confidence",
                "created_by",
                "created_at",
                "updated_at",
            )
        }
        return dict(
            result,
            name=row["title"],
            kcal=row["calories"],
            meal_type=row["category"].lower(),
            photos=photo_list(db(), owner(), row["id"]),
        )

    def logged_days():
        return [
            r[0]
            for r in db().execute(
                "SELECT DISTINCT date FROM meals WHERE owner=? AND deleted_at IS NULL ORDER BY date DESC",
                (owner(),),
            )
        ]

    @app.get("/v1/health")
    def health():
        result = {"status": "ok", "user_id": owner(), "timezone": g.user["timezone"]}
        if not g.by_key or "days:read" in json.loads(g.user["scopes"]):
            result.update(units=g.user["units"], dietary_notes=g.user["dietary_notes"])
        return jsonify(result)

    @app.get("/v1/days/today", defaults={"day": None})
    @app.get("/v1/days/<day>")
    def get_day(day):
        day = day or today()
        db().execute("BEGIN")
        result = summary(iso_day(day))
        rows = db().execute(
            "SELECT * FROM meals WHERE owner=? AND date=? AND deleted_at IS NULL ORDER BY coalesce(eaten_at,created_at),rowid",
            (owner(), day),
        )
        return jsonify(
            **result,
            timezone=g.user["timezone"],
            meals=[
                present(r)
                for r in rows
                if r["status"] == "confirmed"
                or request.args.get("include_pending", "true") != "false"
            ],
        )

    @app.get("/v1/days")
    def days():
        db().execute("BEGIN")
        start, end = (
            date.fromisoformat(iso_day(request.args.get(k))) for k in ("from", "to")
        )
        span = (end - start).days
        if not 0 <= span < 92:
            abort(422, "Choose a range of 1 to 92 days.")
        return jsonify(
            days=[
                summary((start + timedelta(days=i)).isoformat())
                for i in range(span + 1)
            ]
        )

    @app.get("/v1/history")
    @app.get("/api/history")
    def history():
        db().execute("BEGIN")
        return jsonify(days=[summary(d) for d in logged_days()])

    def write(data, blobs, url, action):
        key = request.headers.get("Idempotency-Key")
        if key is not None and not 1 <= len(key) <= 128:
            abort(422, "Invalid idempotency key.")
        signature = hashlib.sha256(
            json.dumps(
                [
                    request.method,
                    request.path,
                    data,
                    url,
                    [(mime, hashlib.sha256(raw).hexdigest()) for mime, raw in blobs],
                ],
                sort_keys=True,
            ).encode()
        ).hexdigest()

        def replay():
            row = (
                db()
                .execute(
                    "SELECT * FROM replays WHERE owner=? AND token=?", (owner(), key)
                )
                .fetchone()
            )
            if row:
                if row["signature"] != signature:
                    abort(409, "Idempotency key was used with a different request.")
                return (
                    ("", 204)
                    if row["result"] == "null"
                    else (jsonify(json.loads(row["result"])), 200)
                )

        cached = replay() if key else None
        if cached:
            return cached
        charge_photos(db(), [raw for _, raw in blobs] + ([url] if url is not None else []))
        records = prepare_photos(blobs, url) if blobs or url is not None else []
        db().execute("BEGIN IMMEDIATE")
        # Image processing can outlast a logout, key rotation or account erasure.
        if hasattr(g, "agent_digest"):
            active = db().execute(
                "SELECT 1 FROM agent_links WHERE owner=? AND credential=? AND expires>unixepoch()",
                (owner(), g.agent_digest),
            ).fetchone()
        elif g.by_key:
            active = (
                db()
                .execute(
                    "SELECT 1 FROM users WHERE id=? AND api_hash=?",
                    (owner(), g.user["api_hash"]),
                )
                .fetchone()
            )
        else:
            session = hashlib.sha256(
                request.cookies.get("journal_session", "").encode()
            ).hexdigest()
            active = (
                db()
                .execute(
                    "SELECT 1 FROM sessions WHERE owner=? AND digest=? AND expires>unixepoch()",
                    (owner(), session),
                )
                .fetchone()
            )
        if not active:
            abort(401, "The credential used to start this request is no longer active.")
        cached = replay() if key else None
        if cached:
            db().rollback()
            return cached
        result, status = action(records)
        if key:
            db().execute(
                "INSERT INTO replays VALUES(?,?,?,?,?)",
                (owner(), key, signature, json.dumps(result), now()),
            )
        db().commit()
        return ("", 204) if result is None else (jsonify(result), status)

    @app.route("/v1/targets", methods=["GET", "PUT"])
    def targets():
        if request.method == "GET":
            return jsonify(target(today()))
        data = obj(request.get_json())
        if set(data) != {"effective_from", *TARGETS}:
            abort(422, "Supply effective_from and all five daily targets.")
        day = iso_day(data["effective_from"])
        values = [numeric(data[k], k) for k in TARGETS]

        def update(_):
            db().execute(
                "INSERT OR REPLACE INTO targets VALUES(?,?,?,?,?,?,?)",
                (owner(), day, *values),
            )
            return target(day), 200

        return write(data, [], None, update)

    @app.post("/v1/meals")
    def create():
        data, blobs, url = read_input(True)
        values = fields(data, True)

        def insert(records):
            mid = secrets.token_urlsafe(16)
            row = dict(
                values,
                id=mid,
                owner=owner(),
                created_by="assistant" if g.by_key else "user",
                created_at=now(),
                updated_at=now(),
            )
            db().execute(
                f"INSERT INTO meals({','.join(row)}) VALUES({','.join('?' for _ in row)})",
                tuple(row.values()),
            )
            save_photos(db(), owner(), mid, records)
            return dict(present(lookup(mid)), day=summary(row["date"])["totals"]), 201

        return write(data, blobs, url, insert)

    @app.route("/v1/meals/<mid>", methods=["GET", "PATCH", "DELETE"])
    @app.post("/v1/meals/<mid>/photos")
    def meal(mid):
        if request.method == "GET":
            return jsonify(present(lookup(mid)))
        add = request.method == "POST"
        data, blobs, url = (
            ({}, [], None) if request.method == "DELETE" else read_input(add, add)
        )
        values = fields(data, False)

        def change(records):
            current = lookup(mid)
            if request.method == "DELETE":
                db().execute("UPDATE meals SET deleted_at=? WHERE id=?", (now(), mid))
                return None, 204
            if g.by_key and current["user_edited"] and values:
                abort(
                    409, "This meal was edited in the app. Make further changes there."
                )
            if records:
                save_photos(db(), owner(), mid, records)
            updates = dict(values, updated_at=now())
            if not g.by_key and values:
                updates["user_edited"] = 1
            db().execute(
                f"UPDATE meals SET {','.join(k + '=?' for k in updates)} WHERE id=?",
                (*updates.values(), mid),
            )
            result = present(lookup(mid))
            return dict(
                result, day=summary(result["date"])["totals"]
            ), 201 if add else 200

        return write(data, blobs, url, change)

    @app.patch("/api/profile")
    def profile():
        data = obj(request.get_json())
        if set(data) - {"timezone", "units", "dietary_notes"}:
            abort(422, "Unknown profile field.")
        try:
            ZoneInfo(data.get("timezone", g.user["timezone"]))
        except (TypeError, ValueError, ZoneInfoNotFoundError):
            abort(422, "Choose a valid timezone.")
        if (
            data.get("units", "us") not in ("us", "metric")
            or not isinstance(data.get("dietary_notes", ""), str)
            or len(data.get("dietary_notes", "")) > 2000
        ):
            abort(422, "Check your units and dietary notes.")
        if data:
            db().execute(
                f"UPDATE users SET {','.join(k + '=?' for k in data)} WHERE id=?",
                (*data.values(), owner()),
            )
            db().commit()
        return jsonify(ok=True)

    @app.get("/v1/export")
    @app.get("/api/export")
    def export():
        import tempfile

        db().execute("BEGIN")
        bundle = tempfile.SpooledTemporaryFile(max_size=8 * 1024**2)
        with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED) as z:
            data = {
                "profile": {
                    k: g.user[k]
                    for k in ("username", "timezone", "units", "dietary_notes")
                }
            }
            for table in ("targets", "meals", "audit", "conversations"):
                data[table] = [
                    dict(r)
                    for r in db().execute(
                        f"SELECT * FROM {table} WHERE owner=?", (owner(),)
                    )
                ]
            data["photos"] = []
            for r in db().execute(
                "SELECT id,meal_id,data,metadata FROM photos WHERE owner=?",
                (owner(),),
            ):
                path = f"photos/{r['id']}.jpg"
                z.writestr(path, r["data"])
                item = dict(id=r["id"], meal_id=r["meal_id"], path=path)
                if r["metadata"]:
                    item["metadata"] = json.loads(r["metadata"])
                data["photos"].append(item)
            z.writestr("journal.json", json.dumps(data, ensure_ascii=False))
        bundle.seek(0)
        return send_file(
            bundle,
            as_attachment=True,
            download_name="food-journal.zip",
            mimetype="application/zip",
        )

    @app.delete("/api/account")
    def delete_account():
        from administration import erase_account

        password = obj(request.get_json()).get("password")
        if not isinstance(password, str) or not check_password_hash(
            g.user["password"], password
        ):
            abort(403, "Enter your current password.")
        db().execute("BEGIN IMMEDIATE")
        erase_account(db(), g.user)
        db().commit()
        response = jsonify(ok=True)
        response.delete_cookie("journal_session")
        return response
