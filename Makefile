PYTHON ?= python3
NPM ?= npm
NODE ?= node
UV ?= uv
BACKEND_AI_VENV ?= backend-ai/venv
BACKEND_AI_PYTHON ?= $(BACKEND_AI_VENV)/bin/python
BACKEND_AI_PIP ?= $(BACKEND_AI_VENV)/bin/pip
BACKEND_AI_PYTHONPATH ?=
BACKEND_AI_TEST_ENV = $(if $(BACKEND_AI_PYTHONPATH),PYTHONPATH=$(BACKEND_AI_PYTHONPATH),)
BACKEND_AI_TEST_PYTHONPATH_SUFFIX = $(if $(BACKEND_AI_PYTHONPATH),:$(BACKEND_AI_PYTHONPATH),)

.PHONY: setup prepare-verify test test-bdd test-ai test-api-client test-mcp test-n8n test-n8n-runtime typecheck-node lint lint-ai format format-web format-check format-check-web build audit-mcp audit-production verify dev-web dev-api dev-ai dev-mobile

setup:
	NPM="$(NPM)" PYTHON="$(PYTHON)" BACKEND_AI_VENV="$(BACKEND_AI_VENV)" BACKEND_AI_PIP="$(BACKEND_AI_PIP)" $(NODE) scripts/prepare-worktree-dependencies.mjs --force

prepare-verify:
	NPM="$(NPM)" PYTHON="$(PYTHON)" BACKEND_AI_VENV="$(BACKEND_AI_VENV)" BACKEND_AI_PIP="$(BACKEND_AI_PIP)" $(NODE) scripts/prepare-worktree-dependencies.mjs

test:
	cd backend-node && $(NPM) test
	$(MAKE) test-bdd
	cd web && $(NPM) test
	$(BACKEND_AI_TEST_ENV) COVERAGE_RCFILE=backend-ai/.coveragerc $(BACKEND_AI_PYTHON) -m pytest backend-ai/tests
	cd mobile/eisenhower-matrix && $(NPM) test

test-bdd:
	cd backend-node && $(NPM) run test:bdd

test-ai:
	$(BACKEND_AI_TEST_ENV) COVERAGE_RCFILE=backend-ai/.coveragerc $(BACKEND_AI_PYTHON) -m pytest backend-ai/tests

test-api-client:
	$(NPM) --prefix packages/api-client run check

test-mcp:
	UV_LINK_MODE=copy $(UV) run --project mcp/eisenhower_adapter --locked python -W error -m unittest discover -s mcp/eisenhower_adapter/tests -v

test-n8n:
	$(PYTHON) -m unittest discover -s n8n/tests -p 'test_*.py' -v
	node --test n8n/tests/*.test.mjs

test-n8n-runtime:
	n8n/scripts/rehearse-runtime.sh

typecheck-node:
	cd backend-node && $(NPM) exec -- tsc --noEmit -p tsconfig.json

lint:
	$(MAKE) lint-ai
	$(MAKE) format-check-web

lint-ai:
	$(BACKEND_AI_TEST_ENV) $(BACKEND_AI_PYTHON) -m pylint --rcfile=backend-ai/.pylintrc --fail-under=10.0 backend-ai/app
	PYTHONPATH=backend-ai$(BACKEND_AI_TEST_PYTHONPATH_SUFFIX) $(BACKEND_AI_PYTHON) -m pylint --rcfile=backend-ai/.pylintrc --disable=use-dict-literal,unused-argument,wrong-import-order --fail-under=10.0 backend-ai/tests

format:
	$(MAKE) format-web

format-web:
	cd web && npx prettier --write "src/**/*.{ts,tsx,js,jsx,css}" "*.{js,ts,json}"

format-check:
	$(MAKE) format-check-web

format-check-web:
	cd web && npx prettier --check "src/**/*.{ts,tsx,js,jsx,css}" "*.{js,ts,json}"

build:
	cd backend-node && $(NPM) run build
	cd web && $(NPM) run build

audit-mcp:
	@set -eu; requirements=$$(mktemp); trap 'rm -f "$$requirements"' EXIT; \
	  $(UV) export --project mcp/eisenhower_adapter --locked --no-dev --no-emit-project --format requirements.txt --output-file "$$requirements" >/dev/null; \
	  $(BACKEND_AI_PYTHON) -m pip_audit --requirement "$$requirements" --require-hashes --disable-pip --progress-spinner off

audit-production: audit-mcp
	cd backend-node && $(NPM) audit --omit=dev --audit-level=high
	cd web && $(NPM) audit --omit=dev --audit-level=high
	cd mobile/eisenhower-matrix && $(NPM) run audit:production
	$(BACKEND_AI_PYTHON) backend-ai/scripts/production_dependency_audit.py

verify: prepare-verify
	$(MAKE) audit-production
	$(MAKE) test-api-client
	$(MAKE) test-mcp
	$(MAKE) test-n8n
	cd backend-node && $(NPM) run build && $(NPM) run test:coverage
	$(MAKE) test-bdd
	cd web && $(NPM) run format:check && $(NPM) run build && $(NPM) run test:coverage && $(NPM) run test:integration
	$(BACKEND_AI_TEST_ENV) COVERAGE_RCFILE=backend-ai/.coveragerc $(BACKEND_AI_PYTHON) -m pytest backend-ai/tests
	cd mobile/eisenhower-matrix && $(NPM) run test:coverage
	$(MAKE) typecheck-node
	$(MAKE) lint-ai

dev-web:
	cd web && $(NPM) run dev

dev-api:
	cd backend-node && $(NPM) run dev

dev-ai:
	cd backend-ai && .venv/bin/python -m uvicorn main:app --reload

dev-mobile:
	cd mobile/eisenhower-matrix && $(NPM) run start
