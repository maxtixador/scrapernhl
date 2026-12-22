"""Execute selected documentation examples against frozen data."""

import json
import re
import shlex
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from click.testing import CliRunner

from scrapernhl import HockeyScraper, scrape
from scrapernhl.cli import cli
from scrapernhl.dataset import GameBundle

ROOT = Path(__file__).resolve().parents[1]


def test_api_notebook_cli_examples_match_registered_commands():
    notebook = json.loads((ROOT / "docs" / "api_notebook.ipynb").read_text(encoding="utf-8"))
    section = next(
        "".join(cell["source"])
        for cell in notebook["cells"]
        if cell["cell_type"] == "markdown" and "## 16 — CLI Reference" in "".join(cell["source"])
    )
    commands = [
        shlex.split(line)
        for line in section.split("```bash\n", 1)[1].split("```", 1)[0].splitlines()
        if line.startswith("scrapernhl ")
    ]
    assert commands
    for command in commands:
        result = CliRunner().invoke(cli, [*command[1:], "--help"])
        assert result.exit_code == 0, (command, result.output)


def test_readme_historical_standings_example_passes_date():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    line = next(
        line for line in readme.splitlines()
        if re.match(r"standings\s*=\s*scrape\('nhl',\s*'standings'", line)
    )
    with patch.object(HockeyScraper, "standings", return_value={"standings": []}) as standings:
        exec(line, {"scrape": scrape})
    standings.assert_called_once_with(date="2024-04-18")


def test_notebook_workflow_bundle_example_with_frozen_fixture():
    docs = (ROOT / "docs" / "notebook-workflows.md").read_text(encoding="utf-8")
    section = docs.split("### Pattern 3:", 1)[1]
    code = section.split("```python\n", 1)[1].split("```", 1)[0]
    fixture = json.loads((ROOT / "tests" / "fixtures" / "nhl_bundle_fixture.json").read_text())
    bundle = GameBundle(
        league=fixture["league"],
        game_id=fixture["game_id"],
        tables={name: pd.DataFrame(rows) for name, rows in fixture["tables"].items()},
    )
    scraper = HockeyScraper("nhl")
    with patch.object(scraper, "scrape_game_bundle", return_value=bundle):
        namespace = {"nhl": scraper}
        exec(code, namespace)
    assert len(namespace["pbp"]) == 2
    assert len(namespace["shifts"]) == 1
    assert len(namespace["rosters"]) == 1


def test_release_announcement_replay_example_uses_public_columns():
    announcement = (ROOT / "docs" / "announcements" / "version-040.md").read_text(encoding="utf-8")
    section = announcement.split("## Notebook Workflow", 1)[1]
    code = section.split("```python\n", 1)[1].split("```", 1)[0]
    url = "https://example.test/replay.json"
    pbp = pd.DataFrame({"ppt_replay_url": [None, url]})
    scraper = HockeyScraper("nhl")

    with (
        patch("scrapernhl.HockeyScraper", return_value=scraper),
        patch.object(scraper, "play_by_play", return_value=pbp),
        patch.object(scraper, "goal_replay_df", return_value=pd.DataFrame()) as tracking,
        patch.object(scraper, "goal_replay_with_pbp", return_value=pd.DataFrame()) as joined,
        patch.object(scraper, "goal_replay_summary", return_value=pd.DataFrame()) as summary,
    ):
        exec(code, {})

    tracking.assert_called_once_with(url)
    joined.assert_called_once_with(url, pbp=pbp)
    summary.assert_called_once_with(url)
