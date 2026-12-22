"""Frozen contract tests for canonical bundle and modeling fixtures."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

import pandas as pd
import pytest

from scrapernhl.client import HockeyScraper
from scrapernhl.dataset import GameBundle, _to_snake_case, build_dataset_manifest
from scrapernhl.features import (
    TrainingDataset,
    build_replay_context_feature_frame,
    build_replay_feature_frame,
    build_score_state_feature_frame,
    build_training_dataset,
    list_feature_sets,
    list_targets,
)
from scrapernhl.schema import TABLE_SCHEMAS
from scrapernhl.transform import transform_pbp

FIXTURES = Path(__file__).parent / "fixtures"


class TestFrozenPublicClientResponses:
    @pytest.mark.parametrize("league", ["nhl", "ahl", "pwhl", "ohl", "whl", "qmjhl"])
    @pytest.mark.parametrize("method", ["play_by_play", "player_stats", "schedule", "roster", "standings"])
    def test_recorded_raw_and_normalized_responses(self, monkeypatch, league, method):
        samples = json.loads((FIXTURES / "public_client_response_samples.json").read_text(encoding="utf-8"))
        league_sample = samples[league]
        case = league_sample["cases"][method]
        scraper = HockeyScraper(league)
        requests = []

        def fake_fetch(url, **kwargs):
            requests.append(url)
            return deepcopy(case["response"])

        monkeypatch.setattr(scraper, "_fetch", fake_fetch)
        monkeypatch.setattr(scraper, "_get_season_bootstrap", lambda season: league_sample["bootstrap"])

        raw = getattr(scraper, method)(**case["kwargs"], raw=True)
        frame = getattr(scraper, method)(**case["kwargs"])

        assert raw == case["response"]
        assert len(requests) == 2 and requests[0] == requests[1]
        assert not frame.empty
        assert all(column == column.lower() for column in frame.columns)
        assert frame.iloc[0]["league"].lower() == league
        for column, expected in case["expected"].items():
            value = frame.iloc[0][column]
            if isinstance(value, pd.Timestamp):
                value = value.isoformat()
            assert value == expected, column

    @pytest.mark.parametrize(
        ("league", "first_name", "last_name"),
        [
            ("ahl", "Jakob", "Pelletier"),
            ("pwhl", "Kelly", "Pannek"),
            ("ohl", "Nikita", "Klepov"),
            ("whl", "Markus", "Ruck"),
            ("qmjhl", "Maxim", "Massé"),
        ],
    )
    def test_recorded_hockeytech_player_profiles(self, monkeypatch, league, first_name, last_name):
        samples = json.loads((FIXTURES / "public_client_response_samples.json").read_text(encoding="utf-8"))
        profile = samples[league]["profile"]
        scraper = HockeyScraper(league)
        monkeypatch.setattr(scraper, "_fetch", lambda url, **kwargs: deepcopy(profile["response"]))

        kwargs = {"season": profile["season"], "stats_type": "bio"}
        raw = scraper.player_profile(profile["player_id"], raw=True, **kwargs)
        result = scraper.player_profile(profile["player_id"], **kwargs)

        assert raw == profile["response"]
        assert result["info"]["firstName"] == first_name
        assert result["info"]["lastName"] == last_name
        assert int(result["info"]["playerId"]) == profile["player_id"]

    @pytest.mark.parametrize("league", ["ahl", "pwhl", "ohl", "whl", "qmjhl"])
    def test_recorded_hockeytech_season_and_team_metadata(self, monkeypatch, league):
        samples = json.loads((FIXTURES / "public_client_response_samples.json").read_text(encoding="utf-8"))
        sample = samples[league]
        bootstrap = sample["bootstrap"]
        season = sample["cases"]["roster"]["kwargs"]["season"]
        scraper = HockeyScraper(league)
        scraper.bootstrap_data = bootstrap
        scraper._extra_seasons = []
        monkeypatch.setattr(scraper, "_get_season_bootstrap", lambda value: bootstrap)

        assert scraper.seasons(raw=True) == bootstrap
        assert scraper.teams_by_season(season=season, raw=True) == bootstrap
        seasons = scraper.seasons(season_type="regular")
        teams = scraper.teams_by_season(season=season)
        assert seasons.iloc[0]["id"] == int(bootstrap["regularSeasons"][0]["id"])
        assert seasons.iloc[0]["name"] == bootstrap["regularSeasons"][0]["name"]
        assert teams.iloc[0]["team_id"] == int(bootstrap["teamsNoAll"][0]["id"])
        assert teams.iloc[0]["team_name"] == bootstrap["teamsNoAll"][0]["name"]


class TestFrozenNHLSpecializedResponses:
    def test_game_plays_and_replay_through_public_client(self, monkeypatch):
        from scrapernhl.nhl.scrapers import games

        sample = json.loads((FIXTURES / "nhl_specialized_responses.json").read_text(encoding="utf-8"))
        response = MagicMock(status_code=200)
        response.json.return_value = deepcopy(sample["replay"])
        monkeypatch.setattr(games, "fetch_json", lambda url: deepcopy(sample["game"]))
        monkeypatch.setattr(games, "scrapePlays", games.scrapePlays.__wrapped__)
        monkeypatch.setattr(games.SESSION, "get", lambda *args, **kwargs: response)
        scraper = HockeyScraper("nhl", strict=True)

        plays = scraper.scrape_plays(2023020001, use_rich=False)
        frames = scraper.goal_replay(sample["replay_url"])
        tracking = scraper.goal_replay_df(sample["replay_url"])

        assert plays["event_id"].tolist() == [102, 101, 8, 154]
        assert plays["game_id"].eq(2023020001).all()
        assert plays.loc[plays["event_id"].eq(154), "ppt_replay_url"].iloc[0] == sample["replay_url"]
        assert frames == sample["replay"]
        assert len(tracking) == sum(len(frame["onIce"]) for frame in frames)
        assert tracking["event_id"].eq(154).all()
        assert tracking["is_puck"].any()
        assert {"x", "y", "raw_x", "raw_y"}.issubset(tracking.columns)

    def test_nhl_seasons_through_public_client(self, monkeypatch):
        sample = json.loads((FIXTURES / "nhl_specialized_responses.json").read_text(encoding="utf-8"))
        scraper = HockeyScraper("nhl")
        urls = []

        def fake_fetch(url, **kwargs):
            urls.append(url)
            return deepcopy(sample["seasons"])

        monkeypatch.setattr(scraper, "_fetch", fake_fetch)
        raw = scraper.seasons(raw=True)
        seasons = scraper.seasons()

        assert urls == [sample["season_url"], sample["season_url"]]
        assert raw == sample["seasons"]
        assert seasons["id"].tolist() == [19531954, 20162017]
        assert seasons["formatted_season_id"].tolist() == ["1953-54", "2016-17"]


class TestFrozenNHLClientResponses:
    @pytest.mark.parametrize(
        ("method", "args", "module", "sample", "expected_url", "expected"),
        [
            (
                "standings_by_date", ("2024-04-18",), "standings", "standings",
                "https://api-web.nhle.com/v1/standings/2024-04-18",
                {"team_abbrev_default": "NYR", "points": 114, "wins": 55},
            ),
            (
                "team_stats", ("MTL", 20232024), "stats", "team_stats",
                "https://api-web.nhle.com/v1/club-stats/MTL/20232024/2",
                {"player_id": 8475233, "first_name_default": "David", "points": 24},
            ),
            (
                "draft", (2023, 1), "draft", "draft",
                "https://api-web.nhle.com/v1/draft/picks/2023/1",
                {"first_name_default": "Connor", "overall_pick": 1, "year": 2023},
            ),
            (
                "draft_records", (2023,), "draft", "draft_records",
                "https://records.nhl.com/site/api/draft",
                {"player_id": 8484144, "overall_pick_number": 1, "year": 2023},
            ),
        ],
    )
    def test_public_client_normalizes_recorded_upstream_sample(
        self, monkeypatch, method, args, module, sample, expected_url, expected,
    ):
        from importlib import import_module

        payload = json.loads((FIXTURES / "nhl_public_response_samples.json").read_text(encoding="utf-8"))
        scraper_module = import_module(f"scrapernhl.nhl.scrapers.{module}")
        urls = []

        def fake_fetch(url):
            urls.append(url)
            return payload[sample]

        monkeypatch.setattr(scraper_module, "fetch_json", fake_fetch)
        if module == "standings":
            monkeypatch.setattr(
                scraper_module, "getStandingsData", scraper_module.getStandingsData.__wrapped__,
            )
        scraper = HockeyScraper("nhl")
        raw = getattr(scraper, method)(*args, raw=True, use_rich=False)
        result = getattr(scraper, method)(*args, use_rich=False)

        assert len(urls) == 2 and urls[0] == urls[1]
        if sample == "draft_records":
            parts = urlsplit(urls[0])
            assert f"{parts.scheme}://{parts.netloc}{parts.path}" == expected_url
            assert parse_qs(parts.query)["cayenneExp"][0].strip() == "draftYear = 2023"
        else:
            assert urls[0] == expected_url
        row_key = {"standings": "standings", "team_stats": "skaters", "draft": "picks", "draft_records": "data"}[sample]
        assert len(raw) == 1
        assert all(raw[0][key] == value for key, value in payload[sample][row_key][0].items())
        assert len(result) == 1
        assert {key: result.iloc[0][key] for key in expected} == expected


class TestFrozenNHLPlayerResponses:
    def test_profile_and_game_log_preserve_upstream_identity(self, monkeypatch):
        from scrapernhl.nhl.scrapers import players

        payload = json.loads((FIXTURES / "nhl_player_responses.json").read_text(encoding="utf-8"))
        monkeypatch.setattr(
            players, "fetch_json",
            lambda url: payload["game_log"] if "/game-log/" in url else payload["landing"].copy(),
        )

        profile = players.getPlayerProfile.__wrapped__(8478402, use_rich=False)
        games = players.getPlayerGameLog.__wrapped__(8478402, "20232024", "2", use_rich=False)

        assert profile["firstName"]["default"] == "Connor"
        assert profile["playerId"] == "8478402"
        assert games[0]["gameId"] == 2023021306
        assert games[0]["playerId"] == "8478402"
        assert games[0]["season"] == "20232024"


class TestFrozenBundleFixture:
    def test_nhl_bundle_fixture_matches_registered_schema_contracts(self):
        payload = json.loads((FIXTURES / "nhl_bundle_fixture.json").read_text(encoding="utf-8"))
        tables = {name: pd.DataFrame(rows) for name, rows in payload["tables"].items()}

        bundle = GameBundle(league=payload["league"], game_id=payload["game_id"], tables=tables)
        bundle.validate_tables()

        manifest = bundle.manifest.to_dict()
        assert manifest["schema_versions"]["pbp"] == TABLE_SCHEMAS["pbp"].version
        expected_order = [
            _to_snake_case(column)
            for column in TABLE_SCHEMAS["pbp"].column_order
            if _to_snake_case(column) in bundle.table("pbp").columns
        ]
        assert bundle.table("pbp").columns.tolist()[:5] == expected_order[:5]
        assert str(bundle.table("pbp")["game_id"].dtype) == "Int64"
        assert str(bundle.table("shifts")["player_id"].dtype) == "Int64"

    def test_bundle_manifest_carries_game_lineage(self):
        payload = json.loads((FIXTURES / "nhl_bundle_fixture.json").read_text(encoding="utf-8"))
        tables = {name: pd.DataFrame(rows) for name, rows in payload["tables"].items()}
        bundle = GameBundle(league=payload["league"], game_id=payload["game_id"], tables=tables)
        bundle.validate_tables()

        manifest = build_dataset_manifest([bundle], artifact_type="training_dataset").to_dict()

        assert manifest["game_ids"] == [payload["game_id"]]
        assert manifest["schema_versions"]["pbp"] == TABLE_SCHEMAS["pbp"].version


class TestFrozenReplayFixture:
    @pytest.mark.parametrize("url_column", ["pptReplayUrl", "ppt_replay_url"])
    def test_bundle_replay_features_are_computed_per_clip(self, url_column):
        from scrapernhl.nhl.stages import derive_nhl_bundle_tables

        tracking = pd.DataFrame(
            json.loads((FIXTURES / "replay_tracking_fixture.json").read_text(encoding="utf-8"))
        )
        second = tracking.assign(event_id=3, time_stamp=tracking["time_stamp"] + 100)
        scraper = MagicMock()
        scraper.seconds_matrix.return_value = pd.DataFrame()
        scraper.strengths_by_second.return_value = pd.DataFrame()
        scraper.goal_replay_df.side_effect = [tracking, second]
        components = {
            "pbp": pd.DataFrame({url_column: ["first", "second"]}),
            "shifts": pd.DataFrame(),
            "rosters": pd.DataFrame(),
        }

        tables = derive_nhl_bundle_tables(scraper, components, 2023020001, include_replay_features=True)

        assert len(tables["replay_tracking"]) == 6
        features = tables["replay_features"]
        assert features.groupby("event_id")["time_to_goal"].max().to_dict() == {2: 10, 3: 10}
        assert scraper.goal_replay_df.call_count == 2

    def test_replay_fixture_builds_stable_replay_features(self):
        tracking = pd.DataFrame(json.loads((FIXTURES / "replay_tracking_fixture.json").read_text(encoding="utf-8")))

        features = build_replay_feature_frame(tracking)

        assert "time_to_goal" in features.columns
        assert "distance_to_event" in features.columns
        assert features["is_scorer"].max() == 1

    def test_replay_fixture_builds_event_level_context_features(self):
        tracking = pd.DataFrame(json.loads((FIXTURES / "replay_tracking_fixture.json").read_text(encoding="utf-8")))
        bundle = GameBundle(
            league="nhl",
            game_id="2023020001",
            tables={
                "pbp": pd.DataFrame(
                    {
                        "gameId": [2023020001],
                        "eventId": [2],
                        "period": [1],
                        "timeRemaining": ["19:00"],
                        "homeScore": [1],
                        "awayScore": [0],
                        "eventTeam": ["MTL"],
                        "homeTeam": ["MTL"],
                        "awayTeam": ["TOR"],
                        "eventType": ["goal"],
                    }
                ),
                "replay_tracking": tracking,
                "replay_features": build_replay_feature_frame(tracking),
            },
        )

        replay_context = build_replay_context_feature_frame([bundle])
        training = build_training_dataset([bundle], feature_sets=["event", "score_state", "replay"], include_replay=True)

        assert replay_context["replay_entity_count"].iloc[0] == 2
        assert training.manifest["feature_sets"][2]["name"] == "replay"
        assert "replay_entity_count" in training.features.columns


class TestFrozenHockeyTechFixture:
    def test_hockeytech_fixture_transforms_with_stable_core_columns(self):
        rows = json.loads((FIXTURES / "hockeytech_event_fixture.json").read_text(encoding="utf-8"))

        df = transform_pbp(rows, "ahl", game_id=1027781)

        required = {"event", "period", "time_seconds", "game_seconds", "score_home", "score_away", "game_id"}
        assert required.issubset(df.columns)
        assert df["score_home"].iloc[-1] + df["score_away"].iloc[-1] == 1

    def test_score_state_features_can_build_from_hockeytech_fixture(self):
        rows = json.loads((FIXTURES / "hockeytech_event_fixture.json").read_text(encoding="utf-8"))
        df = transform_pbp(rows, "ahl", game_id=1027781)

        features = build_score_state_feature_frame(
            df.assign(
                game_id=df["game_id"],
                event_id=range(1, len(df) + 1),
                event_team=["home", "home"],
                home_team=["home", "home"],
                away_team=["away", "away"],
            )
        )

        assert "is_leading" in features.columns
        assert "is_tied" in features.columns


class TestRegistryContracts:
    def test_feature_registry_is_discoverable_for_notebooks(self):
        specs = list_feature_sets()
        names = {spec.name for spec in specs}
        assert {"event", "historical", "score_state", "replay"}.issubset(names)

    def test_target_registry_is_discoverable_for_notebooks(self):
        specs = list_targets()
        names = {spec.name for spec in specs}
        assert {
            "is_goal_event",
            "is_home_event",
            "is_scoring_chance",
            "is_trailing_event",
            "is_rebound_attempt",
            "next_event_is_goal",
            "is_rush_attempt",
            "score_state_change",
        }.issubset(names)


class TestPersistedTrainingFixture:
    @pytest.mark.requires_pyarrow
    def test_training_fixture_round_trips_through_parquet_artifact(self, tmp_path: Path):
        payload = json.loads((FIXTURES / "training_dataset_fixture.json").read_text(encoding="utf-8"))
        bundles = [
            GameBundle(
                league=bundle["league"],
                game_id=bundle["game_id"],
                tables={name: pd.DataFrame(rows) for name, rows in bundle["tables"].items()},
            )
            for bundle in payload["bundles"]
        ]

        training = build_training_dataset(
            bundles,
            feature_sets=payload["feature_sets"],
            target=payload["target"],
        )
        out_dir = training.to_parquet(tmp_path / "training_fixture")
        loaded = TrainingDataset.from_parquet(out_dir)

        assert loaded.features.shape == training.features.shape
        assert loaded.target.tolist() == training.target.tolist()
        assert loaded.manifest["target"]["name"] == payload["target"]
        assert loaded.manifest["feature_sets"][1]["name"] == "score_state"
