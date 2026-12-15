# Digital Twin

An AI-powered digital twin chatbot built with **Google ADK (Agent Development Kit)**, **Google Gemini**, and **FastAPI**, grounded in a short personal summary (`summary.txt`) plus a **live CV** and **live career facts** fetched on the fly over **MCP (Model Context Protocol)** from **Reactive Resume**.

Visitors can chat naturally about the owner's career, background, skills, projects, and achievements while the agent stays in character, always serves the latest CV from Reactive Resume without redeploying, pulls authoritative career facts on demand, and avoids fabricating information.

---

## Features

- **Live CV from Reactive Resume MCP** — Fetches the configured resume on the fly via Reactive Resume's Streamable HTTP MCP server (`list_resumes` + `read_resume`), converts its structured JSON to concise Markdown, caches it with a configurable TTL (`6 hours` / `21600s` default), and automatically strips `basics.email` and `basics.phone` so direct contact details are never volunteered unprompted.
- **Configurable CV selection** — Choose which Reactive Resume document to use via `REACTIVE_RESUME_CV` (accepts a resume **name**, **slug**, or **ID**; defaults to your primary or most recently updated resume if omitted).
- **Live career facts** — Queries Reactive Resume's `api_career_facts` MCP tool on demand to incorporate active career facts while ignoring excluded ones.
- **Native Google Gemini** — Connects directly to Google Gemini via Google ADK (`AGENT_MODEL`, defaulting to `gemini-2.5-flash`).
- **Lightweight FastAPI chat UI** — Serves a responsive, zero-dependency HTML/CSS/JS chat interface (`static/index.html`) using the `fastapi` and `uvicorn` already bundled by `google-adk`, keeping memory usage well within free-tier container limits (~110–130 MB RSS).
- **On-demand recruiter contact info** — Exposes an optional `get_contact_info` ADK tool backed by `CONTACT_EMAIL` and `CONTACT_PHONE` environment variables, keeping personal contact details out of Git and sharing them only when a visitor explicitly asks how to get in touch.
- **Per-visitor session isolation & cleanup** — Tracks each visitor with an isolated Google ADK session (`InMemorySessionService`), serializes concurrent turns per session, supports instant session resets, and deletes evicted LRU sessions (`100` max) to keep RAM bounded.
- **Multiple run modes** — Run as a production-ready **FastAPI** web app (`app.py`), or inspect and debug directly with the **Google ADK Dev UI** (`adk web`) and **ADK CLI** (`adk run`).
- **Cloud-ready deployment** — Ready for **Google Cloud Run** (`.gcloudignore` + GitHub Actions workflow).

---

## Architecture

```mermaid
flowchart LR
    Visitor["Website Visitor"] -->|HTTPS| UI["Single-Page Chat UI (static/index.html)"]
    UI -->|POST /api/chat| API["FastAPI Server (app.py)"]
    API -->|Per-visitor session| Runner["Google ADK Runner (InMemorySessionService)"]
    Runner --> Agent["root_agent (digital_twin/agent.py)"]

    Agent -->|Native ADK| Gemini["Google Gemini API"]
    Agent -->|Loaded at startup| Summary["summary.txt"]
    Agent -->|Dynamic TTL-cached MCP| CV["Reactive Resume CV (list_resumes + read_resume)"]
    Agent -->|On-demand tool| Contact["get_contact_info (CONTACT_EMAIL / CONTACT_PHONE)"]
    Agent -->|Streamable HTTP MCP| MCP["Reactive Resume MCP (api_career_facts)"]
```

### How it works

