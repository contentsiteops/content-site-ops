# Search traffic diagnosis: {site or property} - {current window} vs {baseline window}

<!-- Write in the user's language. Translate headings too. Every number comes from diagnosis.json.
     Delete these comments in the final report. -->

## 1. Verdict in one line
<!-- One sentence: real drop / mostly measurement / demand (season) / too early to tell,
     with the cleaned number next to the apparent one.
     e.g. "Most of the 18% click drop is measurement: on clean days clicks are -1%." -->

## 2. Data sanity
| Check | Found? | How it changes the numbers |
|---|---|---|
| Partial last days | | e.g. "3 days still filling in = 96% of the apparent click drop" |
| Row cap / anonymized share | | |
| Jump-link (#) URLs | | |
| Bot-like impression spikes | | |
| Concentration in a few days | | |
| Window length / weekday mix | | |
| Season (not year over year) | | |
| Average-position mix | | |

Apparent change: clicks {x%}, impressions {y%}. After removing artifacts: clicks {x'%}, impressions {y'%}.
<!-- If breakdowns could not be cleaned (UI exports), say the per-page numbers are upper bounds. -->

## 3. What actually changed
- Clicks change {n} = impression effect {a} + CTR effect {b} (demand/visibility vs. click-through/rank).
- Where: top clusters/pages with their share of the total loss (loss concentration: top 10 pages = {z%}).
- Brand vs non-brand (if brand terms were given). Device and country only if they differ.
- New / lost queries (mark "possibly truncated" ones).

## 4. Likely causes, ranked
| # | Cause | Evidence | Status |
|---|---|---|---|
| 1 | | numbers from the diagnosis, dates from the events | confirmed / likely / unverified / contradicted |
<!-- Event alignment is correlation. Write "started 1 day after X", never "X caused it",
     unless a control or a primary source proves it. Mark any Google update not in
     references/google-updates.md, or newer than its verification date, as unverified. -->

## 5. What NOT to do yet
<!-- From references/decision-rules.md: e.g. no title rewrites at position >= 9, no judging
     during a rollout, no changes based on partial days, no "no demand" calls without
     index checks. One clause of reason each. -->

## 6. Next actions
| Action | Owner | Re-check date | What would change the verdict |
|---|---|---|---|
| | user / developer / SEO / content | YYYY-MM-DD | |

## 7. Data limits
<!-- What the exports could not show (no date x page in UI exports, anonymized share,
     one period only, short window, missing dimensions) and which export would fix it. -->
