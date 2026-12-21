"""FastAPI web application for the Google ADK Digital Twin agent."""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import uuid
import webbrowser
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import uvicorn
from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types as genai_types
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from pydantic import BaseModel, Field

from digital_twin import root_agent
from digital_twin.notifications import notify_new_chat, telegram_credentials
from digital_twin.profile import profile

logger = logging.getLogger(__name__)

APP_NAME = "digital_twin"
DEFAULT_LOCAL_PORT = 7860
MAX_TRACKED_SESSIONS = 100
MAX_MESSAGE_LENGTH = 4000
STATIC_DIR = Path(__file__).resolve().parent / "static"


def is_cloud_run_environment() -> bool:
    """Return True when running on Google Cloud Run."""
    return bool(os.getenv("K_SERVICE"))


class ChatRequest(BaseModel):
    visitor_role: Literal["Recruiter", "Friend", "Colleague", "Just browsing", "Other"]
    message: str = Field(..., min_length=1, max_length=MAX_MESSAGE_LENGTH)
    session_id: str | None = None


class ChatResponse(BaseModel):
    reply: str
    session_id: str


class ResetSessionRequest(BaseModel):
    session_id: str | None = None


class ResetSessionResponse(BaseModel):
    session_id: str
    welcome_message: str


@dataclass
class ChatSession:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    started: bool = False


class DigitalTwinChatService:
    """Manages per-visitor Google ADK sessions with bounded in-memory cleanup."""

    def __init__(self) -> None:
        self.session_service = InMemorySessionService()
        self.runner = Runner(
            agent=root_agent,
            app_name=APP_NAME,
            session_service=self.session_service,
            auto_create_session=True,
        )
        self._sessions: OrderedDict[str, ChatSession] = OrderedDict()

    async def _delete_adk_session(self, session_id: str) -> None:
        try:
            await self.session_service.delete_session(
                app_name=APP_NAME,
                user_id=session_id,
                session_id=session_id,
            )
        except Exception:
            logger.debug("Ignoring error while deleting session %s", session_id, exc_info=True)

    async def _get_session(self, requested_session_id: str | None) -> tuple[str, ChatSession]:
        session_id = (requested_session_id or "").strip()
        if session_id not in self._sessions:
            session_id = str(uuid.uuid4())
            self._sessions[session_id] = ChatSession()
        # Keep the least recently used session first so it gets evicted next.
        self._sessions.move_to_end(session_id)

        while len(self._sessions) > MAX_TRACKED_SESSIONS:
            old_session_id, _ = self._sessions.popitem(last=False)
            await self._delete_adk_session(old_session_id)

        return session_id, self._sessions[session_id]

    async def reset_session(self, old_session_id: str | None) -> str:
        if old_session_id and self._sessions.pop(old_session_id, None) is not None:
            await self._delete_adk_session(old_session_id)
        new_session_id, _ = await self._get_session(None)
        return new_session_id

    async def chat(
        self, message: str, session_id: str | None = None
    ) -> tuple[str, str, bool]:
        cleaned = message.strip()
        if not cleaned:
            raise HTTPException(status_code=400, detail="Message cannot be empty.")

        active_session_id, session = await self._get_session(session_id)
        user_content = genai_types.Content(
            role="user",
            parts=[genai_types.Part.from_text(text=cleaned)],
        )

        final_reply = ""
        async with session.lock:
            async for event in self.runner.run_async(
                user_id=active_session_id,
                session_id=active_session_id,
                new_message=user_content,
            ):
                if event.is_final_response() and event.content and event.content.parts:
                    text_parts = [part.text for part in event.content.parts if part.text]
                    if text_parts:
                        final_reply = "\n".join(text_parts)

            # Claim the first successful turn under the lock so only one request sends an alert.
            first_turn = not session.started
            session.started = True

        return final_reply, active_session_id, first_turn


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    chat_service = DigitalTwinChatService()
    templates = Environment(loader=FileSystemLoader(STATIC_DIR), autoescape=True, undefined=StrictUndefined)
    index_html = templates.get_template("index.html").render(
        profile=profile, telegram_enabled=bool(telegram_credentials())
    )

    fastapi_app = FastAPI(title=profile.title, docs_url=None, redoc_url=None)

    @fastapi_app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        return HTMLResponse(content=index_html)

    @fastapi_app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @fastapi_app.get("/api/config")
    async def config() -> dict[str, str]:
        return {
            "title": profile.title,
            "description": profile.description,
            "welcome_message": profile.welcome,
        }

    @fastapi_app.post("/api/chat", response_model=ChatResponse)
    async def chat(payload: ChatRequest, background: BackgroundTasks) -> ChatResponse:
        try:
            reply, session_id, first_turn = await chat_service.chat(
                payload.message, payload.session_id
            )
            if first_turn:
                background.add_task(notify_new_chat, session_id[:8], payload.visitor_role)
            return ChatResponse(reply=reply, session_id=session_id)
        except HTTPException:
            raise
        except Exception as exc:
            logger.exception("Error while handling chat message")
            detail = (
                "Sorry, something went wrong while generating a response. Please try again."
                if is_cloud_run_environment()
                else str(exc)
            )
            raise HTTPException(status_code=500, detail=detail) from exc

    @fastapi_app.post("/api/session/reset", response_model=ResetSessionResponse)
    async def reset_session(payload: ResetSessionRequest | None = None) -> ResetSessionResponse:
        old_id = payload.session_id if payload else None
        new_id = await chat_service.reset_session(old_id)
        return ResetSessionResponse(session_id=new_id, welcome_message=profile.welcome)

    return fastapi_app


app = create_app()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    on_cloud_run = is_cloud_run_environment()
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT") or DEFAULT_LOCAL_PORT)
    open_browser = not on_cloud_run and os.getenv("OPEN_BROWSER", "true").lower() == "true"

    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()

    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
