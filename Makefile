.PHONY: check test build e2e eval deploy

check: test build

test:
	cd backend && python -m pytest -q

build:
	cd frontend && npm run build

e2e:
	cd frontend && npm run e2e

eval:
	cd backend && python ../eval/run_eval.py

deploy:
	@echo "Use docs/RUNBOOK.md deploy commands; no rsync is assumed."
