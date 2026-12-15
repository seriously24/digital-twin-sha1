import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

import app


async def fake_turn(*, user_id, session_id, new_message):
    def event(final, *texts):
        parts = [SimpleNamespace(text=text) for text in texts]
        return SimpleNamespace(is_final_response=lambda: final, content=SimpleNamespace(parts=parts))

    yield event(False, "draft")
    yield event(True, user_id, session_id, new_message.parts[0].text, None)


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(app, "notify_new_chat"))
        self.enterContext(patch.object(app.Runner, "run_async", staticmethod(fake_turn)))
        self.client = self.enterContext(TestClient(app.create_app()))

    def chat(self, session_id=None):
        response = self.client.post("/api/chat", json={"visitor_role": "Friend", "message": "  Hello  ", "session_id": session_id})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        sid = data["session_id"]
        self.assertTrue(sid)
        self.assertEqual(data["reply"], f"{sid}\n{sid}\nHello")
        return sid

    def test_home_and_health(self):
        self.assertIn("/api/chat", self.client.get("/").text)
        self.assertEqual(self.client.get("/health").json(), {"status": "ok"})

    def test_role_required_before_chat(self):
        with patch.object(app.Runner, "run_async") as runner:
            for fields in [{}, {"visitor_role": ""}, {"visitor_role": "unlisted"}]:
                response = self.client.post("/api/chat", json={"message": "Hi", **fields})
                self.assertEqual(response.status_code, 422)
            runner.assert_not_called()
            app.notify_new_chat.assert_not_called()

    def test_each_intro_choice_reaches_only_its_own_alert(self):
        home = self.client.get("/").text
        for role in ["Recruiter", "Friend", "Colleague", "Just browsing", "Other"]:
            with self.subTest(role=role):
                self.assertIn(f'data-role="{role}"', home)
                response = self.client.post("/api/chat", json={"visitor_role": role, "message": "Hi"})
                self.assertEqual(response.status_code, 200)
                sid = response.json()["session_id"]
                self.assertEqual(response.json()["reply"], f"{sid}\n{sid}\nHi")
                app.notify_new_chat.assert_called_once_with(sid[:8], role)
                app.notify_new_chat.reset_mock()

    def test_visitors_keep_separate_sessions(self):
        first = self.chat("unknown")
        self.assertNotEqual(first, "unknown")
        second = self.chat()
        self.assertNotEqual(first, second)
        self.assertEqual(self.chat(first), first)
        self.assertEqual(self.chat(second), second)

    def test_reset_retires_previous_session(self):
        old = self.chat()
        reset = self.client.post("/api/session/reset", json={"session_id": old}).json()
        welcome = self.client.get("/api/config").json()["welcome_message"]
        self.assertTrue(welcome)
        self.assertEqual(reset["welcome_message"], welcome)
        self.assertNotEqual(reset["session_id"], old)
        self.assertEqual(self.chat(reset["session_id"]), reset["session_id"])
        self.assertNotEqual(self.chat(old), old)

    @patch.object(app, "MAX_TRACKED_SESSIONS", 2)
    def test_evict_least_recently_used_visitor(self):
        first, second = self.chat(), self.chat()
        self.chat(first)
        self.chat()
        self.assertEqual(self.chat(first), first)
        self.assertNotEqual(self.chat(second), second)

    def test_message_limits(self):
        for message, status in [("", 422), ("  ", 400), ("x" * 4001, 422), ("x" * 4000, 200)]:
            with self.subTest(length=len(message)):
                response = self.client.post("/api/chat", json={"visitor_role": "Friend", "message": message})
                self.assertEqual(response.status_code, status)

    @patch.dict(os.environ, K_SERVICE="digital-twin")
    def test_cloud_run_hides_provider_errors(self):
        with patch.object(app.Runner, "run_async", side_effect=RuntimeError("private detail")):
            with self.assertLogs(level="ERROR"):
                response = self.client.post("/api/chat", json={"visitor_role": "Friend", "message": "Hi"})
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("private detail", response.text)
