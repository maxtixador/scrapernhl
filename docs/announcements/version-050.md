---
title: Version 0.5.0
categories: ["announcements"]
---

# ANNOUNCEMENT: Version 0.5.0


朋友们，你们好! Hello everyone! Salut tout le monde!

I'm excited to share what I've been working on for `scrapernhl` version
`0.5.0`! This release focuses on making the data more consistent, the
validation more useful, and the notebook-to-dataset workflow more dependable.
I also took a closer look at the project as a whole, from the public API and
live endpoints to the documentation and examples. You'll find that assessment
and its history below.

I want it to be easier to trust what comes back from the scraper and to take
that data straight into your own hockey analysis. There are a couple of
important changes to existing code, so please take a look at the migration
notes before updating!

## What's New

- **More consistent public DataFrames:** NHL `scrape_plays()` now follows the
  same `snake_case` naming convention as the other public client methods.
- **Stronger dataset checks:** opt-in strict validation checks values as well
  as required columns, while accepting legitimate pregame events without a
  period. Normalization preserves a numeric column and logs a warning if it
  encounters a non-null value that cannot be converted.
- **More dependable replay and training workflows:** replay-enabled bundles
  use the normalized replay columns, compute time-to-goal per clip, and
  support Parquet export. Training features keep their rows when event IDs
  are missing or repeated.
- **Safer season behavior:** omitted seasons use the latest available regular
  season where metadata permits. NHL historical standings require an explicit
  date rather than silently returning current standings.
- **Clearer HockeyTech assists:** empty first- and second-assist IDs are treated
  as missing rather than incorrectly reported as malformed values.
- **Cleaner NHL internals:** client methods now call their implementation
  modules directly; the deprecated compatibility imports remain available.
- **More testing:** recorded upstream samples exercise the core public client
  across all six leagues and selected NHL and HockeyTech-specific workflows.
  Scheduled live checks cover raw endpoints and representative client paths.

Here's how to opt into strict checks for a game bundle:

```python
from scrapernhl import HockeyScraper

nhl = HockeyScraper("nhl")
bundle = nhl.scrape_game_bundle(2023020001)
bundle.validate_tables(strict=True)
```

Strict validation is not a guarantee of upstream data quality: a parser may
already have discarded a malformed value before schema normalization sees it.
Inspect the raw response when that distinction matters.

## Migration Notes

- `HockeyScraper("nhl").scrape_plays()` now returns names such as `game_id`,
  `event_id`, and `type_desc_key` instead of `gameId`, `eventId`, and
  `typeDescKey`. The lower-level `scrapePlays()` keeps its original output.
- In bundle PBP, `game_pbp()`, and event features, shift clock durations are
  in `shift_duration`; numeric event durations remain in `duration`.
- If a numeric column contains a malformed non-null value, schema
  normalization now preserves the column instead of converting that value to
  null. Strict validation can then report it.

## Documentation and Notebooks

The five tutorial notebooks and API notebook have been updated for the current
workflows and executed successfully in isolated directories. Their saved outputs
are cleared so you can rerun them with fresh data; the examples use live
services and some create local export files.
The [notebook guide](../notebook-workflows.md), [API reference](../api.md), and
[architecture guide](../architecture.md) have also been updated.

## Verification and Remaining Boundaries

The latest local checks were run on macOS with Python 3.12.2. The offline suite
passed **517 tests**, and the earlier complete live integration suite passed
**514 tests with zero skips**. Recorded samples and live checks cover selected
responses, not every endpoint, parameter, season, or future upstream change.
The CI matrix covers additional Python and operating-system combinations, but
those combinations were not run locally.

The strict documentation build can warn when a new page has no Git revision
history; that will change when the pages are committed. The
[release checklist](../release-checklist.md) records the current release gate.

## Resources

- [Documentation](https://maxtixador.github.io/scrapernhl/)
- [API Reference](../api.md)
- [Notebook workflows](../notebook-workflows.md)
- [Changelog](https://github.com/maxtixador/scrapernhl/blob/master/CHANGELOG.md)
- [GitHub issues](https://github.com/maxtixador/scrapernhl/issues)

## Thank You

Thank you to everyone using ScraperNHL and sharing feedback! I hope these
changes make it easier to spend less time cleaning hockey data and more time
exploring it. Please let me know what you think or open an issue if you run
into trouble.

Happy scraping!
