"""Private food photos. All writes participate in the meal's database transaction."""
import hashlib
import hmac
import http.client
import io
import ipaddress
import json
import os
import secrets
import socket
import ssl
import time
from datetime import datetime, timezone
from typing import NamedTuple
from urllib.parse import urlsplit

from flask import Response, abort, g, request, url_for
from PIL import ExifTags, Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

register_heif_opener()
MAX_PHOTO_BYTES = 10 * 1024 * 1024
MAX_PHOTOS = 4
MAX_PIXELS = 52_000_000  # Accommodates a 48 MP iPhone image.
LINK_SECONDS = 3600
FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP",
           "image/heic": "HEIF", "image/heif": "HEIF"}

photo_schema = """
CREATE TABLE IF NOT EXISTS photos (
    id TEXT PRIMARY KEY, owner INTEGER NOT NULL, meal_id TEXT NOT NULL,
    content_type TEXT NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL,
    data BLOB NOT NULL, thumb BLOB NOT NULL, created_at TEXT NOT NULL,
    signing_key BLOB NOT NULL, metadata TEXT
);
CREATE INDEX IF NOT EXISTS photos_by_meal ON photos(owner,meal_id);
"""
# Columns added after the first release. The journal migration adds any that are missing.
PHOTO_COLUMNS = {"metadata": "TEXT"}


class PhotoRecord(NamedTuple):
    data: bytes          # Compressed, oriented JPEG with no embedded metadata.
    thumb: bytes
    width: int
    height: int
    metadata: dict       # When, where and with what the photo was taken, read before compression.


def public_address(host):
    # Pin the TLS socket to the checked DNS result. Host verification still uses
    # the original allowlisted hostname. No second DNS lookup or proxy is used.
    candidates = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not candidates:
        abort(422, "The photo host has no address.")
    for _, _, _, _, sockaddr in candidates:
        address = ipaddress.ip_address(sockaddr[0])
        translated = isinstance(address, ipaddress.IPv6Address) and (
            address not in ipaddress.IPv6Network("2000::/3")
            or address.sixtofour is not None or address.teredo is not None
        )
        if not address.is_global or address.is_multicast or address.is_reserved or translated:
            abort(422, "The photo host requires a public address.")
    return candidates[0]


def fetch_photo(url):
    if not isinstance(url, str) or not url.isascii() or len(url) > 4096 or any(ord(c) <= 32 for c in url):
        abort(422, "Provide a valid HTTPS photo URL.")
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        abort(422, "Provide a valid HTTPS photo URL.")
    allowed = {name.strip().lower() for name in os.getenv("PHOTO_HOSTS", "").split(",") if name.strip()}
    if (parsed.scheme != "https" or not host or host not in allowed or port not in (None, 443)
            or parsed.username is not None or parsed.password is not None or parsed.fragment):
        abort(422, "Upload the photo directly or use a configured HTTPS photo host.")
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    connection = http.client.HTTPSConnection(host, timeout=6)
    try:
        family, kind, proto, _, sockaddr = public_address(host)
        with socket.socket(family, kind, proto) as sock:
            sock.settimeout(6)
            sock.connect(sockaddr)
            connection.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
            connection.request("GET", path, headers={"Accept": ", ".join(FORMATS), "Connection": "close"})
            with connection.getresponse() as response:
                if response.status != 200:
                    abort(422, "The photo host could not provide the image. Upload the file directly.")
                mime = response.headers.get_content_type()
                if mime not in FORMATS:
                    abort(415, "The photo host must return a supported image.")
                if response.length is not None and response.length > MAX_PHOTO_BYTES:
                    abort(413, "Choose a photo no larger than 10 MiB.")
                deadline = time.monotonic() + 15
                raw = bytearray()
                while len(raw) <= MAX_PHOTO_BYTES:
                    if time.monotonic() >= deadline:
                        abort(422, "The photo download timed out. Upload the file directly.")
                    chunk = response.read1(min(65536, MAX_PHOTO_BYTES + 1 - len(raw)))
                    if not chunk:
                        return mime, bytes(raw)
                    raw.extend(chunk)
                abort(413, "Choose a photo no larger than 10 MiB.")
    except (OSError, http.client.HTTPException, ValueError):
        abort(422, "The photo host could not provide the image. Upload the file directly.")
    finally:
        connection.close()


