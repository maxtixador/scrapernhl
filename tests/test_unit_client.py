"""Unit tests for scrapernhl.client.HockeyScraper — all HTTP mocked."""
import json
import time
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest
import requests

from scrapernhl.client import HockeyScraper
from scrapernhl.dataset import GameBundle
from scrapernhl.exceptions import APIError, InvalidGameError, RateLimitError
from scrapernhl.features import PBPAnalyticsTables
from scrapernhl.schema import validate_public_table
from scrapernhl.utils import Cache

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ok_response(body: dict) -> MagicMock:
    """Return a mock requests.Response with status 200 and JSON body."""
    resp = MagicMock(spec=requests.Response)
    resp.status_code = 200
    resp.json.return_value = body
    resp.text = json.dumps(body)
    resp.raise_for_status.return_value = None
    return resp


def _make_scraper(league: str = "nhl", bootstrap: dict | None = None) -> HockeyScraper:
    """Create a HockeyScraper with a mocked session and optional injected bootstrap."""
    scraper = HockeyScraper(league)
    scraper.session = MagicMock()
    # Disable disk cache for unit tests
    scraper.cache = MagicMock()
    scraper.cache.get.return_value = None
    if bootstrap is not None:
        scraper.bootstrap_data = bootstrap
    return scraper


# ---------------------------------------------------------------------------
# Instantiation
# ---------------------------------------------------------------------------

class TestHockeyScraperInit:
    def test_nhl_no_rate_limiter(self):
        scraper = HockeyScraper("nhl")
        assert scraper.limiter is None

    def test_league_normalized_to_lowercase(self):
        scraper = HockeyScraper("NHL")
        assert scraper.league == "nhl"

    def test_nhl_bootstrap_not_auto_fetched(self):
        """NHL league must never auto-fetch bootstrap on instantiation."""
        scraper = HockeyScraper("nhl")
        assert scraper._bootstrap_data is None

    def test_ahl_has_rate_limiter(self):
        scraper = HockeyScraper("ahl")
        assert scraper.limiter is not None

    def test_ohl_has_rate_limiter(self):
        scraper = HockeyScraper("ohl")
        assert scraper.limiter is not None

    def test_unknown_league_raises_key_error(self):
        with pytest.raises(KeyError):
            HockeyScraper("invalid_league")

    def test_league_stored(self):
        scraper = HockeyScraper("pwhl")
        assert scraper.league == "pwhl"

    def test_nhl_bootstrap_property_returns_empty_dict(self):
        """_bootstrap for NHL returns {} since NHL never fetches bootstrap data."""
        scraper = HockeyScraper("nhl")
        assert scraper._bootstrap == {}


# ---------------------------------------------------------------------------
# Bootstrap property and injection
# ---------------------------------------------------------------------------

class TestBootstrapProperty:
    def test_strict_bootstrap_surfaces_failure(self):
        scraper = HockeyScraper("ahl", strict=True)
        scraper.session = MagicMock()
        scraper.session.get.side_effect = requests.ConnectionError("network down")
        with pytest.raises(APIError, match="Bootstrap fetch failed"):
            _ = scraper.bootstrap_data

    def test_injected_bootstrap_accessible_via_property(self):
        scraper = HockeyScraper("ahl")
        scraper.bootstrap_data = {"ahl": {"current_season_id": "90"}}
        assert scraper.bootstrap_data["ahl"]["current_season_id"] == "90"

    def test_bootstrap_setter(self):
        scraper = HockeyScraper("ahl")
        scraper.bootstrap_data = {"ahl": {"teams": []}}
        assert scraper._bootstrap_data == {"ahl": {"teams": []}}

    def test_bootstrap_underscore_extracts_league_subtree(self):
        scraper = HockeyScraper("ahl")
        scraper.bootstrap_data = {
            "ahl": {"current_season_id": "90", "teamsNoAll": []},
        }
        assert scraper._bootstrap["current_season_id"] == "90"


class TestPublicNormalization:
    def test_blank_public_columns_are_dropped_when_empty(self):
        scraper = _make_scraper("ahl")
        df = pd.DataFrame({"": [pd.NA], "playerId": [1]})

        result = scraper._normalize_public_dataframe(df, "player_stats")

        assert "" not in result.columns
        assert "player_id" in result.columns


# ---------------------------------------------------------------------------
# Bootstrap accessor methods
# ---------------------------------------------------------------------------

class TestBootstrapAccessors:
    def test_default_season_uses_latest_regular_not_current_playoffs(self):
        scraper = _make_scraper("qmjhl", bootstrap={
            "qmjhl": {
                "current_season_id": "212",
                "regularSeasons": [{"id": "208"}, {"id": "211"}],
                "playoffSeasons": [{"id": "212"}],
            }
        })

        assert scraper._resolve_season() == 211
        assert scraper._resolve_season(208) == 208

    def test_latest_regular_season_uses_year_not_numeric_id_order(self):
        scraper = _make_scraper("ahl", bootstrap={"ahl": {"regularSeasons": [
            {"id": "900", "name": "2024-25 Regular Season"},
            {"id": "100", "name": "2025-26 Regular Season"},
        ]}})
        assert scraper._resolve_season() == 100

    def test_missing_regular_seasons_logs_configured_fallback(self, scrapernhl_caplog):
        scraper = _make_scraper("ahl", bootstrap={"ahl": {}})

        assert scraper._resolve_season() == scraper.config.default_season
        assert "No usable regular-season metadata" in scrapernhl_caplog.text

    @pytest.mark.parametrize(("league", "fallback"), [
        ("ohl", 83), ("whl", 289), ("qmjhl", 211),
    ])
    def test_junior_fallbacks_are_known_regular_seasons(self, league, fallback):
        scraper = _make_scraper(league, bootstrap={league: {}})
        assert scraper._resolve_season() == fallback

    def test_nhl_default_uses_latest_started_season(self):
        scraper = _make_scraper("nhl")
        scraper.session.get.return_value = _ok_response({"data": [
            {"id": 20232024, "startDate": "2023-10-10"},
            {"id": 20242025, "startDate": "2024-10-08"},
            {"id": 29993000, "startDate": "2999-10-01"},
        ]})

        assert scraper._resolve_season() == 20242025

    def test_roster_and_raw_url_use_latest_regular_season(self):
        scraper = _make_scraper("qmjhl", bootstrap={"qmjhl": {
            "current_season_id": "212",
            "regularSeasons": [{"id": "211", "name": "2025-26 Regular Season"}],
        }})
        scraper.session.get.return_value = _ok_response({"roster": []})

        scraper.roster("16", raw=True)

        assert "season_id=211" in scraper.session.get.call_args.args[0]
        assert "season_id=211" in scraper.url_for("roster", team="16")

    def test_get_teams_returns_teams_no_all(self):
        scraper = _make_scraper("ahl", bootstrap={
            "ahl": {
                "teamsNoAll": [{"id": "1", "name": "Laval Rocket", "team_code": "LAV"}],
                "teams": [{"id": "0", "name": "All Teams"}, {"id": "1", "name": "Laval Rocket"}],
            }
        })
        teams = scraper.get_teams()
        assert len(teams) == 1
        assert teams[0]["name"] == "Laval Rocket"

    def test_get_teams_include_all(self):
        scraper = _make_scraper("ahl", bootstrap={
            "ahl": {
                "teamsNoAll": [{"id": "1", "name": "Laval"}],
                "teams": [{"id": "0", "name": "All"}, {"id": "1", "name": "Laval"}],
            }
        })
        teams = scraper.get_teams(include_all=True)
        assert len(teams) == 2

    def test_get_team_by_code_found(self):
        scraper = _make_scraper("ahl", bootstrap={
            "ahl": {
                "teams": [{"id": "5", "name": "Team", "team_code": "TM"}],
                "teamsNoAll": [{"id": "5", "name": "Team", "team_code": "TM"}],
            }
        })
        team = scraper.get_team_by_code("TM")
        assert team is not None
        assert team["id"] == "5"

    def test_get_team_by_code_case_insensitive(self):
        scraper = _make_scraper("ahl", bootstrap={
            "ahl": {
                "teams": [{"id": "5", "name": "Team", "team_code": "LAV"}],
                "teamsNoAll": [{"id": "5", "name": "Team", "team_code": "LAV"}],
            }
        })
        team = scraper.get_team_by_code("lav")
        assert team is not None
        assert team["id"] == "5"

    def test_get_team_by_code_not_found(self):
        scraper = _make_scraper("ahl", bootstrap={"ahl": {"teamsNoAll": []}})
        result = scraper.get_team_by_code("ZZZZ")
        assert result is None

    def test_get_seasons_regular(self):
        scraper = _make_scraper("ahl", bootstrap={
            "ahl": {
                "regularSeasons": [{"id": "90", "name": "2024-25"}],
                "playoffSeasons": [{"id": "91", "name": "2024-25 Playoffs"}],
            }
        })
        seasons = scraper.get_seasons("regular")
        assert len(seasons) == 1
        assert seasons[0]["id"] == "90"

    def test_get_seasons_playoff(self):
        scraper = _make_scraper("ahl", bootstrap={
            "ahl": {
                "regularSeasons": [{"id": "90"}],
                "playoffSeasons": [{"id": "91"}],
            }
        })
        seasons = scraper.get_seasons("playoff")
        assert len(seasons) == 1
        assert seasons[0]["id"] == "91"

    def test_get_current_season_id(self):
        scraper = _make_scraper("ahl", bootstrap={
            "ahl": {"current_season_id": "90"}
        })
        assert scraper.get_current_season_id() == "90"

    def test_empty_bootstrap_returns_empty_teams(self):
        scraper = _make_scraper("ahl", bootstrap={"ahl": {}})
        assert scraper.get_teams() == []


