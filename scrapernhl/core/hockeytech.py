"""
Generic HockeyTech/LeagueStat API Scraper

This module provides a unified interface for scraping play-by-play data from leagues
that use the HockeyTech/LeagueStat platform:
- QMJHL (Quebec Major Junior Hockey League)
- OHL (Ontario Hockey League)
- WHL (Western Hockey League)
- AHL (American Hockey League)
- PWHL (Professional Women's Hockey League)

All these leagues use the same API structure with different client codes and keys.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, cast

import pandas as pd
import requests

from scrapernhl.config import LEAGUES, LeagueConfig, LeagueType
from scrapernhl.parsers import parse_pbp
from scrapernhl.transform import transform_pbp
from scrapernhl.urls import build_pbp_url
from scrapernhl.utils import clean_jsonp

HOCKEYTECH_LEAGUES: tuple[LeagueType, ...] = ("ahl", "pwhl", "ohl", "whl", "qmjhl")

# Backward-compatible public name.  Values are the canonical LeagueConfig
# objects from scrapernhl.config, not a second local config model.
LEAGUE_CONFIGS: dict[LeagueType, LeagueConfig] = {
    league: LEAGUES[league]
    for league in HOCKEYTECH_LEAGUES
}


def _normalize_league(league: str) -> LeagueType:
    normalized = league.lower()
    if normalized not in LEAGUE_CONFIGS:
        raise ValueError(
            f"Unsupported league: {league}. "
            f"Supported leagues: {', '.join(LEAGUE_CONFIGS.keys())}"
        )
    return cast(LeagueType, normalized)


def _pbp_url(league: LeagueType, game_id: int, lang: str) -> str:
    url = build_pbp_url(league, LEAGUE_CONFIGS[league], game_id)
    if lang != "en":
        url = url.replace("&lang=en", f"&lang={lang}")
    return url


def get_api_events(
    game_id: int,
    league: str = "qmjhl",
    timeout: int = 10,
    lang: str = "en"
) -> list[dict[str, Any]]:
    """
    Fetch raw event data from HockeyTech API for any supported league.

    Args:
        game_id: The unique identifier for the game
        league: League code ('qmjhl', 'ohl', 'whl', 'ahl', 'pwhl')
        timeout: Request timeout in seconds (default: 10)
        lang: Language code ('en' or 'fr')

    Returns:
        Dictionary containing play-by-play event data

    Raises:
        ValueError: If league is not supported
        requests.RequestException: If the API request fails
        KeyError: If the response format is unexpected

    Example:
        >>> events = get_api_events(31171, league='qmjhl')
        >>> events = get_api_events(28528, league='ohl')
        >>> events = get_api_events(1028297, league='ahl')
    """
    league_type = _normalize_league(league)
    config = LEAGUE_CONFIGS[league_type]
    url = _pbp_url(league_type, game_id, lang)

    try:
        response = requests.get(url, timeout=timeout)
        response.raise_for_status()
        text = clean_jsonp(response.text)
        data = json.loads(text) if text else {}
        return parse_pbp(league_type, config.pbp_style, data)

    except requests.RequestException as e:
        raise requests.RequestException(
            f"Failed to fetch {league_type.upper()} game {game_id}: {e}"
        )
    except (KeyError, json.JSONDecodeError) as e:
        raise KeyError(
            f"Unexpected API response format for {league_type.upper()} game {game_id}: {e}"
        )


def scrape_game(
    game_id: int,
    league: str = "qmjhl",
    nhlify: bool = True,
    clean_fn: Callable[..., pd.DataFrame] | None = None,
    timeout: int = 30,
    lang: str = "en"
) -> pd.DataFrame:
    """
    Fetch and clean play-by-play data for any HockeyTech league.

    Args:
        game_id: The unique identifier for the game
        league: League code ('qmjhl', 'ohl', 'whl', 'ahl', 'pwhl')
        nhlify: If True, merge shot+goal rows into single rows (NHL-style)
        clean_fn: Optional custom cleaning function. If None, uses default cleaning.
        timeout: Maximum time to wait for page load in seconds
        lang: Language code ('en' or 'fr')

    Returns:
        Cleaned DataFrame with play-by-play event data ready for analysis

    Example:
        >>> # QMJHL game
        >>> df = scrape_game(31171, league='qmjhl')
        >>>
        >>> # OHL game
        >>> df = scrape_game(28528, league='ohl')
        >>>
        >>> # AHL game with custom cleaning
        >>> from scrapernhl.ahl.scrapers.games import clean_pbp as ahl_clean
        >>> df = scrape_game(1028297, league='ahl', clean_fn=ahl_clean)
    """
    # Fetch raw data
    league_type = _normalize_league(league)
    data = get_api_events(game_id, league_type, timeout, lang)

    # Apply cleaning function
    if clean_fn is not None:
        df = pd.DataFrame(data)
        df["game_id"] = int(game_id)
        df["league"] = league_type.upper()
        df = clean_fn(df, nhlify=nhlify)
    else:
        df = transform_pbp(data, league_type, nhlify=nhlify, game_id=int(game_id))

    return df


def get_league_config(league: str) -> LeagueConfig:
    """
    Get the configuration for a specific league.

    Args:
        league: League code ('qmjhl', 'ohl', 'whl', 'ahl', 'pwhl')

    Returns:
        LeagueConfig object

    Raises:
        ValueError: If league is not supported
    """
    return LEAGUE_CONFIGS[_normalize_league(league)]


__all__ = [
    'LeagueConfig',
    'LEAGUE_CONFIGS',
    'get_api_events',
    'scrape_game',
    'get_league_config',
]
