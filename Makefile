.PHONY: test lint typecheck format check check-docs all test-cov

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

check-docs:
	python -m pytest tests/test_docs.py -v

check: lint typecheck test check-docs

all: format check
