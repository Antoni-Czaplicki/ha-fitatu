# Fitatu for Home Assistant

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)
[![Validate](https://github.com/Antoni-Czaplicki/ha-fitatu/actions/workflows/validate.yml/badge.svg)](https://github.com/Antoni-Czaplicki/ha-fitatu/actions/workflows/validate.yml)

Home Assistant custom integration for [Fitatu](https://www.fitatu.com). Signs in directly to your Fitatu account to track daily calories, macronutrients, targets, water intake, logged meals, and corrected long-term daily statistics.

- **Direct Fitatu login** — no third-party bridge or companion service required.
- **Token-only persistence** — your password is used once during setup/reauth to obtain session tokens and is never saved. Access tokens refresh automatically.
- **Read-only** — the integration only reads your diary, goals, and water intake and never modifies Fitatu data.
- **Accurate historical statistics** — imports external statistics every hour for a configurable backfill window so late meal edits and additions are reflected in Home Assistant charts.

> **Note:** Fitatu does not offer an official public API. This integration uses the same unofficial web/mobile API endpoints as the Fitatu app and may break if Fitatu changes its backend.

## Installation

### HACS / Home Assistant Marketplace (recommended)

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Antoni-Czaplicki&repository=ha-fitatu&category=integration)

1. Open **HACS** in Home Assistant.
2. Open the menu (⋮) → **Custom repositories**.
3. Add `https://github.com/Antoni-Czaplicki/ha-fitatu` with category **Integration**.
4. Download **Fitatu** and restart Home Assistant.

### Manual

1. Copy `custom_components/fitatu/` to `/config/custom_components/fitatu/`.
2. Restart Home Assistant.

## Configuration

Go to **Settings → Devices & services → Add integration → Fitatu** and enter:

- **Email**: your Fitatu account email address
- **Password**: your Fitatu password (used once to obtain session tokens; not stored)
- **Fitatu region**: regional Fitatu server for your account (e.g. `pl-pl`, `en-gb`, `de-de`)

When your session can no longer be refreshed automatically, Home Assistant will prompt you to reauthenticate via the standard repair/reauth flow.

### Options

Click **Configure** on the Fitatu integration entry:

- **Polling interval**: how often today's sensors refresh (default: `10` min, range: `2–180` min)
- **Days of history to keep corrected**: backfill window re-imported every hour into external statistics (default: `14` days, max: `31` days)

Changing an option automatically reloads the integration.

## Entities

All entities belong to a single **Fitatu** service device.

| Key | Default entity ID (English) | Unit | State class |
|---|---|---|---|
| `calories_logged` | `sensor.fitatu_calories_logged_today` | kcal | `total` + `last_reset` |
| `protein_logged` / `fat_logged` / `carbs_logged` | `sensor.fitatu_*_logged_today` | g | `total` + `last_reset` |
| `calories_target`, `protein_target`, `fat_target`, `carbs_target` | `sensor.fitatu_calorie_target`, `sensor.fitatu_*_target` | kcal / g | `measurement` |
| `calories_remaining` | `sensor.fitatu_calories_remaining` | kcal | `measurement` (target − logged; can be negative) |
| `water` | `sensor.fitatu_water_today` | mL (`volume`) | `total` + `last_reset` |
| `meals` | `sensor.fitatu_meals_today` | item count | none (unrecorded `meals` attribute with bucket, name, macros) |

- **Targets**: read from Fitatu's per-day and diet plan settings (`unknown` when not set).
- **Why `total` + `last_reset`**: daily nutrition resets at local midnight and can decrease when foods are removed. `total` with `last_reset` handles decreases accurately, whereas `total_increasing` would misinterpret drops as meter resets.

## Whole-day external statistics

Live sensors only capture what Home Assistant observed while a day was still "today". Because meals are often logged or edited retroactively, the integration also imports external statistics on startup and once per hour, rewriting one hourly row per day at local midnight for the configured backfill window:

| Statistic ID | Unit | `unit_class` |
|---|---|---|
| `fitatu:calories_logged` | kcal | none |
| `fitatu:protein_logged` | g | none |
| `fitatu:fat_logged` | g | none |
| `fitatu:carbs_logged` | g | none |
| `fitatu:water` | mL | `volume` |

### Dashboard chart example

Use a **Statistics graph** card with `stat_types: [change]` and `period: day` so each bar shows the exact total for that day:

```yaml
type: statistics-graph
title: Calories per day
chart_type: bar
period: day
days_to_show: 14
stat_types:
  - change
entities:
  - fitatu:calories_logged
```

## Development & Tests

Tests use `pytest-homeassistant-custom-component` on Python 3.14:

```bash
python -m venv .venv
.venv/bin/pip install pytest-homeassistant-custom-component==0.13.375 habluetooth==7.1.2
.venv/bin/python -m pytest
```

## License

[MIT](LICENSE)
