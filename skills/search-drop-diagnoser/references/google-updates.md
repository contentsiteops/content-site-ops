# Confirmed Google ranking updates, 2025-2026

Read this when the user asks "was it the core update?" or when a drop needs to be lined up with
Google's announced updates.

**Source**: Google Search Status Dashboard, ranking incidents
(https://status.search.google.com/products/rGHU1u87FJnkP6W2GwMi/history, its incident pages,
and https://status.search.google.com/incidents.json).
**Verified on 2026-11-29.** Times are as published; dates below are US Pacific (the time zone
GSC uses for daily data).

| Update | Start (PT) | Rollout complete (PT) | Duration on dashboard |
|---|---|---|---|
| March 2025 core update | 2025-03-13 09:00 | 2025-03-27 05:35 | 13 days 21 hours |
| June 2025 core update | 2025-06-30 07:30 | 2025-07-17 01:00 | 16 days 18 hours |
| August 2025 spam update | 2025-08-26 09:00 | 2025-09-22 00:00 | 26 days 15 hours |
| December 2025 core update | 2025-12-11 09:25 | 2025-12-29 11:00 | 18 days 2 hours |
| February 2026 Discover update (Discover only, not web search) | 2026-02-05 09:00 | 2026-02-27 02:00 | 21 days 17 hours |
| March 2026 spam update | 2026-03-24 12:00 | 2026-03-25 07:30 | 19 hours 30 minutes |
| March 2026 core update | 2026-03-27 02:00 | 2026-04-08 06:00 | 12 days 4 hours |
| May 2026 core update | 2026-05-21 08:40 | 2026-06-02 05:40 | 11 days 21 hours |
| June 2026 spam update | 2026-06-24 09:00 | 2026-06-26 10:00 | 2 days 1 hour |
| August 2026 spam update | 2026-08-18 09:27 | 2026-08-21 01:49 | 2 days 16 hours |
| September 2026 spam update | 2026-09-24 09:15 | 2026-10-08 01:00 | 13 days 16 hours |
| November 2026 core update | 2026-11-10 10:06 | 2026-11-24 06:03 | 13 days 20 hours |

Pre-announced, **not started** as of 2026-11-29: "December 2026 core update" (announcement posted
2026-11-24 07:02 PT, no start date). Do not treat the announcement time as a start.

The 2026 rows were read from `incidents.json` (UTC) and converted to PT; the 2025 rows from the
individual incident pages. Only ranking updates listed on the dashboard are included; smaller
unannounced changes happen all the time and are not listed anywhere.

## How to use

- A ready-made events file is in `assets/google-updates-2025-2026.csv` (date,label,end). Pass it to
  the script with a second `--events` flag next to the user's own events.
- **This table goes stale.** If the user's data is newer than 2026-11-29, or the dates matter for
  a decision, ask the user to open https://status.search.google.com/ and confirm (or paste) the
  entries for their window. If you have web access, open the dashboard yourself and label the
  entry "confirmed (opened <date>)". Without that, label any newer update "unverified".
- A rollout spans days to weeks; effects can appear at any point in it. Judge after completion
  plus about a week (see decision-rules.md).
- A drop that starts *before* an update's start date was not caused by that update.
