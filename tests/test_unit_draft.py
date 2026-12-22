"""Unit tests for NHL draft and Central Scouting helpers."""

from __future__ import annotations

from unittest.mock import patch

import pandas as pd

from scrapernhl.nhl.scrapers.draft import (
    getCentralScoutingRankingsData,
    scrapeCentralScoutingRankings,
)

RANKINGS_PAYLOAD = {
    "draftYear": 2026,
    "categoryId": 1,
    "categoryKey": "north-american-skater",
    "draftYears": [2026, 2025, 2024],
    "categories": [
        {"id": 1, "name": "North American Skater", "consumerKey": "north-american-skater"},
        {"id": 2, "name": "International Skater", "consumerKey": "international-skater"},
        {"id": 3, "name": "North American Goalie", "consumerKey": "north-american-goalie"},
        {"id": 4, "name": "International Goalie", "consumerKey": "international-goalie"},
    ],
    "rankings": [
        {
            "lastName": "McKenna",
            "firstName": "Gavin",
            "positionCode": "LW",
            "shootsCatches": "L",
            "midtermRank": 1,
        },
        {
            "lastName": "Verhoeff",
            "firstName": "Keaton",
            "positionCode": "D",
            "shootsCatches": "R",
            "midtermRank": 2,
        },
    ],
}


class TestCentralScoutingDiscovery:
    @patch("scrapernhl.nhl.scrapers.draft.fetch_json", return_value=RANKINGS_PAYLOAD)
    def test_get_central_scouting_rankings_data_uses_api_payload(self, _mock_fetch_json):
        rows = getCentralScoutingRankingsData(year=2026, category=1)

        assert len(rows) == 2
        assert rows[0]["rank"] == 1
        assert rows[0]["categoryId"] == 1
        assert rows[0]["categoryKey"] == "north-american-skater"
        assert rows[0]["categoryName"] == "North American Skater"
        assert rows[0]["draftYear"] == 2026
        assert rows[0]["firstName"] == "Gavin"

    @patch("scrapernhl.nhl.scrapers.draft.fetch_json", return_value=RANKINGS_PAYLOAD)
    def test_get_central_scouting_rankings_data_accepts_category_key(self, _mock_fetch_json):
        rows = getCentralScoutingRankingsData(year=2026, category="north-american-skater")
        assert rows[0]["categoryId"] == 1

    @patch("scrapernhl.nhl.scrapers.draft.fetch_json", return_value=RANKINGS_PAYLOAD)
    def test_scrape_central_scouting_rankings_returns_dataframe(self, _mock_fetch_json):
        df = scrapeCentralScoutingRankings(year=2026, category=1)

        assert isinstance(df, pd.DataFrame)
        assert {"rank", "draftYear", "categoryId", "categoryKey", "categoryName", "firstName", "lastName"}.issubset(df.columns)
