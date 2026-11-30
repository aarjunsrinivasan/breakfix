.PHONY: install up status test lint typecheck check eval-scripted eval-noop eval-live dashboard demo

install:            ## install Python + dashboard dependencies
	uv sync --dev
	cd dashboard && npm install

up:                 ## start the pack's services, the A2A agents and the harness API
	uv run breakfix up

status:
	uv run breakfix status

lint:
	uv run ruff check . && uv run ruff format --check .

typecheck:
	uv run mypy src

test:               ## unit + contract + smoke + benchmark-validity (no LLM, no network)
	uv run pytest

check: lint typecheck test

eval-scripted:      ## reference fixes: must pass every scenario (stack must be up)
	uv run breakfix eval --mode scripted

eval-noop:          ## do-nothing baseline: must fail every scenario
	uv run breakfix eval --mode noop --expect-fail

eval-live:          ## real Claude agents (stack must be up; spends API credits)
	uv run breakfix eval --mode live

dashboard:          ## dashboard dev server on http://localhost:5174
	cd dashboard && npm run dev

demo:               ## build the static replay dashboard from demo/ (what GitHub Pages serves)
	cd dashboard && VITE_DEMO=1 npm run build
