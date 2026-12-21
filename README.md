# Digital Twin

Visitors can ask an AI version of you about your work, skills, and projects. The chatbot uses your bio and can pull your CV and career facts from [Reactive Resume](https://rxresu.me/) without a redeploy.

## How it works

```mermaid
flowchart LR
    Chat[Web chat] <--> API[FastAPI]
    API <--> Agent[Google ADK agent]
    Agent <--> Gemini
    Bio[profile.toml] --> Agent
    Bio --> API
    Resume[Reactive Resume] -->|MCP| Agent
```

FastAPI keeps each visitor’s conversation in memory. The agent caches the CV for six hours by default and looks up career facts as needed.

## Run locally

Start with Python 3.12+ and a [Gemini API key](https://aistudio.google.com/apikey). Install [uv](https://docs.astral.sh/uv/) if you don’t already have it.

```sh
python -m pip install uv
git clone https://github.com/seriously24/digital-twin-sha1.git
cd digital-twin-sha1
uv sync --locked
cp .env.example .env
```

Set `GOOGLE_API_KEY` in `.env`. Keep this file private.

- For a live CV, set `REACTIVE_RESUME_API_KEY` to a read-only key and `REACTIVE_RESUME_CV` to your résumé’s name, slug, or ID. Leave the API key blank to use only your bio.
- Set `CONTACT_EMAIL` or `CONTACT_PHONE` to share contact details on request. Set both Telegram variables to receive the visitor’s selected role when a chat starts.

```sh
uv run --locked python app.py
```

Open [localhost:7860](http://localhost:7860), choose a visitor role, and try asking “Which project best shows your skills?”

## Make it yours

Edit [`profile.toml`](profile.toml) and restart the app. Only `name` and `summary` are required. The name sets the default title, initials and greeting. The summary gives the agent your bio, so include only information you’re happy to share.

Customize the text and suggested questions below the bio, or delete those settings to use the defaults. Use `{name}` to insert your name. The Telegram notice appears only when both Telegram settings are present. For Docker, rebuild the image after editing the profile.
