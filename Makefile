# Common tasks. Run `make help` for the list.
PY := backend/.venv/bin/python
CONFIG ?= config/simulator.config.yaml

.PHONY: help setup setup-backend setup-ui dev serve ui-dev build-ui test test-backend test-postgres test-ui lint e2e generate check

help:
	@grep -E '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  %-16s %s\n", $$1, $$2}'

setup: setup-backend setup-ui ## install backend and UI dependencies

setup-backend: ## create backend/.venv and install the simulator
	cd backend && python3 -m venv .venv && .venv/bin/pip install -q -e ".[dev]"

setup-ui: ## install UI dependencies
	cd ui && npm install

serve: ## run the simulator (API + built UI) on http://127.0.0.1:8099
	$(PY) -m velocity_sim --config $(CONFIG) serve

ui-dev: ## run the UI dev server with hot reload (proxies to the simulator)
	cd ui && npm run dev

build-ui: ## build the UI into ui/dist (served by `make serve`)
	cd ui && npm run build

test: test-backend test-ui ## run all unit/integration tests

test-backend:
	cd backend && .venv/bin/pytest -q

test-postgres: ## run the store and API tests against PostgreSQL (needs VSIM_TEST_POSTGRES_URL, see docs/shared-database.md)
	cd backend && .venv/bin/pip install -q -e ".[postgres]" && .venv/bin/pytest -q tests/test_store.py tests/test_api.py

test-ui:
	cd ui && npm test --silent

lint: ## ruff + eslint/tsc
	cd backend && .venv/bin/ruff check src tests
	cd ui && npm run lint --silent

e2e: ## browser tests (needs a built UI and Chrome)
	cd e2e && npm test

generate: ## regenerate config schema, config reference and simulator OpenAPI
	$(PY) -m velocity_sim config-schema
	$(PY) -m velocity_sim config-docs
	$(PY) -m velocity_sim openapi

check: lint test ## everything CI would run
