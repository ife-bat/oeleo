# Development

Day-to-day toolchain is **uv** (`uv.lock` is committed). Requires Python `>=3.11` (see `pyproject.toml`); CI tests 3.12 and 3.13.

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

## Publish a release

No workflow uploads to PyPI, so publishing is done by hand:

1. In a pull request, set the version with `uv version --bump minor` (or `patch`),
   and move the notes in `HISTORY.md` from `Unreleased` to the new version. The
   date there must be the day you publish.
2. When it is merged, build from a clean and updated `main`:

    ```bash
    git switch main
    git pull --ff-only
    git status --short          # must print nothing
    uv build --clear            # empties dist/ first
    uvx twine check --strict dist/*
    ```

3. Publish. A version number can never be uploaded to PyPI twice, so check the
   file names in `dist/` first.

    ```bash
    uv publish                  # asks for a user name: __token__, then the PyPI token
    ```

4. Check the package from PyPI in an empty environment:

    ```bash
    uvx --refresh --python 3.13 oeleo version
    ```

5. Tag the commit. A tag that starts with `v` also builds the Windows installer
   (kept as an artifact of the workflow run, not published).

    ```bash
    git tag v0.10.0             # the version you published
    git push origin v0.10.0
    ```

### Development lead

Jan Petter Maehlen, IFE
