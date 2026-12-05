# Portable Makefile. Bash (not zsh) so it runs on Linux CI and macOS alike.
SHELL := /bin/bash

.PHONY: help venv legacy legacy-check verify clean

# The repo's pinned Python (.python-version), never whichever virtual environment the shell has
# active. Falls back to python3.12, then python3, on machines without pyenv, such as Linux CI.
PYTHON ?= $(shell pyenv which python3 2>/dev/null || command -v python3.12 || command -v python3)
VENV   := .venv
VPY    := $(VENV)/bin/python

help:
	@echo "make venv          -- create .venv from the pinned Python and install legacy/requirements.txt"
	@echo "make legacy        -- run the 2025 course build (Streamlit) at http://localhost:8501"
	@echo "make legacy-check  -- run the course build headless and fail on any error box or exception"
	@echo "make verify        -- every check that exists so far, the gate before any commit"
	@echo "make clean         -- remove caches and build output"

$(VPY):
	$(PYTHON) -m venv $(VENV)
	$(VPY) -m pip install -q --upgrade pip
	$(VPY) -m pip install -q -r legacy/requirements.txt

venv: $(VPY)

legacy: $(VPY)
	cd legacy && ../$(VENV)/bin/streamlit run weather_app.py

# Runs the real app script with Streamlit's test harness. Needs network (it calls weather.gov),
# so it is a local check, not a CI one.
legacy-check: $(VPY)
	cd legacy && PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 ../$(VPY) -c "from streamlit.testing.v1 import AppTest; \
	at = AppTest.from_file('weather_app.py', default_timeout=90); at.run(); \
	bad = len(at.error) + len(at.exception); print('legacy-check errors:', bad); raise SystemExit(1 if bad else 0)"

# Grows with each sprint: S2 adds the API tests, S3 the front end gates.
verify: $(VPY)
	PYTHONDONTWRITEBYTECODE=1 $(VPY) -m py_compile legacy/weather_app.py legacy/weather_scraper.py
	@echo "ok verify"

clean:
	rm -rf .pytest_cache coverage out .next deploy/aws/.build
	find . -name __pycache__ -not -path './$(VENV)/*' -prune -exec rm -rf {} +