# ---------------------------------------------------------------------------
# NHL play_by_play
# ---------------------------------------------------------------------------

class TestNHLPlayByPlay:
    def test_returns_dataframe(self):
        data = {
            "plays": [
                {"typeDescKey": "faceoff", "timeInPeriod": "00:00"},
                {"typeDescKey": "shot-on-goal", "timeInPeriod": "05:20"},
            ],
            "homeTeam": {"id": 8},
            "awayTeam": {"id": 9},
        }
        scraper = _make_scraper("nhl")
        scraper.session.get.return_value = _ok_response(data)
        result = scraper.play_by_play(2023020001)
        assert isinstance(result, pd.DataFrame)
        assert len(result) == 2

    def test_raw_true_returns_dict(self):
        data = {"plays": [{"typeDescKey": "goal"}], "homeTeam": {}, "awayTeam": {}}
        scraper = _make_scraper("nhl")
        scraper.session.get.return_value = _ok_response(data)
        result = scraper.play_by_play(2023020001, raw=True)
        assert isinstance(result, dict)
        assert "plays" in result

    def test_dataframe_has_league_column(self):
        data = {"plays": [{"typeDescKey": "faceoff", "timeInPeriod": "00:00"}]}
        scraper = _make_scraper("nhl")
        scraper.session.get.return_value = _ok_response(data)
        result = scraper.play_by_play(2023020001)
        assert "league" in result.columns
        assert result["league"].iloc[0] == "NHL"

    def test_invalid_game_id_raises_value_error(self):
        scraper = _make_scraper("nhl")
        with pytest.raises(InvalidGameError):
            scraper.play_by_play("not_a_game_id")

    def test_negative_game_id_raises_value_error(self):
        scraper = _make_scraper("nhl")
        with pytest.raises(InvalidGameError):
            scraper.play_by_play(-1)

    def test_empty_plays_returns_empty_dataframe(self):
        data = {"plays": [], "homeTeam": {}, "awayTeam": {}}
        scraper = _make_scraper("nhl")
        scraper.session.get.return_value = _ok_response(data)
        result = scraper.play_by_play(2023020001)
        assert isinstance(result, pd.DataFrame)
        assert result.empty

    def test_hockeytech_jsonp_to_public_play_by_play(self):
        events = [
            {"event": "shot", "details": {"period": {"id": "1"}, "time": "05:00"}},
            {"event": "goal", "details": {"period": {"id": "1"}, "time": "06:00"}},
        ]
        scraper = _make_scraper("ahl")
        response = _ok_response(events)
        response.text = f"callback({json.dumps(events)});"
        scraper.session.get.return_value = response

        result = scraper.play_by_play(1027781, season_id=90)

        assert result["event"].tolist() == ["shot", "goal"]
        assert result["period"].tolist() == [1, 1]
        assert result["time_seconds"].tolist() == [300, 360]
        assert result["game_id"].tolist() == [1027781, 1027781]

    @pytest.mark.parametrize("nhlify", [False, True])
    def test_hockeytech_blank_assists_are_missing_not_invalid(self, monkeypatch, scrapernhl_caplog, nhlify):
        events = [
            {"event": "shot", "period_id": "3", "time": "04:14",
             "assist1_player_id": "", "assist2_player_id": ""},
            {"event": "goal", "period": "3rd", "period_id": "3", "time": "4:14",
             "goal_player_id": "20184", "assist1_player_id": "", "assist2_player_id": ""},
            {"event": "goal", "period": "3rd", "period_id": "3", "time": "5:14",
             "goal_player_id": "20185", "assist1_player_id": "19541", "assist2_player_id": "19542"},
        ]
        data = {"GC": {"Pxpverbose": events}}
        scraper = _make_scraper("qmjhl")
        monkeypatch.setattr(scraper, "_fetch", lambda *args, **kwargs: data)

        assert scraper.play_by_play(31171, raw=True) == data
        result = scraper.play_by_play(31171, nhlify=nhlify, season_id=211)

        assert len(result) == (2 if nhlify else 3)
        assert str(result["assist1_player_id"].dtype) == "Int64"
        assert str(result["assist2_player_id"].dtype) == "Int64"
        assert result["assist1_player_id"].isna().sum() == (1 if nhlify else 2)
        assert result["assist2_player_id"].dropna().tolist() == [19542]
        assert "contains invalid numeric values" not in scrapernhl_caplog.text
        assert data["GC"]["Pxpverbose"][0]["assist2_player_id"] == ""

    @pytest.mark.parametrize("value", ["invalid", " "])
    def test_hockeytech_nonblank_malformed_assist_is_preserved_and_warned(
        self, monkeypatch, scrapernhl_caplog, value
    ):
        data = {"GC": {"Pxpverbose": [
            {"event": "goal", "period": "1st", "period_id": "1", "time": "01:00", "assist2_player_id": value}
        ]}}
        scraper = _make_scraper("qmjhl")
        monkeypatch.setattr(scraper, "_fetch", lambda *args, **kwargs: data)

        result = scraper.play_by_play(31171, season_id=211)

        assert result["assist2_player_id"].iloc[0] == value
        assert "play_by_play.assist2_player_id contains invalid numeric values" in scrapernhl_caplog.text
        with pytest.raises(ValueError, match="assist2_player_id.*invalid numeric"):
            validate_public_table(result, "play_by_play", strict=True)

    def test_scrape_plays_forwards_use_rich_flag(self):
        scraper = _make_scraper("nhl")

        plays = pd.DataFrame({
            "gameId": [2023020001], "eventId": [1], "typeDescKey": ["goal"],
            "periodDescriptor.number": [1],
        })
        with patch("scrapernhl.nhl.scrapers.games.scrapePlays", return_value=plays) as mock_scrape:
            result = scraper.scrape_plays(2023020001, use_rich=False)

        assert isinstance(result, pd.DataFrame)
        assert result[["game_id", "event_id", "type_desc_key", "period_descriptor_number"]].iloc[0].tolist() == [
            2023020001, 1, "goal", 1,
        ]
        assert "eventId" not in result.columns
        mock_scrape.assert_called_once_with(
            2023020001,
            addGoalReplayData=False,
            output_format="pandas",
            use_rich=False,
        )

    def test_standings_by_date_forwards_use_rich_flag(self):
        scraper = _make_scraper("nhl")

        with patch("scrapernhl.nhl.scrapers.standings.scrapeStandings", return_value=pd.DataFrame({"team": ["MTL"]})) as mock_standings:
            result = scraper.standings_by_date("2025-01-01", use_rich=False)

        assert isinstance(result, pd.DataFrame)
        mock_standings.assert_called_once_with(date="2025-01-01", output_format="pandas", use_rich=False)

    def test_team_stats_forwards_use_rich_flag(self):
        scraper = _make_scraper("nhl")

        with patch("scrapernhl.nhl.scrapers.stats.scrapeTeamStats", return_value=pd.DataFrame({"playerId": [1]})) as mock_stats:
            result = scraper.team_stats("MTL", season=20232024, use_rich=False)

        assert isinstance(result, pd.DataFrame)
        mock_stats.assert_called_once_with(
            "MTL",
            20232024,
            2,
            False,
            output_format="pandas",
            use_rich=False,
        )

    def test_string_numeric_game_id_accepted(self):
        data = {"plays": [], "homeTeam": {}, "awayTeam": {}}
        scraper = _make_scraper("nhl")
        scraper.session.get.return_value = _ok_response(data)
        # "2023020001" should be coerced to int
        result = scraper.play_by_play("2023020001")
        assert isinstance(result, pd.DataFrame)


class TestNHLAsyncMethods:
    @pytest.mark.anyio
    async def test_html_pbp_async_delegates_to_legacy(self):
        scraper = _make_scraper("nhl")
        expected = pd.DataFrame({"Event": ["SHOT"]})

        async def fake_html_pbp_async(game_id, return_raw=False):
            assert game_id == 2023020001
            assert return_raw is False
            return expected

        with patch("scrapernhl.nhl.game_pipeline.scrape_html_pbp_async", side_effect=fake_html_pbp_async):
            result = await scraper.html_pbp_async("2023020001")

        assert "event" in result.columns
        assert result["event"].iloc[0] == "SHOT"


