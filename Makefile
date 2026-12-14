BIN ?= .venv/bin
PYTHON = $(BIN)/python
TEST = $(PYTHON) -m pytest -q

.PHONY: setup lint typecheck test-unit test-contract verify
setup:
	uv sync --frozen
lint:
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .
typecheck:
	$(BIN)/mypy
test-unit:
	$(TEST) tests/unit
test-contract:
	$(TEST) tests/contract
verify: lint typecheck test-unit test-contract

.PHONY: test-integration test-failure-injection
test-integration:
	$(TEST) tests/integration
test-failure-injection:
	$(TEST) tests/integration/test_failure.py tests/integration/test_archive_failure.py

.PHONY: test-codex-discovery
test-codex-discovery:
	$(PYTHON) scripts/check_codex_discovery.py

.PHONY: test-atlasrag-integration
test-atlasrag-integration:
	$(TEST) tests/integration/atlas_case.py

.PHONY: test-archive-roundtrip
test-archive-roundtrip:
	$(TEST) tests/integration/test_archive.py tests/integration/test_archive_failure.py

.PHONY: eval-skills
eval-skills:
	$(TEST) -s tests/integration/test_skills.py

.PHONY: eval-memory eval-memory-recorded
eval-memory:
	$(PYTHON) -u -m evaluation.pilot.run $(PILOT_ARGS)
eval-memory-recorded:
	$(PYTHON) -m evaluation.pilot.run --recorded

.PHONY: test-portability
test-portability:
	node --version
	$(TEST) tests/integration/node_case.py
