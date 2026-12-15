"""Live CV loader backed by the Reactive Resume Streamable HTTP MCP server."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from html.parser import HTMLParser
from typing import Any

import httpx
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


class _HTMLToMarkdownParser(HTMLParser):
    """Minimal zero-dependency HTML-to-Markdown converter for Reactive Resume rich text fields."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._list_stack: list[str] = []
        self._ol_counters: list[int] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in ("p", "div", "h1", "h2", "h3", "h4", "h5", "h6"):
            if self._parts and not self._parts[-1].endswith("\n"):
                self._parts.append("\n")
        elif tag == "br":
            self._parts.append("\n")
        elif tag == "ul":
            self._list_stack.append("ul")
            if self._parts and not self._parts[-1].endswith("\n"):
                self._parts.append("\n")
        elif tag == "ol":
            self._list_stack.append("ol")
            self._ol_counters.append(0)
            if self._parts and not self._parts[-1].endswith("\n"):
                self._parts.append("\n")
        elif tag == "li":
            if self._parts and not self._parts[-1].endswith("\n"):
                self._parts.append("\n")
            indent = "  " * max(0, len(self._list_stack) - 1)
            if self._list_stack and self._list_stack[-1] == "ol" and self._ol_counters:
                self._ol_counters[-1] += 1
                self._parts.append(f"{indent}{self._ol_counters[-1]}. ")
            else:
                self._parts.append(f"{indent}- ")
        elif tag in ("strong", "b"):
            self._parts.append("**")
        elif tag in ("em", "i"):
            self._parts.append("*")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in ("p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li"):
            if self._parts and not self._parts[-1].endswith("\n"):
                self._parts.append("\n")
        elif tag == "ul":
            if self._list_stack and self._list_stack[-1] == "ul":
                self._list_stack.pop()
            if self._parts and not self._parts[-1].endswith("\n"):
                self._parts.append("\n")
        elif tag == "ol":
            if self._list_stack and self._list_stack[-1] == "ol":
                self._list_stack.pop()
            if self._ol_counters:
                self._ol_counters.pop()
            if self._parts and not self._parts[-1].endswith("\n"):
                self._parts.append("\n")
        elif tag in ("strong", "b"):
            self._parts.append("**")
        elif tag in ("em", "i"):
            self._parts.append("*")

    def handle_data(self, data: str) -> None:
        self._parts.append(data)

    def get_markdown(self) -> str:
        text = "".join(self._parts)
        text = re.sub(r"[ \t]+\n", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()


def html_to_markdown(raw: Any) -> str:
    """Convert an HTML fragment (or plain text) to clean Markdown."""
    if not raw or not isinstance(raw, str):
        return ""
    if "<" not in raw and "&" not in raw:
        return raw.strip()
    parser = _HTMLToMarkdownParser()
    parser.feed(raw)
    parser.close()
    return parser.get_markdown()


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


def _format_section_items(section_key: str, items: list[dict[str, Any]]) -> list[str]:
    lines: list[str] = []
    for item in items:
        if not isinstance(item, dict) or item.get("hidden"):
            continue

        if section_key == "profiles":
            network = str(item.get("network") or "").strip()
            username = str(item.get("username") or "").strip()
            website = _format_website(item.get("website") or item.get("url"))
            parts = [p for p in (network, username, website) if p]
            if parts:
                lines.append(f"- {' — '.join(parts)}")

        elif section_key == "experience":
            position = str(item.get("position") or "").strip()
            company = str(item.get("company") or "").strip()
            location = str(item.get("location") or "").strip()
            period = _format_period(item)
            header_parts = [p for p in (position, company) if p]
            header = " — ".join(header_parts) if header_parts else "Role"
            meta = " | ".join(p for p in (period, location) if p)
            lines.append(f"#### {header}" + (f" ({meta})" if meta else ""))
            desc = html_to_markdown(item.get("description"))
            if desc:
                lines.append(desc)
            roles = item.get("roles")
            if isinstance(roles, list):
                for role in roles:
                    if not isinstance(role, dict) or role.get("hidden"):
                        continue
                    r_pos = str(role.get("position") or "").strip()
                    r_period = _format_period(role)
                    if r_pos:
                        lines.append(f"**{r_pos}**" + (f" ({r_period})" if r_period else ""))
                    r_desc = html_to_markdown(role.get("description"))
                    if r_desc:
                        lines.append(r_desc)

        elif section_key == "education":
            degree = str(item.get("degree") or "").strip()
            area = str(item.get("area") or "").strip()
            school = str(item.get("school") or "").strip()
            grade = str(item.get("grade") or "").strip()
            location = str(item.get("location") or "").strip()
            period = _format_period(item)
            title = " — ".join(p for p in (degree, area, school) if p)
            meta = " | ".join(p for p in (period, location, grade) if p)
            if title:
                lines.append(f"#### {title}" + (f" ({meta})" if meta else ""))
            desc = html_to_markdown(item.get("description"))
            if desc:
                lines.append(desc)

        elif section_key == "projects":
            name = str(item.get("name") or "").strip()
            period = _format_period(item)
            website = _format_website(item.get("website"))
            meta = " | ".join(p for p in (period, website) if p)
            if name:
                lines.append(f"#### {name}" + (f" ({meta})" if meta else ""))
            desc = html_to_markdown(item.get("description"))
            if desc:
                lines.append(desc)

        elif section_key == "skills":
            name = str(item.get("name") or "").strip()
            proficiency = str(item.get("proficiency") or "").strip()
            keywords = [str(k).strip() for k in (item.get("keywords") or []) if str(k).strip()]
            label = f"**{name}**" if name else ""
            if proficiency:
                label = f"{label} ({proficiency})" if label else proficiency
            if keywords:
                kw_text = ", ".join(keywords)
                lines.append(f"- {label}: {kw_text}" if label else f"- {kw_text}")
            elif label:
                lines.append(f"- {label}")

        elif section_key == "languages":
            language = str(item.get("language") or "").strip()
            fluency = str(item.get("fluency") or "").strip()
            if language:
                lines.append(f"- **{language}**" + (f": {fluency}" if fluency else ""))

        elif section_key == "certifications":
            title = str(item.get("title") or item.get("name") or "").strip()
            issuer = str(item.get("issuer") or "").strip()
            period = _format_period(item)
            meta = " | ".join(p for p in (issuer, period) if p)
            if title:
                lines.append(f"- **{title}**" + (f" ({meta})" if meta else ""))
            desc = html_to_markdown(item.get("description"))
            if desc:
                lines.append(f"  {desc}")

        elif section_key == "awards":
            title = str(item.get("title") or "").strip()
            awarder = str(item.get("awarder") or "").strip()
            period = _format_period(item)
            meta = " | ".join(p for p in (awarder, period) if p)
            if title:
                lines.append(f"- **{title}**" + (f" ({meta})" if meta else ""))
            desc = html_to_markdown(item.get("description"))
            if desc:
                lines.append(f"  {desc}")

        elif section_key == "publications":
            title = str(item.get("title") or item.get("name") or "").strip()
            publisher = str(item.get("publisher") or "").strip()
            period = _format_period(item)
            website = _format_website(item.get("website"))
            meta = " | ".join(p for p in (publisher, period, website) if p)
            if title:
                lines.append(f"- **{title}**" + (f" ({meta})" if meta else ""))
            desc = html_to_markdown(item.get("description"))
            if desc:
                lines.append(f"  {desc}")

        elif section_key == "volunteer":
            org = str(item.get("organization") or "").strip()
            pos = str(item.get("position") or "").strip()
            period = _format_period(item)
            header = " — ".join(p for p in (pos, org) if p)
            if header:
                lines.append(f"#### {header}" + (f" ({period})" if period else ""))
            desc = html_to_markdown(item.get("description"))
            if desc:
                lines.append(desc)

        elif section_key == "interests":
            name = str(item.get("name") or "").strip()
            keywords = [str(k).strip() for k in (item.get("keywords") or []) if str(k).strip()]
            if name and keywords:
                lines.append(f"- **{name}**: {', '.join(keywords)}")
            elif name:
                lines.append(f"- {name}")

        elif section_key == "references":
            name = str(item.get("name") or "").strip()
            pos = str(item.get("position") or "").strip()
            desc = html_to_markdown(item.get("description"))
            header = " — ".join(p for p in (name, pos) if p)
            if header:
                lines.append(f"- **{header}**" + (f": {desc}" if desc else ""))

        else:
            # Generic fallback for custom section items
            title = str(
                item.get("title") or item.get("name") or item.get("position") or ""
            ).strip()
            subtitle = str(
                item.get("subtitle") or item.get("company") or item.get("issuer") or ""
            ).strip()
            period = _format_period(item)
            desc = html_to_markdown(item.get("description") or item.get("content"))
            header = " — ".join(p for p in (title, subtitle) if p)
            if header:
                lines.append(f"- **{header}**" + (f" ({period})" if period else ""))
            if desc:
                lines.append(desc)

    return lines


def format_resume_markdown(resume_payload: dict[str, Any]) -> str:
    """Convert Reactive Resume JSON into clean Markdown while excluding direct email/phone."""
    data = resume_payload.get("data") if isinstance(resume_payload.get("data"), dict) else resume_payload
    blocks: list[str] = []

    basics = data.get("basics")
    if isinstance(basics, dict):
        basic_lines: list[str] = []
        name = str(basics.get("name") or "").strip()
        headline = str(basics.get("headline") or "").strip()
        location = str(basics.get("location") or "").strip()
        website = _format_website(basics.get("website"))

        if name:
            basic_lines.append(f"**Name:** {name}")
        if headline:
            basic_lines.append(f"**Headline:** {headline}")
        if location:
            basic_lines.append(f"**Location:** {location}")
        if website:
            basic_lines.append(f"**Website:** {website}")

        # Intentionally omit basics.email and basics.phone so direct contact stays gated behind get_contact_info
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

    sections = data.get("sections")
    if isinstance(sections, dict):
        section_order = [
            "experience",
            "projects",
            "skills",
            "education",
            "certifications",
            "awards",
            "languages",
            "publications",
            "volunteer",
            "profiles",
            "interests",
            "references",
        ]
        ordered_keys = [k for k in section_order if k in sections] + [
            k for k in sections if k not in section_order
        ]
        for key in ordered_keys:
            sec = sections.get(key)
            if not isinstance(sec, dict) or sec.get("hidden"):
                continue
            items = sec.get("items") or []
            if not isinstance(items, list) or not items:
                continue
            formatted_items = _format_section_items(key, items)
            if formatted_items:
                heading = str(sec.get("title") or key.replace("_", " ").title()).strip()
                blocks.append(f"### {heading}\n" + "\n".join(formatted_items))

    custom_sections = data.get("customSections")
    if isinstance(custom_sections, list):
        for sec in custom_sections:
            if not isinstance(sec, dict) or sec.get("hidden"):
                continue
            items = sec.get("items") or []
            formatted_items = _format_section_items("custom", items) if isinstance(items, list) else []
            if formatted_items:
                heading = str(sec.get("title") or "Additional Information").strip()
                blocks.append(f"### {heading}\n" + "\n".join(formatted_items))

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
