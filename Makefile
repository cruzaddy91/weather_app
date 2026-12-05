# Portable Makefile. Bash (not zsh) so it runs on Linux CI and macOS alike.
SHELL := /bin/bash

.PHONY: help venv legacy legacy-check api-dev test-py lint-py fixtures verify clean

# The repo's pinned Python (.python-version), never whichever virtual environment the shell has
# active. Falls back to python3.12, then python3, on machines without pyenv, such as Linux CI.
PYTHON ?= $(shell pyenv which python3 2>/dev/null || command -v python3.12 || command -v python3)
VENV   := .venv
VPY    := $(VENV)/bin/python

help:
	@echo "make venv          -- create .venv from the pinned Python and install the legacy and API requirements"
	@echo "make legacy        -- run the 2025 course build (Streamlit) at http://localhost:8501"
	@echo "make legacy-check  -- run the course build headless and fail on any error box or exception"
	@echo "make api-dev       -- FastAPI with reload at http://localhost:8000 (docs at /docs)"
	@echo "make test-py       -- API tests, offline against recorded upstream responses"
	@echo "make lint-py       -- ruff lint and format check on the API"
	@echo "make fixtures      -- re-record the upstream responses the tests replay (needs network)"
	@echo "make verify        -- every check that exists so far, the gate before any commit"
	@echo "make clean         -- remove caches and build output"

$(VPY):
	$(PYTHON) -m venv $(VENV)
	$(VPY) -m pip install -q --upgrade pip
	$(VPY) -m pip install -q -r legacy/requirements.txt -r api/requirements-dev.txt

venv: $(VPY)

legacy: $(VPY)
	cd legacy && ../$(VENV)/bin/streamlit run weather_app.py

# Runs the real app script with Streamlit's test harness. Needs network (it calls weather.gov),
# so it is a local check, not a CI one.
legacy-check: $(VPY)
	cd legacy && PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 ../$(VPY) -c "from streamlit.testing.v1 import AppTest; \
	at = AppTest.from_file('weather_app.py', default_timeout=90); at.run(); \
	bad = len(at.error) + len(at.exception); print('legacy-check errors:', bad); raise SystemExit(1 if bad else 0)"

api-dev: $(VPY)
	cd api && ../$(VENV)/bin/uvicorn weather_api.main:app --reload --port 8000

test-py: $(VPY)
	cd api && PYTHONDONTWRITEBYTECODE=1 ../$(VPY) -m pytest -q -W ignore::DeprecationWarning

lint-py: $(VPY)
	cd api && ../$(VENV)/bin/ruff check . && ../$(VENV)/bin/ruff format --check .

fixtures:
	$(PYTHON) tools/record_fixtures.py

# Grows with each sprint: S3 adds the front end gates.
verify: $(VPY) lint-py test-py
	PYTHONDONTWRITEBYTECODE=1 $(VPY) -m py_compile legacy/weather_app.py legacy/weather_scraper.py
	@echo "ok verify"

clean:
	rm -rf .pytest_cache coverage out .next deploy/aws/.build
	find . -name __pycache__ -not -path './$(VENV)/*' -prune -exec rm -rf {} +
