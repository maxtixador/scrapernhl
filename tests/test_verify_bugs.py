"""Tests that verify reported bugs are fixed."""
import hashlib
import time
import warnings
from unittest.mock import patch

import pandas as pd

from scrapernhl.config import LEAGUES
from scrapernhl.core import hockeytech
from scrapernhl.transform import _time_to_seconds
from scrapernhl.urls import build_stats_url
from scrapernhl.utils import Cache

# ---------------------------------------------------------------------------
# Fix 1: Cache now logs warnings instead of silently swallowing exceptions
# ---------------------------------------------------------------------------

class TestCacheLogsOnFailure:
    def test_corrupted_cache_file_logs_warning(self, tmp_path, scrapernhl_caplog):
        cache = Cache(cache_dir=tmp_path)
        key = "http://example.com/test"
        key_hash = hashlib.md5(key.encode()).hexdigest()
        (tmp_path / f"{key_hash}.json").write_text("NOT VALID JSON {{{")

        result = cache.get(key)

        assert result is None
        assert any("Cache read failed" in r.message for r in scrapernhl_caplog.records)

    def test_cache_write_failure_logs_warning(self, tmp_path, scrapernhl_caplog):
        cache = Cache(cache_dir=tmp_path)
        key = "http://example.com/test"

        tmp_path.chmod(0o444)
        try:
            cache.set(key, {"data": "value"}, ttl=3600)
        finally:
            tmp_path.chmod(0o755)

        assert any("Cache write failed" in r.message for r in scrapernhl_caplog.records)


# ---------------------------------------------------------------------------
# Fix 2: _time_to_seconds() logs a warning on unparseable input
# ---------------------------------------------------------------------------

class TestTimeToSecondsLogsOnBadInput:
    def test_valid_mm_ss_still_works(self):
        assert _time_to_seconds("05:30") == 330
        assert _time_to_seconds("00:00") == 0
        assert _time_to_seconds("19:59") == 1199

    def test_valid_hh_mm_ss_still_works(self):
        assert _time_to_seconds("00:05:30") == 330

    def test_none_returns_none_without_warning(self, scrapernhl_caplog):
        result = _time_to_seconds(None)
        assert result is None
        assert len(scrapernhl_caplog.records) == 0

    def test_bad_string_logs_warning(self, scrapernhl_caplog):
        result = _time_to_seconds("not-a-time")
        assert result is None
        assert len(scrapernhl_caplog.records) == 1
        assert "not-a-time" in scrapernhl_caplog.records[0].message

    def test_wrong_part_count_logs_warning(self, scrapernhl_caplog):
        result = _time_to_seconds("01:02:03:04")
        assert result is None
        assert len(scrapernhl_caplog.records) == 1


# ---------------------------------------------------------------------------
# Fix 3: build_stats_url() — confirmed not a bug (caller dict not mutated)
# ---------------------------------------------------------------------------

class TestBuildStatsUrlMutation:
    def test_caller_filters_dict_not_mutated(self):
        config = LEAGUES['ahl']
        caller_filters: dict = {}
        build_stats_url('ahl', config, season=90, team='all', position='skaters',
                        **caller_filters)
        assert len(caller_filters) == 0

    def test_url_includes_defaults(self):
        config = LEAGUES['ahl']
        url = build_stats_url('ahl', config, season=90, team='all', position='skaters')
        assert "start=0" in url
        assert "limit=2000" in url

    def test_nhl_session_filter_is_respected(self):
        config = LEAGUES['nhl']
        url = build_stats_url('nhl', config, season=20232024, team='MTL', position='skaters', session=3)
        assert url.endswith("/v1/club-stats/MTL/20232024/3")


# ---------------------------------------------------------------------------
# Fix 4: scrape_multiple_games() now runs in parallel
# ---------------------------------------------------------------------------

class TestScrapeMultipleGamesParallel:
    def test_runs_in_parallel(self):
        """4 tasks each sleeping 50ms should complete in ~50ms, not ~200ms."""
        def fake_pbp(game_id, **kwargs):
            time.sleep(0.05)
            return pd.DataFrame({"event": ["faceoff"], "game_id": [game_id]})

        from scrapernhl.client import HockeyScraper
        scraper = HockeyScraper('nhl')

        with patch.object(scraper, 'play_by_play', side_effect=fake_pbp):
            start = time.time()
            result = scraper.scrape_multiple_games([1, 2, 3, 4], max_workers=4)
            elapsed = time.time() - start

        assert elapsed < 0.18, f"Expected ~50ms (parallel), took {elapsed:.3f}s"
        assert len(result) == 4

    def test_failed_games_logged_and_skipped(self, scrapernhl_caplog):
        """Exceptions are caught, logged as warnings, and excluded from results."""
        def fake_pbp(game_id, **kwargs):
            if game_id == 2:
                raise ConnectionError("Network failure")
            return pd.DataFrame({"event": ["faceoff"], "game_id": [game_id]})

        from scrapernhl.client import HockeyScraper
        scraper = HockeyScraper('nhl')

        with patch.object(scraper, 'play_by_play', side_effect=fake_pbp):
            result = scraper.scrape_multiple_games([1, 2, 3])

        assert len(result) == 2
        warning_messages = " ".join(r.message for r in scrapernhl_caplog.records)
        assert "2" in warning_messages

    def test_returns_empty_df_when_all_fail(self):
        from scrapernhl.client import HockeyScraper
        scraper = HockeyScraper('nhl')

        with patch.object(scraper, 'play_by_play', side_effect=RuntimeError("fail")):
            result = scraper.scrape_multiple_games([1, 2, 3])

        assert isinstance(result, pd.DataFrame)
        assert result.empty


