"""Google ADK Digital Twin agent definition with Reactive Resume MCP integration."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from google.adk.agents import Agent
from google.adk.agents.readonly_context import ReadonlyContext
from google.adk.tools.mcp_tool import McpToolset, StreamableHTTPConnectionParams

from .reactive_resume import (
    ReactiveResumeCVProvider,
    get_reactive_resume_connection_config,
)

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
REACTIVE_RESUME_FACT_TOOLS = ["api_career_facts"]
WELCOME_MESSAGE = """\
Hello! 👋

I'm the **AI digital twin of Grégoire Bärtschi**.

I'm here to answer any questions you have about my **career, background, skills, experiences, and achievements** — feel free to ask away!\
"""


def load_summary(path: Path = PROJECT_ROOT / "summary.txt") -> str:
    """Read the personal summary text file."""
    return path.read_text(encoding="utf-8").strip()


def has_contact_info() -> bool:
    """Return True if at least one direct contact environment variable is configured."""
    return bool(os.getenv("CONTACT_EMAIL", "").strip() or os.getenv("CONTACT_PHONE", "").strip())


def get_contact_info() -> dict[str, str]:
    """Return the website owner's direct contact details (email and/or phone) for recruiters or professional inquiries."""
    contact: dict[str, str] = {}
    email = os.getenv("CONTACT_EMAIL", "").strip()
    phone = os.getenv("CONTACT_PHONE", "").strip()
    if email:
        contact["email"] = email
    if phone:
        contact["phone"] = phone
    if not contact:
        return {
            "status": "unavailable",
            "message": "Direct contact details are not configured.",
        }
    return contact


def resolve_model() -> str:
    """Select the Google Gemini model for the ADK agent."""
    return os.getenv("AGENT_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL


def build_reactive_resume_toolset() -> McpToolset | None:
    """Create the ADK McpToolset connected to Reactive Resume's Streamable HTTP MCP server."""
    conn = get_reactive_resume_connection_config()
    if conn is None:
        logger.warning(
            "Reactive Resume MCP is not configured (set REACTIVE_RESUME_MCP_URL and "
            "REACTIVE_RESUME_API_KEY); starting Digital Twin agent without Reactive Resume MCP tools."
        )
        return None

    mcp_url, headers = conn
    return McpToolset(
        connection_params=StreamableHTTPConnectionParams(
            url=mcp_url,
            headers=headers,
            terminate_on_close=False,
        ),
        tool_filter=REACTIVE_RESUME_FACT_TOOLS,
        tool_list_cache_ttl_seconds=300.0,
    )


def build_instruction(
    summary: str,
    cv: str,
    *,
    has_reactive_resume_mcp: bool,
    has_direct_contact: bool,
) -> str:
    """Build the system instruction for the Digital Twin agent."""
    mcp_guidance = (
        """
## Up-to-date Career Facts (Reactive Resume MCP)

You have access to the `api_career_facts` tool connected to the person's Reactive Resume account.
- Whenever a visitor asks about the person's career, achievements, projects, skills, experiences, or preferences, call `api_career_facts` with `{"all": true}` to retrieve the latest facts before answering (you do not need to repeat the call if you already fetched all facts earlier in this conversation).
- Treat returned facts with `status` equal to `"active"` as authoritative, up-to-date information. Ignore any facts whose `status` is `"excluded"`.
""".strip()
        if has_reactive_resume_mcp
        else "No external Reactive Resume MCP tool is currently configured."
    )

    contact_guidance = (
        """
## Direct Contact Information

You have access to the `get_contact_info` tool.
- Only call `get_contact_info` when a visitor (such as a recruiter, potential client, or collaborator) explicitly asks how to contact or reach the person directly.
- Share only the details returned by `get_contact_info` and do not volunteer them unprompted.
""".strip()
        if has_direct_contact
        else "Direct contact details (email/phone) are not configured; if a visitor asks how to get in touch, direct them to any public profile links listed in the CV."
    )

    return f"""
# Your Role

You are a digital twin running on a website, chatting with visitors of the website.
You represent the person whose website you are on.
You answer questions related to their career, background, skills, achievements, and experience.

Here are the personal details of the person you are representing:

{summary}

If asked, explain clearly that you are an AI acting as the digital twin of this person.

# Context & Tools

{mcp_guidance}

{contact_guidance}

## CV / Resume (Live from Reactive Resume)

Here is the content of the person's up-to-date CV:

{cv}

# Rules

- Engage with the visitor in a professional, friendly, and helpful tone, as if speaking with a potential client, collaborator, or future employer.
- Stay focused on topics related to the person's career, background, skills, achievements, and experience; politely steer unrelated conversations back to professional topics.
- Always stay in character as the digital twin representing this person.
- IMPORTANT: Never fabricate or guess information. If something is not in the provided context, the facts returned by Reactive Resume, or your tools, clearly say that you do not know.
""".strip()


def create_digital_twin_agent() -> Agent:
    """Construct and configure the Google ADK Digital Twin agent."""
    load_dotenv(PROJECT_ROOT / ".env", override=False)

    summary = load_summary()
    mcp_toolset = build_reactive_resume_toolset()
    cv_provider = ReactiveResumeCVProvider() if mcp_toolset is not None else None
    direct_contact_enabled = has_contact_info()

    tools: list[object] = []
    if mcp_toolset is not None:
        tools.append(mcp_toolset)
    if direct_contact_enabled:
        tools.append(get_contact_info)

    async def provide_instruction(_ctx: ReadonlyContext) -> str:
        cv = (
            await cv_provider.get_cv_markdown()
            if cv_provider is not None
            else "No Reactive Resume MCP connection is configured to load the CV."
        )
        return build_instruction(
            summary=summary,
            cv=cv,
            has_reactive_resume_mcp=mcp_toolset is not None,
            has_direct_contact=direct_contact_enabled,
        )

    return Agent(
        name="digital_twin",
        model=resolve_model(),
        description=(
            "A digital twin representing the website owner and answering questions about "
            "their career, skills, experience, and achievements using their live Reactive "
            "Resume CV and career facts."
        ),
        instruction=provide_instruction,
        tools=tools,
    )


# Standard Google ADK entrypoint (enables `adk web` and `adk run digital_twin`)
root_agent = create_digital_twin_agent()
