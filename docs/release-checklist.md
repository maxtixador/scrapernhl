# Release Checklist

This is the practical release gate for `scrapernhl`.

## Before Tagging

1. Confirm package version and docs version match.
2. Confirm changelog entries describe the actual shipped behavior.
3. Confirm public `HockeyScraper` DataFrame outputs use `snake_case`.
4. Confirm public schema validation passes for the client surface.
5. Confirm notebook and docs examples use canonical function names.

## Local Verification

Run the local quality gates from the project root with `.venv`:

```bash
./.venv/bin/python -m pytest tests/test_bug_fixes.py tests/test_24_issues.py tests/test_unit_client.py tests/test_contract_fixtures.py -q
./.venv/bin/ruff check scrapernhl tests
./.venv/bin/mypy scrapernhl
```

## Live Verification

Run the live integration suite from a stable network:

```bash
./.venv/bin/python -m pytest tests/test_endpoints.py tests/test_client.py tests/test_all_non_nhl_leagues.py -q
```

For the `0.4.0` candidate, this completed at:

- `511 passed`
- `3 skipped`
- `2 warnings`

The remaining warnings are expected deprecations from legacy aliases.

## Release Decision Rule

Do not tag a release if either of these is true:

- the live suite has real failures in product code
- public DataFrame contracts are drifting from the documented snake_case surface

Skips are acceptable when they are explicitly tied to unstable upstream or environment-sensitive conditions and are already documented in the tests.

## After Tagging

1. Create the git tag.
2. Publish to PyPI.
3. Publish docs.
4. Verify the notebooks and docs examples still match the published package version.
