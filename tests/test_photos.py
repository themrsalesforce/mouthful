import io
import os
import sqlite3
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from flask import Flask, abort, g, request
from PIL import Image
from werkzeug.exceptions import HTTPException

import photos


def sample_image(fmt):
    buf = io.BytesIO()
    image = Image.new("RGB", (320, 250), "#687f78")
    exif = Image.Exif()
    exif[0x010e] = "private caption"
    image.save(buf, format=fmt, exif=exif)
    return buf.getvalue()


class PhotoTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("CREATE TABLE meals (id TEXT,owner INTEGER,deleted_at TEXT);" + photos.photo_schema)
        self.db.execute("INSERT INTO meals VALUES ('m',1,NULL)")
        self.app = Flask(__name__)
        photos.install_photos(self.app, lambda: self.db)

        @self.app.before_request
        def authorize():
            if "Owner" not in request.headers:
                abort(401)
            g.user = {"id": int(request.headers["Owner"])}
        self.client = self.app.test_client()

    def test_source_types_become_clean_jpeg_and_thumbnail(self):
        for mime, fmt in photos.FORMATS.items():
            with self.subTest(fmt=fmt):
                raw = sample_image(fmt)
                data, thumb, width, height, _ = photos.prepare_photos([(mime, raw)])[0]
                self.assertEqual((width, height), (320, 250))
                with Image.open(io.BytesIO(data)) as full:
                    self.assertEqual(full.format, "JPEG")
                    self.assertEqual(len(full.getexif()), 0)
                with Image.open(io.BytesIO(thumb)) as small:
                    self.assertEqual(small.size, (240, 188))

    def test_capture_details_are_kept_privately(self):
        exif = Image.Exif()
        exif[0x010f], exif[0x0110] = "Apple", "iPhone 15 Pro"
        exif.get_ifd(0x8769).update({0x9003: "2026:11:29 19:42:10", 0x9011: "-05:00", 0xA434: "Main camera"})
        exif.get_ifd(0x8825).update({1: "N", 2: (25.0, 47.0, 25.2), 3: "W", 4: (80.0, 7.0, 48.0), 6: 3.5})
        buf = io.BytesIO()
        Image.new("RGB", (320, 250), "#687f78").save(buf, format="JPEG", exif=exif)
        raw = buf.getvalue()
        record = photos.prepare_photos([("image/jpeg", raw)])[0]
        self.assertEqual(record.metadata["taken_at"], "2026-11-29T19:42:10-05:00")
        self.assertEqual(record.metadata["camera"], {"make": "Apple", "model": "iPhone 15 Pro", "lens": "Main camera"})
        self.assertAlmostEqual(record.metadata["location"]["latitude"], 25.79033, places=4)
        self.assertAlmostEqual(record.metadata["location"]["longitude"], -80.13, places=4)
        with Image.open(io.BytesIO(record.data)) as served:
            self.assertEqual(len(served.getexif()), 0)
        photos.save_photos(self.db, 1, "m", [record])
        row = self.db.execute("SELECT metadata FROM photos").fetchone()
        self.assertIn("iPhone 15 Pro", row["metadata"])
        with self.app.test_request_context():
            self.assertNotIn("metadata", photos.photo_list(self.db, 1, "m")[0])

    def test_access_and_expiry(self):
        records = photos.prepare_photos([("image/png", sample_image("PNG"))])
        photos.save_photos(self.db, 1, "m", records)
        with self.app.test_request_context():
            item = photos.photo_list(self.db, 1, "m")[0]
        path = item["thumb_url"]
        self.assertEqual(self.client.get(path).status_code, 401)
        self.assertEqual(self.client.get(path, headers={"Owner": "2"}).status_code, 404)
        self.assertEqual(self.client.get(path, headers={"Owner": "1"}).mimetype, "image/jpeg")
        tampered = path.replace("size=thumb", "size=full")
        self.assertEqual(self.client.get(tampered, headers={"Owner": "1"}).status_code, 404)
        expiry = int(parse_qs(urlsplit(path).query)["expires"][0])
        with patch.object(photos.time, "time", return_value=expiry):
            self.assertEqual(self.client.get(path, headers={"Owner": "1"}).status_code, 404)
        self.db.execute("UPDATE meals SET deleted_at='now'")
        self.assertEqual(self.client.get(path, headers={"Owner": "1"}).status_code, 404)

    def test_invalid_content_and_limits(self):
        with self.assertRaises(HTTPException) as mismatch:
            photos.prepare_image("image/webp", sample_image("JPEG"))
        self.assertEqual(mismatch.exception.code, 415)
        with self.assertRaises(HTTPException) as oversize:
            photos.prepare_image("image/jpeg", b"0" * (photos.MAX_PHOTO_BYTES + 1))
        self.assertEqual(oversize.exception.code, 413)
        records = photos.prepare_photos([("image/png", sample_image("PNG"))])
        photos.save_photos(self.db, 1, "m", records * 4)
        with self.assertRaises(HTTPException) as excess:
            photos.save_photos(self.db, 1, "m", records)
        self.assertEqual(excess.exception.code, 422)

    def test_unconfigured_remote_photo_host_is_rejected_before_lookup(self):
        with patch.dict(os.environ, {"PHOTO_HOSTS": ""}), patch.object(photos.socket, "getaddrinfo") as lookup:
            with self.assertRaises(HTTPException) as rejected:
                photos.prepare_photos([], "https://example.org/food.jpg")
            self.assertEqual(rejected.exception.code, 422)
            lookup.assert_not_called()

    def test_allowlisted_name_resolving_privately_is_rejected(self):
        addresses = [(photos.socket.AF_INET, photos.socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
        with patch.dict(os.environ, {"PHOTO_HOSTS": "cdn.example.org"}), \
                patch.object(photos.socket, "getaddrinfo", return_value=addresses), \
                patch.object(photos.socket, "socket") as open_socket:
            with self.assertRaises(HTTPException) as rejected:
                photos.prepare_photos([], "https://cdn.example.org/food.jpg")
            self.assertEqual(rejected.exception.code, 422)
            open_socket.assert_not_called()
