import importlib
import os
import tempfile
import unittest
from html.parser import HTMLParser
from unittest.mock import patch


class ApprovalLink(HTMLParser):
    path = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and attrs.get("id") == "approval":
            self.path = attrs["href"]


class AgentConnections(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"DATA_DIR": tmp.name, "REGISTRATION_OPEN": "1"})
        env.start()
        self.addCleanup(env.stop)
        import app
        self.module = importlib.reload(app)
        self.owner = self.module.app.test_client()
        self.agent = self.module.app.test_client()
        self.other = self.module.app.test_client()
        self.headers = {"X-Journal-Agent": "1"}
        response = self.agent.post("/agent", follow_redirects=True)
        link = ApprovalLink()
        link.feed(response.get_data(as_text=True))
        self.path = link.path
        self.assertTrue(self.path)

    def test_approval_use_and_disconnect(self):
        self.assertEqual(self.agent.get("/v1/days/today", headers=self.headers).status_code, 401)
        login = self.owner.get(self.path, follow_redirects=True)
        self.assertIn("/register?agent=", login.get_data(as_text=True))
        self.owner.post("/api/register", json={"username":"owner","password":"dummy-password"})
        self.other.post("/api/register", json={"username":"other","password":"dummy-password"})
        manual_key = self.owner.post("/api/key").json["key"]
        self.assertIn("Allow the agent", self.owner.get(self.path).get_data(as_text=True))
        self.assertEqual(self.owner.head(self.path).status_code, 200)
        self.assertEqual(self.owner.get("/api/me").json["agents"], [])
        self.assertEqual(self.agent.get("/agent").headers["Referrer-Policy"], "strict-origin")
        self.assertEqual(self.owner.post(self.path, headers={"Origin":"https://other.test"}).status_code, 403)
        self.assertEqual(self.owner.post(self.path).status_code, 200)
        self.assertEqual(self.other.post(self.path).status_code, 410)
        self.assertEqual(self.agent.get("/v1/days/today", headers=self.headers).status_code, 200)
        self.assertEqual(self.other.get("/v1/days/today", headers=self.headers).status_code, 401)
        self.assertEqual(self.agent.get("/v1/export", headers=self.headers).status_code, 403)
        self.assertEqual(self.agent.get("/api/me").status_code, 401)
        meal = dict(name="Synthetic pear",meal_type="snack",kcal=100,protein_g=1,carbs_g=26,fat_g=0,status="confirmed")
        self.assertEqual(self.agent.post("/v1/meals",json=meal,headers=self.headers).status_code,201)
        self.assertEqual(self.owner.get("/v1/days/today").json["totals"]["eaten_kcal"],100)
        self.assertEqual(self.other.get("/v1/days/today").json["totals"]["eaten_kcal"],0)
        link_id = self.owner.get("/api/me").json["agents"][0]["id"]
        self.assertEqual(self.other.delete(f"/api/agents/{link_id}").status_code,404)
        self.assertEqual(self.owner.delete(f"/api/agents/{link_id}").status_code,200)
        self.assertEqual(self.agent.get("/v1/days/today",headers=self.headers).status_code,401)
        self.assertEqual(self.other.get("/v1/health",headers={"Authorization":"Bearer "+manual_key}).status_code,200)

    def test_expired_approval(self):
        with self.module.app.app_context():
            self.module.db().execute("UPDATE agent_links SET expires=0")
            self.module.db().commit()
        self.owner.post("/api/register", json={"username":"owner","password":"dummy-password"})
        self.assertEqual(self.owner.post(self.path).status_code,410)
        self.assertEqual(self.agent.get("/v1/days/today",headers=self.headers).status_code,401)
