import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import Runner, create_app
from digital_twin.notifications import notify_new_chat


async def fake_run(self, **kwargs):
    yield SimpleNamespace(
        is_final_response=lambda: True,
        content=SimpleNamespace(parts=[SimpleNamespace(text="private reply")]),
    )


@patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "fake-token", "TELEGRAM_CHAT_ID": "123"})
@patch("digital_twin.notifications.urlopen")
class NotificationTests(unittest.TestCase):
    @patch.object(Runner, "run_async", fake_run)
    def test_one_alert_per_session(self, send):
        send.return_value.__enter__.return_value.read.return_value = b'{"ok":true}'
        with TestClient(create_app()) as client:
            def chat(session_id=None, message="private question"):
                return client.post("/api/chat", json={"visitor_role": "Recruiter", "message": message, "session_id": session_id})

            self.assertEqual(chat(message=" ").status_code, 400)
            send.assert_not_called()
            session = chat().json()["session_id"]
            send.assert_called_once()
            request = send.call_args.args[0]
            self.assertEqual(request.full_url, "https://api.telegram.org/botfake-token/sendMessage")
            payload = json.loads(request.data)
            self.assertEqual(payload["chat_id"], "123")
            self.assertIn("Visitor: Recruiter", payload["text"])
            self.assertIn(session[:8], payload["text"])
            self.assertNotIn(session, payload["text"])
            self.assertNotIn("private question", payload["text"])
            self.assertNotIn("private reply", payload["text"])
            self.assertEqual(chat(session).status_code, 200)
            reset = client.post("/api/session/reset", json={"session_id": session})
            send.assert_called_once()
            self.assertEqual(chat(reset.json()["session_id"]).status_code, 200)
            self.assertEqual(send.call_count, 2)

    def test_missing_secret_disables_delivery(self, send):
        for key in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
            with patch.dict(os.environ, {key: ""}):
                notify_new_chat("abcd", "Friend")
        send.assert_not_called()

    def test_failure_does_not_leak_token_or_raise(self, send):
        send.side_effect = TimeoutError("fake-token")
        with self.assertLogs("digital_twin.notifications", level="WARNING") as logs:
            notify_new_chat("abcd", "Friend")
        self.assertNotIn("fake-token", str(logs.output))
