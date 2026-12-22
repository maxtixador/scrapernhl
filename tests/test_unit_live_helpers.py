"""Verify that live endpoint tests distinguish HTTP failures from transport outages."""

import pytest
import requests
from conftest import pytest_sessionfinish
from test_client import skip_on_live_network_issue as skip_on_client_network_issue
from test_endpoints import ht_get, skip_on_live_network_issue

from scrapernhl.exceptions import APIError


def test_http_error_is_not_reported_as_a_network_skip():
    error = requests.HTTPError("404 Client Error")
    with pytest.raises(requests.HTTPError, match="404"):
        skip_on_live_network_issue(error)


def test_timeout_is_reported_as_a_network_skip():
    with pytest.raises(pytest.skip.Exception, match="unavailable or unstable"):
        skip_on_live_network_issue(requests.Timeout("timed out"))


def test_ht_get_does_not_skip_http_error():
    class Response:
        def raise_for_status(self):
            raise requests.HTTPError("503 Server Error")

    class Session:
        def get(self, url, timeout):
            return Response()

    with pytest.raises(requests.HTTPError, match="503"):
        ht_get(Session(), "https://example.invalid")


def test_client_http_error_is_not_skipped_even_with_transport_cause():
    error = APIError("upstream error", status_code=503)
    error.__cause__ = requests.ConnectionError("connection reset")
    with pytest.raises(APIError):
        skip_on_client_network_issue(error)


def test_client_wrapped_timeout_is_skipped():
    error = APIError("request failed")
    error.__cause__ = requests.Timeout("timed out")
    with pytest.raises(pytest.skip.Exception):
        skip_on_client_network_issue(error)


def test_client_unclassified_api_error_is_not_skipped():
    with pytest.raises(APIError):
        skip_on_client_network_issue(APIError("invalid response"))


def test_skip_budget_changes_session_exit_status():
    from types import SimpleNamespace

    class Reporter:
        stats = {"skipped": [object()]}

        def write_line(self, text):
            self.message = text

    reporter = Reporter()
    session = SimpleNamespace(
        config=SimpleNamespace(
            getoption=lambda name: 0,
            pluginmanager=SimpleNamespace(getplugin=lambda name: reporter),
        ),
        exitstatus=pytest.ExitCode.OK,
    )
    pytest_sessionfinish(session, session.exitstatus)
    assert session.exitstatus == pytest.ExitCode.TESTS_FAILED
    assert "1 skipped" in reporter.message
