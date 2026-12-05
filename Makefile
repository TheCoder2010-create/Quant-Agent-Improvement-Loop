.PHONY: build-rust data traces feedback evals gate halo compare loop

build-rust:
	powershell -NoProfile -ExecutionPolicy Bypass -File scripts/build_rust.ps1

data: build-rust
	python -m src.data_loader --mode synthetic

traces: build-rust data
	python scripts/generate_traces.py --limit 5

feedback: traces
	python scripts/collect_feedback.py

evals: feedback
	PROMPTFOO_VERSION=$${PROMPTFOO_VERSION:-0.121.9} python scripts/build_evals.py

gate: evals
	set RUN_PROMPTFOO=1&& set PROMPTFOO_NODE=D:\node22\node.exe&& set PROMPTFOO_ENTRYPOINT=D:\promptfoo-quant\node_modules\promptfoo\dist\src\entrypoint.js&& python scripts/run_gate.py

halo: gate
	python scripts/run_halo.py

compare: gate
	python scripts/compare_versions.py

loop: build-rust data traces feedback evals gate halo compare