1. At startup, `digital_twin/agent.py` loads `.env` (without overriding existing platform environment variables) and reads `summary.txt`.
2. On incoming conversations, the agent's async ADK `InstructionProvider` calls `ReactiveResumeCVProvider` (`digital_twin/reactive_resume.py`), which fetches the CV configured in `REACTIVE_RESUME_CV` from Reactive Resume's MCP server (`list_resumes` → `read_resume`), strips layout metadata and direct `email`/`phone` fields, formats the structured resume into clean Markdown, and caches it for `REACTIVE_RESUME_CV_CACHE_TTL_SECONDS` (`21600s` / 6 hours by default).
3. The agent also attaches an ADK `McpToolset` restricted to `api_career_facts` so it can query live career facts (`{"all": true}`), treating `status: "active"` facts as authoritative and ignoring `status: "excluded"` entries.
4. When `CONTACT_EMAIL` or `CONTACT_PHONE` is configured, the agent attaches the `get_contact_info` tool so it can share direct contact details only when a recruiter or visitor explicitly asks.
5. `app.py` serves `static/index.html` and exposes lightweight JSON endpoints (`/api/config`, `/api/chat`, `/api/session/reset`, `/health`) backed by `DigitalTwinChatService` and ADK's `Runner`.

---

## Project Structure

```text
.
├── app.py                          # Cloud-ready FastAPI web application entrypoint
├── static/
│   └── index.html                  # Zero-dependency responsive chat frontend
├── digital_twin/
│   ├── __init__.py                 # Exports root_agent, create_digital_twin_agent, WELCOME_MESSAGE
│   ├── agent.py                    # Google ADK agent definition (Gemini) & tools
│   └── reactive_resume.py          # Live Reactive Resume MCP CV loader, formatter & TTL cache
├── summary.txt                     # Short personal introduction and bio
├── pyproject.toml                  # Runtime and development dependencies, Ruff
├── uv.lock                         # Locked dependency versions
├── Dockerfile                      # Cloud Run production image
├── .gcloudignore                   # Excludes secrets & dev files from Google Cloud builds
├── .github/workflows/deploy.yml    # GitHub Actions deployment workflow for Cloud Run
├── .env.example                    # Environment variable template
└── .gitignore
```

---

## Prerequisites

