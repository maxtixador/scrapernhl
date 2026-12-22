"""Backward-compatible NHL legacy shim.

The historical compatibility wrapper surface now lives in
:mod:`scrapernhl.nhl.compat`. This module remains the stable import path for
callers on `0.3.x`.

.. deprecated:: 0.4.0
    Import from the canonical modules (``nhl/scrapers/*``,
    ``nhl/game_pipeline.py``, ``nhl/html_*.py``) instead.
    This module will be removed in a future release.
"""

import warnings

warnings.warn(
    "scrapernhl.nhl.scraper_legacy is deprecated and will be removed in a future release. "
    "Import from the canonical modules (scrapernhl.nhl.scrapers.*, "
    "scrapernhl.nhl.game_pipeline, scrapernhl.nhl.html_pbp, "
    "scrapernhl.nhl.html_shifts) instead.",
    DeprecationWarning,
    stacklevel=2,
)

from .compat import *  # noqa: F401,F403,E402
from .game_pipeline import (
    _build_sweater_number_lookup,
    _fetch_parsed_shifts_report,
    _fetch_parsed_shifts_report_async,
    _fetch_scrape_game_sources,
    _fetch_scrape_game_sources_async,
    _map_numbers,
    _map_numbers_with_lookup,
)
from .html_pbp import parse_html_pbp, scrapeHtmlPbp, scrapeHtmlPbp_async
from .html_rosters import _parse_game_info, _parse_officials, _parse_team_roster, parse_html_rosters
from .html_shifts import parse_html_shifts, scrapeHTMLShifts, scrapeHTMLShifts_async
from .utils import _add_normalized_coordinates, _group_merge_index
