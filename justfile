# Production runtime is Python; the Rust scaffold is retained only for provenance.
setup:
    uv sync --locked
    cd ui && npm ci

test:
    uv run pytest -q
    cd ui && npm test && npm run typecheck

build:
    uv run python scripts/build.py

smoke:
    uv run python scripts/smoke_package.py dist/amazon-redshift-plugin
