import os
import unittest
from unittest.mock import patch

from digital_twin import agent
from digital_twin import reactive_resume as resume


class ResumeTests(unittest.TestCase):
    def test_section_order_and_visible_items(self):
        sections = {
            "interests": {"items": [{"keywords": ["unnamed"]}, {"name": "Music"}]},
            "experience": {"items": [{
                "company": "Acme",
                "roles": [{"position": "Lead"}, {"position": "Intern", "hidden": True}],
            }]},
            "skills": {"items": [{"keywords": ["Python", "SQL"]}]},
        }
        self.assertEqual(
            resume.format_resume_markdown({"sections": sections}),
            "### Experience\n#### Acme\n**Lead**\n\n"
            "### Skills\n- Python, SQL\n\n### Interests\n- Music",
        )

    def test_rich_text_to_markdown(self):
        html = "<p><strong>R&amp;D</strong></p><ul><li><em>Lead</em></li></ul>"
        self.assertEqual(resume.html_to_markdown(html), "**R&D**\n\n- *Lead*")

    def test_link_targets_stay_private(self):
        html = '<a href="mailto:alex@example.org">Email</a> or <a href="tel:5550100">call</a>'
        self.assertEqual(resume.html_to_markdown(html), "Email or call")

    def test_plain_text_and_missing_content(self):
        self.assertEqual(resume.html_to_markdown("  team_lead  "), "team_lead")
        self.assertEqual(resume.html_to_markdown(None), "")
        self.assertEqual(resume.html_to_markdown(42), "")

    def test_cv_preserves_name_and_omits_direct_contact(self):
        basics = {"name": "Alex", "email": "alex@example.org", "phone": "555-0100"}
        for payload in [{"basics": basics}, {"data": {"basics": basics}}]:
            markdown = resume.format_resume_markdown(payload)
            self.assertIn("Alex", markdown)
            self.assertNotIn(basics["email"], markdown)
            self.assertNotIn(basics["phone"], markdown)

    @patch.dict(os.environ, CONTACT_EMAIL=" ", CONTACT_PHONE="")
    def test_contact_tool_only_returns_configured_fields(self):
        self.assertFalse(agent.has_contact_info())
        self.assertEqual(agent.get_contact_info()["status"], "unavailable")
        os.environ["CONTACT_PHONE"] = " 555-0100 "
        self.assertTrue(agent.has_contact_info())
        self.assertEqual(agent.get_contact_info(), {"phone": "555-0100"})

    def test_resume_selection(self):
        entries = [{"id": "latest", "slug": "cv-en", "name": "English"},
                   {"id": "main", "isPrimary": True}]
        for selector, expected in [("", "main"), ("latest", "latest"), ("CV-EN", "latest"),
                                   (" english ", "latest"), ("missing", None)]:
            with self.subTest(selector=selector):
                self.assertEqual(resume._select_resume_id(entries, selector), expected)
        self.assertEqual(resume._select_resume_id(entries[:1], ""), "latest")


class CacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_expiry_failure_and_recovery(self):
        provider = resume.ReactiveResumeCVProvider(cache_ttl_seconds=60)
        with patch.object(resume, "time") as clock, patch.object(
            resume, "fetch_cv_markdown_from_mcp", side_effect=["original", TimeoutError(), "updated"]
        ) as fetch:
            clock.monotonic.return_value = 100
            self.assertEqual(await provider.get_cv_markdown(), "original")
            clock.monotonic.return_value = 159
            self.assertEqual(await provider.get_cv_markdown(), "original")
            fetch.assert_awaited_once()
            clock.monotonic.return_value = 160
            with self.assertLogs(level="ERROR"):
                self.assertEqual(await provider.get_cv_markdown(), "original")
            self.assertEqual(await provider.get_cv_markdown(), "updated")
