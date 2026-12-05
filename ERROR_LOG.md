# Weather dashboard: Error Log

Append-only record of every error in this project: what broke, what it cost, what it taught.
Errors are logged deliberately. The point is not to look clean, it is to not repeat them.
Sprint context for each entry is in [SPRINT_LOG.md](SPRINT_LOG.md).

| # | Sprint | Error | Cost | Lesson | Fix |
| :-- | :-- | :-- | :-- | :-- | :-- |
| E1 | S0 | "pyarrow requires NumPy 2.0 or newer, found 1.26.4". Streamlit depends on pyarrow without a pin, so a fresh install pulled pyarrow 26 against the 2024 NumPy pin | The 8 hour forecast table failed to load | Pin the transitive packages that matter, not only the direct ones; a partial pin set rots | Moved the whole set to a current compatible group and pinned pyarrow |
| E2 | S0 | Wind Speed showed "26°F (-3°C)". The scraper matched any row label containing "Wind", and the later "Wind Chill" row overwrote "Wind Speed" | A temperature displayed as wind speed, silently | Match labels exactly; substring matching on scraped text fails quietly | Exact match on "Wind Speed"; the rebuild drops HTML scraping for the JSON API |
