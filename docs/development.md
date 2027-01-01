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

Pushing a version tag starts two workflows: `release.yml` builds the package and
waits for approval before uploading it to PyPI, and `installer.yml` builds and
tests the Windows installer (kept as an artifact of the run, not published).
Do the [one-time setup](#one-time-setup-for-publishing) before the first release
this way.

1. In a pull request, set the version with `uv version --bump minor` (or `patch`),
   and move the notes in `HISTORY.md` from `Unreleased` to the new version. The
   date there must be the day you publish, so merge, tag and approve on that day.
2. When it is merged and the tests on `main` are green, tag that commit:

    ```bash
    git switch main
    git pull --ff-only
    git tag "v$(uv version --short)"
    git push origin "v$(uv version --short)"
    ```

3. On the [Actions page](https://github.com/ife-bat/oeleo/actions), wait until
   *Windows installer* is green for the tag. The two workflows do not wait for
   each other, so this check is yours.
4. Open the *Publish to PyPI* run, select *Review deployments*, tick `pypi` and
   select *Approve and deploy*. A version number can never be uploaded to PyPI
   twice, so select *Reject* if anything looks wrong. Nothing is uploaded then.
5. Check the package from PyPI in an empty environment:

    ```bash
    uvx --refresh --python 3.13 oeleo version
    ```

The build stops if the tag differs from the version in `pyproject.toml`, or if
the tagged commit is not on `main`.

### One-time setup for publishing

Do step 1 before step 2. If the `pypi` environment does not exist when the
workflow runs, GitHub creates it without a reviewer, and nothing waits for
approval.

1. **GitHub** (needs admin access): open
   [Settings → Environments](https://github.com/ife-bat/oeleo/settings/environments),
   select *New environment* and name it `pypi`. Then:
    - Tick *Required reviewers*, add yourself, and leave *Prevent self-review*
      off. With it on, you cannot approve a release that you tagged yourself.
    - Untick *Allow administrators to bypass configured protection rules*.
    - Select *Save protection rules*.
    - Under *Deployment branches and tags*, choose *Selected branches and tags*
      and add a rule with ref type *Tag* and pattern `v*`.
2. **PyPI**: open
   [the publishing settings for oeleo](https://pypi.org/manage/project/oeleo/settings/publishing/)
   and add a GitHub publisher:

    | Field | Value |
    |-------|-------|
    | Owner | `ife-bat` |
    | Repository name | `oeleo` |
    | Workflow name | `release.yml` |
    | Environment name | `pypi` |

3. After the first release this way, delete the old API token for oeleo in the
   [PyPI account settings](https://pypi.org/manage/account/).

### Publish by hand

This still works, for example for 0.10.0 or if GitHub Actions is down.

1. Build from a clean and updated `main`:

    ```bash
    git switch main
    git pull --ff-only
    git status --short          # must print nothing
    uv build --clear            # empties dist/ first
    uvx twine check --strict dist/*
    ```

2. Check the file names in `dist/`, then publish:

    ```bash
    uv publish                  # asks for a user name: __token__, then the PyPI token
    ```

3. Check the package from PyPI as in step 5 above, and tag the commit as in
   step 2 above. Wait with the tag until the `pypi` environment from step 1 of the
   [one-time setup](#one-time-setup-for-publishing) exists. The tag also starts
   *Publish to PyPI*: reject that run, because the version is already uploaded.

### Development lead

Jan Petter Maehlen, IFE
