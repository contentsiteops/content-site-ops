# Decision rules: what to do, and what not to do yet

Read this when writing "Likely causes", "What NOT to do yet" and "Next actions".
Rules are field observations from operating several content sites in 2026 unless marked
otherwise. They are defaults, not laws: say so when you apply one, and let the user's own
data override them.

## A. Before any action

| Symptom in the diagnosis | Do | Do not |
|---|---|---|
| `adjusted.clicks.cleaned_change` is within about ±5% while the apparent change is large | Say the drop is mostly measurement. Re-check on final data in 3-7 days | Change content, titles, links or templates |
| Drop starts in the last 1-3 days only | Wait until those days are final (3+ days) and re-run | Escalate or roll back anything based on those days |
| A Google core update is rolling out | Wait until the dashboard says complete, then about 1 more week, then compare equal windows | Judge winners/losers or rewrite pages mid-rollout |
| Two or more changes landed in the same window (deploy + update + season) | Report them as confounded; say what extra data would separate them | Name one of them as "the cause" |
| No control group (pages that did not change) | Use "correlated with", never "caused by" | Claim causation |

## B. Symptom -> likely cause -> check

| Pattern | Most likely reading | Check before acting |
|---|---|---|
| Clicks down, impressions flat, CTR effect dominates, position worse in one cluster | Ranking loss in that cluster | URL Inspection on 3 affected URLs (indexed? canonical? rendered content?), compare the template/HTML before vs after, look at who now ranks above |
| Clicks down, impressions down at a stable position (`demand_vs_rank.loss_at_stable_rank_share` high) | Demand: season, news cycle, trend | Year-over-year comparison, Google Trends for the head queries |
| Clicks down, position stable, CTR down | SERP layout change (AI answers, ads, other features) or a snippet/title change | Look at the live results page for 3-5 head queries; check if titles were rewritten |
| Impressions down only on desktop, clicks flat | Bot spike ended (or started) | Mobile-only view; analytics visits on the spike days |
| Many queries "lost" near the bottom of the table | Truncation, not loss | Same query in a filtered export or the API |
| Whole site down evenly across clusters, starting on one day | Site-wide: indexing/robots/noindex/canonical, server errors, manual action, or an update | Page indexing report, Crawl stats, Manual actions, robots.txt and recent deploys |
| One cluster down from the day after a deploy | Template or internal-link change on those pages | Diff of the template, rendered HTML of 1 page before vs after, structured data count on the live page |
| Brand clicks flat, non-brand down | Search visibility problem | Non-brand clusters breakdown |
| Brand clicks down too | Demand or reputation (not SEO) | Direct/brand traffic in analytics |

## C. Rules for what to change later

- **Position 9 or worse with low CTR is a ranking problem, not a title problem.** Do not rewrite
  titles for it; work on the page's usefulness, internal links and first-hand information.
- **Position 1-7 with low CTR** may be a title/snippet problem. Change one thing at a time.
- **Do not judge a new page by its publish date.** Count from its first impression in GSC; a
  page with zero impressions may not be indexed yet.
- **Do not call a topic "no demand"** from zero impressions without checking indexing and
  whether a matching page existed.
- **Do not set up an A/B or before/after test that cannot reach about 10 clicks per group** in
  the window; it cannot be judged. For group judgments, aim for 50+ clicks before the change.
- **One change per page group per window.** Overlapping changes cannot be separated.
- **Bulk changes** (mass noindex, mass redirects, template swaps): measure again 2-4 weeks later
  before the next bulk change.
- **Fix the cause found, not the symptom**: a recovered template or reverted noindex needs
  recrawl time; field observation: about half of re-opened URLs were still not recrawled after
  2 weeks. Check index status before judging the fix.

## D. Re-check dates (put them in "Next actions")

| Situation | Re-check |
|---|---|
| Partial last days found | 3 days after the current end date (final data) |
| Core update in progress | Completion date on the dashboard + 7 days |
| Template / technical fix shipped | +14 days (index status first), then +28 days (clicks) |
| Seasonal reading | Same weeks next year, or as soon as a YoY export is available |

## E. Wording rules for the report

- Every cause gets an evidence status: **confirmed** (seen in the data or a primary source
  opened this session), **likely** (pattern fits, not proven), **unverified** (plausible, no
  evidence yet), **contradicted** (data argues against it).
- Quote the numbers from `diagnosis.json`; do not round away the artifact share.
- "Not found in the export" never means "does not exist".
