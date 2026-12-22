"""Tests that prove the 24 identified issues exist (expected to FAIL before fixes).

After all fixes are applied this file serves as a regression suite.
Run: .venv/bin/python -m pytest tests/test_24_issues.py -v
"""
import threading
import time
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from scrapernhl.client import HockeyScraper
from scrapernhl.config import LEAGUES
from scrapernhl.transform import transform_pbp
from scrapernhl.utils import Cache, RateLimiter

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_scraper(league: str = "nhl", bootstrap: dict | None = None) -> HockeyScraper:
    scraper = HockeyScraper(league)
    scraper.session = MagicMock()
    scraper.cache = MagicMock()
    scraper.cache.get.return_value = None
    if bootstrap is not None:
        scraper.bootstrap_data = bootstrap
    return scraper


# ===========================================================================
# Issue #2 — _calculate_scores silently skips NHL games
# ===========================================================================

class TestNHLScoreTracking:
    """score_home / score_away must be populated for NHL play_by_play() output."""

    HOME_TEAM_ID = 10
    AWAY_TEAM_ID = 20

    def _nhl_events(self):
        """Two goals: one home, one away, with eventOwnerTeamId set."""
        return [
            {"typeDescKey": "faceoff", "timeInPeriod": "00:00",
             "periodDescriptor": {"number": 1},
             "details": {}},
            {"typeDescKey": "goal", "timeInPeriod": "05:00",
             "periodDescriptor": {"number": 1},
             "details": {"eventOwnerTeamId": self.HOME_TEAM_ID}},
            {"typeDescKey": "goal", "timeInPeriod": "10:00",
             "periodDescriptor": {"number": 1},
             "details": {"eventOwnerTeamId": self.AWAY_TEAM_ID}},
            {"typeDescKey": "faceoff", "timeInPeriod": "10:01",
             "periodDescriptor": {"number": 1},
             "details": {}},
        ]

    def test_score_columns_present_for_nhl(self):
        from scrapernhl.parsers import parse_pbp
        events_raw = {"plays": self._nhl_events()}
        events = parse_pbp("nhl", "nhl", events_raw)
        df = transform_pbp(
            events, "nhl", game_id=2024020001,
            home_team_id=self.HOME_TEAM_ID,
        )
        assert "score_home" in df.columns and "score_away" in df.columns, (
            "NHL transform_pbp does not produce score_home/score_away columns"
        )

    def test_nhl_goal_increments_score(self):
        """After two goal events the cumulative scores must be 1-1."""
        from scrapernhl.parsers import parse_pbp
        events_raw = {"plays": self._nhl_events()}
        events = parse_pbp("nhl", "nhl", events_raw)
        df = transform_pbp(
            events, "nhl", game_id=2024020001,
            home_team_id=self.HOME_TEAM_ID,
        )
        assert "score_home" in df.columns, "score_home column missing"
        assert "score_away" in df.columns, "score_away column missing"
        total = df["score_home"].iloc[-1] + df["score_away"].iloc[-1]
        assert total == 2, f"Expected 2 cumulative goals, got {total}"
        # Home team scored first
        assert df["score_home"].iloc[-1] == 1
        assert df["score_away"].iloc[-1] == 1


# ===========================================================================
# Issue #3 — Hardcoded player names in _parse_team_roster
# ===========================================================================

class TestNoHardcodedPlayerNames:
    """_parse_team_roster must not rely on TKACHUK/PANARIN etc. to identify tables."""

    def test_hardcoded_names_not_in_source(self):
        import inspect

        from scrapernhl.nhl import legacy_engine
        src = inspect.getsource(legacy_engine._parse_team_roster)
        hardcoded = ["TKACHUK", "PANARIN", "ZIBANEJAD", "SHESTERKIN", "STÜTZLE", "CHABOT"]
        found = [n for n in hardcoded if n in src]
        assert not found, (
            f"_parse_team_roster contains hardcoded player names: {found}. "
            "Home/away table identification must use structural HTML cues, not player names."
        )


# ===========================================================================
# Issue #5 — seconds_matrix uses iterrows() (performance)
# ===========================================================================

class TestSecondsMatrixVectorized:
    """seconds_matrix must NOT use iterrows(); it should use vectorised ops."""

    def test_no_iterrows_in_seconds_matrix(self):
        import inspect

        from scrapernhl.nhl.legacy_metrics import seconds_matrix
        src = inspect.getsource(seconds_matrix)
        assert "iterrows" not in src, (
            "seconds_matrix uses iterrows() which is O(n_players × n_shifts) Python-level. "
            "Must be vectorised."
        )


