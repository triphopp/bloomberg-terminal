# Settings and upkeep

## SETTINGS

The gear in the header, or `SETTINGS` in the search box.

![SETTINGS](../images/settings.png)

| Kept in | What |
|---|---|
| **This browser** | Panels of MKT, live prices, what the chart's tools start from |
| **This machine** (`backend/.env`) | Risk rules, alerts, AI, Google Calendar, background jobs, data plans, API keys, limits |

A key goes in and is never shown or logged. A change that needs a restart says so and offers it. Settings that decide where
data lives are left out on purpose: change those in `backend/.env`.

## STATUS

`STATUS` in the search box shows the quote provider, sync between machines, and problems found in the background. On Windows
the tray icon reports the same.

## Logs

| File | What it records |
|---|---|
| `logs/errors.jsonl` | Every warning and error of the backend and the page, one group per problem |
| `logs/upstream.jsonl` | Every call to a data source: failures, retries, stale data. Never a URL or a key |
| `logs/backend.log` · `frontend.log` · `stream.log` | The servers' own output |

```bash
python backend/scripts/error_report.py --trace              # with our lines of each traceback
python backend/scripts/upstream_report.py --hours 24        # a longer window
python backend/scripts/upstream_report.py --source FRED     # one source
```

One target failing over and over is a dead series, not an outage. DNS failures at several sources are your connection.

## The same book on two machines

Set `SYNC_DIR` to a cloud folder that both machines see. Each writes its changes there as a log, and the other replays them.
Two edits of the same row become a conflict, which `STATUS` shows for you to decide. Update the code on both machines
before you use a new feature on one of them.

## Rust kernels

They build themselves after a pull and when the backend starts. By hand:

```bash
python backend/native/bt_native/build.py           # build
python backend/native/bt_native/build.py --check   # report only
```

Without a current build, older calculations fall back to Python: the same numbers, slower. Newer ones have no fallback and
say which command to run.

## Taking new pictures for these pages

The repository is public, so pictures never come from a real book. Run a second backend with its own `PORTFOLIO_DB`,
`LOCALAPPDATA`, `SYNC_DIR` and `ASK_SESSIONS_DIR`, with `SYNC_ENABLED`, `SYNC_AUTODETECT` and `OPLOG_ENABLED` set to `false`,
on other ports, and fill it with invented data. For OPT use a scenario: **DATA → SCENARIO**. Replace news headlines: they
belong to their publishers.
