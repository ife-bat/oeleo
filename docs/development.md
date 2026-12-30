# Development

Day-to-day toolchain is **uv** (`uv.lock` is committed). Requires Python `>=3.11,<3.13` (see `pyproject.toml`); develop on **3.11+** (CI uses 3.12).

```bash
# Sync the project environment with the extras the tests need
# (--all-extras also adds pystray, which needs a display on Linux)
uv sync --extra ssh --extra sharepoint --extra rich --extra watch

# Unit tests (CI runs these on Linux and Windows)
uv run pytest -m "not ssh"

# SSH integration tests (needs a local SSH server — see tests/README.md)
uv run pytest -m ssh

# Lint, format and type check (all three run in CI)
uv run ruff check --fix oeleo packages/oeleo-app/src tests packages/oeleo-app/tests
uv run ruff format oeleo packages/oeleo-app/src tests packages/oeleo-app/tests
uv run mypy oeleo packages/oeleo-app/src

# Bump version in pyproject.toml (e.g. 0.7.0 → 0.7.1)
uv version --bump patch

# Build and publish
uv build
uv publish   # uses PyPI token from the environment / keyring
```

## Offline wheels for Windows

`uv run nox -s pack` collects oeleo and all its dependencies, in the versions from `uv.lock`, as wheels in `oeleo-bins/`. They are for a 64-bit Windows PC that already has Python 3.12 but no internet. For a PC without Python, build the [installer](https://github.com/ife-bat/oeleo/blob/main/installer/README.md) instead.

If `BIN_SERVER_NAME` and `BIN_SERVER_FOLDER` are set, the wheels are also copied there with `scp`.

## Documentation (Zensical)

Docs live under `docs/` and are built with [Zensical](https://zensical.org/). They are published at https://oeleo.readthedocs.io (see `.readthedocs.yaml` at the repo root). The [API reference](api.md) is generated from docstrings by mkdocstrings, so write docstrings in Google style (`Args:`, `Returns:`).

```bash
# Install the docs tool
uv sync --group docs

# Preview locally
uv run zensical serve

# Build static site into site/ (gitignored)
uv run zensical build
```

Read the Docs installs from `docs/requirements.txt` and runs `zensical build`. It rebuilds `latest` on every push to `main` through the GitHub webhook; if the site stops updating, check *Admin → Integrations* and the *Builds* list in the Read the Docs dashboard.

Every Markdown file under `docs/` is published, even if it is not in `nav`. Keep internal notes elsewhere. The issue-flow guide lives in `.issueflows/04-designs-and-guides/issue-workflow.md`; set `ISSUEFLOW_DOCS_DIR=.issueflows/04-designs-and-guides` before running `issue-flow update` so it is not written back into `docs/`.

### Development lead

Jan Petter Maehlen, IFE