def _text(value):
    if isinstance(value, bytes):
        value = value.decode("utf-8", "ignore")
    value = str(value).replace("\x00", "").strip()
    return value[:200] or None


def _number(value):
    try:
        number = float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _degrees(parts, ref):
    try:
        d, m, sec = (_number(x) for x in parts)
    except (TypeError, ValueError):
        return None
    if None in (d, m, sec):
        return None
    value = d + m / 60 + sec / 3600
    return round(-value if _text(ref) in ("S", "W") else value, 7)


def read_metadata(image):
    """Summarize the capture details a photo carries. Missing or malformed tags are skipped."""
    try:
        exif = image.getexif()
        base = {ExifTags.TAGS.get(k, k): v for k, v in exif.items()}
        detail = {ExifTags.TAGS.get(k, k): v for k, v in exif.get_ifd(ExifTags.IFD.Exif).items()}
        gps = {ExifTags.GPSTAGS.get(k, k): v for k, v in exif.get_ifd(ExifTags.IFD.GPSInfo).items()}
    except Exception:  # A damaged EXIF block must never stop the photo from saving.
        return {}
    meta = {}
    stamp = _text(detail.get("DateTimeOriginal") or detail.get("DateTimeDigitized") or base.get("DateTime") or "")
    if stamp:
        try:
            taken = datetime.strptime(stamp[:19], "%Y:%m:%d %H:%M:%S").isoformat()
            offset = _text(detail.get("OffsetTimeOriginal") or detail.get("OffsetTime") or "")
            if offset and len(offset) == 6 and offset[0] in "+-":
                taken += offset
            meta["taken_at"] = taken
        except ValueError:
            pass
    camera = {key: _text(value) for key, value in [("make", base.get("Make")), ("model", base.get("Model")),
              ("lens", detail.get("LensModel")), ("software", base.get("Software"))] if value is not None}
    camera = {k: v for k, v in camera.items() if v}
    if camera:
        meta["camera"] = camera
    latitude = _degrees(gps.get("GPSLatitude"), gps.get("GPSLatitudeRef"))
    longitude = _degrees(gps.get("GPSLongitude"), gps.get("GPSLongitudeRef"))
    if latitude is not None and longitude is not None and abs(latitude) <= 90 and abs(longitude) <= 180:
        location = {"latitude": latitude, "longitude": longitude}
        altitude = _number(gps.get("GPSAltitude"))
        if altitude is not None:
            location["altitude_m"] = round(-altitude if gps.get("GPSAltitudeRef") in (1, b"\x01") else altitude, 1)
        meta["location"] = location
    meta["original_size"] = [image.width, image.height]
    return meta


def jpeg(image, quality):
    output = io.BytesIO()
    image.save(output, format="JPEG", quality=quality)
    return output.getvalue()


def prepare_image(mime, raw):
    if not isinstance(mime, str) or mime not in FORMATS:
        abort(415, "Choose a JPEG, PNG, WebP, or HEIC photo.")
    if not isinstance(raw, bytes) or not raw:
        abort(422, "The photo is empty or incorrectly encoded.")
    if len(raw) > MAX_PHOTO_BYTES:
        abort(413, "Choose a photo no larger than 10 MiB.")
    try:
        with Image.open(io.BytesIO(raw), formats=[FORMATS[mime]]) as source:
            if source.width * source.height > MAX_PIXELS:
                abort(413, "Choose a photo of 52 megapixels or less.")
            metadata = read_metadata(source)
            source.thumbnail((3200, 3200), Image.Resampling.LANCZOS)
            oriented = ImageOps.exif_transpose(source)
            if oriented.has_transparency_data:
                rgba = oriented.convert("RGBA")
                normalized = Image.new("RGB", rgba.size, "white")
                normalized.paste(rgba, mask=rgba.getchannel("A"))
            else:
                normalized = oriented.convert("RGB")
            # Some encoders automatically forward metadata from Image.info.
            normalized.info.clear()
            data = jpeg(normalized, 88)
            width, height = normalized.size
            normalized.thumbnail((240, 240), Image.Resampling.LANCZOS)
            return PhotoRecord(data, jpeg(normalized, 78), width, height, metadata)
    except Image.DecompressionBombError:
        abort(413, "Choose a photo of 52 megapixels or less.")
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, EOFError):
        abort(415, "The photo could not be decoded as its declared image type.")