class TestNHLGoalReplayDataFrame:
    def test_goal_replay_df_enriches_with_game_roster(self):
        scraper = _make_scraper("nhl")
        frames = [
            {
                "timeStamp": 100,
                "onIce": {
                    "entity-1": {"id": "entity-1", "x": 1200, "y": 510, "playerId": 1, "teamId": 10},
                },
            }
        ]
        roster_spots = [
            {
                "playerId": 1,
                "firstName": {"default": "Ada"},
                "lastName": {"default": "Lovelace"},
                "positionCode": "C",
                "sweaterNumber": "16",
            }
        ]

        with patch.object(scraper, "goal_replay", return_value=frames):
            with patch.object(scraper, "get_game_data", return_value={"rosterSpots": roster_spots}):
                result = scraper.goal_replay_df("https://api-web.nhle.com/v1/ppt-replay/2023020001/ev123.json")

        assert "full_name" in result.columns
        assert {"x", "y", "raw_x", "raw_y", "rink_x", "rink_y"}.issubset(result.columns)
        assert result["x"].iloc[0] == result["rink_x"].iloc[0]
        assert result["y"].iloc[0] == result["rink_y"].iloc[0]
        assert result["full_name"].iloc[0] == "Ada Lovelace"
        assert result["position_code"].iloc[0] == "C"

    def test_goal_replay_df_uses_supplied_roster_but_still_enriches_context(self):
        scraper = _make_scraper("nhl")
        frames = [
            {
                "timeStamp": 100,
                "onIce": {
                    "entity-1": {"id": "entity-1", "x": 1200, "y": 510, "playerId": 1, "teamId": 10},
                },
            }
        ]
        roster = pd.DataFrame(
            [{"playerId": 1, "fullName": "Ada Lovelace", "positionCode": "C", "sweaterNumber": "16"}]
        )
        game_data = {
            "id": 2023020001,
            "gameDate": "2023-10-01",
            "homeTeam": {"id": 10, "abbrev": "MTL"},
            "awayTeam": {"id": 20, "abbrev": "TOR"},
            "plays": [],
        }

        with patch.object(scraper, "goal_replay", return_value=frames):
            with patch.object(scraper, "get_game_data", return_value=game_data) as get_game_data:
                result = scraper.goal_replay_df(
                    "https://api-web.nhle.com/v1/ppt-replay/2023020001/ev123.json",
                    roster=roster,
                )

        get_game_data.assert_called_once_with("2023020001")
        assert result["full_name"].iloc[0] == "Ada Lovelace"
        assert result["game_id"].iloc[0] == 2023020001

    def test_goal_replay_df_enriches_with_matching_play_context(self):
        scraper = _make_scraper("nhl")
        frames = [
            {
                "timeStamp": 100,
                "onIce": {
                    "entity-1": {"id": "entity-1", "x": 1200, "y": 510, "playerId": 1, "teamId": 10},
                },
            }
        ]
        game_data = {
            "id": 2023020001,
            "gameDate": "2023-10-01",
            "gameType": 2,
            "startTimeUTC": "2023-10-01T00:00:00Z",
            "venue": {"default": "Bell Centre"},
            "venueLocation": {"default": "Montreal, QC"},
            "homeTeam": {"id": 10, "abbrev": "MTL"},
            "awayTeam": {"id": 20, "abbrev": "TOR"},
            "rosterSpots": [
                {
                    "playerId": 1,
                    "firstName": {"default": "Ada"},
                    "lastName": {"default": "Lovelace"},
                    "positionCode": "C",
                    "sweaterNumber": "16",
                }
            ],
            "plays": [
                {
                    "eventId": 123,
                    "typeDescKey": "goal",
                    "timeInPeriod": "12:34",
                    "timeRemaining": "07:26",
                    "eventOwnerTeamId": 10,
                    "homeScore": 2,
                    "awayScore": 1,
                    "pptReplayUrl": "https://api-web.nhle.com/v1/ppt-replay/2023020001/ev123.json",
                    "periodDescriptor": {"number": 2},
                    "details": {"scoringPlayerId": 1, "assist1PlayerId": 2},
                }
            ],
        }

        with patch.object(scraper, "goal_replay", return_value=frames):
            with patch.object(scraper, "get_game_data", return_value=game_data):
                result = scraper.goal_replay_df("https://api-web.nhle.com/v1/ppt-replay/2023020001/ev123.json")

        row = result.iloc[0]
        assert row["event_type"] == "goal"
        assert row["period"] == 2
        assert row["time_in_period"] == "12:34"
        assert row["scoring_player_id"] == 1


    def test_goal_replay_df_adds_team_side_and_goal_detail_context(self):
        scraper = _make_scraper("nhl")
        frames = [
            {
                "timeStamp": 100,
                "onIce": {
                    "entity-1": {"id": "entity-1", "x": 1200, "y": 510, "playerId": 1, "teamId": 10},
                    "entity-2": {"id": "entity-2", "x": 1250, "y": 520, "playerId": 2, "teamId": 20},
                },
            }
        ]
        game_data = {
            "id": 2023020001,
            "gameDate": "2023-10-01",
            "homeTeam": {"id": 10, "abbrev": "MTL"},
            "awayTeam": {"id": 20, "abbrev": "TOR"},
            "rosterSpots": [
                {
                    "playerId": 1,
                    "firstName": {"default": "Ada"},
                    "lastName": {"default": "Lovelace"},
                    "positionCode": "C",
                    "sweaterNumber": "16",
                },
                {
                    "playerId": 2,
                    "firstName": {"default": "Grace"},
                    "lastName": {"default": "Hopper"},
                    "positionCode": "D",
                    "sweaterNumber": "6",
                },
            ],
            "plays": [
                {
                    "eventId": 123,
                    "typeDescKey": "goal",
                    "eventOwnerTeamId": 10,
                    "pptReplayUrl": "https://api-web.nhle.com/v1/ppt-replay/2023020001/ev123.json",
                    "periodDescriptor": {"number": 2},
                    "details": {
                        "scoringPlayerId": 1,
                        "shotType": "wrist",
                        "emptyNet": False,
                        "gameWinningGoal": True,
                        "strength": "pp",
                    },
                }
            ],
        }

        with patch.object(scraper, "goal_replay", return_value=frames):
            with patch.object(scraper, "get_game_data", return_value=game_data):
                result = scraper.goal_replay_df("https://api-web.nhle.com/v1/ppt-replay/2023020001/ev123.json")

        home_row = result.loc[result["player_id"].eq(1)].iloc[0]
        away_row = result.loc[result["player_id"].eq(2)].iloc[0]

        assert home_row["event_team"] == "MTL"
        assert home_row["event_team_side"] == "home"
        assert home_row["entity_team"] == "MTL"
        assert bool(home_row["is_event_team"]) is True
        assert home_row["goal_strength"] == "pp"
        assert home_row["shot_type"] == "wrist"
        assert bool(home_row["is_game_winning_goal"]) is True
        assert bool(home_row["is_empty_net"]) is False

        assert away_row["entity_team"] == "TOR"
        assert away_row["entity_team_side"] == "away"
        assert bool(away_row["is_event_team"]) is False

    def test_goal_replay_df_adds_attacking_direction_context(self):
        scraper = _make_scraper("nhl")
        frames = [
            {
                "timeStamp": 100,
                "onIce": {
                    "entity-1": {"id": "entity-1", "x": 1800, "y": 510, "playerId": 1, "teamId": 10},
                },
            }
        ]
        game_data = {
            "id": 2023020001,
            "homeTeam": {"id": 10, "abbrev": "MTL"},
            "awayTeam": {"id": 20, "abbrev": "TOR"},
            "rosterSpots": [{"playerId": 1, "firstName": {"default": "Ada"}, "lastName": {"default": "Lovelace"}}],
            "plays": [
                {
                    "eventId": 123,
                    "typeDescKey": "goal",
                    "eventOwnerTeamId": 10,
                    "homeTeamDefendingSide": "left",
                    "pptReplayUrl": "https://api-web.nhle.com/v1/ppt-replay/2023020001/ev123.json",
                    "details": {"xCoord": 80, "yCoord": 10, "zoneCode": "O"},
                }
            ],
        }

        with patch.object(scraper, "goal_replay", return_value=frames):
            with patch.object(scraper, "get_game_data", return_value=game_data):
                result = scraper.goal_replay_df("https://api-web.nhle.com/v1/ppt-replay/2023020001/ev123.json")

        row = result.iloc[0]
        assert row["home_team_defending_side"] == "left"
        assert row["event_team_attacking_side"] == "right"
        assert row["entity_attacking_side"] == "right"
        assert row["event_zone_code"] == "O"
        assert row["event_team_zone"] == "O"

    def test_goal_replay_with_pbp_merges_event_row(self):
        scraper = _make_scraper("nhl")
        tracking = pd.DataFrame({"event_id": [123], "entity_id": ["entity-1"], "player_id": [1]})
        pbp = pd.DataFrame({"eventId": [123], "event": ["goal"], "strength": ["5v4"]})

        with patch.object(scraper, "goal_replay_df", return_value=tracking) as goal_replay_df:
            result = scraper.goal_replay_with_pbp(
                "https://api-web.nhle.com/v1/ppt-replay/2023020001/ev123.json",
                pbp=pbp,
                pbp_columns=["event", "strength"],
            )

        goal_replay_df.assert_called_once()
        row = result.iloc[0]
        assert row["event"] == "goal"
        assert row["strength"] == "5v4"

    def test_goal_replay_with_pbp_fetches_pbp_when_missing(self):
        scraper = _make_scraper("nhl")
        tracking = pd.DataFrame({"event_id": [123], "entity_id": ["entity-1"]})
        pbp = pd.DataFrame({"eventId": [123], "event": ["goal"]})

        with patch.object(scraper, "goal_replay_df", return_value=tracking):
            with patch.object(scraper, "play_by_play", return_value=pbp) as play_by_play:
                result = scraper.goal_replay_with_pbp(
                    "https://api-web.nhle.com/v1/ppt-replay/2023020001/ev123.json"
                )

        play_by_play.assert_called_once_with("2023020001")
        assert result["event"].iloc[0] == "goal"

    def test_goal_replay_summary_delegates_to_transform_helper(self):
        scraper = _make_scraper("nhl")
        tracking = pd.DataFrame({"entity_id": ["entity-1"], "time_stamp": [100], "rink_x": [0.0], "rink_y": [0.0]})

        with patch.object(scraper, "goal_replay_df", return_value=tracking) as goal_replay_df:
            result = scraper.goal_replay_summary("https://api-web.nhle.com/v1/ppt-replay/2023020001/ev123.json")

        goal_replay_df.assert_called_once()
        assert result["entity_id"].iloc[0] == "entity-1"
        assert result["frames_tracked"].iloc[0] == 1

    @pytest.mark.anyio
    async def test_shifts_async_delegates_to_legacy(self):
        scraper = _make_scraper("nhl")
        expected = pd.DataFrame({"playerId": [1]})

        async def fake_shifts_async(game_id):
            assert game_id == 2023020001
            return expected

        with patch("scrapernhl.nhl.game_pipeline.scrape_shifts_async", side_effect=fake_shifts_async):
            result = await scraper.shifts_async("2023020001")

        assert "player_id" in result.columns
        assert result["player_id"].iloc[0] == 1

    @pytest.mark.anyio
    async def test_scrape_game_async_delegates_to_legacy(self):
        scraper = _make_scraper("nhl")
        expected = pd.DataFrame({"Event": ["GOAL"]})

        async def fake_scrape_game_async(
            game_id,
            **kwargs,
        ):
            add_goal_replay_data = kwargs.get("add_goal_replay_data", False)
            include_rosters = kwargs.get("include_rosters", False)
            include_shifts = kwargs.get("include_shifts", False)
            include_seconds_matrix = kwargs.get("include_seconds_matrix", False)
            include_strengths = kwargs.get("include_strengths", False)
            assert game_id == 2023020001
            assert add_goal_replay_data is True
            assert include_rosters is True
            assert include_shifts is True
            assert include_seconds_matrix is False
            assert include_strengths is True
            return expected

        with patch("scrapernhl.nhl.game_pipeline.scrape_game_async", side_effect=fake_scrape_game_async):
            result = await scraper.scrape_game_async(
                "2023020001",
                add_goal_replay=True,
                include_rosters=True,
                include_shifts=True,
                include_strengths=True,
            )

        assert "event" in result.columns
        assert result["event"].iloc[0] == "GOAL"

    @pytest.mark.anyio
    async def test_scrape_game_async_returns_multiple_requested_tables(self):
        from collections import namedtuple

        scraper = _make_scraper("nhl")
        result_type = namedtuple("GameResult", ["data", "shifts", "rosters"])
        raw = result_type(
            pd.DataFrame({"Event": ["GOAL"]}),
            pd.DataFrame({"playerId": [1]}),
            pd.DataFrame({"playerId": [2]}),
        )
        with patch("scrapernhl.nhl.game_pipeline.scrape_game_async", return_value=raw):
            result = await scraper.scrape_game_async(
                "2023020001", include_shifts=True, include_rosters=True,
            )
        assert result.data["event"].tolist() == ["GOAL"]
        assert result.shifts["player_id"].tolist() == [1]
        assert result.rosters["player_id"].tolist() == [2]


