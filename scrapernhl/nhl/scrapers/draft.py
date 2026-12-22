"""NHL draft and Central Scouting data scrapers."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import polars as pl

from scrapernhl.core.http import fetch_json
from scrapernhl.core.utils import json_normalize
from scrapernhl.urls import (
    build_nhl_draft_picks_url,
    build_nhl_draft_rankings_url,
    build_nhl_records_draft_url,
    build_nhl_records_team_draft_history_url,
)

LOG = logging.getLogger(__name__)


def _coerce_draft_year(value: str | int) -> int:
    """Normalize draft years to a four-digit integer."""
    return int(str(value))


_CENTRAL_SCOUTING_CATEGORY_KEYS: dict[int, str] = {
    1: "north-american-skater",
    2: "international-skater",
    3: "north-american-goalie",
    4: "international-goalie",
}

_CENTRAL_SCOUTING_CATEGORY_NAMES: dict[int, str] = {
    1: "North American Skater",
    2: "International Skater",
    3: "North American Goalie",
    4: "International Goalie",
}


def _normalize_central_scouting_category(category: int | str) -> int:
    """Resolve a Central Scouting category input to the NHL API category id."""
    if isinstance(category, int):
        if category in _CENTRAL_SCOUTING_CATEGORY_KEYS:
            return category
        raise ValueError("category must be 1-4 or a known Central Scouting key/name")

    text = str(category).strip().lower().replace("_", "-")
    if text.isdigit():
        return _normalize_central_scouting_category(int(text))

    for category_id, key in _CENTRAL_SCOUTING_CATEGORY_KEYS.items():
        if text == key:
            return category_id
    for category_id, name in _CENTRAL_SCOUTING_CATEGORY_NAMES.items():
        if text == name.lower().replace(" ", "-"):
            return category_id
    raise ValueError("category must be 1-4 or a known Central Scouting key/name")


def getDraftData(
    year: str | int = "2024",
    round: str | int = "all",
    use_rich: bool | None = None,
) -> list[dict]:
    """
    Scrapes NHL draft data for a given season.

    Parameters:
    - year (str or int): Season ID (e.g., "2024")
    - round (str or int): Round number (default is "all" for all rounds)

    Returns:
    - List[Dict]: Raw draft records with metadata
    """
    year = str(year)
    if str(round).lower() == "all":
        round_value = "all"
    else:
        round_value = str(round)
    url = build_nhl_draft_picks_url(_coerce_draft_year(year), round_value)

    try:
        response = fetch_json(url)

        # Normalize nested keys
        if isinstance(response, dict) and "picks" in response:
            data = response["picks"]
        elif isinstance(response, list):
            data = response
        else:
            data = [response]

    except Exception as e:
        raise RuntimeError(f"Error fetching draft data: {e}")

    now = datetime.now(timezone.utc).isoformat()
    return [
        {**record, "year": year, "scrapedOn": now, "source": "NHL Draft API"}
        for record in data
        if isinstance(record, dict)
    ]


def scrapeDraftData(
    year: str | int = "2024",
    round: str | int = "all",
    output_format: str = "pandas",
    use_rich: bool | None = None,
) -> pd.DataFrame | pl.DataFrame:
    """
    Scrapes NHL draft data for a given season.

    Parameters:
    - year (str or int): Season ID (e.g., "2024")
    - round (str or int): Round number (default is "all" for all rounds)
    - output_format (str): One of ["pandas", "polars"]

    Returns:
    - pd.DataFrame or pl.DataFrame: Draft data with metadata in the specified format.
    """
    raw_data = getDraftData(year, round, use_rich=use_rich)
    return json_normalize(raw_data, output_format)


def getRecordsDraftData(year: str | int = "2025", use_rich: bool | None = None) -> list[dict]:
    """
    Scrapes NHL draft records for a given season from NHL Records API.

    Parameters:
    - year (str or int): Season ID (e.g., "2024")

    Returns:
    - List[Dict]: Raw draft records with metadata
    """
    year = str(year)
    url = build_nhl_records_draft_url(_coerce_draft_year(year))

    try:
        response = fetch_json(url)

        # Normalize nested keys
        if isinstance(response, dict) and "data" in response:
            data = response["data"]
        elif isinstance(response, list):
            data = response
        else:
            data = [response]

    except Exception as e:
        raise RuntimeError(f"Error fetching draft records: {e}")

    now = datetime.now(timezone.utc).isoformat()
    return [
        {**record, "year": year, "scrapedOn": now, "source": "NHL Draft Records API"}
        for record in data
        if isinstance(record, dict)
    ]


def scrapeDraftRecords(
    year: str | int = "2025",
    output_format: str = "pandas",
    use_rich: bool | None = None,
) -> pd.DataFrame | pl.DataFrame:
    """
    Scrapes NHL draft records for a given season from NHL Records API.

    Parameters:
    - year (str or int): Season ID (e.g., "2024")
    - output_format (str): One of ["pandas", "polars"]

    Returns:
    - pd.DataFrame or pl.DataFrame: Draft records data with metadata in the specified format.
    """
    raw_data = getRecordsDraftData(year, use_rich=use_rich)
    return json_normalize(raw_data, output_format)


def getRecordsTeamDraftHistoryData(
    franchise: str | int = 1,
    use_rich: bool | None = None,
) -> list[dict]:
    """
    Scrapes NHL team draft history for a given franchise.

    Parameters:
    - franchise (str or int): Franchise ID

    Returns:
    - List[Dict]: Raw draft history records with metadata
    """
    franchise = str(franchise)
    url = build_nhl_records_team_draft_history_url(franchise)
    LOG.info(f"Fetching team draft history for franchise: {franchise} from {url}")

    try:
        response = fetch_json(url)

        # Normalize nested keys
        if isinstance(response, dict) and "data" in response:
            data = response["data"]
        elif isinstance(response, list):
            data = response
        else:
            data = [response]

    except Exception as e:
        raise RuntimeError(f"Error fetching team draft history: {e}")

    now = datetime.now(timezone.utc).isoformat()
    return [
        {**record, "scrapedOn": now, "source": "NHL Team Draft History API"}
        for record in data
        if isinstance(record, dict)
    ]


def scrapeTeamDraftHistory(
    franchise: str | int = 1,
    output_format: str = "pandas",
    use_rich: bool | None = None,
) -> pd.DataFrame | pl.DataFrame:
    """
    Scrapes NHL team draft history for a given franchise from NHL Records API.

    Parameters:
    - franchise (str or int): Franchise ID
    - output_format (str): One of ["pandas", "polars"]

    Returns:
    - pd.DataFrame or pl.DataFrame: Team draft history data with metadata in the specified format.
    """
    raw_data = getRecordsTeamDraftHistoryData(franchise, use_rich=use_rich)
    return json_normalize(raw_data, output_format)


def getCentralScoutingRankingsData(
    year: str | int,
    *,
    category: int | str = 1,
    use_rich: bool | None = None,
) -> list[dict[str, Any]]:
    """Fetch Central Scouting prospect rankings from the NHL draft rankings API."""
    del use_rich  # kept for consistency with the rest of the NHL scraper surface
    draft_year = _coerce_draft_year(year)
    category_id = _normalize_central_scouting_category(category)
    url = build_nhl_draft_rankings_url(draft_year, category_id)
    response = fetch_json(url)

    rankings = response.get("rankings", [])
    categories = response.get("categories", [])
    category_map = {int(item["id"]): item for item in categories if isinstance(item, dict) and "id" in item}
    category_payload = category_map.get(category_id, {})

    now = datetime.now(timezone.utc).isoformat()
    rows: list[dict[str, Any]] = []
    for rank_index, record in enumerate(rankings, start=1):
        if not isinstance(record, dict):
            continue
        rows.append(
            {
                **record,
                "rank": rank_index,
                "draftYear": response.get("draftYear", draft_year),
                "categoryId": response.get("categoryId", category_id),
                "categoryKey": response.get("categoryKey", category_payload.get("consumerKey")),
                "categoryName": category_payload.get("name", _CENTRAL_SCOUTING_CATEGORY_NAMES.get(category_id)),
                "availableDraftYears": response.get("draftYears", []),
                "availableCategories": categories,
                "scrapedOn": now,
                "source": "NHL Central Scouting API",
            }
        )
    return rows


def scrapeCentralScoutingRankings(
    year: str | int,
    *,
    category: int | str = 1,
    output_format: str = "pandas",
    use_rich: bool | None = None,
) -> pd.DataFrame | pl.DataFrame:
    """Return Central Scouting prospect rankings as a DataFrame."""
    raw_data = getCentralScoutingRankingsData(
        year=year,
        category=category,
        use_rich=use_rich,
    )
    return json_normalize(raw_data, output_format)
