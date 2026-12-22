"""Unit tests for CLI Rich toggle forwarding."""

from __future__ import annotations

from unittest.mock import patch

import pandas as pd
from click.testing import CliRunner

from scrapernhl.cli import cli


class TestCliRichToggle:
    def test_teams_forwards_no_rich_to_scraper(self, tmp_path):
        runner = CliRunner()

        with patch("scrapernhl.nhl.scrapers.teams.scrapeTeams", return_value=pd.DataFrame({"id": [1]})) as mock_scrape:
            result = runner.invoke(
                cli,
                ["--no-rich", "teams", "--output", str(tmp_path / "teams.csv")],
            )

        assert result.exit_code == 0, result.output
        mock_scrape.assert_called_once_with(output_format="pandas", use_rich=False)

    def test_game_forwards_no_rich_to_scraper(self, tmp_path):
        runner = CliRunner()

        with patch("scrapernhl.nhl.scrapers.games.scrapePlays", return_value=pd.DataFrame({"eventId": [1]})) as mock_scrape:
            result = runner.invoke(
                cli,
                ["--no-rich", "game", "2024020001", "--output", str(tmp_path / "game.csv")],
            )

        assert result.exit_code == 0, result.output
        mock_scrape.assert_called_once_with(2024020001, use_rich=False)
