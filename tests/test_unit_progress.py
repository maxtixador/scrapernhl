"""Unit tests for explicit Rich toggle behavior."""

from __future__ import annotations

from unittest.mock import MagicMock

import pandas as pd

from scrapernhl.core.batch import BatchScraper
from scrapernhl.core.progress import (
    ConsoleWrapper,
    _DummyProgress,
    create_progress_bar,
    get_console,
)
from scrapernhl.nhl.scrapers.games import scrapeMultipleGames
from scrapernhl.nhl.scrapers.players import scrapeMultiplePlayerStats


class TestProgressToggles:
    def test_create_progress_bar_can_disable_rich_explicitly(self):
        progress = create_progress_bar(use_rich=False)
        assert isinstance(progress, _DummyProgress)

    def test_get_console_can_disable_rich_explicitly(self):
        console = get_console(use_rich=False)
        assert isinstance(console, ConsoleWrapper)
        assert console.use_rich is False


class TestPublicUseRichFlags:
    def test_scrape_multiple_games_passes_use_rich_to_progress(self, monkeypatch):
        progress = MagicMock()
        progress.__enter__.return_value = progress
        progress.__exit__.return_value = None
        progress.add_task.return_value = 1

        monkeypatch.setattr("scrapernhl.nhl.scrapers.games.create_progress_bar", MagicMock(return_value=progress))
        monkeypatch.setattr(
            "scrapernhl.nhl.scrapers.games.scrapePlays",
            lambda *args, **kwargs: pd.DataFrame({"gameId": [1], "eventId": [1]}),
        )

        result = scrapeMultipleGames([1], show_progress=True, use_rich=False)

        assert isinstance(result, pd.DataFrame)
        from scrapernhl.nhl.scrapers import games as games_module
        games_module.create_progress_bar.assert_called_once_with(use_rich=False)

    def test_scrape_multiple_games_retries_transient_failure(self, monkeypatch):
        progress = MagicMock()
        progress.__enter__.return_value = progress
        progress.__exit__.return_value = None
        progress.add_task.return_value = 1
        calls = {"count": 0}

        def fake_scrape_plays(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("Response ended prematurely")
            return pd.DataFrame({"gameId": [1], "eventId": [1]})

        monkeypatch.setattr("scrapernhl.nhl.scrapers.games.create_progress_bar", MagicMock(return_value=progress))
        monkeypatch.setattr("scrapernhl.nhl.scrapers.games.scrapePlays", fake_scrape_plays)

        result = scrapeMultipleGames([1], show_progress=True, use_rich=False, max_retries=1, retry_delay=0)

        assert isinstance(result, pd.DataFrame)
        assert len(result) == 1
        assert calls["count"] == 2

    def test_scrape_multiple_player_stats_passes_use_rich_to_progress(self, monkeypatch):
        progress = MagicMock()
        progress.__enter__.return_value = progress
        progress.__exit__.return_value = None
        progress.add_task.return_value = 1

        monkeypatch.setattr("scrapernhl.core.progress.create_progress_bar", MagicMock(return_value=progress))
        monkeypatch.setattr(
            "scrapernhl.nhl.scrapers.players.scrapePlayerSeasonStats",
            lambda *args, **kwargs: pd.DataFrame({"playerId": [1], "season": ["20232024"]}),
        )

        result = scrapeMultiplePlayerStats([1], show_progress=True, use_rich=False)

        assert isinstance(result, pd.DataFrame)
        from scrapernhl.core import progress as progress_module
        progress_module.create_progress_bar.assert_called_once_with(use_rich=False)

    def test_batch_scraper_uses_explicit_console_policy(self):
        scraper = BatchScraper(show_progress=False, use_rich=False)
        assert scraper.use_rich is False
        assert scraper.console.use_rich is False
