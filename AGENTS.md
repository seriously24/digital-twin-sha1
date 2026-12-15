# Regression testing

For feature changes, add tests for the new behavior and preserve existing contracts.
For bug fixes, reproduce the failure in a test before fixing it when feasible.
Keep the default suite offline with synthetic data and fake external services.

Before finishing a code change, run the full suite from the repository root with
`.venv/bin/python -m unittest discover -s tests -v` or the equivalent activated
Python 3.12+ environment with requirements.txt installed. Report the results
and explain any failures or skipped checks. Avoid weakening existing assertions
unless the requested behavior has changed.
