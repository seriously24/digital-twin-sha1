"""Live CV loader backed by the Reactive Resume Streamable HTTP MCP server."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections.abc import Iterator
from typing import Any

import httpx
from markdownify import markdownify
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

logger = logging.getLogger(__name__)

DEFAULT_CV_CACHE_TTL_SECONDS = 6 * 60 * 60  # 6 hours (21600 seconds)
MCP_HTTP_TIMEOUT_SECONDS = 30.0


def get_reactive_resume_connection_config() -> tuple[str, dict[str, str]] | None:
    """Return (mcp_url, auth_headers) if Reactive Resume MCP is configured, else None."""
    mcp_url = os.getenv("REACTIVE_RESUME_MCP_URL", "").strip()
    if not mcp_url:
        return None

    api_key = os.getenv("REACTIVE_RESUME_API_KEY", "").strip()
    bearer_token = os.getenv("REACTIVE_RESUME_BEARER_TOKEN", "").strip()

    if api_key:
        return mcp_url, {"x-api-key": api_key}
    if bearer_token:
        return mcp_url, {"Authorization": f"Bearer {bearer_token}"}
    return None


def html_to_markdown(raw: Any) -> str:
    """Convert an HTML fragment (or plain text) to clean Markdown."""
    if not raw or not isinstance(raw, str):
        return ""
    if "<" not in raw and "&" not in raw:
        return raw.strip()
    # Keep visible text without exposing contact details in link targets.
    return markdownify(raw, bullets="-", strip=["a", "img"]).strip()


def _extract_mcp_json(result: Any) -> Any:
    """Parse JSON returned in an MCP tool call result."""
    if getattr(result, "isError", False):
        error_text = "\n".join(
            getattr(part, "text", str(part)) for part in (result.content or [])
        ).strip()
        raise RuntimeError(f"Reactive Resume MCP tool returned an error: {error_text}")

    structured = getattr(result, "structuredContent", None)
    if structured is not None:
        return structured

    raw_text = "\n".join(
        part.text for part in (result.content or []) if getattr(part, "text", None)
    ).strip()
    if not raw_text:
        return None
    return json.loads(raw_text)


def _format_website(website: Any) -> str:
    if isinstance(website, dict):
        url = str(website.get("url") or "").strip()
        label = str(website.get("label") or "").strip()
        if url and label:
            return f"[{label}]({url})"
        return url or label
    if isinstance(website, str):
        return website.strip()
    return ""


def _format_period(item: dict[str, Any]) -> str:
    period = str(item.get("period") or item.get("date") or "").strip()
    if period:
        return period
    dates = item.get("dates")
    if isinstance(dates, dict):
        start = str(dates.get("start") or "").strip()
        end = "Present" if dates.get("present") else str(dates.get("end") or "").strip()
        if start and end:
            return f"{start} – {end}"
        return start or end
    return ""


def _text(item: dict[str, Any], key: str) -> str:
    return str(item.get(key) or "").strip()


def _join(*parts: str, separator: str = " — ") -> str:
    return separator.join(filter(None, parts))


def _with_details(label: str, *details: str) -> str:
    meta = _join(*details, separator=" | ")
    return f"{label} ({meta})" if meta else label


def _visible_items(items: Any) -> Iterator[dict[str, Any]]:
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict) and not item.get("hidden"):
                yield item


SOURCES = {"certifications": "issuer", "awards": "awarder", "publications": "publisher"}


def _format_item(section: str, item: dict[str, Any]) -> Iterator[str]:
    def field(key: str) -> str:
        return _text(item, key)

    if section == "profiles":
        website = _format_website(item.get("website") or item.get("url"))
        profile = _join(field("network"), field("username"), website)
        if profile:
            yield f"- {profile}"
        return

    if section in ("skills", "interests"):
        name = field("name")
        keywords = ", ".join(k for raw in item.get("keywords") or [] if (k := str(raw).strip()))
        if section == "interests":
            if name:
                yield f"- **{name}**: {keywords}" if keywords else f"- {name}"
            return

        level = field("proficiency")
        label = _with_details(f"**{name}**", level) if name else level
        if label or keywords:
            yield "- " + _join(label, keywords, separator=": ")
        return

    if section == "languages":
        language = field("language")
        if language:
            yield "- " + _join(f"**{language}**", field("fluency"), separator=": ")
        return

    description = html_to_markdown(item.get("description"))
    period = _format_period(item)
    if section == "experience":
        title = _join(field("position"), field("company")) or "Role"
        yield _with_details(f"#### {title}", period, field("location"))
    elif section == "education":
        title = _join(field("degree"), field("area"), field("school"))
        if title:
            yield _with_details(f"#### {title}", period, field("location"), field("grade"))
    elif section == "projects":
        if name := field("name"):
            yield _with_details(f"#### {name}", period, _format_website(item.get("website")))
    elif section == "volunteer":
        title = _join(field("position"), field("organization"))
        if title:
            yield _with_details(f"#### {title}", period)
    elif section in SOURCES:
        title = field("title")
        if section != "awards" and not item.get("title"):
            title = field("name")
        website = _format_website(item.get("website")) if section == "publications" else ""
        if title:
            yield _with_details(f"- **{title}**", field(SOURCES[section]), period, website)
        if description:
            yield f"  {description}"
        return
    elif section == "references":
        title = _join(field("name"), field("position"))
        if title:
            yield "- " + _join(f"**{title}**", description, separator=": ")
        return
    else:
        title = str(item.get("title") or item.get("name") or item.get("position") or "").strip()
        subtitle = str(item.get("subtitle") or item.get("company") or item.get("issuer") or "").strip()
        if header := _join(title, subtitle):
            yield _with_details(f"- **{header}**", period)
        if not item.get("description"):
            description = html_to_markdown(item.get("content"))

    if description:
        yield description
    if section == "experience":
        for role in _visible_items(item.get("roles")):
            if position := _text(role, "position"):
                yield _with_details(f"**{position}**", _format_period(role))
            if detail := html_to_markdown(role.get("description")):
                yield detail


SECTION_ORDER = (
    "experience", "projects", "skills", "education", "certifications", "awards",
    "languages", "publications", "volunteer", "profiles", "interests", "references",
)


def _sections(data: dict[str, Any]) -> Iterator[tuple[str, str, dict[str, Any]]]:
    sections = data.get("sections")
    if isinstance(sections, dict):
        # Keep known sections in display order, then append extra keys in their original order.
        for key in dict.fromkeys((*SECTION_ORDER, *sections)):
            section = sections.get(key)
            if isinstance(section, dict) and not section.get("hidden"):
                yield key, key.replace("_", " ").title(), section
    for section in _visible_items(data.get("customSections")):
        yield "custom", "Additional Information", section


def format_resume_markdown(resume_payload: dict[str, Any]) -> str:
    """Convert Reactive Resume JSON into clean Markdown while excluding direct email/phone."""
    data = resume_payload.get("data") if isinstance(resume_payload.get("data"), dict) else resume_payload
    blocks: list[str] = []

    basics = data.get("basics")
    if isinstance(basics, dict):
        basic_lines: list[str] = []
        # Keep direct contact details behind get_contact_info.
        for key in ("name", "headline", "location"):
            if value := _text(basics, key):
                basic_lines.append(f"**{key.title()}:** {value}")
        if website := _format_website(basics.get("website")):
            basic_lines.append(f"**Website:** {website}")

        for field in basics.get("customFields") or []:
            if isinstance(field, dict):
                text = str(field.get("text") or "").strip()
                link = str(field.get("link") or "").strip()
                if text and link:
                    basic_lines.append(f"- [{text}]({link})")
                elif text:
                    basic_lines.append(f"- {text}")

        if basic_lines:
            blocks.append("### Profile\n" + "\n".join(basic_lines))

    summary_obj = data.get("summary")
    if isinstance(summary_obj, dict) and not summary_obj.get("hidden"):
        summary_md = html_to_markdown(summary_obj.get("content"))
        if summary_md:
            title = str(summary_obj.get("title") or "Professional Summary").strip()
            blocks.append(f"### {title}\n{summary_md}")

    for key, default_title, section in _sections(data):
        lines = []
        for item in _visible_items(section.get("items")):
            lines.extend(_format_item(key, item))
        if lines:
            title = str(section.get("title") or default_title).strip()
            blocks.append(f"### {title}\n" + "\n".join(lines))

    return "\n\n".join(blocks).strip()


def _select_resume_id(resumes: list[dict[str, Any]], selector: str) -> str | None:
    """Resolve a resume ID from list_resumes output using ID, slug, or name (or primary/latest)."""
    if not resumes:
        return None

    if selector:
        needle = selector.strip()
        needle_lower = needle.lower()

        for r in resumes:
            if str(r.get("id") or "").strip() == needle:
                return str(r["id"])
        for r in resumes:
            if str(r.get("slug") or "").strip().lower() == needle_lower:
                return str(r["id"])
        for r in resumes:
            if str(r.get("name") or "").strip().lower() == needle_lower:
                return str(r["id"])
        return None

    # No explicit selector: prefer primary resume, otherwise most recently updated (list is sorted by lastUpdatedAt)
    for r in resumes:
        if r.get("isPrimary") and r.get("id"):
            return str(r["id"])
    return str(resumes[0]["id"]) if resumes[0].get("id") else None


async def fetch_cv_markdown_from_mcp() -> str:
    """Fetch the configured resume from Reactive Resume MCP and format it as Markdown."""
    conn = get_reactive_resume_connection_config()
    if conn is None:
        raise RuntimeError(
            "Reactive Resume MCP is not configured (set REACTIVE_RESUME_MCP_URL and REACTIVE_RESUME_API_KEY)."
        )

    mcp_url, headers = conn
    selector = os.getenv("REACTIVE_RESUME_CV", "").strip()

    async with httpx.AsyncClient(headers=headers, timeout=MCP_HTTP_TIMEOUT_SECONDS) as http_client:
        async with streamable_http_client(mcp_url, http_client=http_client) as (
            read_stream,
            write_stream,
        ):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()

                list_result = await session.call_tool(
                    "list_resumes",
                    {"sort": "lastUpdatedAt", "limit": 100},
                )
                resumes_raw = _extract_mcp_json(list_result)
                resumes = resumes_raw if isinstance(resumes_raw, list) else []

                resume_id = _select_resume_id(resumes, selector)
                if not resume_id and selector:
                    # Allow passing an ID directly even if not in the first 100 listed resumes
                    logger.info(
                        "REACTIVE_RESUME_CV=%r not found in list_resumes; trying direct read_resume by ID.",
                        selector,
                    )
                    resume_id = selector

                if not resume_id:
                    available = [f"{r.get('name')} ({r.get('id')})" for r in resumes]
                    raise RuntimeError(
                        f"No matching resume found in Reactive Resume for REACTIVE_RESUME_CV={selector!r}. "
                        f"Available resumes: {available}"
                    )

                read_result = await session.call_tool("read_resume", {"id": resume_id})
                resume_json = _extract_mcp_json(read_result)
                if not isinstance(resume_json, dict):
                    raise RuntimeError(f"Unexpected read_resume payload for ID {resume_id!r}.")

                formatted = format_resume_markdown(resume_json)
                logger.info(
                    "Loaded CV from Reactive Resume MCP (resume_id=%s, chars=%d).",
                    resume_id,
                    len(formatted),
                )
                return formatted


class ReactiveResumeCVProvider:
    """TTL-cached async CV provider backed by Reactive Resume MCP."""

    def __init__(self, cache_ttl_seconds: float | None = None) -> None:
        if cache_ttl_seconds is None:
            raw_ttl = os.getenv("REACTIVE_RESUME_CV_CACHE_TTL_SECONDS", "").strip()
            try:
                cache_ttl_seconds = float(raw_ttl) if raw_ttl else DEFAULT_CV_CACHE_TTL_SECONDS
            except ValueError:
                logger.warning(
                    "Invalid REACTIVE_RESUME_CV_CACHE_TTL_SECONDS=%r; falling back to %.0fs.",
                    raw_ttl,
                    DEFAULT_CV_CACHE_TTL_SECONDS,
                )
                cache_ttl_seconds = DEFAULT_CV_CACHE_TTL_SECONDS
        self._cache_ttl = max(0.0, cache_ttl_seconds)
        self._cached_cv: str | None = None
        self._fetched_at: float = 0.0
        self._lock = asyncio.Lock()

    async def get_cv_markdown(self) -> str:
        """Return the latest CV Markdown, refreshing from MCP when the TTL has expired."""
        now = time.monotonic()
        if self._cached_cv is not None and (now - self._fetched_at) < self._cache_ttl:
            return self._cached_cv

        async with self._lock:
            # Another request may have refreshed the CV while we waited for the lock.
            now = time.monotonic()
            if self._cached_cv is not None and (now - self._fetched_at) < self._cache_ttl:
                return self._cached_cv

            try:
                cv_md = await fetch_cv_markdown_from_mcp()
                self._cached_cv = cv_md
                self._fetched_at = time.monotonic()
                return cv_md
            except Exception:
                logger.exception("Failed to load CV from Reactive Resume MCP")
                if self._cached_cv is not None:
                    logger.warning("Using previously cached CV after MCP refresh failure.")
                    return self._cached_cv
                return "CV data could not be loaded from Reactive Resume at this time."
