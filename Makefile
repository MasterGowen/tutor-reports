.PHONY: install lint format test run-cli run-scheduler export-reqs clean

install:
	poetry install --all-extras

lint:
	poetry run black tutor_reports tests
	poetry run flake8 tutor_reports tests

format:
	poetry run black tutor_reports tests

test:
	poetry run pytest --maxfail=1 --disable-warnings

run-cli:
	poetry run tutor-reports --help

run-scheduler:
	poetry run tutor-reports scheduler --help

export-reqs:
	poetry export -f requirements.txt --output requirements.txt

clean:
	rm -rf .pytest_cache .mypy_cache dist build
	find tutor_reports -name "__pycache__" -type d -exec rm -rf {} +
	find tests -name "__pycache__" -type d -exec rm -rf {} +poetry run tutor-reports --help