def prepare_photos(items, photo_url=None):
    items = list(items)
    if len(items) + (photo_url is not None) > MAX_PHOTOS:
        abort(422, "Each meal can have up to four photos.")
    if photo_url is not None:
        items.append(fetch_photo(photo_url))
    return [prepare_image(mime, raw) for mime, raw in items]


def save_photos(dbconn, owner, meal_id, records):
    if not records:
        return
    # Take the SQLite writer lock before counting alongside competing uploads.
    if not dbconn.in_transaction:
        dbconn.execute("BEGIN IMMEDIATE")
    count = dbconn.execute("SELECT count(*) FROM photos WHERE owner=? AND meal_id=?", (owner, meal_id)).fetchone()[0]
    if count + len(records) > MAX_PHOTOS:
        abort(422, "Each meal can have up to four photos.")
    created = datetime.now(timezone.utc).isoformat()
    dbconn.executemany("""INSERT INTO photos
        (id, owner, meal_id, content_type, width, height, data, thumb, created_at, signing_key, metadata)
        VALUES (?, ?, ?, 'image/jpeg', ?, ?, ?, ?, ?, ?, ?)""",
        [(secrets.token_urlsafe(20), owner, meal_id, r.width, r.height, r.data, r.thumb, created,
          secrets.token_bytes(32), json.dumps(r.metadata))
         for r in records])


def signature(key, photo_id, owner, variant, expiry):
    message = f"{photo_id}:{owner}:{variant}:{expiry}".encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def photo_list(dbconn, owner, meal_id):
    rows = dbconn.execute("""SELECT id, width, height, created_at, signing_key FROM photos
        WHERE owner=? AND meal_id=? ORDER BY rowid""", (owner, meal_id))
    expiry = int(time.time()) + LINK_SECONDS
    result = []
    for row in rows:
        photo_id = row["id"]
        item = dict(id=photo_id, content_type="image/jpeg", width=row["width"], height=row["height"],
                    expires_at=datetime.fromtimestamp(expiry, timezone.utc).isoformat())
        for variant, field in [("full", "url"), ("thumb", "thumb_url")]:
            token = signature(row["signing_key"], photo_id, owner, variant, expiry)
            path = url_for("private_photo", photo_id=photo_id, size=variant, expires=expiry, sig=token)
            base = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
            item[field] = base + path if base else path
        result.append(item)
    return result


def install_photos(app, db):
    @app.get("/v1/photos/<photo_id>")
    def private_photo(photo_id):
        variant = request.args.get("size")
        expiry = request.args.get("expires", type=int)
        if variant not in ("full", "thumb") or expiry is None or expiry <= int(time.time()):
            abort(404, "Photo link is unavailable. Refresh the meal to get a new link.")
        owner = g.user["id"]
        row = db().execute("""SELECT p.signing_key FROM photos p JOIN meals m
            ON m.id=p.meal_id AND m.owner=p.owner WHERE p.id=? AND p.owner=? AND m.deleted_at IS NULL""",
            (photo_id, owner)).fetchone()
        supplied = request.args.get("sig", "")
        if not row or len(supplied) != 64 or not supplied.isascii() or not hmac.compare_digest(
                signature(row["signing_key"], photo_id, owner, variant, expiry), supplied):
            abort(404, "Photo link is unavailable. Refresh the meal to get a new link.")
        field = "data" if variant == "full" else "thumb"
        blob = db().execute(f"""SELECT p.{field} FROM photos p JOIN meals m ON m.id=p.meal_id
            AND m.owner=p.owner WHERE p.id=? AND p.owner=? AND m.deleted_at IS NULL""", (photo_id, owner)).fetchone()
        if blob is None:
            abort(404, "Photo is unavailable.")
        return Response(blob[0], mimetype="image/jpeg", headers={"Cache-Control": "private, no-store"})
