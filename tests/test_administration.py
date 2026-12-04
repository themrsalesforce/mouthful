import importlib
import os
import tempfile
import unittest
from unittest.mock import patch


class Administration(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {"DATA_DIR": temp.name, "REGISTRATION_OPEN": "1"})
        env.start()
        self.addCleanup(env.stop)
        import app
        self.module = importlib.reload(app)
        self.web = app.app.test_client()
        self.member = app.app.test_client()
        self.owner = dict(username="owner", password="local-owner-pass")
        self.target = dict(username="member", password="local-member-pass")
        self.web.post("/api/register", json=self.owner)
        self.member.post("/api/register", json=self.target)
        with app.app.app_context():
            conn = app.db()
            conn.execute("UPDATE users SET admin=1 WHERE username='owner'")
            self.uid = conn.execute("SELECT id FROM users WHERE username='member'").fetchone()[0]
            conn.commit()

    def elevate(self):
        return self.web.post("/api/login", json=self.owner)

    def action(self, action, **extra):
        return self.web.post(f"/api/admin/users/{self.uid}/{action}",
                             json={"username": "member", **extra})

    def test_admin_boundary_and_impersonation(self):
        self.assertEqual(self.web.get("/admin").status_code, 403)
        self.assertEqual(self.action("suspend").status_code, 403)
        self.assertFalse(self.member.post("/api/login", json={**self.target, "admin_mode": True}).json["admin_mode"])
        self.assertEqual(self.member.post("/api/admin/return").status_code, 403)
        self.assertEqual(self.elevate().status_code, 200)
        self.assertIn(b"Sign-in activity", self.web.get("/admin").data)
        self.assertEqual(self.action("impersonate").status_code, 200)
        self.assertEqual(self.web.get("/api/me").json["username"], "member")
        self.assertEqual(self.web.get("/admin").status_code, 403)
        self.assertEqual(self.web.post("/api/key").status_code, 403)
        with self.module.app.app_context():
            row = self.module.db().execute("SELECT * FROM auth_events WHERE event='impersonate'").fetchone()
            self.assertEqual((row["username"], row["actor"]), ("member", "owner"))

        self.assertEqual(self.web.post("/api/admin/return").status_code, 200)
        self.assertEqual(self.web.get("/api/me").json["username"], "owner")
        self.assertEqual(self.web.get("/admin").status_code, 200)
        self.assertEqual(self.web.post("/api/admin/return").status_code, 403)

    def test_account_lifecycle_and_history(self):
        key = self.member.post("/api/key").json["key"]
        self.elevate()
        self.assertEqual(self.action("password", password="replacement-pass").status_code, 200)
        self.assertEqual(self.member.get("/api/me").status_code, 401)
        self.assertEqual(self.member.post("/api/login", json=self.target).status_code, 401)
        self.target["password"] = "replacement-pass"
        self.assertEqual(self.member.post("/api/login", json=self.target).status_code, 200)
        self.assertEqual(self.action("suspend").status_code, 200)
        self.assertEqual(self.member.get("/v1/health", headers={"X-API-Key": key}).status_code, 401)
        self.assertEqual(self.member.post("/api/login", json=self.target).status_code, 401)
        self.assertEqual(self.action("reactivate").status_code, 200)
        self.assertEqual(self.member.post("/api/login", json=self.target).status_code, 200)
        self.assertEqual(self.action("delete").status_code, 200)
        self.assertEqual(self.member.get("/api/me").status_code, 401)
        with self.module.app.app_context():
            conn = self.module.db()
            self.assertIsNone(conn.execute("SELECT id FROM users WHERE id=?", (self.uid,)).fetchone())
            self.assertTrue(conn.execute("SELECT created_at AND last_login IS NOT NULL FROM users").fetchone()[0])
            row = conn.execute("SELECT * FROM auth_events WHERE event='register' LIMIT 1").fetchone()
            self.assertEqual(row["ip"], "127.0.0.1")
            self.assertTrue(row["browser"])