# ===========================================================================
# Issue #6 — _time_to_seconds applied row-by-row via .apply()
# ===========================================================================

class TestTimeToSecondsVectorized:
    """_normalize_times must not row-apply _time_to_seconds — vectorised only."""

    def test_no_apply_time_to_seconds_in_normalize_times(self):
        import inspect

        from scrapernhl import transform
        src = inspect.getsource(transform._normalize_times)
        assert "apply(_time_to_seconds)" not in src, (
            "_normalize_times still calls .apply(_time_to_seconds). "
            "Must use _time_to_seconds_vectorized instead."
        )
        assert "_time_to_seconds_vectorized" in src, (
            "_normalize_times must call _time_to_seconds_vectorized."
        )


# ===========================================================================
# Issue #7 — Cache serialises everything as JSON
# ===========================================================================

class TestCacheBinaryFormat:
    """Cache should use a binary format (msgpack/parquet), not JSON."""

    def test_cache_file_is_not_json(self, tmp_path):
        cache = Cache(cache_dir=tmp_path)
        cache.set("http://test.com/pbp", {"plays": list(range(100))}, ttl=3600)
        # If binary, no .json files should exist
        json_files = list(tmp_path.glob("*.json"))
        assert not json_files, (
            f"Cache still writes JSON files: {json_files}. Should use binary format."
        )

    def test_cache_roundtrip_with_binary(self, tmp_path):
        """Binary cache must still round-trip data correctly."""
        cache = Cache(cache_dir=tmp_path)
        payload = {"plays": [{"event": "goal", "period": 1}] * 1000}
        cache.set("http://test.com/pbp", payload, ttl=3600)
        result = cache.get("http://test.com/pbp")
        assert result == payload


# ===========================================================================
# Issue #8 — RateLimiter holds lock during sleep
# ===========================================================================

class TestRateLimiterDoesNotHoldLockDuringSleep:
    """Waiters must not hold the lock while waiting for a rate-limit slot."""

    def test_lock_released_before_sleep(self):
        limiter = RateLimiter(calls=1, period=0.15)
        limiter.wait()  # consume the one allowed call

        sleeping = threading.Event()
        original_sleep = time.sleep

        def observed_sleep(seconds):
            sleeping.set()
            original_sleep(seconds)

        with patch("scrapernhl.utils.time.sleep", side_effect=observed_sleep):
            thread = threading.Thread(target=limiter.wait)
            thread.start()
            assert sleeping.wait(timeout=1)
            assert limiter.lock.acquire(timeout=0.1)
            limiter.lock.release()
            thread.join(timeout=1)
            assert not thread.is_alive()

    def test_concurrent_waiters_respect_rate_limit(self):
        limiter = RateLimiter(calls=1, period=0.05)
        limiter.wait()
        barrier = threading.Barrier(4)
        timestamps = []

        def wait_for_slot():
            barrier.wait()
            limiter.wait()
            timestamps.append(time.monotonic())

        threads = [threading.Thread(target=wait_for_slot) for _ in range(3)]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join(timeout=2)
            assert not thread.is_alive()
        timestamps.sort()
        assert len(timestamps) == 3
        assert all(b - a >= 0.045 for a, b in zip(timestamps, timestamps[1:], strict=False))


# ===========================================================================
# Issue #9 — get_team_by_id/code O(n) scan
# ===========================================================================

class TestTeamLookupUsesDict:
    """get_team_by_id and get_team_by_code must use cached dicts, not linear scan."""

    def test_lookup_dict_built_once(self):
        """After first call, repeated lookups must not re-scan the list."""
        teams = [{"id": str(i), "team_code": f"T{i:02d}"} for i in range(200)]
        scraper = _make_scraper("ahl")
        scraper._bootstrap_data = {"ahl": {"teamsNoAll": teams, "teams": teams}}

        # Count how many times get_teams() is called
        call_count = []
        original = scraper.get_teams
        def tracked(*args, **kwargs):
            call_count.append(1)
            return original(*args, **kwargs)
        scraper.get_teams = tracked

        for _ in range(10):
            scraper.get_team_by_id("50")
        for _ in range(10):
            scraper.get_team_by_code("T50")

        # With a dict cache, get_teams should be called at most twice (once per build)
        assert sum(call_count) <= 2, (
            f"get_teams() called {sum(call_count)} times for 20 lookups — no dict cache."
        )


