.PHONY: install dev test lint typecheck run clean

install:
	cd backend && python -m pip install -r requirements.txt

dev:
	@echo "Starting the FastAPI dev server on http://localhost:8001"
	cd backend && python -m uvicorn main:app --reload --port 8001

test:
	python -m pytest -q

lint:
	ruff check backend tests

typecheck:
	mypy backend

run: dev

clean:
	rm -rf backend/__pycache__ tests/__pycache__ .pytest_cache backend/.pytest_cache
	rm -f server.log server.err.log