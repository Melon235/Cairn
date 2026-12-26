BIN ?= .venv/bin
PYTHON = $(BIN)/python
# Ordinary tests must not inherit real model endpoints or deployment policies.
BASE_ENV = env -u CAIRN_RERANK_ENV -u CAIRN_CONFIG -u CAIRN_WIKI -u CAIRN_RELATIONS \
	-u CAIRN_ALLOW_ARCHIVE_REQUEST -u CAIRN_ARCHIVE_CLOSURES \
	-u CAIRN_ARCHIVE_DAYS -u CAIRN_ARCHIVE_TIMEZONE
TEST = $(BASE_ENV) -u CAIRN_TEST_LESSON_ATLAS -u CAIRN_ATLAS_DSN -u CAIRN_ATLAS_ROOT -u CAIRN_ATLAS_PYTHON \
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

.PHONY: test-integration test-failure-injection test-wiki-roundtrip
test-integration:
	$(TEST) tests/integration
test-failure-injection:
	$(TEST) tests/integration/test_failure.py tests/integration/test_archive_failure.py
test-wiki-roundtrip:
	$(TEST) -s tests/integration/wiki_case.py

.PHONY: test-lesson-roundtrip test-lesson-atlas
test-lesson-roundtrip:
	$(TEST) -s tests/integration/diagnosis_case.py
test-lesson-atlas:
	$(BASE_ENV) CAIRN_TEST_LESSON_ATLAS=1 $(PYTHON) -m pytest -q -s tests/integration/diagnosis_case.py

.PHONY: test-codex-discovery test-codex-workflow
test-codex-discovery:
	$(PYTHON) scripts/check_codex_discovery.py
test-codex-workflow:
	$(TEST) -s tests/integration/codex_case.py

.PHONY: test-atlasrag-integration
test-atlasrag-integration:
	$(BASE_ENV) $(PYTHON) -m pytest -q tests/integration/atlas_case.py \
		tests/integration/listwise_case.py::test_denied_rerank_returns_verified_rrf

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