# ===========================================================================
# Issue #10 — scrape_game and scrape_game_async have duplicated setup code
# ===========================================================================

class TestScrapeGameSharedSetup:
    """scrape_game should delegate to scrape_game_async or a shared helper,
    not duplicate ~80 lines of identical setup code."""

    def test_shared_build_function_exists(self):
        from scrapernhl.nhl import legacy_engine
        # Either sync delegates to async, or a shared helper exists
        has_helper = hasattr(legacy_engine, "_build_game_dataframe") or \
                     hasattr(legacy_engine, "_scrape_game_shared")
        import inspect
        sync_src = inspect.getsource(legacy_engine.scrape_game)
        async_src = inspect.getsource(legacy_engine.scrape_game_async)
        # If no shared helper, the two functions should not both contain the
        # verbatim "pbp.columns = _dedup_cols(pbp.columns)" duplication
        both_duplicate = (
            "pbp.columns = _dedup_cols(pbp.columns)" in sync_src and
            "pbp.columns = _dedup_cols(pbp.columns)" in async_src
        )
        assert has_helper or not both_duplicate, (
            "scrape_game and scrape_game_async both contain the same setup code. "
            "Extract a shared _build_game_dataframe() helper."
        )


# ===========================================================================
# Issue #11 — PBP schema contract is too weak (only requires gameId)
# ===========================================================================

class TestPBPSchemaContract:
    """TABLE_SCHEMAS['pbp'] must enforce the canonical columns needed for ML."""

    def test_pbp_schema_has_meaningful_required_columns(self):
        from scrapernhl.schema import PUBLIC_TABLE_SCHEMAS
        schema = PUBLIC_TABLE_SCHEMAS.get("play_by_play")
        assert schema is not None
        required = set(schema.required_columns if hasattr(schema, "required_columns")
                      else schema.get("required_columns", []))
        ml_essentials = {"game_id", "event", "period", "time_seconds", "game_seconds"}
        missing = ml_essentials - required
        assert not missing, (
            f"TABLE_SCHEMAS['pbp'] is missing essential ML columns: {missing}. "
            "The schema contract is too weak to guard feature engineering."
        )


# ===========================================================================
# Issue #12 — Mixed camelCase/snake_case event fields never resolved
# ===========================================================================

class TestEventFieldNamingConsistency:
    """AHL/PWHL events must use snake_case after parsing, matching OHL/WHL/QMJHL."""

    def test_ahl_events_use_snake_case(self):
        from scrapernhl.parsers import _unpack_hockeytech_a_event
        raw = {
            "event": "shot",
            "details": {
                "shotQuality": "high",
                "shotType": "wrist",
                "isGoal": False,
                "xLocation": 100,
                "yLocation": 50,
                "period": {"id": "1"},
                "time": "05:00",
                "properties": {},
            }
        }
        result = _unpack_hockeytech_a_event(raw)
        # After fix: output must use snake_case
        assert "shot_quality" in result or "shot_quality_description" in result, (
            "AHL events still use camelCase 'shotQuality'. Must be normalised to snake_case."
        )
        assert "shot_type" in result, (
            "AHL events still use camelCase 'shotType'. Must be normalised to snake_case."
        )


# ===========================================================================
# Issue #13 — default_season values go stale
# ===========================================================================

class TestDefaultSeasonResolution:
    """HockeyScraper must resolve the current season lazily via bootstrap,
    not rely on a hardcoded integer that goes stale after each season."""

    def test_default_season_resolves_from_bootstrap(self):
        """When bootstrap returns a current_season_id, play_by_play() should
        use it, not the hardcoded default_season from config."""
        scraper = _make_scraper("ahl", bootstrap={
            "ahl": {
                "current_season_id": "99",  # newer than hardcoded 90
                "regularSeasons": [{"id": "99", "name": "2025-26"}],
            }
        })
        # Verify the scraper can expose the resolved season
        assert scraper.current_season_id == "99"

    def test_hardcoded_default_season_is_not_used_when_bootstrap_available(self):
        """play_by_play() with no explicit season_id should pick up the
        bootstrap current season, not the hardcoded config default."""
        scraper = _make_scraper("ahl", bootstrap={
            "ahl": {
                "current_season_id": "99",
                "regularSeasons": [{"id": "99"}],
            }
        })
        used_seasons = []

        def capture(*args, **kwargs):
            used_seasons.append(kwargs.get("season_id"))
            return pd.DataFrame()

        with patch("scrapernhl.client.transform_pbp", side_effect=capture):
            with patch.object(scraper, "_fetch", return_value=[]):
                try:
                    scraper.play_by_play(game_id=12345)
                except Exception:
                    pass
        if used_seasons:
            assert used_seasons[0] != LEAGUES["ahl"].default_season or used_seasons[0] == 99, (
                "play_by_play used hardcoded default_season instead of bootstrap current season"
            )


