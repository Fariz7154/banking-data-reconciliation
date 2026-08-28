VENV := .venv
PY   := $(VENV)/bin/python
export PYTHONPATH := src

.PHONY: setup seed demo run test profile clean

setup:
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install -q --upgrade pip
	$(VENV)/bin/pip install -q -r requirements.txt
	@echo "ready -- run 'make demo'"

seed:
	$(PY) -m recon.seed --rows 20000

run:
	$(PY) -m recon.cli run recon/gl_vs_subledger.yml \
		--report reports/gl_vs_subledger.md \
		--html reports/exceptions.html \
		--json reports/summary.json

demo: seed run

profile:
	$(PY) -m recon.cli profile subledger_postings

test:
	$(VENV)/bin/pytest tests -q

clean:
	rm -rf data/*.duckdb reports .pytest_cache
	find . -name __pycache__ -type d -exec rm -rf {} +
