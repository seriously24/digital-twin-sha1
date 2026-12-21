import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

import app
from digital_twin import agent
from digital_twin.profile import Profile


class ProfileTests(unittest.TestCase):
    def test_minimal_profile(self):
        profile = Profile(name="  Ana María Cruz ", summary="I design bridges.")
        self.assertEqual(profile.initials, "AC")
        self.assertEqual(profile.title, "Digital Twin — Ana María Cruz")
        self.assertIn(profile.name, profile.welcome)
        self.assertEqual(Profile(name="李", summary="Bio").initials, "李")
        with self.assertRaises(ValidationError):
            Profile(name="  ", summary="Bio")
        with self.assertRaises(ValidationError):
            Profile(name="Ana", summary="Bio", titel="Typo")

    @patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "private-token", "TELEGRAM_CHAT_ID": ""})
    def test_custom_page_and_reset(self):
        profile = Profile(
            name="A & B", summary="Agent context only", initials="AB",
            title="Meet {name}", welcome="Hi from {name}! </script>",
            suggestions=["Ask {name} about <design>"],
        )
        with patch.object(app, "profile", profile), TestClient(app.create_app()) as client:
            page = client.get("/").text
            self.assertIn("<title>Meet A &amp; B</title>", page)
            self.assertIn(">AB</div>", page)
            self.assertIn("Ask A &amp; B about &lt;design&gt;", page)
            self.assertNotIn(profile.summary, page)
            self.assertNotIn("Telegram", page)
            self.assertEqual(page.count("</script>"), 1)
            config = client.get("/api/config").json()
            self.assertEqual(config["title"], profile.title)
            self.assertEqual(config["welcome_message"], profile.welcome)
            reset = client.post("/api/session/reset").json()
            self.assertEqual(reset["welcome_message"], profile.welcome)

    @patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "private-token", "TELEGRAM_CHAT_ID": "private-id"})
    def test_alert_notice_without_credentials_in_html(self):
        profile = Profile(name="Ana", summary="Bio", telegram_notice="Telegram alerts for {name}")
        with patch.object(app, "profile", profile), TestClient(app.create_app()) as client:
            page = client.get("/").text
            self.assertIn("Telegram alerts for Ana", page)
            self.assertNotIn("private-token", page)
            self.assertNotIn("private-id", page)


class AgentProfileTests(unittest.IsolatedAsyncioTestCase):
    async def test_agent_knows_name_and_summary_without_resume(self):
        profile = Profile(name="Alex Lee", summary="I build bridges.")
        with patch.object(agent, "profile", profile), patch.object(
            agent, "build_reactive_resume_toolset", return_value=None
        ):
            twin = agent.create_digital_twin_agent()
            instruction = await twin.instruction(None)
            self.assertIn(profile.name, instruction)
            self.assertIn(profile.summary, instruction)