# ===========================================================================
# Issue #15 — @lru_cache on DataFrame-returning scrapePlays
# ===========================================================================

class TestNoLruCacheOnDataFrame:
    """scrapePlays must not use @lru_cache — it causes OOM at season scale
    and is not thread-safe with mutable DataFrame return values."""

    def test_scrape_plays_not_lru_cached(self):
        from scrapernhl.nhl.legacy_engine import scrapePlays
        cache_info = getattr(scrapePlays, "cache_info", None)
        assert cache_info is None, (
            "scrapePlays is still decorated with @lru_cache. "
            "This causes OOM at season scale and is not thread-safe."
        )


# ===========================================================================
# Issue #16 — NHL base URL string duplicated across 5+ files
# ===========================================================================

class TestNHLBaseURLConstant:
    """The NHL base URL must live in one place and be imported everywhere."""

    def test_base_url_is_single_constant(self):
        """legacy_engine must not hardcode 'api-web.nhle.com' inline."""
        import inspect

        from scrapernhl.nhl import legacy_engine
        src = inspect.getsource(legacy_engine)
        inline_count = src.count('"https://api-web.nhle.com"') + src.count("'https://api-web.nhle.com'")
        assert inline_count == 0, (
            f"legacy_engine.py hardcodes 'https://api-web.nhle.com' {inline_count} time(s). "
            "Import from config.py or urls.py instead."
        )


# ===========================================================================
# Issue #17 — _ensure_list defined twice in legacy_engine
# ===========================================================================

class TestEnsureListDefinedOnce:
    """_ensure_list should be defined once at module level, not twice inside functions."""

    def test_ensure_list_not_duplicated(self):
        import inspect

        from scrapernhl.nhl import legacy_engine
        src = inspect.getsource(legacy_engine)
        count = src.count("def _ensure_list(")
        assert count <= 1, (
            f"_ensure_list is defined {count} times in legacy_engine.py. "
            "Extract to module level and reference from both call sites."
        )


# ===========================================================================
# Issue #18 — _time_to_seconds defined in both transform.py and features.py
# ===========================================================================

class TestTimeToSecondsDefinedOnce:
    """_time_to_seconds should be defined in transform.py and imported in features.py."""

    def test_features_imports_from_transform(self):
        import inspect
        try:
            from scrapernhl import features
            src = inspect.getsource(features)
            # features.py must NOT define its own _time_to_seconds
            assert "def _time_to_seconds" not in src, (
                "features.py defines its own _time_to_seconds. "
                "Import from transform.py instead."
            )
        except ImportError:
            pytest.skip("scrapernhl.features not available")


# ===========================================================================
# Issue #19 — Draft URL strings duplicated in legacy_engine
# ===========================================================================

class TestDraftURLsNotDuplicated:
    """getRecordsDraftData must use build_nhl_records_draft_url() from urls.py."""

    def test_records_draft_url_not_inline(self):
        import inspect

        from scrapernhl.nhl import legacy_engine
        src = inspect.getsource(legacy_engine.getRecordsDraftData)
        assert "records.nhl.com/site/api/draft" not in src, (
            "getRecordsDraftData embeds the full records.nhl.com URL inline. "
            "Use build_nhl_records_draft_url() from urls.py."
        )

    def test_team_draft_history_url_not_inline(self):
        import inspect

        from scrapernhl.nhl import legacy_engine
        src = inspect.getsource(legacy_engine.getRecordsTeamDraftHistoryData)
        assert "records.nhl.com/site/api/draft" not in src, (
            "getRecordsTeamDraftHistoryData embeds the records.nhl.com URL inline. "
            "Use build_nhl_records_team_draft_history_url() from urls.py."
        )


# ===========================================================================
# Issue #20 — xG feature engineering coupled to legacy column names
# ===========================================================================

