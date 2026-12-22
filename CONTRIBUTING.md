# Contributing

Contributions are welcome.

## Setup

1. Install `svgbob` (`brew install svgbob` or `cargo install svgbob_cli --version 0.7.6 --locked`).
2. Install `uv` (https://docs.astral.sh/uv/).
3. Install dependencies:
   ```bash
   uv sync --dev
   ```

## Checks Before Opening a PR

```bash
uv run ruff format --check .
uv run ruff check .
uv run pytest -v
uv build
```
