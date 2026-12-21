FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-cache --no-python-downloads
COPY app.py profile.toml ./
COPY digital_twin/ digital_twin/
COPY static/ static/
ENV OPEN_BROWSER=false PYTHONUNBUFFERED=1
CMD ["/app/.venv/bin/python", "app.py"]