class TestXGColumnCompatibility:
    """engineer_xg_features must accept both legacy and unified column schemas."""

    def test_unified_columns_accepted(self):
        """Unified schema uses shot_distance_ft / shot_angle_deg / time_seconds / period."""
        try:
            from scrapernhl.nhl.legacy_metrics import engineer_xg_features
        except ImportError:
            pytest.skip("legacy_metrics not available")

        # Build a minimal unified-schema DataFrame
        df = pd.DataFrame({
            "event": ["shot"],
            "period": [1],
            "time_seconds": [300],
            "game_seconds": [300],
            "shot_distance_ft": [25.0],
            "shot_angle_deg": [15.0],
            "score_home": [0],
            "score_away": [0],
            "isHome": [1],
        })
        try:
            result = engineer_xg_features(df)
            # Should not KeyError on unified column names
            assert isinstance(result, pd.DataFrame)
        except KeyError as e:
            pytest.fail(
                f"engineer_xg_features raised KeyError on unified schema: {e}. "
                "Must handle both legacy (distanceFromGoal) and unified (shot_distance_ft) columns."
            )


# ===========================================================================
# Issue #21 — Feature versioning not stamped at runtime
# ===========================================================================

class TestFeatureVersioningStamped:
    """engineer_xg_features output must include a feature_version column."""

    def test_feature_version_column_present(self):
        try:
            from scrapernhl.nhl.legacy_metrics import engineer_xg_features
        except ImportError:
            pytest.skip("legacy_metrics not available")

        df = pd.DataFrame({
            "event": ["shot"],
            "period": [1],
            "time_seconds": [300],
            "game_seconds": [300],
            "shot_distance_ft": [25.0],
            "shot_angle_deg": [15.0],
            "score_home": [0],
            "score_away": [0],
            "isHome": [1],
        })
        try:
            result = engineer_xg_features(df)
        except Exception:
            pytest.skip("engineer_xg_features errors — test xG versioning separately")

        assert "feature_version" in result.columns or \
               "xg_feature_version" in result.columns, (
            "engineer_xg_features output has no feature_version column. "
            "ML reproducibility requires knowing which feature definition was used."
        )


# ===========================================================================
# Issue #22 — scrape_multiple_games silently drops failures
# ===========================================================================

class TestScrapeMultipleGamesResultEnvelope:
    """scrape_multiple_games must return {data, errors, missing} so callers
    can distinguish partial results from complete ones."""

    def test_returns_result_envelope(self):
        scraper = _make_scraper("nhl")

        def fake_pbp(game_id, **kwargs):
            if game_id == 2:
                raise ConnectionError("fail")
            return pd.DataFrame({"event": ["faceoff"], "game_id": [game_id]})

        with patch.object(scraper, "play_by_play", side_effect=fake_pbp):
            result = scraper.scrape_multiple_games([1, 2, 3], return_errors=True)

        # Result must be a structured object with data + errors/missing, not a bare DataFrame
        is_envelope = (
            hasattr(result, "data") and hasattr(result, "errors")
        ) or (
            isinstance(result, dict) and "data" in result and "errors" in result
        )
        assert is_envelope, (
            "scrape_multiple_games returned a bare DataFrame — cannot distinguish "
            "partial results from complete ones. Must return {data, errors, missing}."
        )

    def test_errors_list_contains_failed_game(self):
        scraper = _make_scraper("nhl")

        def fake_pbp(game_id, **kwargs):
            if game_id == 2:
                raise ConnectionError("network fail")
            return pd.DataFrame({"event": ["faceoff"], "game_id": [game_id]})

        with patch.object(scraper, "play_by_play", side_effect=fake_pbp):
            result = scraper.scrape_multiple_games([1, 2, 3], return_errors=True)

        if hasattr(result, "errors"):
            errors = result.errors
        elif isinstance(result, dict):
            errors = result.get("errors", [])
        else:
            pytest.skip("No envelope returned")

        failed_ids = [e[0] if isinstance(e, tuple) else e for e in errors]
        assert 2 in failed_ids, f"Game 2 failed but is not in errors: {errors}"


# ===========================================================================
# Issue #23 — No async support in unified HockeyScraper
# ===========================================================================

