# Uses a local virtualenv so nothing is installed system-wide.
VENV ?= .venv
PY := $(VENV)/bin/python
PORT ?= 8000

.PHONY: install test lint format typecheck eval run docker-build clean

$(PY):
	python3 -m venv $(VENV)
	$(PY) -m pip install --upgrade pip

install: $(PY)
	$(PY) -m pip install -e ".[dev]"

test:
	$(PY) -m pytest --cov

lint:
	$(PY) -m ruff check .
	$(PY) -m ruff format --check .
	$(PY) -m mypy

format:
	$(PY) -m ruff format .
	$(PY) -m ruff check --fix .

eval:
	$(PY) -m evals.run

run:
	PORT=$(PORT) $(PY) -m app

docker-build:
	docker build -t production-ai-backend:local .

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache .coverage htmlcov
