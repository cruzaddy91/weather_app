# Portable Makefile. Bash (not zsh) so it runs on Linux CI and macOS alike.
SHELL := /bin/bash

.PHONY: help venv legacy legacy-check api-dev test-py lint-py fixtures model-install model-data model-select test-model lint-model mock pipeline-install pipeline-run pipeline-score test-pipeline lint-pipeline bench before-after image image-smoke lint-deploy hooks web-install dev dev-live lint-web typecheck test-web build e2e verify clean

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
	@echo "make model-data    -- download ten years of hourly observations for 12 stations (IEM, cached)"
	@echo "make model-select  -- fit and score every baseline and candidate, write model/reports"
	@echo "make test-model    -- model tests (no lookahead, time split, baselines), offline"
	@echo "make mock          -- re-export web/src/lib/mock.json from the recorded API responses"
	@echo "make pipeline-run   -- one ETL run: 12 stations, parallel, rate limited, into pipeline/lake"
	@echo "make pipeline-score -- NWS vs our model, paired MAE by lead and station, from the lake"
	@echo "make test-pipeline  -- pipeline tests offline: scheduler, idempotence, failure isolation"
	@echo "make bench          -- before and after timings into docs/BENCHMARKS.md (about 3 minutes)"
	@echo "make before-after   -- measure the 2025 build against the rebuild, live (about 2 minutes)"
	@echo "make image        -- the Lambda container image (arm64), one image for the API and the pipeline"
	@echo "make image-smoke  -- run the image under the Lambda emulator; live calls to weather.gov"
	@echo "make lint-deploy    -- cfn-lint both CloudFormation templates plus the cost gate; deploy steps are in docs/DEPLOY.md"
	@echo "make hooks          -- install the commit hook that runs the cost gate"
	@echo "make web-install   -- install the front end's locked dependencies (npm ci)"
	@echo "make dev           -- front end at http://localhost:3000 on mock data"
	@echo "make dev-live      -- API on :8000 plus the front end on :3000, real weather"
	@echo "make lint-web      -- ESLint on the front end"
	@echo "make typecheck     -- TypeScript, including the mock.json contract"
	@echo "make test-web      -- front end unit tests (Vitest)"
	@echo "make build         -- production static export to web/out"
	@echo "make e2e           -- mock build in Chromium and WebKit, phone and desktop, dark and light"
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
	cd api && PYTHONPATH=../model ../$(VENV)/bin/uvicorn weather_api.main:app --reload --port 8000

test-py: $(VPY)
	cd api && PYTHONDONTWRITEBYTECODE=1 ../$(VPY) -m pytest -q -W ignore::DeprecationWarning

lint-py: $(VPY)
	cd api && ../$(VENV)/bin/ruff check . && ../$(VENV)/bin/ruff format --check .

fixtures:
	$(PYTHON) tools/record_fixtures.py

model-install: $(VPY)
	$(VPY) -m pip install -q -r legacy/requirements.txt -r model/requirements.txt

model-data: model-install
	cd model && ../$(VPY) -m weather_model.data

model-select: model-data
	cd model && ../$(VPY) -m weather_model.select

test-model: model-install
	cd model && PYTHONDONTWRITEBYTECODE=1 ../$(VPY) -m pytest -q -p no:cacheprovider

lint-model: $(VPY)
	cd model && ../$(VENV)/bin/ruff check . && ../$(VENV)/bin/ruff format --check .

pipeline-install: model-install
	$(VPY) -m pip install -q -r pipeline/requirements-dev.txt

pipeline-run: pipeline-install
	cd pipeline && PYTHONPATH=.:../api:../model ../$(VPY) -m weather_pipeline run

pipeline-score: pipeline-install
	cd pipeline && PYTHONPATH=.:../api:../model ../$(VPY) -m weather_pipeline score

test-pipeline: pipeline-install
	cd pipeline && PYTHONDONTWRITEBYTECODE=1 ../$(VPY) -m pytest -q -p no:cacheprovider

lint-pipeline: $(VPY)
	cd pipeline && ../$(VENV)/bin/ruff check . && ../$(VENV)/bin/ruff format --check .

bench: pipeline-install
	$(VPY) tools/bench.py

image:
	docker build --platform linux/arm64 -f deploy/Dockerfile -t weather-app:local .

before-after: model-install
	$(VPY) tools/before_after.py

image-smoke: image
	$(VPY) tools/image_smoke.py

lint-deploy: $(VPY)
	$(VPY) -m pip install -q -r deploy/requirements-dev.txt
	$(VENV)/bin/cfn-lint deploy/aws/registry.yaml deploy/aws/app.yaml
	$(VPY) tools/test_cost_gate.py
	$(VPY) tools/cost_gate.py
	bash -n deploy/aws/deploy.sh

# Point this clone's commit hook at the tracked one. Run once per clone.
hooks:
	ln -sf ../../.guardrails/pre-commit .git/hooks/pre-commit
	@echo "ok hooks: .git/hooks/pre-commit -> .guardrails/pre-commit"

mock: $(VPY)
	$(VPY) tools/export_mock.py

web/node_modules:
	cd web && npm ci --no-audit --no-fund

web-install: web/node_modules

dev: web/node_modules
	cd web && npm run dev

# Both servers in one terminal; Ctrl-C stops both.
dev-live: $(VPY) web/node_modules
	trap 'kill 0' EXIT; (cd api && PYTHONPATH=../model ../$(VENV)/bin/uvicorn weather_api.main:app --port 8000) & (cd web && npm run dev:api)

lint-web: web/node_modules
	cd web && npm run lint

typecheck: web/node_modules
	cd web && npm run typecheck

test-web: web/node_modules
	cd web && npm test

build: web/node_modules
	cd web && npm run build

e2e: web/node_modules
	cd web && npm run build:mock && npm run e2e

verify: $(VPY) lint-py test-py lint-model test-model lint-pipeline test-pipeline lint-deploy lint-web typecheck test-web e2e
	PYTHONDONTWRITEBYTECODE=1 $(VPY) -m py_compile legacy/weather_app.py legacy/weather_scraper.py
	@echo "ok verify"

clean:
	rm -rf .pytest_cache web/out web/.next web/e2e/shots deploy/aws/.build
	find . -name __pycache__ -not -path './$(VENV)/*' -prune -exec rm -rf {} +
