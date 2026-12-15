# Regression testing

For feature changes, add tests for the new behavior and preserve existing contracts.
For bug fixes, reproduce the failure in a test before fixing it when feasible.
Keep the default suite offline with synthetic data and fake external services.

Manage dependencies with uv and commit pyproject.toml and uv.lock together.
Before finishing a code change, run these checks from the repository root.

```sh
uv sync --locked
uv run --locked ruff check .
uv run --locked python -m unittest discover -s tests -v
```

Report results and explain failures or skipped checks. Preserve existing assertions
unless the requested behavior has changed.
