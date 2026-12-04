"""Exercise the same persistent journal through the browser and chatbot interfaces."""
import base64
import os
import tempfile
import unittest
from unittest.mock import patch

from flask import Flask


class JournalTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        env = patch.dict(os.environ, {"DATA_DIR": self.directory.name, "REGISTRATION_OPEN": "1"})
        env.start()
        self.addCleanup(env.stop)
        # Import once per test to initialize a new empty database.
        import importlib
        import app
        self.server: Flask = importlib.reload(app).app
        self.browser = self.server.test_client()
        self.bot = self.server.test_client()
        self.owner = {"username": "reader", "password": "morsel-example"}
        self.assertEqual(self.browser.post("/api/register", json=self.owner).status_code, 200)
        key = self.browser.post("/api/key").json["key"]
        self.headers = {"Authorization": "Bearer " + key}
        self.draft = self.bot.post("/api/conversations", headers=self.headers, json={"date": "2026-11-30"}).json
        self.path = "/api/conversations/" + self.draft["id"]

    def test_photo_and_text_share_a_draft_with_the_browser(self):
        suggestion = {"title": "Apple and yogurt", "category": "Snack", "calories": 210}
        photo = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\nphoto").decode()
        with patch("meal_ai.analyze", side_effect=[("How much yogurt?", None), ("Estimated 210 kcal.", suggestion)]) as model:
            first = self.bot.post(self.path + "/messages", headers=self.headers, json={"image": photo})
            self.assertEqual(first.json["messages"][-1]["content"], "How much yogurt?")
            second = self.browser.post(self.path + "/messages", json={"text": "One small cup"})
            self.assertEqual(second.json["suggestion"], suggestion)
            self.assertEqual(model.call_args.args[0][0]["image"], photo)
        meal = dict(suggestion, calories=220)
        for _ in range(2):
            self.assertEqual(self.browser.post(self.path + "/save", json=meal).json["calories"], 220)
        self.assertEqual(len(self.bot.get("/api/meals", headers=self.headers).json["meals"]), 1)
        self.assertEqual(self.browser.get("/api/conversations").json["conversations"], [])

    def test_link_preview_is_public(self):
        with self.server.test_client() as visitor:
            with patch.dict(os.environ, {"PUBLIC_ORIGIN": "", "PUBLIC_BASE_URL": ""}):
                page = visitor.get("/login").get_data(as_text=True)
            self.assertIn('property="og:title" content="Mouthful', page)
            self.assertIn('content="https://eat.mrsalesforce.com/static/og-card.png', page)
            self.assertIn('name="twitter:card" content="summary_large_image"', page)
            image = visitor.get("/static/og-card.png")
            self.assertEqual(image.status_code, 200)
            self.assertEqual(image.mimetype, "image/png")
            with patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://meals.example.com", "PUBLIC_ORIGIN": ""}):
                contract = self.browser.get("/openapi.json").json
            self.assertEqual(contract["servers"][0]["url"], "https://meals.example.com")

    def test_ownership_rotation_and_logout(self):
        other = self.server.test_client()
        other.post("/api/register", json=dict(self.owner, username="another"))
        self.assertEqual(other.get(self.path).status_code, 404)
        self.assertEqual(self.bot.post("/api/key", headers=self.headers).status_code, 403)
        self.browser.post("/api/key")
        self.assertEqual(self.bot.get(self.path, headers=self.headers).status_code, 401)
        self.browser.post("/api/logout")
        self.assertEqual(self.browser.get(self.path).status_code, 401)
        self.browser.post("/api/login", json=self.owner)
        self.assertEqual(self.browser.get(self.path).status_code, 200)

    def test_self_service_registration_and_returning_sign_in(self):
        visitor = self.server.test_client()
        account = {"username": "new-reader", "password": "example-password"}
        with patch.dict(os.environ):
            os.environ.pop("REGISTRATION_OPEN", None)
            self.assertIn(b'href="/register"', visitor.get("/", follow_redirects=True).data)
            self.assertIn(b'action="/api/register"', visitor.get("/register").data)
            self.assertEqual(visitor.post("/api/register", json=account).status_code, 200)
            self.assertEqual(visitor.get("/api/me").json["username"], account["username"])
            self.assertEqual(visitor.get(self.path).status_code, 404)
            visitor.post("/api/logout")
            self.assertEqual(visitor.get("/api/me").status_code, 401)
            self.assertEqual(visitor.post("/api/register", json=account).status_code, 409)
        with patch.dict(os.environ, {"REGISTRATION_OPEN": "0"}):
            self.assertNotIn(b'href="/register"', visitor.get("/login").data)
            self.assertEqual(visitor.get("/register").location, "/login")
            self.assertEqual(visitor.post("/api/register", json=account).status_code, 403)
            self.assertEqual(visitor.post("/api/login", json=account).status_code, 200)
            self.assertEqual(visitor.get("/api/me").json["username"], account["username"])

    def test_failed_analysis_keeps_draft_retryable(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "", "XAI_API_KEY": "", "MEAL_AI_PROVIDER": ""}):
            response = self.browser.post(self.path + "/messages", json={"text": "Yogurt"})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.browser.get(self.path).json["messages"], [])
