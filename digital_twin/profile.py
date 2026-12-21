"""Public profile shared by the web app and ADK agent."""

import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, model_validator

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_min_length=1)

    name: str
    summary: str
    initials: str | None = None
    title: str = "Digital Twin — {name}"
    description: str = "Ask me about my work and experience."
    intro: str = "Hi! I’m the AI digital twin of {name}."
    placeholder: str = "Ask me about my work…"
    welcome: str = "Hello! I’m the **AI digital twin of {name}**. What would you like to know?"
    suggestions: list[str] = ["Tell me about your background", "What are your key skills?"]
    telegram_notice: str = (
        "When you start chatting, {name} receives your choice via Telegram. "
        "The alert won’t include your messages."
    )

    @model_validator(mode="after")
    def personalize(self) -> "Profile":
        if not self.initials:
            parts = self.name.split()
            self.initials = (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper()
        for key in ("title", "description", "intro", "placeholder", "welcome", "telegram_notice"):
            setattr(self, key, getattr(self, key).replace("{name}", self.name))
        self.suggestions = [s.replace("{name}", self.name) for s in self.suggestions]
        return self


with (PROJECT_ROOT / "profile.toml").open("rb") as file:
    profile = Profile.model_validate(tomllib.load(file))
