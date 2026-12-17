.DEFAULT_GOAL := help
PY := backend/.venv/bin/python
API := cd backend && env PYTHONPATH=. .venv/bin/uvicorn app.main:app --port 8000
WEB := cd frontend && npm run dev

help:
	@echo "make install   install backend + frontend dependencies"
	@echo "make dev       run API (:8000) and web (:5173) together"
	@echo "make api       run the API only (serves frontend/dist if built)"
	@echo "make web       run the Vite dev server only"
	@echo "make build     type-check and build the frontend into frontend/dist"
	@echo "make test      run backend unit tests"

install:
	cd backend && uv sync
	cd frontend && npm install

api:
	$(API)

web:
	$(WEB)

dev:
	@./scripts/dev.sh

build:
	cd frontend && npm run build

test:
	cd backend && env PYTHONPATH=. .venv/bin/python -m pytest tests -q
