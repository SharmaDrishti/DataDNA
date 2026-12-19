.PHONY: up down dev-api dev-web test verify
up:
	python3 scripts/configure.py
	docker compose --profile observability up --build -d

down:
	docker compose --profile observability down

dev-api:
	python -m uvicorn datadna.api:app --host 127.0.0.1 --reload

dev-web:
	npm --prefix frontend run dev

test:
	python -m pytest -q

verify:
	python -m ruff check .
	python -m pytest -q
	npm --prefix frontend run build
