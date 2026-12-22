"""Shared pytest fixtures."""
import contextlib
import io
import logging

import pytest


def pytest_addoption(parser):
    parser.addoption(
        "--max-live-skips", type=int, default=None,
        help="Fail the run when the number of skipped tests exceeds this budget.",
    )


def pytest_sessionfinish(session, exitstatus):
    budget = session.config.getoption("--max-live-skips")
    reporter = session.config.pluginmanager.getplugin("terminalreporter")
    if budget is not None and reporter is not None:
        skipped = len(reporter.stats.get("skipped", []))
        if skipped > budget:
            reporter.write_line(f"Skip budget exceeded: {skipped} skipped, maximum {budget}")
            session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture
def anyio_backend():
    """Run anyio-marked tests against asyncio only."""
    return "asyncio"


def _pyarrow_import_error() -> str | None:
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            import pyarrow  # noqa: F401
    except Exception as exc:  # pragma: no cover - environment dependent
        return str(exc)
    return None


def pytest_collection_modifyitems(config, items):
    pyarrow_error = _pyarrow_import_error()
    if pyarrow_error is None:
        return

    skip_pyarrow = pytest.mark.skip(
        reason=f"pyarrow is unavailable or ABI-incompatible: {pyarrow_error}"
    )
    for item in items:
        if item.get_closest_marker("requires_pyarrow"):
            item.add_marker(skip_pyarrow)


@pytest.fixture
def scrapernhl_caplog(caplog):
    """caplog variant that captures scrapernhl logs.

    scrapernhl sets propagate=False on its root logger to avoid leaking into
    the application root logger.  pytest's caplog attaches its handler to the
    root logger, so records never arrive there.  This fixture temporarily
    attaches caplog's handler directly to the scrapernhl logger so tests can
    assert on log output with caplog.records as normal.
    """
    scrapernhl_logger = logging.getLogger("scrapernhl")
    scrapernhl_logger.addHandler(caplog.handler)
    old_level = scrapernhl_logger.level
    scrapernhl_logger.setLevel(logging.DEBUG)
    try:
        yield caplog
    finally:
        scrapernhl_logger.removeHandler(caplog.handler)
        scrapernhl_logger.setLevel(old_level)
