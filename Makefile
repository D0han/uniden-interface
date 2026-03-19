.PHONY: test lint typecheck format check all test-cov

test:
	python -m pytest tests/ -v

test-cov:
	python -m pytest tests/ -v --cov=uniden_scanner --cov-report=term-missing

lint:
	python -m ruff check src/ tests/

typecheck:
	python -m mypy --strict src/uniden_scanner/

format:
	python -m ruff format src/ tests/
	python -m ruff check --fix src/ tests/

check: lint typecheck test

all: format check
