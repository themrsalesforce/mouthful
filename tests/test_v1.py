import concurrent.futures
import importlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

MEAL = {
    "meal_type": "lunch",
    "name": "Test bowl",
    "date": "2026-11-30",
    "kcal": 280,
    "protein_g": 8,
    "carbs_g": 30,
    "fat_g": 10,
    "status": "confirmed",
}
TARGET = {
    "effective_from": "2026-11-01",
    "goal_kcal": 1850,
    "expenditure_kcal": 2300,
    "protein_g": 105.5,
    "carbs_g": 210.5,
    "fat_g": 65.5,
}


class JournalAPI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"DATA_DIR": tmp.name, "REGISTRATION_OPEN": "1"})
        env.start()
        self.addCleanup(env.stop)
        import app

        self.app = importlib.reload(app).app
        self.web = self.app.test_client()
        self.bot = self.app.test_client()
        self.owner = {"username": "test-owner", "password": "sample-password"}
        self.assertEqual(
            self.web.post("/api/register", json=self.owner).status_code, 200
        )
        self.key = self.web.post("/api/key").json["key"]
        self.auth = {"Authorization": "Bearer " + self.key}

    def test_worked_day_and_revision(self):
        self.web.put("/v1/targets", json=TARGET)
        for kcal, prot, carb, fat in [
            (280, 8, 30, 10),
            (500, 36, 12, 30),
            (170, 0.5, 20, 9),
        ]:
            res = self.bot.post(
                "/v1/meals",
                json=dict(MEAL, kcal=kcal, protein_g=prot, carbs_g=carb, fat_g=fat),
                headers=self.auth,
            )
            self.assertEqual(res.status_code, 201)
        self.assertEqual(
            res.json["day"],
            dict(
                eaten_kcal=950,
                remaining_kcal=900,
                deficit_kcal=1350,
                protein_g=44.5,
                carbs_g=62,
                fat_g=49,
            ),
        )
        self.web.put(
            "/v1/targets",
            json=dict(TARGET, effective_from="2026-12-01", goal_kcal=2000),
        )
        pending = self.bot.post(
            "/v1/meals", json=dict(MEAL, status="pending"), headers=self.auth
        ).json
        self.assertEqual(pending["day"]["eaten_kcal"], 950)
        self.assertEqual(
            len(
                self.web.get("/v1/days/2026-11-30?include_pending=false").json["meals"]
            ),
            3,
        )
        path = "/v1/meals/" + pending["id"]
        self.assertEqual(
            self.web.patch(
                path, json={"status": "confirmed", "date": "2026-12-01"}
            ).json["day"]["remaining_kcal"],
            1720,
        )
        self.assertEqual(
            self.bot.patch(path, json={"kcal": 100}, headers=self.auth).status_code, 409
        )
        self.assertEqual(self.bot.get(path, headers=self.auth).json["kcal"], 280)
        self.assertEqual(
            len(self.web.get("/v1/days?from=2026-11-29&to=2026-12-01").json["days"]), 3
        )

    def test_atomic_retry_and_errors(self):
        headers = dict(self.auth, **{"Idempotency-Key": "identical"})

        def post(_):
            return self.app.test_client().post("/v1/meals", json=MEAL, headers=headers)

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(post, range(4)))
        self.assertEqual(sorted(r.status_code for r in responses), [200, 200, 200, 201])
        self.assertEqual(len({r.json["id"] for r in responses}), 1)
        conflict = self.bot.post(
            "/v1/meals", json=dict(MEAL, name="Different"), headers=headers
        )
        self.assertEqual(conflict.json["error"]["code"], "idempotency_conflict")
        for response, status in [
            (self.bot.get("/v1/health"), 401),
            (self.web.get("/v1/days/2026-02-30"), 422),
            (self.web.post("/v1/meals", json=dict(MEAL, kcal=-1)), 422),
            (
                self.web.post("/v1/meals", data="{", content_type="application/json"),
                400,
            ),
            (self.web.get("/v1/meals/missing"), 404),
        ]:
            self.assertEqual(response.status_code, status)
            self.assertEqual(
                response.json["error"]["request_id"], response.headers["X-Request-Id"]
            )

    def test_scopes_ownership_revoke_and_quota(self):
        mid = self.web.post("/v1/meals", json=MEAL).json["id"]
        other = self.app.test_client()
        other.post("/api/register", json=dict(self.owner, username="second-owner"))
        self.assertEqual(other.get("/v1/meals/" + mid).status_code, 404)
        read = self.web.post("/api/key", json={"scopes": ["days:read"]}).json["key"]
        self.assertEqual(self.bot.get("/v1/health", headers=self.auth).status_code, 403)
        headers = {"Authorization": "Bearer " + read}
        self.assertEqual(
            self.bot.post("/v1/meals", json=MEAL, headers=headers).status_code, 403
        )
        self.assertEqual(self.bot.get("/api/export", headers=headers).status_code, 403)
        for _ in range(60):
            self.assertEqual(
                self.bot.get("/v1/health", headers=headers).status_code, 200
            )
        limited = self.bot.get("/v1/health", headers=headers)
        self.assertEqual(limited.status_code, 429)
        self.assertGreater(int(limited.headers["Retry-After"]), 0)

    def test_photo_export_and_erasure(self):
        with open("static/icon.png", "rb") as image:
            res = self.bot.post(
                "/v1/meals",
                data={
                    "meal": (
                        io.BytesIO(json.dumps(MEAL).encode()),
                        "meal.json",
                        "application/json",
                    ),
                    "photo": (image, "meal.png", "image/png"),
                },
                headers=self.auth,
            )
        self.assertEqual(res.status_code, 201)
        thumb = res.json["photos"][0]["thumb_url"]
        self.assertEqual(self.bot.get(thumb).status_code, 401)
        self.assertEqual(self.web.get(thumb).mimetype, "image/jpeg")
        export = self.web.get("/api/export")
        self.addCleanup(export.close)
        with zipfile.ZipFile(io.BytesIO(export.data)) as archive:
            data = json.loads(archive.read("journal.json"))
            self.assertEqual(
                archive.read(data["photos"][0]["path"])[:3], b"\xff\xd8\xff"
            )
        path = "/v1/meals/" + res.json["id"]
        self.assertEqual(self.web.delete(path).status_code, 204)
        self.assertEqual(self.web.get(thumb).status_code, 404)
        self.assertEqual(self.web.get("/api/meals").json["meals"], [])
        # token_urlsafe ids can start with "-", which Click treats as an option.
        restored = self.app.test_cli_runner().invoke(
            args=["restore-meal", "test-owner", "--", res.json["id"]]
        )
        self.assertEqual(restored.exit_code, 0)
        self.assertEqual(self.web.get(thumb).status_code, 200)
        self.web.delete(path)
        import app

        with self.app.app_context():
            app.db().execute(
                "UPDATE meals SET deleted_at=?",
                ((datetime.now(UTC) - timedelta(days=31)).isoformat(),),
            )
            app.db().commit()
        self.assertEqual(
            self.app.test_cli_runner().invoke(args=["purge-expired"]).exit_code, 0
        )
        with self.app.app_context():
            self.assertEqual(
                app.db().execute("SELECT count(*) FROM photos").fetchone()[0], 0
            )
        self.assertEqual(
            self.web.delete("/api/account", json={"password": "wrong"}).status_code, 403
        )
        self.assertEqual(
            self.web.delete(
                "/api/account", json={"password": self.owner["password"]}
            ).status_code,
            200,
        )
        self.assertEqual(self.web.get("/api/me").status_code, 401)
        self.assertEqual(self.bot.get("/v1/health", headers=self.auth).status_code, 401)

    def test_daily_photo_limit_counts_each_photo_once(self):
        from PIL import Image

        def picture(n):
            buf = io.BytesIO()
            Image.new("RGB", (40, 30), (n, 90, 120)).save(buf, format="PNG")
            return buf.getvalue()

        estimate = {"title":"Test","calories":100,"protein_g":1,"carbs_g":1,"fat_g":1,"category":"Lunch"}
        with patch.dict(os.environ,{"OPENAI_API_KEY":"fixture"}), patch("meal_ai.analyze",return_value=("ok",estimate)):
            # Estimating, re-estimating and saving the same photo uses one of the 20.
            for _ in range(2):
                res = self.web.post("/api/estimate", data={"photo": (io.BytesIO(picture(0)), "a.png", "image/png")})
                self.assertEqual(res.status_code, 200)
            res = self.web.post("/v1/meals", data={"meal": json.dumps(MEAL),
                                "photo": (io.BytesIO(picture(0)), "a.png", "image/png")})
            self.assertEqual(res.status_code, 201)
            for n in range(1, 20):
                res = self.bot.post("/v1/meals", headers=self.auth, data={"meal": json.dumps(MEAL),
                                    "photo": (io.BytesIO(picture(n)), "a.png", "image/png")})
                self.assertEqual(res.status_code, 201, n)
            # The 21st distinct photo is refused everywhere; meals without photos still work.
            blocked = self.web.post("/api/estimate", data={"photo": (io.BytesIO(picture(21)), "a.png", "image/png")})
            self.assertEqual(blocked.status_code, 429)
            self.assertIn("20 photos", blocked.json["error"])
            blocked = self.bot.post("/v1/meals", headers=self.auth, data={"meal": json.dumps(MEAL),
                                    "photo": (io.BytesIO(picture(21)), "a.png", "image/png")})
            self.assertEqual(blocked.status_code, 429)
            self.assertEqual(blocked.json["error"]["code"], "rate_limited")
            self.assertGreaterEqual(int(blocked.headers["Retry-After"]), 60)
            self.assertEqual(self.bot.post("/v1/meals", json=MEAL, headers=self.auth).status_code, 201)
            # Another account has its own allowance.
            other = self.app.test_client()
            other.post("/api/register", json={"username": "second", "password": "sample-password"})
            res = other.post("/api/estimate", data={"photo": (io.BytesIO(picture(21)), "a.png", "image/png")})
            self.assertEqual(res.status_code, 200)

    def test_estimate_uses_grok_when_that_is_the_only_key(self):
        from PIL import Image

        estimate = {"title":"Test","calories":100,"protein_g":1,"carbs_g":1,"fat_g":1,"category":"Lunch"}
        buf = io.BytesIO()
        Image.new("RGB", (40, 30), (3, 9, 12)).save(buf, format="PNG")
        buf.seek(0)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "", "XAI_API_KEY": "xai-test", "MEAL_AI_PROVIDER": ""}), \
                patch("meal_ai.analyze", return_value=("ok", estimate)):
            ready = self.web.post("/api/estimate", data={"photo": (buf, "a.png", "image/png")})
        self.assertEqual(ready.status_code, 200, ready.get_json())
        self.assertEqual(ready.json["suggestion"], estimate)
        blocked = io.BytesIO()
        Image.new("RGB", (40, 30), (4, 5, 6)).save(blocked, format="PNG")
        blocked.seek(0)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "", "XAI_API_KEY": "", "MEAL_AI_PROVIDER": ""}):
            missing = self.web.post("/api/estimate", data={"photo": (blocked, "a.png", "image/png")})
        self.assertEqual(missing.status_code, 503)
        self.assertIn("Grok or OpenAI", missing.json["error"])

    def test_photo_estimate_requires_review_and_history_exports_saved_edits(self):
        estimate = {"title":"Test lunch","calories":400,"protein_g":20,"carbs_g":50,"fat_g":12,"category":"Lunch"}
        with patch.dict(os.environ,{"OPENAI_API_KEY":"fixture"}), patch("meal_ai.analyze",return_value=("Portion estimate",estimate)):
            with open("static/icon-192.png","rb") as pic:
                result = self.web.post("/api/estimate",data={"photo":(pic,"example.png","image/png")})
        self.assertEqual(result.json["suggestion"],estimate)
        self.assertEqual(self.bot.get("/v1/history",headers=self.auth).json["days"],[])
        day = self.bot.get("/v1/days/today",headers=self.auth).json
        meal = self.web.post("/v1/meals",json=dict(MEAL,date=day["date"],kcal=375,protein_g=18.5))
        self.assertEqual(meal.status_code,201)
        self.assertEqual(self.bot.get("/v1/days/today",headers=self.auth).json["totals"]["eaten_kcal"],375)
        self.assertEqual(self.bot.get("/v1/history",headers=self.auth).json["days"][0]["totals"]["protein_g"],18.5)
        export = self.bot.get("/v1/export",headers=self.auth)
        self.addCleanup(export.close)
        with zipfile.ZipFile(io.BytesIO(export.data)) as archive:
            self.assertEqual(json.loads(archive.read("journal.json"))["meals"][0]["calories"],375)