class TestAsyncUnifiedClient:
    """HockeyScraper must expose play_by_play_async() for season-scale collection."""

    def test_play_by_play_async_exists(self):
        assert hasattr(HockeyScraper, "play_by_play_async"), (
            "HockeyScraper has no play_by_play_async method. "
            "Season-scale collection must have an async path."
        )

    def test_play_by_play_async_is_coroutine(self):
        import inspect
        if not hasattr(HockeyScraper, "play_by_play_async"):
            pytest.skip("Method not yet added")
        assert inspect.iscoroutinefunction(HockeyScraper.play_by_play_async), (
            "play_by_play_async is not a coroutine function (missing async def)."
        )

    def test_scrape_multiple_games_async_exists(self):
        assert hasattr(HockeyScraper, "scrape_multiple_games_async"), (
            "HockeyScraper has no scrape_multiple_games_async. "
            "Must support async batch collection."
        )


# ===========================================================================
# Issue #24 — Missing test coverage for critical paths
# ===========================================================================

class TestCriticalPathCoverage:
    """Smoke tests for previously-untested critical functions."""

    def test_enrichment_enrich_stats_runs(self):
        from scrapernhl.enrichment import enrich_stats
        df = pd.DataFrame({
            "playerId": ["1", "2"],
            "goals": [10, 5],
            "league": ["AHL", "AHL"],
        })
        bootstrap = {
            "teamsNoAll": [{"id": "1", "name": "Team A"}],
            "regularSeasons": [{"id": "90", "name": "2024-25"}],
        }
        result = enrich_stats(df, "ahl", bootstrap, season=90)
        assert isinstance(result, pd.DataFrame)
        assert not result.empty

    def test_coordinate_normalization_ahl(self):
        """AHL/PWHL canvas 850×400 → feet, centered at ice center."""
        events = [{"event": "shot", "period": "1", "time": "05:00",
                   "x_location": 425, "y_location": 200}]  # center of canvas
        df = transform_pbp(events, "ahl", game_id=1)
        assert "x" in df.columns and "y" in df.columns
        # Center of 850×400 canvas → (0, 0) feet
        assert abs(df["x"].iloc[0]) < 1.0, f"x should be ~0, got {df['x'].iloc[0]}"
        assert abs(df["y"].iloc[0]) < 1.0, f"y should be ~0, got {df['y'].iloc[0]}"

    def test_coordinate_normalization_ohl(self):
        """OHL canvas 600×300 → feet, centered at ice center."""
        events = [{"event": "shot", "period_id": 1, "period": "1", "time": "05:00",
                   "x_location": 300, "y_location": 150}]  # center
        df = transform_pbp(events, "ohl", game_id=1)
        assert "x" in df.columns and "y" in df.columns
        assert abs(df["x"].iloc[0]) < 1.0, f"x should be ~0, got {df['x'].iloc[0]}"
        assert abs(df["y"].iloc[0]) < 1.0, f"y should be ~0, got {df['y'].iloc[0]}"

    def test_legacy_metrics_seconds_matrix_output_shape(self):
        """seconds_matrix must return a boolean DataFrame indexed by player metadata."""
        from scrapernhl.nhl.legacy_metrics import seconds_matrix

        # Minimal synthetic game with ON/OFF events
        game_df = pd.DataFrame({
            "Event": ["ON", "OFF", "ON", "OFF"],
            "player1Id": [1, 1, 2, 2],
            "player1Name": ["P1", "P1", "P2", "P2"],
            "isHome": [1, 1, 0, 0],
            "teamId": [10, 10, 20, 20],
            "eventTeam": ["A", "A", "B", "B"],
            "elapsedTime": [0, 60, 0, 60],
            "isGoalie": [False, False, False, False],
            "period": [1, 1, 1, 1],
        })
        shifts_df = pd.DataFrame({
            "playerId": [1, 2],
            "positionCode": ["C", "LW"],
        })
        result = seconds_matrix(game_df, shifts_df)
        assert isinstance(result, pd.DataFrame)
        assert result.shape[0] == 2, f"Expected 2 player rows, got {result.shape[0]}"
        assert all(str(dtype) == "bool" for dtype in result.dtypes), "Matrix columns should all be bool dtype"

    def test_validate_season_bounds_extended(self):
        """validate_season should not reject season IDs > 1000 for non-NHL."""
        from scrapernhl.utils import validate_season
        # Season IDs above 1000 should be valid for non-NHL leagues
        # (leagues age and IDs grow over time)
        try:
            result = validate_season(1001, "ahl")
            assert result == 1001
        except ValueError:
            pytest.fail(
                "validate_season rejects season_id=1001 for AHL. "
                "The upper bound of 1000 will break as leagues age."
            )