class TestNHLDraftAndScouting:
    def test_central_scouting_rankings_forwards_to_canonical_scraper(self):
        scraper = _make_scraper("nhl")

        with patch(
            "scrapernhl.nhl.scrapers.draft.scrapeCentralScoutingRankings",
            return_value=pd.DataFrame({"categoryKey": ["north-american-skater"]}),
        ) as mock_rankings:
            result = scraper.central_scouting_rankings(
                2026,
                category=1,
                use_rich=False,
            )

        assert isinstance(result, pd.DataFrame)
        mock_rankings.assert_called_once_with(
            year=2026,
            category=1,
            output_format="pandas",
            use_rich=False,
        )

    def test_central_scouting_rankings_raw_returns_list(self):
        scraper = _make_scraper("nhl")

        with patch(
            "scrapernhl.nhl.scrapers.draft.getCentralScoutingRankingsData",
            return_value=[{"categoryKey": "north-american-skater"}],
        ) as mock_rankings:
            result = scraper.central_scouting_rankings(
                2026,
                category="north-american-skater",
                raw=True,
            )

        assert isinstance(result, list)
        mock_rankings.assert_called_once_with(
            year=2026,
            category="north-american-skater",
            use_rich=None,
        )


# ---------------------------------------------------------------------------
# NHL schedule
# ---------------------------------------------------------------------------

class TestNHLSchedule:
    def test_returns_dataframe(self):
        data = {
            "games": [
                {"id": 2023020001, "homeTeam": {"abbrev": "MTL"}, "awayTeam": {"abbrev": "TOR"}},
                {"id": 2023020002, "homeTeam": {"abbrev": "BOS"}, "awayTeam": {"abbrev": "FLA"}},
            ]
        }
        scraper = _make_scraper("nhl")
        scraper.session.get.return_value = _ok_response(data)
        result = scraper.schedule("MTL", season=20232024)
        assert isinstance(result, pd.DataFrame)
        assert len(result) == 2

    def test_raw_true_returns_dict(self):
        data = {"games": [{"id": 2023020001}]}
        scraper = _make_scraper("nhl")
        scraper.session.get.return_value = _ok_response(data)
        result = scraper.schedule("MTL", raw=True)
        assert isinstance(result, dict)
        assert "games" in result

    def test_empty_games_returns_empty_dataframe(self):
        scraper = _make_scraper("nhl")
        scraper.session.get.return_value = _ok_response({"games": []})
        result = scraper.schedule("MTL")
        assert isinstance(result, pd.DataFrame)

    def test_all_teams_schedule_collects_complete_season_without_duplicates(self, monkeypatch):
        scraper = _make_scraper("nhl")
        metadata = {"data": [{
            "id": 20242025, "preseasonStartdate": "2024-09-21T19:00:00",
            "startDate": "2024-10-04T13:00:00", "endDate": "2024-09-29T00:00:00",
        }]}
        game1 = {"id": 2024010001, "season": 20242025, "homeTeam": {"abbrev": "MTL"},
                 "awayTeam": {"abbrev": "TOR"}}
        game2 = {"id": 2024020001, "season": 20242025, "homeTeam": {"abbrev": "BOS"},
                 "awayTeam": {"abbrev": "MTL"}}
        def week(start_day, games):
            from datetime import date, timedelta
            start = date.fromisoformat(start_day)
            return {"gameWeek": [
                {"date": (start + timedelta(days=i)).isoformat(), "games": games.get(i, [])}
                for i in range(7)
            ]}

        weeks = {
            "2024-09-21": week("2024-09-21", {0: [game1]}),
            "2024-09-28": week("2024-09-28", {
                0: [game1, game2], 3: [{"id": 2025020001, "season": 20252026}],
            }),
        }
        calls = []

        def fake_fetch(url, **kwargs):
            calls.append(url)
            if url.endswith("/season"):
                return metadata
            return weeks[url.rsplit("/", 1)[-1]]

        monkeypatch.setattr(scraper, "_fetch", fake_fetch)
        monkeypatch.setattr(scraper, "_resolve_season", lambda season=None: season or 20242025)
        result = scraper.scrape_schedule("all")

        assert result["game_id"].tolist() == [2024010001, 2024020001]
        assert result["date"].tolist() == ["2024-09-21", "2024-09-28"]
        assert result["home_team"].tolist() == ["MTL", "BOS"]
        assert len(calls) == 3
        assert "gameDate" not in game1

        raw = scraper.schedule("all", season=20242025, raw=True)
        assert raw == {"season": 20242025, "weeks": list(weeks.values())}

    def test_all_teams_schedule_rejects_malformed_week(self, monkeypatch):
        scraper = _make_scraper("nhl")
        metadata = {"data": [{
            "id": 20242025, "startDate": "2024-10-04", "endDate": "2024-10-04",
        }]}
        monkeypatch.setattr(scraper, "_fetch", lambda url, **kwargs:
                            metadata if url.endswith("/season") else {"gameWeek": None})

        with pytest.raises(APIError, match="schedule"):
            scraper.schedule("all", season=20242025)

    def test_all_teams_schedule_rejects_incomplete_week(self, monkeypatch):
        scraper = _make_scraper("nhl")
        metadata = {"data": [{
            "id": 20242025, "startDate": "2024-10-04", "endDate": "2024-10-04",
        }]}
        monkeypatch.setattr(scraper, "_fetch", lambda url, **kwargs:
                            metadata if url.endswith("/season") else {"gameWeek": []})
        with pytest.raises(APIError, match="Incomplete NHL schedule"):
            scraper.schedule("all", season=20242025)

    def test_all_schedule_url_is_not_a_single_upstream_url(self):
        scraper = _make_scraper("nhl")
        with pytest.raises(ValueError, match="multiple"):
            scraper.url_for("schedule", team="all", season=20242025)


