# Makefile for running expense_agent locally

.PHONY: install playground test clean

install:
	if [ ! -d ".venv" ]; then uv venv; fi
	. .venv/bin/activate && uv pip install --prerelease=allow -e .

playground:
	# Start the local web service in the background on port 8080
	# Log output will go to playground.log
	PYTHONPATH=. uv run python expense_agent/fast_api_app.py > playground.log 2>&1 &
	@echo "Local web service is launching in the background on port 8080."
	@echo "Check logs with: tail -f playground.log"

test:
	GEMINI_API_KEY=$$(grep GEMINI_API_KEY ambient-expense-agent/.env | cut -d'=' -f2) PYTHONPATH=. uv run pytest ambient-expense-agent/tests/unit/test_expense_workflow.py

clean:
	rm -rf .venv
	rm -f playground.log
	rm -rf artifacts/traces
	rm -rf artifacts/grade_results
	rm -f tests/eval/debug_eval.py

generate-traces:
	GEMINI_API_KEY=$$(grep GEMINI_API_KEY ambient-expense-agent/.env | cut -d'=' -f2) PYTHONPATH=. uv run python tests/eval/generate_traces.py

grade:
	GEMINI_API_KEY=$$(grep GEMINI_API_KEY ambient-expense-agent/.env | cut -d'=' -f2) uv run agents-cli eval grade --traces artifacts/traces/generated_traces.json --config tests/eval/eval_config.yaml --output artifacts/grade_results/

run-eval:
	GEMINI_API_KEY=$$(grep GEMINI_API_KEY ambient-expense-agent/.env | cut -d'=' -f2) PYTHONPATH=. uv run python tests/eval/run_eval.py

