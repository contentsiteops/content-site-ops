# Measurement traps in Search Console data

Read this when `diagnosis.json` reports a trap as found, or before you state any
number about a drop. Each trap below has: what it looks like, why it happens, how
`diagnose.py` checks it, and how to report it.

Evidence labels used here:
- **Google docs (verified 2026-11-25)**: stated in Google's Search Console help, opened on that date.
- **Field observation**: seen in 2026 while operating several content sites. Not
  documented by Google. Tell the user to verify it in their own account.

## Contents
1. Fresh / partial last days
2. Table row cap and anonymized queries
3. Jump-link (#) URLs inflate page impressions
4. Bot-like desktop impression spikes
5. A few days hold most impressions
6. Windows that do not match
7. Seasonal demand swap
8. Average position moved by the mix, not by ranking
9. Other traps the script cannot see

---

## 1. Fresh / partial last days
- **Looks like**: the last 1-3 days of the current period are far below normal; the
  "drop" starts exactly at the end of the export.
- **Why**: GSC data usually becomes available after 2-3 days and the newest data can be
  preliminary (Google docs, verified 2026-11-25). Field observation: preliminary days
  were about 10% under their final value even after they "arrived".
- **Script**: `partial_last_days` - trailing days below 60% of their same-weekday median
  (threshold `--partial-threshold`). `adjusted.clicks.cleaned_change` removes them.
- **Report**: "N of the X% drop are days that are still filling in." Re-check after 3 days.

## 2. Table row cap and anonymized queries
- **Looks like**: the Queries/Pages table sums to less than the chart (Dates.csv) total;
  queries "disappear" from the bottom of the table.
- **Why**: UI tables and exports are truncated to 1,000 rows; very rare queries are left out
  of the query table for privacy but are counted in chart totals (Google docs, verified
  2026-11-25). The API returns at most the rowLimit per request and needs `startRow` paging.
- **Script**: `row_cap_query`, `row_cap_page` (rows, hidden share), `hidden_share_shift`
  (did the hidden share change between periods). Lost queries get `possibly_truncated`.
- **Report**: always use Dates.csv/chart totals for the site total. Say what share of clicks
  the query table explains. Never call a query "lost" if it sat near the bottom of a capped table.

## 3. Jump-link (#) URLs inflate page impressions
- **Looks like**: page rows such as `/guide/#prices` next to `/guide/`.
- **Why**: GSC reports jump-link URLs as separate rows. Field observation: stripping `#` and
  adding those rows to the base page multiplied its impressions about 5-6x. Clicks land on one
  URL, so clicks can be merged; impressions cannot.
- **Script**: `anchor_urls` (share and inflation factor). Breakdowns merge clicks only.
- **Report**: count demand on the query dimension; show `#` impressions separately.

## 4. Bot-like desktop impression spikes
- **Looks like**: a few days where impressions jump (often 2x or more) on desktop only, clicks
  and mobile stay flat, average position gets much worse.
- **Why**: field observation - these were non-human (other analytics showed no matching visits).
- **Script**: `impression_spike_days` (per day; uses date x device when present),
  `desktop_only_shift` (desktop vs mobile between periods).
- **Report**: if the spike is in the baseline, the "impression drop" is the spike ending. Read
  impression trends on mobile only (`desktop_only_shift.effect.mobile_only_view`).

## 5. A few days hold most impressions
- **Looks like**: the top 6 days hold more than half of a period's impressions (threshold is
  raised for windows shorter than 18 days).
- **Script**: `concentration`. **Report**: re-read the period without those days.

## 6. Windows that do not match
- **Looks like**: 7 days vs 6 days, Monday-Sunday vs Wednesday-Tuesday, a holiday in one window,
  overlapping windows.
- **Why**: weekday patterns are strong for most sites. GSC labels days in US Pacific time
  (Google docs, verified 2026-11-25), so a "day" is not the user's local day.
- **Script**: `window_mismatch`; the summary scales the baseline to the current length and
  `adjusted.*.cleaned_change` is weekday-balanced.
- **Report**: recommend equal windows that start on the same weekday, on final data
  (for weekly tracking, 7 or 28 days ending 3+ days ago).

## 7. Seasonal demand swap
- **Looks like**: impressions fall for one topic group at an unchanged average position, while
  another group rises.
- **Script**: `season` (found when the baseline is not year over year AND >=5% of baseline query
  impressions were lost at an unchanged rank) and `demand_vs_rank`.
- **Report**: "demand fell, rank held". Ask for a year-over-year export (GSC keeps 16 months).

## 8. Average position moved by the mix, not by ranking
- **Looks like**: site average position goes from 6 to 14 "overnight".
- **Why**: average position is impression-weighted. New deep-ranking queries, lost top queries,
  or bot impressions at position 30-50 move the average without any query ranking differently.
- **Script**: `position_mix` - like-for-like change on common queries, click-weighted position,
  and site position without flagged days.
- **Report**: judge rank on common queries / click-weighted position, never on the site average.

## 9. Other traps the script cannot see (ask or check)
- **Zero impressions is not "no demand"**: before calling a page or topic dead, check (1) the
  first date it appeared in search, (2) the URL Inspection index status, (3) whether a page for
  that query existed at all.
- **New pages are judged from their first impression date, not the publish date.** Field
  observation: first impressions came weeks to about 4 months after publishing.
- **Revenue can hide a traffic drop**: ad RPM often rises in Q4. If the user says "revenue is
  flat so traffic is fine", separate clicks, pageviews and RPM.
- **Search type and property**: Web vs Image/News/Discover; domain vs URL-prefix property;
  http/https or www variants. Check `Filters.csv` and that both periods use the same property.
- **Update timing**: Google lists rollout start and completion on the Search Status Dashboard.
  A dashboard entry can be a pre-announcement with no start yet (seen 2026-11-24).