class TestNHLLeagueWideStats:
    @pytest.mark.parametrize(("position", "alias"), [
        ("skaters", "scrape_skaters"), ("goalies", "scrape_goalies"),
    ])
    def test_all_teams_uses_club_stats_and_preserves_team(self, monkeypatch, position, alias):
        scraper = _make_scraper("nhl")
        standings = {"standings": [
            {"teamAbbrev": {"default": "MTL"}}, {"teamAbbrev": {"default": "TOR"}},
        ]}
        clubs = {
            "MTL": {"skaters": [{"playerId": 10}], "goalies": [{"playerId": 20}]},
            "TOR": {"skaters": [{"playerId": 10}], "goalies": [{"playerId": 21}]},
        }

        def fake_fetch(url, **kwargs):
            if url.endswith("/season"):
                return {"data": [{"id": 20242025, "startDate": "2024-10-04"}]}
            if "/standings/" in url:
                return standings
            return clubs[url.split("/club-stats/")[1].split("/")[0]]

        monkeypatch.setattr(scraper, "_fetch", fake_fetch)
        result = getattr(scraper, alias)(season=20242025)

        assert result["team_code"].tolist() == ["MTL", "TOR"]
        assert result["player_id"].tolist() == ([10, 10] if position == "skaters" else [20, 21])
        limited = scraper.player_stats(season=20242025, position=position, limit=1)
        assert len(limited) == 1
        raw = scraper.player_stats(season=20242025, position=position, raw=True)
        assert raw == {"season": 20242025, "teams": [
            {"team": team, "response": clubs[team]} for team in ("MTL", "TOR")
        ]}

    def test_all_teams_fails_if_upstream_team_list_is_empty(self, monkeypatch):
        scraper = _make_scraper("nhl")
        monkeypatch.setattr(scraper, "_fetch", lambda url, **kwargs:
                            {"data": [{"id": 20242025, "startDate": "2024-10-04"}]}
                            if url.endswith("/season") else {"standings": []})
        with pytest.raises(APIError, match="teams"):
            scraper.player_stats(season=20242025)

    def test_all_stats_url_is_not_a_single_upstream_url(self):
        scraper = _make_scraper("nhl")
        with pytest.raises(ValueError, match="multiple"):
            scraper.url_for("stats", team="all", season=20242025)

    def test_stats_url_honors_nhl_session_filter(self):
        scraper = _make_scraper("nhl")
        assert scraper.url_for("stats", team="MTL", season=20242025, session=3).endswith(
            "/club-stats/MTL/20242025/3"
        )

    def test_invalid_nhl_position_and_ignored_filters_are_rejected(self):
        scraper = _make_scraper("nhl")
        with pytest.raises(ValueError, match="position"):
            scraper.player_stats(season=20242025, team="MTL", position="defenders")
        with pytest.raises(ValueError, match="filter"):
            scraper.player_stats(season=20242025, team="MTL", unknown_filter=10)
        with pytest.raises(ValueError, match="limit"):
            scraper.player_stats(season=20242025, team="MTL", limit=-1)


class TestNHLTeamDiscovery:
    def test_calendar_and_records_provide_available_canonical_names_and_codes(self):
        scraper = _make_scraper("nhl")
        scraper.session.get.side_effect = [
            _ok_response({"teams": [{"id": 8, "abbrev": "MTL",
                                      "name": {"default": "Montreal Canadiens"}}]}),
            _ok_response({"data": [{"id": 1, "mostRecentTeamId": 8,
                                     "teamAbbrev": "MTL", "fullName": "Montreal Canadiens"}]}),
            _ok_response({"data": [{"id": 1, "fullName": "Montreal Canadiens"}]}),
        ]
        calendar = scraper.scrape_teams("calendar")
        records = scraper.scrape_teams("records")
        franchises = scraper.scrape_teams("franchise")
        assert calendar.loc[0, "team_name"] == "Montreal Canadiens"
        assert calendar.loc[0, "team_id"] == 8
        assert records.loc[0, "team_code"] == "MTL"
        assert records.loc[0, "team_id"] == 8
        assert records.loc[0, "franchise_id"] == 1
        assert franchises.loc[0, "franchise_id"] == 1
        assert "team_id" not in franchises.columns

    def test_season_teams_include_canonical_names_and_codes(self, monkeypatch):
        scraper = _make_scraper("nhl")
        monkeypatch.setattr(scraper, "_fetch", lambda url, **kwargs:
                            {"data": [{"id": 20242025, "startDate": "2024-10-04"}]}
                            if url.endswith("/season") else {"standings": [
                                {"teamAbbrev": {"default": "MTL"},
                                 "teamName": {"default": "Montreal Canadiens"}}
                            ]})
        result = scraper.teams_by_season(20242025)
        assert result.loc[0, "team_code"] == "MTL"
        assert result.loc[0, "team_name"] == "Montreal Canadiens"

    def test_season_teams_use_actual_delayed_start_date(self, monkeypatch):
        scraper = _make_scraper("nhl")
        monkeypatch.setattr(scraper, "_fetch", lambda *args, **kwargs: {
            "data": [{"id": 20202021, "startDate": "2021-01-13T00:00:00"}]
        })
        assert scraper.url_for("teams_by_season", season=20202021).endswith("/standings/2021-01-13")

    def test_team_url_rejects_unknown_source(self):
        scraper = _make_scraper("nhl")
        with pytest.raises(ValueError, match="Invalid source"):
            scraper.url_for("teams", source="invalid")


# ---------------------------------------------------------------------------
# NHL roster
# ---------------------------------------------------------------------------

class TestNHLRoster:
    def test_scrape_roster_alias_supports_raw(self):
        data = {"forwards": [], "defensemen": [], "goalies": []}
        scraper = _make_scraper("nhl")
        scraper.session.get.return_value = _ok_response(data)
        assert scraper.scrape_roster("MTL", season=20242025, raw=True) == data

    def test_returns_dataframe_with_all_positions(self):
        data = {
            "forwards": [
                {"playerId": 1, "firstName": {"default": "Alice"}, "lastName": {"default": "A"}},
                {"playerId": 2, "firstName": {"default": "Bob"}, "lastName": {"default": "B"}},
            ],
            "defensemen": [
                {"playerId": 3, "firstName": {"default": "Charlie"}, "lastName": {"default": "C"}},
            ],
            "goalies": [
                {"playerId": 4, "firstName": {"default": "Dave"}, "lastName": {"default": "D"}},
            ],
        }
        scraper = _make_scraper("nhl")
        scraper.session.get.return_value = _ok_response(data)
        result = scraper.roster("MTL")
        assert isinstance(result, pd.DataFrame)
        assert len(result) == 4

    def test_raw_true_returns_dict(self):
        data = {"forwards": [], "defensemen": [], "goalies": []}
        scraper = _make_scraper("nhl")
        scraper.session.get.return_value = _ok_response(data)
        result = scraper.roster("MTL", raw=True)
        assert isinstance(result, dict)


class TestNonNHLRoster:
    def test_empty_whl_roster_returns_empty_dataframe_with_metadata(self, scrapernhl_caplog):
        bootstrap = {
            "whl": {
                "teams": [{"id": "101", "name": "Sample Team", "team_code": "SAM"}],
                "teamsNoAll": [{"id": "101", "name": "Sample Team", "team_code": "SAM"}],
                "regularSeasons": [{"id": "291", "name": "2025-26"}],
            }
        }
        scraper = _make_scraper("whl", bootstrap=bootstrap)
        scraper.session.get.return_value = _ok_response({"roster": []})

        result = scraper.roster("101", season=291)

        assert isinstance(result, pd.DataFrame)
        assert result.empty
        assert "league" in result.columns
        assert "scraped_at" in result.columns
        assert "Roster response contains no players" in scrapernhl_caplog.text


# ---------------------------------------------------------------------------
# NHL standings
# ---------------------------------------------------------------------------

