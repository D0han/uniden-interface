.PHONY: test lint typecheck format check check-docs all test-cov test-hw hooks-install hooks-run

test:
	python -m pytest tests/ -v -m "not hardware"

test-cov:
	python -m pytest tests/ -v --cov=uniden_scanner --cov-report=term-missing

lint:
	python -m ruff check src/ tests/

typecheck:
	python -m mypy --strict src/uniden_scanner/

format:
	python -m ruff format src/ tests/
	python -m ruff check --fix src/ tests/

check-docs:
	python -m pytest tests/test_docs.py -v

check: lint typecheck test check-docs

test-hw:
	SCANNER_URL=$(SCANNER_URL) python -m pytest tests/test_hardware.py -v -m hardware -s --tb=long

all: format check

hooks-install:
	pre-commit install

hooks-run:
	pre-commit run --all-files
