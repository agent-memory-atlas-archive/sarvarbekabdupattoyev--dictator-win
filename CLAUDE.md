# Dictator for Windows — working rules

- Read docs/ARCHITECTURE.md first, then the study file for your area in docs/study/ (exact constants/rules live there).
- Python 3.12 via uv. On this machine TLS is intercepted: always `export UV_SYSTEM_CERTS=1 UV_LINK_MODE=copy`
  (PowerShell: `$env:UV_SYSTEM_CERTS=1; $env:UV_LINK_MODE='copy'`) before `uv sync` / `uv add`.
- Install deps: `uv sync --all-extras`. Tests: `uv run pytest -q`. Lint: `uv run ruff check src tests`.
- Edit only your area's package and `tests/<area>/`; add dependencies only to your area's optional group in pyproject.toml.
- Cross-area calls go through `dictator.contracts` and the `Harness` registry; never import another area's internals.
- Every area exposes `install(harness)` in its `__init__.py`.
- Generated guest scripts must use LF line endings. Never log secrets (use `harness.journal.redact`).
- UI strings: Uzbek (default), English, Russian.