- [uv](https://docs.astral.sh/uv/getting-started/installation/) (CI uses 0.13.9). The project selects Python 3.12 automatically.
- A **Google Gemini API key** (`GOOGLE_API_KEY`, from [Google AI Studio](https://aistudio.google.com/apikey))
- A **Reactive Resume** account (hosted at `rxresu.me` or self-hosted) with a **read-only** API key for live CV and career facts

---

## Local Development

### 1. Clone the repository

```bash
git clone https://github.com/seriously24/digital-twin-sha1.git
cd digital-twin-sha1
```

### 2. Install locked dependencies

```bash
uv sync --locked
```

uv creates `.venv` and installs the development tools. Use `uv add PACKAGE`
for runtime dependencies and `uv add --dev PACKAGE` for development tools.
Commit `pyproject.toml` and `uv.lock` together. Use `uv lock --upgrade-package PACKAGE`
for targeted updates, then run the checks below.

### 3. Configure environment variables

Copy `.env.example` to `.env` and fill in your credentials:

- **macOS / Linux:** `cp .env.example .env`
- **Windows (PowerShell):** `Copy-Item .env.example .env`

Set `GOOGLE_API_KEY`, `REACTIVE_RESUME_API_KEY`, `REACTIVE_RESUME_MCP_URL`, and `REACTIVE_RESUME_CV` (name, slug, or ID of the CV you want to serve), plus optional `CONTACT_EMAIL` and `CONTACT_PHONE` (see [Configuration](#configuration)).

### 4. Run the application

Choose whichever interface fits your workflow:

| Mode | Command | Notes |
| --- | --- | --- |
| **FastAPI Web UI** | `uv run python app.py` | Starts on `http://127.0.0.1:7860` and opens your browser automatically |
| **Uvicorn (dev reload)** | `uv run uvicorn app:app --reload --port 7860` | Auto-reloads on code changes |
| **Google ADK Dev UI** | `uv run python -m google.adk.cli web` | Interactive ADK debugger with event/tool-call inspection |
| **Google ADK CLI** | `uv run python -m google.adk.cli run digital_twin` | Terminal chat session against `digital_twin.root_agent` |

---

## Configuration

All settings are read from environment variables (or `.env` locally; existing shell/host variables take precedence).

### Google Gemini

| Variable | Default | Description |
| --- | --- | --- |
| `GOOGLE_API_KEY` | *(required)* | API key for Google Gemini (used natively by Google ADK). |
| `AGENT_MODEL` | `gemini-2.5-flash` | Gemini model ID (e.g. `gemini-3.5-flash-lite`, `gemini-3.8-flash`, `gemini-2.5-flash`). |

### Reactive Resume MCP

| Variable | Default | Description |
| --- | --- | --- |
| `REACTIVE_RESUME_MCP_URL` | *(unset)* | Streamable HTTP MCP endpoint (e.g. `https://rxresu.me/mcp` or your self-hosted instance URL). |
| `REACTIVE_RESUME_API_KEY` | *(unset)* | Read-only API key sent via the `x-api-key` header. Create one in Reactive Resume under **Settings → Developer → API Keys**. |
| `REACTIVE_RESUME_BEARER_TOKEN` | *(unset)* | Alternative auth token sent as `Authorization: Bearer <token>` if `REACTIVE_RESUME_API_KEY` is not set. |
| `REACTIVE_RESUME_CV` | *(unset — primary/latest)* | Name, slug, or ID of the Reactive Resume document to load live as the CV source. If omitted, uses the primary resume or the most recently updated resume. |
| `REACTIVE_RESUME_CV_CACHE_TTL_SECONDS` | `21600` (6h) | How long (in seconds) to cache the fetched CV in memory before refreshing from Reactive Resume MCP. Set to `0` to fetch fresh on every request. |

> If `REACTIVE_RESUME_MCP_URL` or auth credentials are unset, the agent logs a warning and starts using `summary.txt` alone.

### Direct Contact Information *(Optional)*

| Variable | Default | Description |
| --- | --- | --- |
| `CONTACT_EMAIL` | *(unset)* | Direct email address returned by `get_contact_info` when a recruiter or visitor asks how to get in touch. |
| `CONTACT_PHONE` | *(unset)* | Direct phone number returned by `get_contact_info` when a recruiter or visitor asks how to get in touch. |

> Even if your configured Reactive Resume CV contains an email address or phone number, `format_resume_markdown()` strips `basics.email` and `basics.phone` automatically so direct contact info is only shared via `get_contact_info` when explicitly requested.

### Web Server & Runtime (`app.py`)

| Variable | Default | Description |
| --- | --- | --- |
| `PORT` | `7860` | HTTP port (injected automatically by Cloud Run). |
| `HOST` | `0.0.0.0` | Network interface to bind. |
| `OPEN_BROWSER` | `true` | Automatically opens the browser on local launch. Always disabled on Cloud Run. |

---

## Customizing for Your Own Profile

To adapt this project into your own digital twin:

1. **Personal summary** — Replace the contents of `summary.txt` with your own short biography.
2. **Live CV & career facts** — Set `REACTIVE_RESUME_MCP_URL`, `REACTIVE_RESUME_API_KEY`, and `REACTIVE_RESUME_CV` (your resume's name, slug, or ID) in `.env` and in your cloud environment variables.
3. **Branding & greeting** — Update:
   - `WELCOME_MESSAGE` in `digital_twin/agent.py`
   - `APP_TITLE` and `APP_DESCRIPTION` in `app.py`
   - Avatar initials and suggested prompt chips in `static/index.html`
4. **Direct contact details** — Set `CONTACT_EMAIL` and `CONTACT_PHONE` in `.env` (and in Cloud Run environment variables) so the agent can share them on request.

---

## Deployment on Google Cloud Run

- Cloud Run builds the Dockerfile with Python 3.12 and `uv sync --locked --no-dev`. Ruff stays out of production.
- `.gcloudignore` excludes `.env`, secrets, `.git`, local caches, and non-runtime files from source uploads.
- `.github/workflows/deploy.yml` deploys automatically on push to `main` via `gcloud run deploy --source=.`.
- Configure runtime environment variables (`GOOGLE_API_KEY`, `AGENT_MODEL`, `REACTIVE_RESUME_API_KEY`, `REACTIVE_RESUME_MCP_URL`, `REACTIVE_RESUME_CV`, and optionally `CONTACT_EMAIL` / `CONTACT_PHONE`) on your Cloud Run service (or via Secret Manager).

---

## Security & Operational Notes

- **Keep secrets out of Git and Cloud builds** — `.env`, `.env.*`, and credential files are excluded in both `.gitignore` and `.gcloudignore`.
- **Least-privilege MCP access** — Always provision a **read-only** Reactive Resume API key. The agent's MCP toolset exposes only `api_career_facts` to the LLM, while CV loading runs server-side via `list_resumes` + `read_resume` with `basics.email` and `basics.phone` stripped.
- **In-memory sessions** — Conversation history is stored in process memory (`InMemorySessionService`, capped at 100 active sessions with LRU eviction) and resets on container restart or scale-to-zero.

## Optional Telegram alerts for new chats

The web chat introduces Grégoire’s AI digital twin and asks visitors to select
a role before each new chat. Every `POST /api/chat` request requires a
`visitor_role` of `Recruiter`, `Friend`, `Colleague`, `Just browsing` or `Other`.
This is a self-description. The role is kept in page memory and excluded from
the model input. New chat clears the selection.

The first successful chat request in each in-memory session schedules one
background alert with the selected role and a short conversation reference.
No message content or contact details are sent. Opening the page or pressing New chat alone sends
nothing. Reloads, resets, eviction, restarts or different server instances can
start another session for the same person. Delivery is best effort without retries.

1. Create a bot with [BotFather](https://t.me/BotFather) using `/newbot`.
   Open a private conversation with the bot and press Start.
2. Store the token as `TELEGRAM_BOT_TOKEN`. Use the Bot API
   [getUpdates](https://core.telegram.org/bots/api#getupdates) method from a
   trusted local client and use your own Start message's `message.chat.id`
   as `TELEGRAM_CHAT_ID`. Keep the token out of browser history and logs.
3. Set both values as runtime secrets. On Cloud Run, create two Secret Manager
   secrets, grant the runtime service account Secret Manager Secret Accessor
   on each, then use Edit and deploy new revision → Variables & Secrets to
   reference each secret as the corresponding environment variable.
   For local testing use the ignored
   `.env` file. Leaving either value unset disables alerts.
4. Deploy and send a message. Verify one alert, then send a follow-up and
   verify silence. Select New chat and send a message to trigger another alert.

## Lint and regression tests

Run the same checks as CI from the repository root.

```bash
uv sync --locked
uv run --locked ruff check .
uv run --locked python -m unittest discover -s tests -v
```

No API keys or running server are needed. The tests exercise FastAPI in process,
replace ADK runner events and MCP fetches with synthetic data, and simulate cache
expiry without sleeping. They cover API behavior and CV handling. Browser
interactions, live provider compatibility and model answer quality need separate checks.

Add cases in `tests/test_*.py` for new behavior and bug fixes. Verify that the
test catches the original bug, then run the entire suite after the fix.

Ruff checks Python syntax, imports, undefined names, unused variables and common
bugs across the application and tests. GitHub Actions runs **Ruff and regression tests**
on pull requests and merge queues. The Cloud Run workflow requires the same job
to pass before deploying, including manual deployments. Require this check in
the GitHub rules for `main` to prevent merges when checks fail.

For one-time setup, open **Settings → Rules → Rulesets → New ruleset → Import a ruleset**
and import [main.json](.github/rulesets/main.json). Review and save the active rule.
It requires the GitHub Actions check on an up-to-date branch before merging into
`main`. Committing the JSON alone does not activate it.
