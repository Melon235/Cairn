BIN ?= .venv/bin
PYTHON = $(BIN)/python
# Ordinary tests must not inherit real model endpoints or deployment policies.
BASE_ENV = env -u CAIRN_CONFIG -u CAIRN_WIKI -u CAIRN_RELATIONS \
	-u CAIRN_ALLOW_ARCHIVE_REQUEST -u CAIRN_ARCHIVE_CLOSURES \
	-u CAIRN_ARCHIVE_DAYS -u CAIRN_ARCHIVE_TIMEZONE
TEST = $(BASE_ENV) -u CAIRN_ATLAS_DSN -u CAIRN_ATLAS_ROOT -u CAIRN_ATLAS_PYTHON \
	-u CAIRN_MILVUS_URI -u CAIRN_MILVUS_COLLECTION $(PYTHON) -m pytest -q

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
	$(BASE_ENV) $(PYTHON) -m pytest -q tests/integration/atlas_case.py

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

.PHONY: demo demo-docker package test-clean-install verify-release
demo:
	$(PYTHON) -I examples/import_demo/run.py
demo-docker:
	bash scripts/demo_postgres.sh "$(PYTHON)"
package:
	uv build --no-build-logs
test-clean-install:
	$(PYTHON) -I scripts/check_clean_install.py

# Serial gates. The integration suite includes the skills, failure injection
# and archive subsets. The last gate uses a dedicated real AtlasRAG stack.
verify-release:
	$(MAKE) verify
	$(MAKE) eval-memory-recorded
	$(MAKE) test-integration
	$(MAKE) test-portability
	$(MAKE) test-codex-discovery
	$(MAKE) test-clean-install
	$(MAKE) test-atlasrag-integration