class TestNHLStandings:
    def test_season_without_date_is_rejected_for_client_and_raw_url(self):
        scraper = _make_scraper("nhl")
        with pytest.raises(ValueError, match="explicit date"):
            scraper.standings(season=20232024)
        with pytest.raises(ValueError, match="explicit date"):
            scraper.url_for("standings", season=20232024)
        scraper.session.get.assert_not_called()

    def test_raw_url_honors_standings_date(self):
        scraper = _make_scraper("nhl")
        assert scraper.url_for("standings", date="2024-04-19") == (
            "https://api-web.nhle.com/v1/standings/2024-04-19"
        )

    def test_returns_dataframe(self):
        data = {
            "standings": [
                {"teamName": {"default": "Montréal Canadiens"}, "points": 80},
                {"teamName": {"default": "Toronto Maple Leafs"}, "points": 90},
            ]
        }
        scraper = _make_scraper("nhl")
        scraper.session.get.return_value = _ok_response(data)
        result = scraper.standings()
        assert isinstance(result, pd.DataFrame)
        assert len(result) == 2

    def test_raw_true_returns_dict(self):
        data = {"standings": [{"points": 100}]}
        scraper = _make_scraper("nhl")
        scraper.session.get.return_value = _ok_response(data)
        result = scraper.standings(raw=True)
        assert isinstance(result, dict)
        assert "standings" in result

    def test_explicit_date_selects_historical_standings(self):
        scraper = _make_scraper("nhl")
        scraper.session.get.return_value = _ok_response({"standings": []})

        scraper.standings(season=20232024, date="2024-04-19", raw=True)

        assert scraper.session.get.call_args.args[0] == (
            "https://api-web.nhle.com/v1/standings/2024-04-19"
        )


class TestNHLTeamsBySeason:
    def test_in_progress_season_uses_today_not_future_january(self):
        scraper = _make_scraper("nhl")
        metadata = {"data": [{"id": 20262027, "startDate": "2026-10-01"}]}
        with patch("scrapernhl.client.date") as clock, patch.object(
            scraper, "_fetch", return_value=metadata
        ):
            clock.today.return_value.isoformat.return_value = "2026-12-22"
            assert scraper.url_for("teams_by_season", season=20262027).endswith(
                "/standings/2026-12-22"
            )

    def test_unstarted_season_is_rejected(self):
        scraper = _make_scraper("nhl")
        metadata = {"data": [{"id": 20262027, "startDate": "2026-10-01"}]}
        with patch("scrapernhl.client.date") as clock, patch.object(
            scraper, "_fetch", return_value=metadata
        ):
            clock.today.return_value.isoformat.return_value = "2026-08-01"
            with pytest.raises(ValueError, match="has not started"):
                scraper.url_for("teams_by_season", season=20262027)


class TestFetchErrors:
    def test_legacy_cached_response_is_migrated_without_refetch(self, tmp_path, scrapernhl_caplog):
        scraper = _make_scraper("nhl")
        scraper.cache = Cache(cache_dir=tmp_path)
        url = "https://api-web.nhle.com/v1/club-schedule-season/MTL/20242025"
        scraper.cache._get_legacy_cache_file(url).write_text(json.dumps({
            "timestamp": time.time(), "ttl": 3600, "data": {"games": [{"id": 1}]},
        }))

        assert scraper._fetch(url, cache_ttl=3600) == {"games": [{"id": 1}]}
        scraper.session.get.assert_not_called()
        assert not any(record.levelname == "WARNING" for record in scrapernhl_caplog.records)

    @pytest.mark.parametrize("cached", [{}, []])
    def test_empty_cached_response_is_not_refetched(self, cached):
        scraper = _make_scraper("nhl")
        scraper.cache.get.return_value = cached
        assert scraper._fetch("https://example.com/data", cache_ttl=60) == cached
        scraper.session.get.assert_not_called()

    def test_http_error_is_normalized_to_api_error(self):
        error_resp = MagicMock(spec=requests.Response)
        error_resp.status_code = 503
        error_resp.text = "Service Unavailable"
        error_resp.raise_for_status.side_effect = requests.exceptions.HTTPError(
            "503 Server Error",
            response=error_resp,
        )

        scraper = _make_scraper("nhl")
        scraper.session.get.return_value = error_resp

        with pytest.raises(APIError) as exc_info:
            scraper._fetch("https://api-web.nhle.com/v1/gamecenter/2023020001/play-by-play", cache_ttl=0)

        assert exc_info.value.status_code == 503
        assert "NHL HTTP error" in str(exc_info.value)
        assert "2023020001" in str(exc_info.value)

    def test_request_error_is_normalized_to_api_error(self):
        scraper = _make_scraper("ahl")
        scraper.session.get.side_effect = requests.exceptions.Timeout("timed out")

        with pytest.raises(APIError) as exc_info:
            scraper._fetch("https://lscluster.hockeytech.com/feed/index.php?feed=statviewfeed", cache_ttl=0)

        assert "AHL request failed" in str(exc_info.value)

    def test_json_decode_error_is_normalized_to_api_error(self):
        resp = MagicMock(spec=requests.Response)
        resp.status_code = 200
        resp.text = "{not-json"
        resp.raise_for_status.return_value = None

        scraper = _make_scraper("ahl")
        scraper.session.get.return_value = resp

        with pytest.raises(APIError) as exc_info:
            scraper._fetch("https://lscluster.hockeytech.com/feed/index.php?feed=statviewfeed", cache_ttl=0)

        assert exc_info.value.status_code == 200
        assert "failed to decode" in str(exc_info.value)

    def test_rate_limit_is_normalized_to_rate_limit_error(self):
        resp = MagicMock(spec=requests.Response)
        resp.status_code = 429
        resp.headers = {"Retry-After": "12"}
        resp.text = "Too Many Requests"
        resp.raise_for_status.return_value = None

        scraper = _make_scraper("ahl")
        scraper.session.get.return_value = resp

        with pytest.raises(RateLimitError) as exc_info:
            scraper._fetch("https://lscluster.hockeytech.com/feed/index.php?feed=statviewfeed", cache_ttl=0)

        assert exc_info.value.retry_after == 12


# ---------------------------------------------------------------------------
# scrape_multiple_games
# ---------------------------------------------------------------------------

