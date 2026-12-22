"""Dataset-oriented helper functions used by the HockeyScraper facade."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import pandas as pd

from .core.logging_config import get_logger
from .dataset import GameBundle, build_historical_table
from .exceptions import BatchScrapeError
from .features import TrainingDataset, build_training_dataset

LOG = get_logger(__name__)


def scrape_game_bundle(
    scraper: Any,
    game_id: int | str,
    add_goal_replay: bool = False,
    include_replay_features: bool = False,
) -> GameBundle:
    game_id_str = str(game_id)
    if scraper.league == "nhl":
        from .nhl.stages import build_nhl_game_bundle

        return build_nhl_game_bundle(
            scraper,
            game_id_str,
            add_goal_replay=add_goal_replay,
            include_replay_features=include_replay_features,
        )

    pbp = scraper.play_by_play(game_id_str)
    return GameBundle(
        league=scraper.league,
        game_id=game_id_str,
        tables={"pbp": pbp},
        metadata={
            "league": scraper.league,
            "game_id": game_id_str,
            "schema_version": "1",
        },
    )


def scrape_game_bundles(
    scraper: Any,
    game_ids: Iterable[int | str],
    max_workers: int = 4,
    strict: bool = False,
    **kwargs: Any,
) -> list[GameBundle]:
    bundles: list[GameBundle] = []
    failed: list[tuple[str, Exception]] = []
    game_id_list = [str(game_id) for game_id in game_ids]

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_id = {
            executor.submit(scraper.scrape_game_bundle, game_id, **kwargs): game_id
            for game_id in game_id_list
        }
        for future in as_completed(future_to_id):
            game_id = future_to_id[future]
            try:
                bundle = future.result()
                if strict and ("pbp" not in bundle.tables or bundle.table("pbp").empty):
                    raise ValueError(f"Game {game_id} has no play-by-play data")
                bundles.append(bundle)
            except Exception as exc:
                LOG.warning("Failed to build bundle for game %s: %s", game_id, exc)
                failed.append((game_id, exc))

    if failed:
        LOG.warning("%d/%d bundles failed: %s", len(failed), len(game_id_list), [gid for gid, _ in failed])
        if strict:
            raise BatchScrapeError(failed)

    bundles.sort(key=lambda bundle: bundle.game_id)
    return bundles


def scrape_historical_dataset(
    scraper: Any,
    game_ids: Iterable[int | str],
    table: str = "pbp",
    engine: str = "pandas",
    **kwargs: Any,
) -> pd.DataFrame | Any:
    bundles = scraper.scrape_game_bundles(game_ids, **kwargs)
    return build_historical_table(bundles, table=table, engine=engine)


def scrape_training_dataset(
    scraper: Any,
    game_ids: Iterable[int | str],
    *,
    feature_sets: list[str] | None = None,
    target: str = "is_goal_event",
    include_replay: bool = False,
    engine: str = "pandas",
    **kwargs: Any,
) -> TrainingDataset:
    bundles = scraper.scrape_game_bundles(game_ids, **kwargs)
    return build_training_dataset(
        bundles,
        feature_sets=feature_sets,
        target=target,
        include_replay=include_replay,
        engine=engine,
    )


async def scrape_game_bundle_async(
    scraper: Any,
    game_id: int | str,
    add_goal_replay: bool = False,
    include_replay_features: bool = False,
) -> GameBundle:
    return await asyncio.to_thread(
        scrape_game_bundle,
        scraper,
        game_id,
        add_goal_replay=add_goal_replay,
        include_replay_features=include_replay_features,
    )


async def scrape_game_bundles_async(
    scraper: Any,
    game_ids: Iterable[int | str],
    add_goal_replay: bool = False,
    include_replay_features: bool = False,
    concurrency: int = 4,
) -> list[GameBundle]:
    if concurrency < 1:
        raise ValueError("concurrency must be positive")
    semaphore = asyncio.Semaphore(concurrency)

    async def collect(game_id: int | str) -> GameBundle:
        async with semaphore:
            return await scrape_game_bundle_async(
                scraper,
                game_id,
                add_goal_replay=add_goal_replay,
                include_replay_features=include_replay_features,
            )

    tasks = [
        collect(game_id)
        for game_id in game_ids
    ]
    return list(await asyncio.gather(*tasks))


async def scrape_historical_dataset_async(
    scraper: Any,
    game_ids: Iterable[int | str],
    table: str = "pbp",
    engine: str = "pandas",
    add_goal_replay: bool = False,
    include_replay_features: bool = False,
    concurrency: int = 4,
) -> pd.DataFrame | Any:
    bundles = await scraper.scrape_game_bundles_async(
        game_ids,
        add_goal_replay=add_goal_replay,
        include_replay_features=include_replay_features,
        concurrency=concurrency,
    )
    return build_historical_table(bundles, table=table, engine=engine)


async def scrape_training_dataset_async(
    scraper: Any,
    game_ids: Iterable[int | str],
    *,
    feature_sets: list[str] | None = None,
    target: str = "is_goal_event",
    include_replay: bool = False,
    engine: str = "pandas",
    add_goal_replay: bool = False,
    include_replay_features: bool = False,
    concurrency: int = 4,
) -> TrainingDataset:
    bundles = await scraper.scrape_game_bundles_async(
        game_ids,
        add_goal_replay=add_goal_replay,
        include_replay_features=include_replay_features,
        concurrency=concurrency,
    )
    return build_training_dataset(
        bundles,
        feature_sets=feature_sets,
        target=target,
        include_replay=include_replay,
        engine=engine,
    )