.PHONY: test-dsh
test-dsh:
	env -u DEEPSEEK_API_KEY -u CAIRN_DSN -u CAIRN_CONFIG node --test --test-reporter=tap integrations/dsh/test/*.test.mjs

.PHONY: test-dsh-flash
test-dsh-flash:
	$(TEST) -s tests/integration/dsh_flash_case.py

.PHONY: test-dsh-answers
test-dsh-answers:
	env -u DEEPSEEK_API_KEY -u CAIRN_SYNTHETIC_SPEC $(TEST) -s tests/integration/dsh_answer_case.py

.PHONY: test-dsh-required-reads
test-dsh-required-reads:
	env -u DEEPSEEK_API_KEY -u CAIRN_SYNTHETIC_SPEC $(TEST) -s tests/integration/dsh_required_read_case.py

.PHONY: test-dsh-timing
test-dsh-timing:
	env -u DEEPSEEK_API_KEY -u CAIRN_SYNTHETIC_SPEC $(TEST) -s tests/integration/dsh_timing_case.py

.PHONY: test-dsh-multifile
test-dsh-multifile:
	env -u DEEPSEEK_API_KEY -u CAIRN_SYNTHETIC_SPEC $(TEST) -s tests/integration/dsh_multifile_case.py

.PHONY: test-dsh-construction
test-dsh-construction:
	env -u DEEPSEEK_API_KEY -u CAIRN_SYNTHETIC_SPEC $(TEST) -s tests/integration/dsh_construction_case.py

.PHONY: test-dsh-product
test-dsh-product:
	env -u DEEPSEEK_API_KEY -u CAIRN_DSN -u CAIRN_CONFIG $(TEST) -s tests/integration/dsh_product_case.py

.PHONY: test-dsh-probes test-dsh-probe-limits
test-dsh-probes:
	$(TEST) -s tests/integration/dsh_probe_case.py -k 'not probe_limits'
	$(BASE_ENV) $(PYTHON) evaluation/development/flash/behavior.py
test-dsh-probe-limits:
	$(TEST) -s tests/integration/dsh_probe_case.py::test_e14_probe_limits

.PHONY: test-dsh-first-step
test-dsh-first-step:
	$(TEST) -s tests/integration/dsh_latency_case.py

.PHONY: verify-dsh-interface test-dsh-calibration test-dsh-pilot test-dsh-pilot-stop test-dsh-continuation
.PHONY: test-dsh-comparison verify-dsh-offline
verify-dsh-interface:
	bash evaluation/development/flash/check.sh "$(BIN)" interface
test-dsh-calibration:
	$(TEST) -s tests/integration/dsh_calibration_case.py tests/integration/dsh_ablation_case.py \
		tests/integration/dsh_release_case.py
test-dsh-pilot:
	env -u DEEPSEEK_API_KEY -u CAIRN_SYNTHETIC_SPEC node --test-reporter=tap evaluation/development/flash/pilot/transport.test.mjs
	$(TEST) -s tests/integration/dsh_pilot_case.py
test-dsh-pilot-stop:
	$(PYTHON) -SB -m evaluation.development.flash.pilot.recount
	env -u DEEPSEEK_API_KEY -u CAIRN_SYNTHETIC_SPEC $(TEST) -s tests/integration/dsh_pilot_stop_case.py
test-dsh-continuation:
	env -u DEEPSEEK_API_KEY -u CAIRN_SYNTHETIC_SPEC $(TEST) -s tests/integration/dsh_continuation_case.py
test-dsh-comparison:
	$(PYTHON) -SB -m evaluation.development.flash.pilot.comparison > /dev/null
	env -u DEEPSEEK_API_KEY -u CAIRN_SYNTHETIC_SPEC -u CAIRN_DSN $(TEST) -s tests/integration/dsh_comparison_case.py
verify-dsh-offline:
	bash evaluation/development/flash/check.sh "$(BIN)"

FLASH = evaluation/development/flash
.PHONY: verify-dsh-public test-dsh-records verify-dsh-history
verify-dsh-public:
	$(MAKE) -j1 BIN="$(BIN)" verify test-dsh test-dsh-records test-dsh-yard-transport
test-dsh-records:
	$(PYTHON) -IB $(FLASH)/replay.py
	$(PYTHON) -IB $(FLASH)/audit.py >/dev/null
	$(PYTHON) -ESB -m evaluation.development.flash.pilot.recount >/dev/null
	$(PYTHON) -ESB -m evaluation.development.flash.pilot.comparison >/dev/null
	$(PYTHON) -ESB $(FLASH)/latency/report.py >/dev/null
	$(PYTHON) -ESB -m evaluation.development.flash.multifile.tally >/dev/null
verify-dsh-history:
	$(PYTHON) -IB $(FLASH)/replay.py --history

.PHONY: verify-dsh-yard test-dsh-yard-transport test-dsh-yard test-dsh-yard-host
verify-dsh-yard:
	bash $(FLASH)/check.sh "$(BIN)" yard
test-dsh-yard-transport:
	env -u DEEPSEEK_API_KEY -u CAIRN_SYNTHETIC_SPEC -u CAIRN_REQUEST_SPEC -u YARD_SPEC \
		node --test --test-reporter=dot $(FLASH)/construction/trial/meter.test.mjs
test-dsh-yard:
	env -u DEEPSEEK_API_KEY -u CAIRN_DSN -u CAIRN_CONFIG $(TEST) tests/integration/dsh_yard_case.py
test-dsh-yard-host:
	env -u DEEPSEEK_API_KEY -u CAIRN_SYNTHETIC_SPEC -u CAIRN_REQUEST_SPEC -u YARD_SPEC \
		$(TEST) -s tests/integration/dsh_yard_host_case.py

.PHONY: test-dsh-turn-length
test-dsh-turn-length:
	env -u DEEPSEEK_API_KEY -u CAIRN_SYNTHETIC_SPEC -u CAIRN_REQUEST_SPEC -u YARD_SPEC \
		$(TEST) tests/integration/dsh_turn_length_case.py

.PHONY: test-dsh-reader test-dsh-reader-atlas
test-dsh-reader:
	$(TEST) -s tests/integration/dsh_reader_case.py::test_dsh_reader
test-dsh-reader-atlas:
	$(BASE_ENV) $(PYTHON) -m pytest -q -s tests/integration/dsh_reader_case.py::test_dsh_reader_atlas

.PHONY: test-dsh-semantic
test-dsh-semantic:
	$(BASE_ENV) $(PYTHON) -m pytest -q -s tests/integration/dsh_semantic_case.py

.PHONY: test-dsh-carry test-dsh-carry-atlas
test-dsh-carry:
	$(TEST) -s tests/integration/dsh_carry_case.py::test_same_work_dsh_carry
test-dsh-carry-atlas:
	$(BASE_ENV) $(PYTHON) -m pytest -q -s tests/integration/dsh_carry_case.py::test_hybrid_dsh_carry

.PHONY: test-dsh-host test-dsh-atlas test-dsh-restore test-dsh-restore-atlas
test-dsh-host:
	$(TEST) -s tests/integration/dsh_case.py::test_real_dsh_loopback \
		tests/integration/dsh_case.py::test_real_dsh_detail \
		tests/integration/dsh_case.py::test_real_dsh_strict_gate

test-dsh-restore:
	$(TEST) -s tests/integration/dsh_case.py::test_real_dsh_restored_project

test-dsh-atlas:
	$(BASE_ENV) $(PYTHON) -m pytest -q -s tests/integration/dsh_case.py::test_real_dsh_and_local_atlas_loopback

test-dsh-restore-atlas:
	$(BASE_ENV) $(PYTHON) -m pytest -q -s tests/integration/dsh_case.py::test_real_dsh_restored_atlas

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
	$(MAKE) test-codex-workflow
	$(MAKE) test-clean-install
	$(MAKE) test-atlasrag-integration

# Explicit paid target only. Never included in verify or verify-release.
.PHONY: test-rerank-live
test-rerank-live:
	$(PYTHON) -m pytest -q -s tests/integration/listwise_case.py::test_authorized_real_listwise_over_stdio

.PHONY: test-wiki-atlas-live
test-wiki-atlas-live:
	$(PYTHON) -m pytest -q -s tests/integration/wiki_atlas_case.py

.PHONY: test-session-rerank-live
test-session-rerank-live:
	$(PYTHON) -m pytest -q -s tests/integration/session_rerank_case.py

# Requires an explicitly supplied empty database as well as both dependency roots.
.PHONY: test-upgrade
test-upgrade:
	$(BASE_ENV) $(PYTHON) -m pytest -q -s tests/integration/upgrade_case.py
