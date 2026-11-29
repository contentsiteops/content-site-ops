# Content Site Ops — free Claude Agent Skills for content sites

Two skills for people who run content sites, built and used on real sites and tested against plain Claude before release.

| Skill | Use it when |
|---|---|
| [search-drop-diagnoser](skills/search-drop-diagnoser) | Google Search clicks "dropped" and you want to know whether it is real, where it is, and what it lines up with |
| [content-fact-auditor](skills/content-fact-auditor) | You are about to publish an AI-drafted article and want every checkable claim listed and labelled |

Both work in Claude Code, claude.ai (with code execution) and the Claude API, in Japanese and English. The scripts use only the Python standard library, read only the files you give them, and send nothing anywhere.

## Install

**skills CLI**

```bash
npx skills add contentsiteops/content-site-ops
```

**Claude Code (plugin)**

```
/plugin marketplace add contentsiteops/content-site-ops
/plugin install content-site-ops@content-site-ops
```

**Claude Code (manual)**: copy the folders under `skills/` into `~/.claude/skills/`.

**claude.ai**: zip one skill folder (for example `skills/search-drop-diagnoser`) and upload it under Settings → Capabilities → Skills (code execution must be on). Menu names can change.

## search-drop-diagnoser

Many Search Console "drops" are measurement: the last days are still filling in, the baseline held a bot spike, the windows differ, a table hit its row cap, or the season changed. This skill checks those first with a deterministic script, then splits what really changed and ranks causes with an evidence status.

- **Checks 8 measurement traps first** and reports each as found / not found with its effect: partial last days, the UI 1,000-row cap, `#` jump-link rows, desktop-only bot-like spikes, impression concentration, mismatched windows, seasonal demand swap, average-position mix.
- **Splits the change exactly**: clicks change = impression effect + CTR effect, by page group, page, query, device and country; brand vs non-brand; new and lost queries.
- **Lines the change up with events**: your own deploys and a bundled table of Google ranking updates 2025–2026, verified on Google's Search Status Dashboard (last checked 2026-11-29). Timing is reported as correlation, never as cause.
- **Says when the data is not enough** and what to export next, instead of guessing.

Input: GSC exports (one per period, Compare off; English or Japanese headers, folder or zip) or API-style CSVs. Then ask in your own words, for example: "Clicks fell 20% last month. Here are the two Search Console exports. Is it real, and where?"

## content-fact-auditor

- **Lists every claim worth checking**, with line numbers and a risk level: prices, hours and dates, quantities, availability ("open", "sold out"), absence ("there is no…", ありません), superlatives ("best", No.1), statistics, first-person experiences, and time-limited wording.
- **Separates hidden text** (HTML comments, `display:none`, `<noscript>`) from what readers see, so a stale price or an old "sold out" notice in a comment is not used as evidence.
- **Compares claims with sources you saved**, conservatively: a number mismatch is only a candidate, and "not found in your sources" is reported as unverified, never as false.
- **Labels each claim** confirmed / reported / unverified / contradicted, and flags first-person experiences that have no record behind them.

Ask, for example: "Fact-check this article against the notes I saved before I publish it."

## Examples

`examples/` has worked cases with the scripts' real, unedited output. All data is synthetic.

- `examples/search-drop-diagnoser/false-alarm`: a 14-day "drop" of −18% in clicks that is −0.7% once partial days and baseline bot spikes are removed.
- `examples/search-drop-diagnoser/real-drop-page-cluster`: one page group loses rank from the day after a template change; the rest is flat.
- `examples/absent-in-source-is-not-false` and `examples/japanese-article-hidden-comment`: fact-audit cases in English and Japanese.

To reproduce the first one from the repository root:

```bash
python3 skills/search-drop-diagnoser/scripts/diagnose.py \
  --current examples/search-drop-diagnoser/false-alarm/input/current \
  --baseline examples/search-drop-diagnoser/false-alarm/input/baseline \
  --out ./report
```

## Honest limits

- No guarantee of rankings, traffic or factual accuracy. The skills diagnose and list; they do not change your site.
- In our own tests a strong model without the skills also got many judgements right. What the skills add is verified reference data, whole-dataset calculations and the same auditable report every time.
- The Google updates table is only as fresh as its check date. For data after that date the skill asks you (or Claude, with web access) to confirm on https://status.search.google.com/.

## Membership

A membership at https://contentsiteops.gumroad.com gets you the Google updates table refreshed every month, two more skills (whole-site boilerplate and template checks, and a release guard for AI-merged pull requests), and a new or updated skill each month. The two skills here stay free.

## License

MIT. See `LICENSE`.
