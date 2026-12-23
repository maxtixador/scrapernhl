# Release Checklist

This is the practical release gate for `scrapernhl`.

## Before Tagging

1. Update `project.version` in `pyproject.toml`, run `uv lock`, and confirm
   the package and docs versions match the release tag (for example, `v0.5.3`
   for package version `0.5.3`).
2. Confirm changelog entries describe the actual shipped behavior.
3. Confirm public `HockeyScraper` DataFrame outputs use `snake_case`.
4. Confirm public schema validation passes for the client surface.
5. Confirm notebook and docs examples use canonical function names.

## Local Verification

Run the local quality gates from the project root with `.venv`:

```bash
./.venv/bin/python -m pytest -q
./.venv/bin/ruff check scrapernhl tests
./.venv/bin/mypy scrapernhl
./.venv/bin/python tools/check_deprecated_imports.py
./.venv/bin/mkdocs build --strict
uv lock --check
```

Install `.[dev]` before running these commands. The default configuration excludes live integration tests. Parquet tests skip locally if PyArrow is unavailable; CI explicitly imports PyArrow and AnyIO before testing so those dependencies cannot silently be skipped. CI also tests the optional xG model with `.[analytics]`.

## Live Verification

Run the live integration suite from a stable network:

```bash
./.venv/bin/python -m pytest -o addopts= -m integration --max-live-skips=0 -q --tb=short
```

This selects the live API coverage in `tests/test_endpoints.py`, `tests/test_client.py`, and `tests/test_all_non_nhl_leagues.py`. Record the current pass/skip/warning totals before tagging; expected warnings should be limited to documented deprecations.
Scheduled CI runs the raw endpoint suite and selected public-client contracts
across leagues with a zero-skip budget; it does not replace the full live
release check. CI also defines a three-OS, Python 3.10–3.13 offline matrix.

Latest local verification for the pending 0.5.0 release on macOS/Python 3.12.2:

- Local deterministic pytest: `517 passed`, `514 deselected`, `5 warnings`
- Ruff: `All checks passed`
- Mypy: `Success: no issues found in 50 source files`
- Deprecated-import guard and `uv lock --check`: passed
- Strict MkDocs build: passed; two uncommitted pages lack Git revision history
- Wheel and source distribution built; wheel version, import, and packaged
  analytics model files verified
- Five tutorials and the API notebook executed in isolated directories without
  cell errors; saved outputs remain cleared
- Earlier full live integration run: `514 passed`, zero skipped, `3 warnings`;
  the later HockeyTech assist fix was checked against three live QMJHL games

## Release Decision Rule

Do not tag a release if either of these is true:

- the live suite has real failures in product code
- public DataFrame contracts are drifting from the documented snake_case surface

The release command enforces zero live skips. If an upstream or network issue
prevents that, document it and rerun before deciding whether to release.

## After Tagging

1. Create the git tag.
2. Publish a GitHub release for that tag to trigger the PyPI workflow.
3. Confirm the workflow succeeds and the expected version appears on PyPI.
4. Publish docs.
5. Verify the notebooks and docs examples still match the published package version.

The workflow builds the commit referenced by the release tag, not the current
branch. A failed run cannot pick up a later version change by rerunning it.
Commit the version update before creating a new, unused tag and release. PyPI
does not allow an existing distribution file to be overwritten.