# ---------------------------------------------------------------------------
# Fix 5: Team ID resolution warns when code can't be resolved
# ---------------------------------------------------------------------------

class TestTeamIdResolutionWarns:
    def test_unresolved_team_code_logs_warning(self, scrapernhl_caplog):
        from scrapernhl.client import HockeyScraper

        scraper = HockeyScraper('ahl')
        scraper._bootstrap_data = {}

        with patch.object(scraper, '_fetch', return_value={}):
            with patch('scrapernhl.client.parse_roster', return_value=[]):
                with patch('pandas.json_normalize', return_value=pd.DataFrame()):
                    with patch('scrapernhl.client.enrich_roster',
                               return_value=pd.DataFrame()):
                        scraper.roster(team='BADCODE', season=90)

        assert any("BADCODE" in r.message for r in scrapernhl_caplog.records)

    def test_numeric_team_id_does_not_warn(self, scrapernhl_caplog):
        from scrapernhl.client import HockeyScraper

        scraper = HockeyScraper('ahl')
        scraper._bootstrap_data = {}

        with patch.object(scraper, '_fetch', return_value={}):
            with patch('scrapernhl.client.parse_roster', return_value=[]):
                with patch('pandas.json_normalize', return_value=pd.DataFrame()):
                    with patch('scrapernhl.client.enrich_roster',
                               return_value=pd.DataFrame()):
                        scraper.roster(team='123', season=90)

        resolution_warnings = [
            r for r in scrapernhl_caplog.records if "could not be resolved" in r.message
        ]
        assert len(resolution_warnings) == 0


# ---------------------------------------------------------------------------
# Fix 6: Deprecated aliases emit DeprecationWarning
# ---------------------------------------------------------------------------

class TestDeprecatedAliases:
    def test_scrape_pbp_emits_deprecation_warning(self):
        from scrapernhl.client import HockeyScraper
        scraper = HockeyScraper('nhl')

        with patch.object(scraper, 'play_by_play',
                          return_value=pd.DataFrame({"event": ["faceoff"]})):
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                scraper.scrape_pbp(1)

        deprecations = [w for w in caught if issubclass(w.category, DeprecationWarning)]
        assert len(deprecations) == 1
        assert "play_by_play" in str(deprecations[0].message)


# ---------------------------------------------------------------------------
# Fix 7: core.hockeytech.scrape_game() default path no longer imports removed package
# ---------------------------------------------------------------------------

class TestCoreHockeytechScrapeGame:
    def test_get_league_config_returns_central_config(self):
        assert hockeytech.get_league_config("ahl") is LEAGUES["ahl"]
        assert hockeytech.LEAGUE_CONFIGS["whl"] is LEAGUES["whl"]

    def test_get_api_events_uses_canonical_pbp_url(self):
        class Response:
            text = '[{"event":"shot","details":{"period":{"id":"1"},"time":"00:01"}}]'

            @staticmethod
            def raise_for_status():
                return None

        with patch("scrapernhl.core.hockeytech.requests.get", return_value=Response()) as get:
            events = hockeytech.get_api_events(1027781, league="ahl")

        url = get.call_args.args[0]
        assert "view=gameCenterPlayByPlay" in url
        assert "league_id=4" in url
        assert "league_id=&" not in url
        assert events[0]["event"] == "shot"

    def test_default_cleaning_path_works_without_removed_qmjhl_package(self):
        events = [{"event": "goal", "period": "1", "time": "00:30"}]

        with patch.object(hockeytech, "get_api_events", return_value=events):
            result = hockeytech.scrape_game(31171, league="qmjhl")

        assert isinstance(result, pd.DataFrame)
        assert len(result) == 1
        assert result["event"].iloc[0] == "goal"
        assert result["game_id"].iloc[0] == 31171

    def test_scrape_game_pbp_emits_deprecation_warning(self):
        from scrapernhl.client import HockeyScraper
        scraper = HockeyScraper('nhl')

        with patch.object(scraper, 'play_by_play',
                          return_value=pd.DataFrame({"event": ["faceoff"]})):
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                scraper.scrape_game_pbp(1)

        deprecations = [w for w in caught if issubclass(w.category, DeprecationWarning)]
        assert len(deprecations) == 1
        assert "play_by_play" in str(deprecations[0].message)