class TestScrapeMultipleGames:
    def test_returns_concatenated_dataframe(self):
        data = {
            "plays": [{"typeDescKey": "faceoff", "timeInPeriod": "00:00"}],
            "homeTeam": {},
            "awayTeam": {},
        }
        scraper = _make_scraper("nhl")
        scraper.session.get.return_value = _ok_response(data)
        result = scraper.scrape_multiple_games([2023020001, 2023020002])
        assert isinstance(result, pd.DataFrame)
        assert len(result) == 2  # one event per game

    def test_empty_list_returns_empty_dataframe(self):
        scraper = _make_scraper("nhl")
        result = scraper.scrape_multiple_games([])
        assert isinstance(result, pd.DataFrame)
        assert result.empty

    def test_failed_game_logs_warning_not_raises(self):
        """A fetching failure is logged at WARNING level and does not abort the batch."""
        from unittest.mock import patch

        success_data = {
            "plays": [{"typeDescKey": "shot-on-goal", "timeInPeriod": "05:00"}],
            "homeTeam": {},
            "awayTeam": {},
        }
        error_resp = MagicMock(spec=requests.Response)
        error_resp.raise_for_status.side_effect = requests.exceptions.HTTPError(
            "500 Server Error"
        )

        scraper = _make_scraper("nhl")
        scraper.session.get.side_effect = [
            _ok_response(success_data),
            error_resp,
        ]

        with patch("scrapernhl.client.LOG.warning") as mock_warn:
            results = scraper.scrape_multiple_games([2023020001, 2023020002])

        # First game succeeded
        assert len(results) == 1
        # LOG.warning was called (not print, not raise)
        assert mock_warn.called
        # The failed game ID appears in the warning arguments
        warn_args = str(mock_warn.call_args)
        assert "2023020002" in warn_args

    def test_all_games_fail_returns_empty_dataframe(self):
        error_resp = MagicMock(spec=requests.Response)
        error_resp.raise_for_status.side_effect = requests.exceptions.HTTPError("500")

        scraper = _make_scraper("nhl")
        scraper.session.get.return_value = error_resp

        result = scraper.scrape_multiple_games([2023020001, 2023020002])
        assert isinstance(result, pd.DataFrame)
        assert result.empty

    def test_partial_failure_preserves_successful_games(self):
        """Games after a failed one are still processed."""
        data = {
            "plays": [{"typeDescKey": "faceoff", "timeInPeriod": "00:00"}],
            "homeTeam": {},
            "awayTeam": {},
        }
        error_resp = MagicMock(spec=requests.Response)
        error_resp.raise_for_status.side_effect = requests.exceptions.HTTPError("500")

        scraper = _make_scraper("nhl")
        scraper.session.get.side_effect = [
            _ok_response(data),   # game 1: success
            error_resp,            # game 2: failure
            _ok_response(data),   # game 3: success
        ]
        result = scraper.scrape_multiple_games([2023020001, 2023020002, 2023020003])
        assert len(result) == 2  # two successful games

    def test_retries_transient_game_failure_before_recording_error(self):
        from scrapernhl.exceptions import APIError

        scraper = _make_scraper("nhl")
        calls = {"count": 0}

        def fake_play_by_play(game_id, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise APIError("Request failed: Response ended prematurely")
            return pd.DataFrame({"gameId": [game_id], "event": ["faceoff"]})

        with patch.object(scraper, "play_by_play", side_effect=fake_play_by_play):
            result = scraper.scrape_multiple_games(
                [2023020001],
                max_retries=1,
                retry_delay=0,
                return_errors=True,
            )

        assert isinstance(result, type(scraper.scrape_multiple_games([], return_errors=True)))
        assert len(result.data) == 1
        assert result.errors == []
        assert calls["count"] == 2

    @pytest.mark.anyio
    async def test_async_batch_retries_transient_game_failure(self):
        from scrapernhl.exceptions import APIError

        scraper = _make_scraper("nhl")
        calls = {"count": 0}

        async def fake_play_by_play_async(game_id, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise APIError("Request failed: Response ended prematurely")
            return pd.DataFrame({"gameId": [game_id], "event": ["faceoff"]})

        with patch.object(scraper, "play_by_play_async", side_effect=fake_play_by_play_async):
            result = await scraper.scrape_multiple_games_async(
                [2023020001],
                concurrency=1,
                max_retries=1,
                retry_delay=0,
            )

        assert len(result.data) == 1
        assert result.errors == []
        assert calls["count"] == 2


class TestGameBundles:
    def test_scrape_game_bundle_routes_through_nhl_stages(self):
        scraper = _make_scraper("nhl")
        bundle = GameBundle(league="nhl", game_id="2023020001", tables={"pbp": pd.DataFrame({"eventId": [1]})})

        with patch("scrapernhl.nhl.stages.build_nhl_game_bundle", return_value=bundle) as build_bundle:
            result = scraper.scrape_game_bundle("2023020001")

        build_bundle.assert_called_once_with(scraper, "2023020001", add_goal_replay=False, include_replay_features=False)
        assert result is bundle

    def test_scrape_game_bundle_builds_nhl_bundle(self):
        scraper = _make_scraper("nhl")
        pbp = pd.DataFrame({"gameId": [2023020001], "eventId": [1], "eventType": ["goal"], "period": [1]})
        shifts = pd.DataFrame({"gameId": [2023020001], "playerId": [10]})
        rosters = pd.DataFrame({"playerId": [10], "fullName": ["Ada Lovelace"]})
        strengths = pd.DataFrame({"team_str_home": ["5v5"]})
        game_data = {"id": 2023020001, "rosterSpots": [{"playerId": 10, "fullName": "Ada Lovelace"}]}

        with patch("scrapernhl.nhl.game_pipeline._scrape_game_components",
                   return_value=(pbp, shifts, rosters, "MTL", "TOR", strengths, game_data)) as collect:
            with patch.object(scraper, "strengths_by_second", return_value=strengths) as strengths_by_second:
                with patch.object(scraper, "seconds_matrix", return_value=pd.DataFrame({"sec": [0]})) as seconds_matrix:
                    bundle = scraper.scrape_game_bundle("2023020001")

        collect.assert_called_once_with("2023020001", add_goal_replay_data=False)
        seconds_matrix.assert_called_once()
        strengths_by_second.assert_called_once()
        assert isinstance(bundle, GameBundle)

    def test_scrape_game_bundle_validates_internal_pbp_schema(self):
        scraper = _make_scraper("nhl")
        pbp = pd.DataFrame(
            {
                "gameId": [2023020001],
                "eventId": [1],
                "eventType": ["goal"],
                "period": [1],
            }
        )
        shifts = pd.DataFrame({"gameId": [2023020001], "playerId": [10]})
        rosters = pd.DataFrame({"playerId": [10], "fullName": ["Ada Lovelace"]})
        strengths = pd.DataFrame({"team_str_home": ["5v5"]})
        game_data = {"id": 2023020001, "rosterSpots": [{"playerId": 10, "fullName": "Ada Lovelace"}]}

        with patch("scrapernhl.nhl.game_pipeline._scrape_game_components",
                   return_value=(pbp, shifts, rosters, "MTL", "TOR", strengths, game_data)):
            with patch.object(scraper, "strengths_by_second", return_value=strengths):
                with patch.object(scraper, "seconds_matrix", return_value=pd.DataFrame({"sec": [0]})):
                    bundle = scraper.scrape_game_bundle("2023020001")

        bundle.validate_tables()

    def test_pbp_analytics_tables_routes_through_feature_builder(self):
        scraper = _make_scraper("nhl")
        pbp = pd.DataFrame({"Event": ["GOAL"], "elapsedTime": [10], "eventTeam": ["MTL"]})
        tables = PBPAnalyticsTables(
            toi_by_strength=pd.DataFrame({"strength": ["5v5"]}),
            toi_by_player_and_strength=pd.DataFrame({"player1Id": [1]}),
            toi_by_player_and_score_state=pd.DataFrame({"player1Id": [1], "score_diff": [0]}),
            on_ice_stats_by_player_strength=pd.DataFrame({"player1Id": [1]}),
            combo_on_ice_stats=pd.DataFrame({"team": ["MTL"]}),
            combo_on_ice_stats_both_teams=pd.DataFrame({"team": ["MTL"]}),
            team_strength_aggregates=pd.DataFrame({"team": ["MTL"]}),
            team_strength_score_state_aggregates=pd.DataFrame({"team": ["MTL"], "score_state": ["tied"]}),
            score_adjusted_team_strength_aggregates=pd.DataFrame({"team": ["MTL"]}),
        )

        with patch("scrapernhl.client.build_nhl_pbp_analytics_tables", return_value=tables) as mock_build:
            result = scraper.pbp_analytics_tables(pbp, focus_team="MTL", combo_n_team=1, combo_min_toi=0)

        assert result is tables
        mock_build.assert_called_once_with(
            pbp,
            focus_team="MTL",
            combo_n_team=1,
            combo_m_opp=0,
            combo_min_toi=0,
            include_goalies=False,
            rates=False,
        )

    def test_game_pbp_analytics_uses_game_pbp_result(self):
        scraper = _make_scraper("nhl")
        pbp = pd.DataFrame({"Event": ["GOAL"], "elapsedTime": [10], "eventTeam": ["MTL"]})
        tables = PBPAnalyticsTables(
            toi_by_strength=pd.DataFrame(),
            toi_by_player_and_strength=pd.DataFrame(),
            toi_by_player_and_score_state=pd.DataFrame(),
            on_ice_stats_by_player_strength=pd.DataFrame(),
            combo_on_ice_stats=pd.DataFrame(),
            combo_on_ice_stats_both_teams=pd.DataFrame(),
            team_strength_aggregates=pd.DataFrame(),
            team_strength_score_state_aggregates=pd.DataFrame(),
            score_adjusted_team_strength_aggregates=pd.DataFrame(),
        )

        with patch.object(scraper, "game_pbp", return_value=pbp) as mock_game_pbp:
            with patch.object(scraper, "pbp_analytics_tables", return_value=tables) as mock_tables:
                result = scraper.game_pbp_analytics("2023020001", combo_n_team=1, combo_min_toi=0)

        assert result is tables
        mock_game_pbp.assert_called_once_with("2023020001", add_goal_replay=False)
        mock_tables.assert_called_once_with(
            pbp,
            focus_team=None,
            combo_n_team=1,
            combo_m_opp=0,
            combo_min_toi=0,
            include_goalies=False,
            rates=False,
        )

    def test_historical_pbp_analytics_aggregates_game_results(self):
        scraper = _make_scraper("nhl")
        table_one = PBPAnalyticsTables(
            toi_by_strength=pd.DataFrame({"game_id": [1], "strength": ["5v5"], "seconds": [600], "minutes": [10.0]}),
            toi_by_player_and_strength=pd.DataFrame({"game_id": [1], "player1_id": [10], "player1_name": ["Ada"], "event_team": ["MTL"], "strength": ["5v5"], "seconds": [600], "minutes": [10.0]}),
            toi_by_player_and_score_state=pd.DataFrame({"game_id": [1], "player1_id": [10], "player1_name": ["Ada"], "event_team": ["MTL"], "score_diff": [0], "score_state": ["tied"], "seconds": [400], "minutes": [6.666667]}),
            on_ice_stats_by_player_strength=pd.DataFrame({"game_id": [1], "player1_id": [10], "player1_name": ["Ada"], "event_team": ["MTL"], "strength": ["5v5"], "seconds": [600], "minutes": [10.0], "CF": [12], "CA": [8]}),
            combo_on_ice_stats=pd.DataFrame({"game_id": [1], "team": ["MTL"], "opp": ["TOR"], "team_combo": ["Ada"], "opp_combo": ["ANY"], "strength": ["5v5"], "seconds": [600], "minutes": [10.0], "CF": [12], "CA": [8]}),
            combo_on_ice_stats_both_teams=pd.DataFrame({"game_id": [1], "team": ["MTL"], "opp": ["TOR"], "team_combo": ["Ada"], "opp_combo": ["ANY"], "strength": ["5v5"], "seconds": [600], "minutes": [10.0], "CF": [12], "CA": [8]}),
            team_strength_aggregates=pd.DataFrame({"game_id": [1], "team": ["MTL"], "opp": ["TOR"], "strength": ["5v5"], "seconds": [600], "minutes": [10.0], "CF": [12], "CA": [8]}),
            team_strength_score_state_aggregates=pd.DataFrame({"game_id": [1], "team": ["MTL"], "opp": ["TOR"], "strength": ["5v5"], "score_diff": [0], "score_state": ["tied"], "seconds": [600], "minutes": [10.0], "CF": [12], "CA": [8]}),
            score_adjusted_team_strength_aggregates=pd.DataFrame({"game_id": [1], "team": ["MTL"], "opp": ["TOR"], "strength": ["5v5"], "seconds": [600], "minutes": [10.0], "CF": [12.0], "CA": [8.0]}),
        )
        table_two = PBPAnalyticsTables(
            toi_by_strength=pd.DataFrame({"game_id": [2], "strength": ["5v5"], "seconds": [600], "minutes": [10.0]}),
            toi_by_player_and_strength=pd.DataFrame({"game_id": [2], "player1_id": [10], "player1_name": ["Ada"], "event_team": ["MTL"], "strength": ["5v5"], "seconds": [600], "minutes": [10.0]}),
            toi_by_player_and_score_state=pd.DataFrame({"game_id": [2], "player1_id": [10], "player1_name": ["Ada"], "event_team": ["MTL"], "score_diff": [0], "score_state": ["tied"], "seconds": [400], "minutes": [6.666667]}),
            on_ice_stats_by_player_strength=pd.DataFrame({"game_id": [2], "player1_id": [10], "player1_name": ["Ada"], "event_team": ["MTL"], "strength": ["5v5"], "seconds": [600], "minutes": [10.0], "CF": [12], "CA": [8]}),
            combo_on_ice_stats=pd.DataFrame({"game_id": [2], "team": ["MTL"], "opp": ["BOS"], "team_combo": ["Ada"], "opp_combo": ["ANY"], "strength": ["5v5"], "seconds": [600], "minutes": [10.0], "CF": [12], "CA": [8]}),
            combo_on_ice_stats_both_teams=pd.DataFrame({"game_id": [2], "team": ["MTL"], "opp": ["BOS"], "team_combo": ["Ada"], "opp_combo": ["ANY"], "strength": ["5v5"], "seconds": [600], "minutes": [10.0], "CF": [12], "CA": [8]}),
            team_strength_aggregates=pd.DataFrame({"game_id": [2], "team": ["MTL"], "opp": ["BOS"], "strength": ["5v5"], "seconds": [600], "minutes": [10.0], "CF": [12], "CA": [8]}),
            team_strength_score_state_aggregates=pd.DataFrame({"game_id": [2], "team": ["MTL"], "opp": ["BOS"], "strength": ["5v5"], "score_diff": [0], "score_state": ["tied"], "seconds": [600], "minutes": [10.0], "CF": [12], "CA": [8]}),
            score_adjusted_team_strength_aggregates=pd.DataFrame({"game_id": [2], "team": ["MTL"], "opp": ["BOS"], "strength": ["5v5"], "seconds": [600], "minutes": [10.0], "CF": [12.0], "CA": [8.0]}),
        )

        with patch.object(scraper, "game_pbp_analytics", side_effect=[table_one, table_two]) as mock_game_analytics:
            result = scraper.historical_pbp_analytics(["2023020001", "2023020002"], combo_n_team=1, combo_min_toi=0)

        assert result.toi_by_player_and_strength["seconds"].iloc[0] == 1200
        assert result.toi_by_player_and_strength["games_played"].iloc[0] == 2
        assert mock_game_analytics.call_count == 2

    def test_scrape_game_bundles_returns_successes_only(self):
        scraper = _make_scraper("nhl")
        bundle = GameBundle(
            league="nhl",
            game_id="2023020001",
            tables={"pbp": pd.DataFrame({"eventId": [1]})},
        )

        with patch.object(scraper, "scrape_game_bundle", side_effect=[bundle, RuntimeError("boom")]):
            result = scraper.scrape_game_bundles(["2023020001", "2023020002"], max_workers=2)

        assert len(result) == 1
        assert result[0].game_id == "2023020001"

    def test_scrape_game_bundles_strict_reports_failed_ids(self):
        from scrapernhl.exceptions import BatchScrapeError

        scraper = _make_scraper("nhl")
        bundle = GameBundle(league="nhl", game_id="1", tables={"pbp": pd.DataFrame({"eventId": [1]})})

        def collect(game_id):
            if game_id == "2":
                raise RuntimeError("boom")
            return bundle

        with patch.object(scraper, "scrape_game_bundle", side_effect=collect):
            with pytest.raises(BatchScrapeError) as exc_info:
                scraper.scrape_game_bundles(["1", "2"], strict=True)

        assert [(game_id, str(error)) for game_id, error in exc_info.value.failures] == [("2", "boom")]

    def test_historical_dataset_forwards_strict(self):
        from scrapernhl.exceptions import BatchScrapeError

        scraper = _make_scraper("nhl")
        with patch.object(scraper, "scrape_game_bundle", side_effect=RuntimeError("boom")):
            with pytest.raises(BatchScrapeError):
                scraper.scrape_historical_dataset(["1"], strict=True)

    def test_strict_bundles_reject_empty_play_by_play(self):
        from scrapernhl.exceptions import BatchScrapeError

        scraper = _make_scraper("nhl")
        bundle = GameBundle(league="nhl", game_id="1", tables={"pbp": pd.DataFrame()})
        with patch.object(scraper, "scrape_game_bundle", return_value=bundle):
            with pytest.raises(BatchScrapeError, match="1"):
                scraper.scrape_game_bundles(["1"], strict=True)

    @pytest.mark.anyio
    async def test_async_game_bundles_respect_concurrency(self):
        import asyncio

        scraper = _make_scraper("nhl")
        active = 0
        peak = 0

        async def collect(scraper, game_id, **kwargs):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.01)
            active -= 1
            return GameBundle(league="nhl", game_id=game_id)

        with patch("scrapernhl.client_dataset.scrape_game_bundle_async", side_effect=collect):
            result = await scraper.scrape_game_bundles_async(["1", "2", "3", "4"], concurrency=2)
        assert len(result) == 4
        assert peak == 2

        with pytest.raises(ValueError, match="concurrency"):
            await scraper.scrape_game_bundles_async(["1"], concurrency=0)

    @pytest.mark.requires_pyarrow
    def test_scrape_historical_dataset_returns_polars_when_requested(self):
        scraper = _make_scraper("nhl")
        bundles = [
            GameBundle(league="nhl", game_id="1", tables={"pbp": pd.DataFrame({"gameId": [1], "eventId": [10]})}),
            GameBundle(league="nhl", game_id="2", tables={"pbp": pd.DataFrame({"gameId": [2], "eventId": [20]})}),
        ]

        with patch.object(scraper, "scrape_game_bundles", return_value=bundles):
            result = scraper.scrape_historical_dataset(["1", "2"], table="pbp", engine="polars")

        assert result.height == 2

    def test_scrape_training_dataset_routes_to_client_dataset_helper(self):
        scraper = _make_scraper("nhl")

        with patch("scrapernhl.client_dataset.scrape_training_dataset") as build_training:
            scraper.scrape_training_dataset(["1", "2"], feature_sets=["event"], target="is_goal_event")

        build_training.assert_called_once_with(
            scraper,
            ["1", "2"],
            feature_sets=["event"],
            target="is_goal_event",
            include_replay=False,
            engine="pandas",
        )

    @pytest.mark.anyio
    async def test_scrape_training_dataset_async_routes_to_client_dataset_helper(self):
        scraper = _make_scraper("nhl")

        with patch("scrapernhl.client_dataset.scrape_training_dataset_async", return_value=MagicMock()) as build_training:
            await scraper.scrape_training_dataset_async(
                ["1", "2"],
                feature_sets=["event", "score_state"],
                target="next_event_is_goal",
            )

        build_training.assert_called_once_with(
            scraper,
            ["1", "2"],
            feature_sets=["event", "score_state"],
            target="next_event_is_goal",
            include_replay=False,
            engine="pandas",
            add_goal_replay=False,
            include_replay_features=False,
            concurrency=4,
        )


# ---------------------------------------------------------------------------
# _stamp (lineage columns)
# ---------------------------------------------------------------------------

class TestStamp:
    def test_stamp_adds_scraped_at_and_league(self):
        scraper = _make_scraper("nhl")
        df = pd.DataFrame({"points": [50, 60]})
        result = scraper._stamp(df)
        assert "scraped_at" in result.columns
        assert "league" in result.columns
        assert result["league"].iloc[0] == "nhl"

    def test_stamp_does_not_overwrite_existing_columns(self):
        scraper = _make_scraper("nhl")
        df = pd.DataFrame({"scraped_at": ["2024-01-01"], "league": ["ahl"]})
        result = scraper._stamp(df)
        # Pre-existing values are kept
        assert result["scraped_at"].iloc[0] == "2024-01-01"
        assert result["league"].iloc[0] == "ahl"
