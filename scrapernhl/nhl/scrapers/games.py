"""NHL game and play-by-play data scrapers."""

import logging
import time
from datetime import datetime, timezone
from functools import lru_cache

import pandas as pd
import polars as pl
import requests

from scrapernhl.core.http import DEFAULT_HEADERS, DEFAULT_TIMEOUT, fetch_json
from scrapernhl.core.progress import create_progress_bar, get_console
from scrapernhl.core.utils import json_normalize
from scrapernhl.exceptions import APIError

LOG = logging.getLogger(__name__)

# Session for special requests (goal replay data)
SESSION = requests.Session()


def convert_json_to_goal_url(json_url: str) -> str:
    """Convert a JSON URL to the NHL goal replay URL."""
    parts = json_url.split('/')
    game_id = parts[-2]
    event_id = parts[-1].replace('ev', '').replace('.json', '')
    return f"https://www.nhl.com/ppt-replay/goal/{game_id}/{event_id}"


def getGoalReplayData(json_url: str, *, strict: bool = False) -> list[dict]:
    """
    Fetch NHL goal replay data.

    Args:
        json_url (str): The URL of the JSON file containing goal data.

    Returns:
        list[dict]: A list of dictionaries containing goal replay data.
    """
    goal_url = convert_json_to_goal_url(json_url)

    # Custom headers to simulate a browser request
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Referer": goal_url,
        "Origin": "https://www.nhl.com",
    }

    # Make the request
    response = SESSION.get(json_url, headers={**DEFAULT_HEADERS, **headers}, timeout=DEFAULT_TIMEOUT)
    if response.status_code != 200:
        message = f"Goal replay request failed for {json_url}: HTTP {response.status_code}"
        if strict:
            raise APIError(message, status_code=response.status_code)
        LOG.warning(message)
        return []
    return response.json()


def getGameData(
    game: str | int,
    addGoalReplayData: bool = False,
    use_rich: bool | None = None,
) -> dict:
    """
    Scrape NHL play-by-play data and enrich with metadata.

    Parameters:
    - game (str or int): Game ID
    - addGoalReplayData (bool): Whether to fetch goal replay data for goals

    Returns:
    - Dict: Complete game data with enriched plays
    """
    game = str(game)
    url = f"https://api-web.nhle.com/v1/gamecenter/{game}/play-by-play"
    now = datetime.now(timezone.utc).isoformat()
    data = {}

    try:
        response = fetch_json(url)
        if not isinstance(response, dict) or not response:
            raise ValueError(f"Unexpected response format: {response}")

        data = response
        extra_keys = ['gameDate', 'gameType', 'startTimeUTC', 'easternUTCOffset', 'venueUTCOffset']

        enriched_plays = []
        for play in data.get('plays', []):
            ppt_data = None
            if addGoalReplayData and play.get('pptReplayUrl'):
                ppt_data = getGoalReplayData(play['pptReplayUrl'])

            enriched_play = {
                **play,
                'pptReplayData': ppt_data,
                'gameId': data.get('id'),
                'venue': data.get('venue', {}).get('default'),
                'venueLocation': data.get('venueLocation', {}).get('default'),
                'scrapedOn': now,
                'source': 'NHL Play-by-Play API',
                **{key: data.get(key) for key in extra_keys}
            }
            enriched_plays.append(enriched_play)

        data['plays'] = enriched_plays

    except Exception as e:
        raise RuntimeError(f"Error fetching play-by-play data: {e}")

    data['scrapedOn'] = now
    data['source'] = 'NHL Play-by-Play API'
    return data


@lru_cache(maxsize=1000)
def scrapePlays(
    game: str | int,
    addGoalReplayData: bool = False,
    output_format: str = "pandas",
    use_rich: bool | None = None,
) -> pd.DataFrame | pl.DataFrame:
    """
    Scrapes NHL game data from API for a given game ID.

    Parameters:
    - game (str or int): Game ID
    - addGoalReplayData (bool): Whether to fetch goal replay data
    - output_format (str): One of ["pandas", "polars"]

    Returns:
    - pd.DataFrame or pl.DataFrame: Play-by-play data including enriched play records with metadata in the specified format.
    """
    raw_data = getGameData(game, addGoalReplayData, use_rich=use_rich)
    plays = raw_data.get('plays', [])
    return json_normalize(plays, output_format)


def scrapeMultipleGames(
    game_ids: list[str | int],
    addGoalReplayData: bool = False,
    output_format: str = "pandas",
    show_progress: bool = True,
    use_rich: bool | None = None,
    max_retries: int = 1,
    retry_delay: float = 1.0,
) -> pd.DataFrame | pl.DataFrame:
    """
    Scrape multiple games with progress tracking.

    Parameters:
    - game_ids: List of game IDs to scrape
    - addGoalReplayData: Whether to fetch goal replay data
    - output_format: One of ["pandas", "polars"]
    - show_progress: Whether to show progress bar

    Returns:
    - Combined DataFrame with all games' play-by-play data

    Examples:
        >>> game_ids = [2023020001, 2023020002, 2023020003]
        >>> df = scrapeMultipleGames(game_ids)
        >>> print(f"Scraped {len(df)} plays from {df['gameId'].nunique()} games")
    """
    all_plays = []
    console = get_console(use_rich=use_rich)

    def _scrape_with_retry(game_id: str | int) -> pd.DataFrame | pl.DataFrame:
        for attempt in range(1, max_retries + 2):
            try:
                return scrapePlays(game_id, addGoalReplayData, output_format, use_rich=use_rich)
            except Exception as exc:
                if attempt > max_retries:
                    raise
                wait_seconds = retry_delay * attempt if retry_delay > 0 else 0
                console.print_warning(
                    f"Retrying game {game_id} after transient error "
                    f"(attempt {attempt}/{max_retries + 1}): {exc}"
                )
                if wait_seconds > 0:
                    time.sleep(wait_seconds)

    if show_progress:
        with create_progress_bar(use_rich=use_rich) as progress:
            task = progress.add_task(
                "[cyan]Scraping games...",
                total=len(game_ids)
            )

            for game_id in game_ids:
                try:
                    plays_df = _scrape_with_retry(game_id)
                    all_plays.append(plays_df)
                    progress.update(task, advance=1)
                except Exception as e:
                    console.print_error(f"Failed to scrape game {game_id}: {e}")
                    progress.update(task, advance=1)
    else:
        for game_id in game_ids:
            try:
                plays_df = _scrape_with_retry(game_id)
                all_plays.append(plays_df)
            except Exception as e:
                console.print_error(f"Failed to scrape game {game_id}: {e}")

    # Combine all dataframes
    if not all_plays:
        console.print_warning("No games successfully scraped")
        if output_format == "polars":
            return pl.DataFrame()
        return pd.DataFrame()

    if output_format == "polars":
        combined = pl.concat(all_plays, how="vertical")
    else:
        combined = pd.concat(all_plays, ignore_index=True)

    console.print_success(
        f"Successfully scraped {len(combined)} plays from {len(all_plays)}/{len(game_ids)} games"
    )

    return combined
