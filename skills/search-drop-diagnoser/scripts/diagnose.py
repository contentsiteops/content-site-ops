#!/usr/bin/env python3
"""search-drop-diagnoser: find measurement artifacts in Google Search Console
exports, then decompose the real change between two periods.

Standard library only. No network access. Reads files, writes a JSON and a
Markdown report into --out.

Usage (UI export folders, one per period):
  python3 diagnose.py --current ./current --baseline ./baseline --out ./report

Usage (one API-style CSV holding both periods):
  python3 diagnose.py --current gsc.csv --baseline gsc.csv \
      --current-range 2026-03-01:2026-03-28 --baseline-range 2026-02-01:2026-02-28 \
      --out ./report

Options: --brand "acme,acme shop"  --events events.csv (repeatable)
         --cluster-depth 1         --partial-threshold 0.6

Exit codes: 0 = report written (check "status" in the JSON),
            2 = input problem (message says which file/column and what is expected).
"""

import argparse
import csv
import io
import json
import math
import os
import re
import statistics
import sys
import unicodedata
import zipfile
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlsplit

VERSION = "0.1.0"

# --------------------------------------------------------------------------
# Header vocabulary (English + Japanese GSC UI, plus API-style names)
# --------------------------------------------------------------------------
DIM_ALIASES = {
    "date": ["date", "日付", "day"],
    "query": ["query", "queries", "top queries", "上位のクエリ", "クエリ", "検索キーワード", "keyword"],
    "page": ["page", "pages", "top pages", "上位のページ", "ページ", "url", "landing page"],
    "country": ["country", "countries", "国", "国/地域"],
    "device": ["device", "devices", "デバイス"],
    "appearance": ["search appearance", "searchappearance", "検索での見え方"],
}
METRIC_ALIASES = {
    "clicks": ["clicks", "クリック数", "クリック", "url clicks"],
    "impressions": ["impressions", "表示回数", "表示"],
    "ctr": ["ctr", "url ctr", "クリック率"],
    "position": ["position", "average position", "avg position", "掲載順位", "平均掲載順位"],
}
FILTER_HEADERS = [("filter", "value"), ("フィルタ", "値")]

DEVICE_MAP = {
    "desktop": "desktop", "パソコン": "desktop", "pc": "desktop", "デスクトップ": "desktop",
    "mobile": "mobile", "モバイル": "mobile", "スマートフォン": "mobile", "smartphone": "mobile",
    "tablet": "tablet", "タブレット": "tablet",
}

KNOWN_API_PAGE_SIZES = {1000, 5000, 25000, 50000}


class InputError(Exception):
    pass


def norm_header(h: str) -> str:
    h = unicodedata.normalize("NFKC", h or "").replace("﻿", "").strip().strip('"').lower()
    return re.sub(r"\s+", " ", h)


def classify_header(h: str) -> Tuple[Optional[str], Optional[str]]:
    n = norm_header(h)
    for k, al in DIM_ALIASES.items():
        if n in al:
            return "dim", k
    for k, al in METRIC_ALIASES.items():
        if n in al:
            return "metric", k
    return None, None


def parse_number(s: str) -> float:
    s = unicodedata.normalize("NFKC", (s or "")).strip().replace(",", "").replace(" ", "")
    if s in ("", "-", "~", "—"):
        return 0.0
    pct = s.endswith("%")
    if pct:
        s = s[:-1]
    try:
        v = float(s)
    except ValueError:
        raise ValueError("not a number: %r" % s)
    return v / 100.0 if pct else v


DATE_FORMATS = ["%Y-%m-%d", "%Y/%m/%d", "%Y%m%d", "%m/%d/%Y", "%b %d, %Y", "%d %b %Y", "%Y年%m月%d日"]


def parse_date(s: str) -> date:
    s = unicodedata.normalize("NFKC", s or "").strip()
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            continue
    raise ValueError("unrecognised date %r (expected YYYY-MM-DD)" % s)


def norm_device(s: str) -> str:
    n = norm_header(s)
    return DEVICE_MAP.get(n, n)


def norm_text(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "").casefold().strip()


# --------------------------------------------------------------------------
# Metrics
# --------------------------------------------------------------------------
class M:
    __slots__ = ("clicks", "imps", "pos_sum")

    def __init__(self, clicks=0.0, imps=0.0, pos_sum=0.0):
        self.clicks = clicks
        self.imps = imps
        self.pos_sum = pos_sum

    def add(self, clicks, imps, pos):
        self.clicks += clicks
        self.imps += imps
        self.pos_sum += pos * imps

    def addm(self, o: "M"):
        self.clicks += o.clicks
        self.imps += o.imps
        self.pos_sum += o.pos_sum

    @property
    def ctr(self):
        return self.clicks / self.imps if self.imps else 0.0

    @property
    def pos(self):
        return self.pos_sum / self.imps if self.imps else None

    def scaled(self, k):
        return M(self.clicks * k, self.imps * k, self.pos_sum * k)

    def as_dict(self):
        return {"clicks": round(self.clicks, 2), "impressions": round(self.imps, 2),
                "ctr": round(self.ctr, 5), "position": None if self.pos is None else round(self.pos, 2)}


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------
def read_text(raw: bytes, label: str) -> str:
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16")
    for enc in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise InputError("%s: cannot decode file (expected UTF-8 CSV)" % label)


class Table:
    def __init__(self, label, dims, rows, kind):
        self.label = label      # file name
        self.dims = dims        # tuple of dim names in file order
        self.rows = rows        # list of (dimvals dict, clicks, imps, pos)
        self.kind = kind        # "metrics" | "filters"


def parse_csv_text(text: str, label: str) -> Optional[Table]:
    sample = text[:4096]
    delim = "\t" if sample.count("\t") > sample.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    try:
        header = next(reader)
    except StopIteration:
        raise InputError("%s: file is empty" % label)
    nh = [norm_header(h) for h in header]
    for fh in FILTER_HEADERS:
        if len(nh) >= 2 and nh[0] == fh[0] and nh[1] == fh[1]:
            rows = [r for r in reader if r]
            return Table(label, (), [{"filter": r[0], "value": r[1] if len(r) > 1 else ""} for r in rows], "filters")
    cols = {}
    metric_hits = 0
    for i, h in enumerate(header):
        kind, key = classify_header(h)
        if kind is None:
            if "clicks" in norm_header(h) or "クリック数" in norm_header(h):
                metric_hits += 1
            continue
        if key in cols:
            raise InputError("%s: column %r appears twice" % (label, key))
        cols[key] = i
    if metric_hits >= 1 and "clicks" not in cols or metric_hits >= 2:
        raise InputError(
            "%s: this looks like a GSC *comparison* export (several Clicks columns such as "
            "'Last 28 days Clicks'). Export each period separately (turn off Compare) and pass "
            "them as --current and --baseline." % label)
    dims = tuple(k for k in DIM_ALIASES if k in cols)
    if "clicks" not in cols or "impressions" not in cols:
        if not dims and not cols:
            return None  # unrelated CSV (e.g. a notes file): ignore
        raise InputError(
            "%s: missing required column(s) %s. Found headers: %s. Expected Clicks and "
            "Impressions (or クリック数 / 表示回数), optionally CTR and Position (掲載順位)."
            % (label, [c for c in ("clicks", "impressions") if c not in cols], header))
    if not dims:
        raise InputError("%s: no dimension column (date, query, page, country, device). Headers: %s"
                         % (label, header))
    rows = []
    for ln, r in enumerate(reader, start=2):
        if not r or all(not c.strip() for c in r):
            continue
        try:
            dv = {}
            for d in dims:
                v = r[cols[d]].strip() if cols[d] < len(r) else ""
                if d == "date":
                    v = parse_date(v)
                elif d == "device":
                    v = norm_device(v)
                dv[d] = v
            clicks = parse_number(r[cols["clicks"]])
            imps = parse_number(r[cols["impressions"]])
            pos = parse_number(r[cols["position"]]) if "position" in cols and cols["position"] < len(r) else 0.0
        except (ValueError, IndexError) as e:
            raise InputError("%s line %d: %s" % (label, ln, e))
        rows.append((dv, clicks, imps, pos))
    return Table(label, dims, rows, "metrics")


def load_tables(path: str) -> List[Table]:
    if not os.path.exists(path):
        raise InputError("path not found: %s" % path)
    blobs = []
    if os.path.isdir(path):
        for fn in sorted(os.listdir(path)):
            if fn.lower().endswith((".csv", ".tsv")):
                with open(os.path.join(path, fn), "rb") as f:
                    blobs.append((fn, f.read()))
    elif path.lower().endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            for n in sorted(z.namelist()):
                if n.lower().endswith((".csv", ".tsv")) and not n.startswith("__MACOSX"):
                    blobs.append((os.path.basename(n), z.read(n)))
    else:
        with open(path, "rb") as f:
            blobs.append((os.path.basename(path), f.read()))
    if not blobs:
        raise InputError("%s: no .csv files found (expected a GSC export folder/zip or an API-style CSV)" % path)
    tables = []
    for fn, raw in blobs:
        t = parse_csv_text(read_text(raw, fn), fn)
        if t is not None:
            tables.append(t)
    if not any(t.kind == "metrics" for t in tables):
        raise InputError("%s: no CSV with Clicks/Impressions columns found" % path)
    return tables


def parse_range(s: Optional[str]) -> Optional[Tuple[date, date]]:
    if not s:
        return None
    try:
        a, b = s.split(":")
        a, b = parse_date(a), parse_date(b)
    except ValueError:
        raise InputError("range %r must look like YYYY-MM-DD:YYYY-MM-DD" % s)
    if b < a:
        raise InputError("range %r ends before it starts" % s)
    return a, b


class Period:
    def __init__(self, name: str, tables: List[Table], rng: Optional[Tuple[date, date]]):
        self.name = name
        self.filters = [r for t in tables if t.kind == "filters" for r in t.rows]
        mt = [t for t in tables if t.kind == "metrics"]
        if rng:
            filtered = []
            for t in mt:
                if "date" in t.dims:
                    rows = [r for r in t.rows if rng[0] <= r[0]["date"] <= rng[1]]
                    filtered.append(Table(t.label, t.dims, rows, t.kind))
                else:
                    filtered.append(t)
            mt = filtered
        self.tables = mt
        self.notes = []
        self.source = "api" if any(len(t.dims) > 1 for t in mt) else "ui"
        # --- daily totals
        self.daily: Dict[date, M] = {}
        self.daily_complete = False
        t = self._best_table(must={"date"}, avoid={"query", "page"})
        if t is not None:
            self.daily_complete = True
        else:
            t = self._best_table(must={"date"})
            if t is not None:
                self.notes.append("Daily totals were summed from a table with query/page rows; "
                                  "GSC drops anonymized queries from such rows, so totals are lower "
                                  "than the Search Console chart.")
        self.daily_table = t
        if t is not None:
            for dv, c, i, p in t.rows:
                self.daily.setdefault(dv["date"], M()).add(c, i, p)
        # --- daily by device
        self.daily_device = None
        t = self._best_table(must={"date", "device"}, avoid={"query", "page"}) or \
            self._best_table(must={"date", "device"})
        if t is not None:
            dd = {}
            for dv, c, i, p in t.rows:
                dd.setdefault(dv["date"], {}).setdefault(dv["device"], M()).add(c, i, p)
            self.daily_device = dd
        # --- per-dimension aggregates
        self.by_dim: Dict[str, Dict[str, M]] = {}
        self.dim_rows: Dict[str, int] = {}
        self.dim_from_single: Dict[str, bool] = {}
        self.dim_table: Dict[str, Table] = {}
        for d in ("query", "page", "device", "country"):
            t = self._best_table(must={d}, avoid={"query", "page"} - {d})
            if t is None:
                t = self._best_table(must={d})
            if t is None:
                continue
            agg = {}
            for dv, c, i, p in t.rows:
                agg.setdefault(dv[d], M()).add(c, i, p)
            self.by_dim[d] = agg
            self.dim_table[d] = t
            self.dim_rows[d] = len(t.rows)
            self.dim_from_single[d] = (t.dims == (d,))
        # --- daily by page / query (API only)
        self.daily_page = self._daily_by("page")
        self.daily_query = self._daily_by("query")
        # --- dates
        if self.daily:
            self.start, self.end = min(self.daily), max(self.daily)
        elif rng:
            self.start, self.end = rng
        else:
            self.start = self.end = None
        # --- totals
        if self.daily:
            tot = M()
            for m in self.daily.values():
                tot.addm(m)
        elif "device" in self.by_dim:
            tot = M()
            for m in self.by_dim["device"].values():
                tot.addm(m)
            self.notes.append("No date column/Dates.csv: totals were summed from the device table.")
        elif self.by_dim:
            d0 = sorted(self.by_dim)[0]
            tot = M()
            for m in self.by_dim[d0].values():
                tot.addm(m)
            self.notes.append("No date column/Dates.csv: totals were summed from the %s table (may undercount)." % d0)
        else:
            tot = M()
        self.total = tot

    def dim_agg(self, d, exclude):
        """Aggregate for dimension d without the excluded ISO dates (None if the table has no dates)."""
        t = self.dim_table.get(d)
        if t is None or "date" not in t.dims:
            return None
        agg = {}
        for dv, c, i, p in t.rows:
            if dv["date"].isoformat() in exclude:
                continue
            agg.setdefault(dv[d], M()).add(c, i, p)
        return agg

    def _best_table(self, must, avoid=frozenset()):
        cands = [t for t in self.tables if must <= set(t.dims) and not (set(t.dims) & set(avoid))]
        if not cands:
            return None
        cands.sort(key=lambda t: (len(t.dims), -len(t.rows)))
        return cands[0]

    def _daily_by(self, d):
        t = self._best_table(must={"date", d})
        if t is None:
            return None
        out = {}
        for dv, c, i, p in t.rows:
            out.setdefault(dv[d], {}).setdefault(dv["date"], M()).add(c, i, p)
        return out

    @property
    def days(self):
        if self.start is None:
            return None
        return (self.end - self.start).days + 1

    def info(self):
        return {
            "source": self.source,
            "files": [t.label for t in self.tables],
            "start": self.start.isoformat() if self.start else None,
            "end": self.end.isoformat() if self.end else None,
            "days": self.days,
            "days_with_data": len(self.daily),
            "daily_totals_complete": self.daily_complete,
            "dimensions": sorted(self.by_dim),
            "table_rows": self.dim_rows,
            "filters": self.filters,
            "totals": self.total.as_dict(),
            "notes": self.notes,
        }


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def pct(a, b):
    """relative change b -> a"""
    if not b:
        return None
    return a / b - 1.0


def r(x, n=4):
    return None if x is None else round(x, n)


def fmt_pct(x):
    return "n/a" if x is None else "%+.1f%%" % (x * 100)


def fmt_share(x):
    return "n/a" if x is None else "%.0f%%" % (x * 100)


def base_url(u: str) -> str:
    return u.split("#", 1)[0]


def cluster_of(u: str, depth: int) -> str:
    try:
        path = urlsplit(u).path if "://" in u else u
    except ValueError:
        path = u
    segs = [s for s in path.split("/") if s]
    if not segs:
        return "/"
    if len(segs) <= depth and "." in segs[-1]:
        segs = segs[:-1]
    if not segs:
        return "/"
    return "/" + "/".join(segs[:depth]) + "/"


def median(xs):
    return statistics.median(xs) if xs else 0.0


# --------------------------------------------------------------------------
# Trap checks
# --------------------------------------------------------------------------
def trap(tid, title, applicable, found, effect=None, detail="", advice=""):
    return {"id": tid, "title": title, "applicable": applicable, "found": bool(found) if applicable else None,
            "effect": effect or {}, "detail": detail, "advice": advice}


def partial_days(p: Period, threshold: float):
    """Trailing days far below their same-weekday (or overall) median."""
    if len(p.daily) < 7:
        return []
    days = sorted(p.daily)
    flagged = []
    for d in reversed(days[-3:]):
        prior = [x for x in days if x < days[-3]] or days[:-3]
        same_wd = [p.daily[x].clicks for x in prior if x.weekday() == d.weekday()]
        ref_c = median(same_wd) if len(same_wd) >= 2 else median([p.daily[x].clicks for x in prior])
        same_wd_i = [p.daily[x].imps for x in prior if x.weekday() == d.weekday()]
        ref_i = median(same_wd_i) if len(same_wd_i) >= 2 else median([p.daily[x].imps for x in prior])
        m = p.daily[d]
        low_c = ref_c > 0 and m.clicks < threshold * ref_c
        low_i = ref_i > 0 and m.imps < threshold * ref_i
        if low_c or low_i:
            flagged.append({"date": d.isoformat(), "clicks": m.clicks, "ref_clicks": ref_c,
                            "impressions": m.imps, "ref_impressions": ref_i,
                            "share_of_normal": r(m.clicks / ref_c if ref_c else None, 3)})
        else:
            break  # only a contiguous run at the very end counts
    return list(reversed(flagged))


def spike_days(p: Period):
    """Impression-only spikes. Uses date x device when available."""
    out = []
    if len(p.daily) < 7:
        return out, "none"
    days = sorted(p.daily)
    if p.daily_device:
        dk = [p.daily_device.get(d, {}).get("desktop", M()).imps for d in days]
        mb = [p.daily_device.get(d, {}).get("mobile", M()).imps for d in days]
        ck = [p.daily[d].clicks for d in days]
        md_dk, md_mb, md_c = median(dk), median(mb), median(ck)
        for d, a, b, c in zip(days, dk, mb, ck):
            if md_dk and a > 2.0 * md_dk and (not md_mb or b < 1.3 * md_mb) and (not md_c or c < 1.25 * md_c):
                out.append({"date": d.isoformat(), "desktop_impressions": a, "desktop_median": md_dk,
                            "excess_impressions": round(a - md_dk, 1), "mobile_impressions": b})
        return out, "date_x_device"
    im = [p.daily[d].imps for d in days]
    ck = [p.daily[d].clicks for d in days]
    md_i, md_c = median(im), median(ck)
    for d, a, c in zip(days, im, ck):
        if md_i and a > 1.8 * md_i and (not md_c or c < 1.25 * md_c):
            out.append({"date": d.isoformat(), "impressions": a, "median_impressions": md_i,
                        "excess_impressions": round(a - md_i, 1), "clicks": c, "median_clicks": md_c})
    return out, "daily_totals"


def concentration(p: Period):
    """(top-6-day impression share, threshold). Threshold is 50%, raised for short windows."""
    n = len(p.daily)
    if n < 14:
        return None, None
    vals = sorted((m.imps for m in p.daily.values()), reverse=True)
    tot = sum(vals)
    return (sum(vals[:6]) / tot if tot else None), max(0.5, 1.5 * 6.0 / n)


def weekday_mean(p: Period, metric: str, exclude=()):
    by = {}
    for d, m in p.daily.items():
        if d.isoformat() in exclude:
            continue
        by.setdefault(d.weekday(), []).append(getattr(m, metric))
    return {k: sum(v) / len(v) for k, v in by.items()}


def run_traps(cur: Period, base: Optional[Period], args):
    traps = []
    ctx = {"exclude_cur": set(), "exclude_base": set(), "spike_cur": set(), "spike_base": set()}

    # 1. partial / fresh last days ------------------------------------------
    for p, key in ((cur, "cur"), (base, "base")):
        if p is None:
            continue
        pd = partial_days(p, args.partial_threshold)
        ctx["exclude_" + key] |= {x["date"] for x in pd}
        if not p.daily:
            traps.append(trap("partial_last_days", "Fresh/partial last days (%s)" % p.name, False, False,
                              detail="No daily data (Dates.csv or a date column) in this period."))
            continue
        missing = sum(max(0.0, x["ref_clicks"] - x["clicks"]) for x in pd)
        eff = {"days": [x["date"] for x in pd], "missing_clicks_est": round(missing, 1),
               "missing_share_of_period_clicks": r(missing / p.total.clicks if p.total.clicks else None)}
        traps.append(trap(
            "partial_last_days", "Fresh/partial last days (%s)" % p.name, True, pd, eff,
            detail=("Last %d day(s) are below %.0f%% of their usual level: %s." %
                    (len(pd), args.partial_threshold * 100,
                     ", ".join("%s at %s of normal" % (x["date"], fmt_share(x["share_of_normal"])) for x in pd)))
            if pd else "Last 3 days look normal.",
            advice="GSC data for the newest 2-3 days is usually still filling in (Google: data is "
                   "usually available in 2-3 days). Drop these days from both periods or wait." if pd else ""))

    # 2. UI 1,000-row cap / truncation ---------------------------------------
    for p in (cur, base):
        if p is None:
            continue
        for d in ("query", "page"):
            if d not in p.by_dim:
                continue
            rows = p.dim_rows[d]
            s = M()
            for m in p.by_dim[d].values():
                s.addm(m)
            capped = rows >= 1000 if p.dim_from_single[d] else rows in KNOWN_API_PAGE_SIZES
            hidden_c = 1 - s.clicks / p.total.clicks if p.total.clicks and p.daily_complete else None
            hidden_i = 1 - s.imps / p.total.imps if p.total.imps and p.daily_complete else None
            found = capped or (hidden_c is not None and hidden_c > 0.15)
            if hidden_c is None:
                traps.append(trap(
                    "row_cap_%s" % d, "Rows missing from the %s table (%s)" % (d, p.name), True, capped,
                    {"rows": rows, "capped_at_known_limit": capped},
                    detail="%d rows%s. Anonymized share not measurable: no date-only totals to compare with." %
                           (rows, " - equals a common API page size, the pull may be truncated" if capped else ""),
                    advice="Re-pull with startRow paging until fewer rows than rowLimit come back." if capped else ""))
                continue
            traps.append(trap(
                "row_cap_%s" % d, "Rows missing from the %s table (%s)" % (d, p.name),
                True, found,
                {"rows": rows, "capped_at_known_limit": capped,
                 "hidden_click_share": r(hidden_c), "hidden_impression_share": r(hidden_i)},
                detail=("%d rows%s. The %s table explains %s of clicks and %s of impressions in the "
                        "period total; the rest is anonymized or truncated." %
                        (rows, " (hit the export cap)" if capped else "", d,
                         "n/a" if hidden_c is None else "%.0f%%" % ((1 - hidden_c) * 100),
                         "n/a" if hidden_i is None else "%.0f%%" % ((1 - hidden_i) * 100))),
                advice="Do not read the sum of table rows as the site total. Use Dates.csv (chart) "
                       "totals; treat 'lost' rows near the bottom of a capped table as possibly truncated, "
                       "not lost. For full rows use the Search Analytics API with paging or bulk export."
                if found else ""))
    if cur and base:
        hc = [t for t in traps if t["id"] == "row_cap_query"]
        if len(hc) == 2 and None not in (hc[0]["effect"].get("hidden_click_share"), hc[1]["effect"].get("hidden_click_share")):
            delta = hc[0]["effect"]["hidden_click_share"] - hc[1]["effect"]["hidden_click_share"]
            traps.append(trap("hidden_share_shift", "Change in the hidden (anonymized/truncated) share", True,
                              abs(delta) > 0.05, {"delta_hidden_click_share": r(delta)},
                              detail="Hidden share moved by %+.1f points between periods." % (delta * 100),
                              advice="A query-level 'drop' this size can come from rows moving below the "
                                     "visible table rather than real loss." if abs(delta) > 0.05 else ""))

    # 3. anchor (#) URLs ------------------------------------------------------
    for p in (cur, base):
        if p is None or "page" not in p.by_dim:
            continue
        pages = p.by_dim["page"]
        anchors = {u: m for u, m in pages.items() if "#" in u}
        tot_i = sum(m.imps for m in pages.values())
        a_i = sum(m.imps for m in anchors.values())
        bases = {}
        for u, m in anchors.items():
            bases.setdefault(base_url(u), []).append(m)
        infl = []
        for bu, ms in bases.items():
            if bu in pages and pages[bu].imps:
                infl.append((pages[bu].imps + sum(m.imps for m in ms)) / pages[bu].imps)
        eff = {"anchor_urls": len(anchors), "anchor_impression_share": r(a_i / tot_i if tot_i else None),
               "median_inflation_if_merged": r(median(infl), 2) if infl else None,
               "max_inflation_if_merged": r(max(infl), 2) if infl else None}
        traps.append(trap(
            "anchor_urls", "Jump-link (#) URLs in the page table (%s)" % p.name, True, bool(anchors), eff,
            detail=("%d '#' URLs carry %.0f%% of page-table impressions. Adding them to their base page would "
                    "multiply that page's impressions by about %sx." %
                    (len(anchors), (a_i / tot_i * 100) if tot_i else 0,
                     eff["median_inflation_if_merged"] or "n/a")) if anchors else "No '#' URLs.",
            advice="Count query demand on the query dimension only. When grouping pages, merge clicks "
                   "(a click lands on one URL) but keep '#' impressions separate." if anchors else ""))

    # 4. desktop-only / impression-only spikes -------------------------------
    for p, key in ((cur, "cur"), (base, "base")):
        if p is None:
            continue
        sd, mode = spike_days(p)
        ctx["spike_" + key] |= {x["date"] for x in sd}
        excess = sum(x["excess_impressions"] for x in sd)
        traps.append(trap(
            "impression_spike_days", "Bot-like impression spikes (%s)" % p.name, mode != "none", sd,
            {"days": [x["date"] for x in sd], "excess_impressions": round(excess, 1),
             "excess_share_of_period_impressions": r(excess / p.total.imps if p.total.imps else None),
             "method": mode},
            detail=("%d day(s) where %s impressions jumped while clicks stayed flat: %s." %
                    (len(sd), "desktop" if mode == "date_x_device" else "total",
                     ", ".join(x["date"] for x in sd))) if sd else "No impression-only spike days.",
            advice="Field observation (2026, several content sites): desktop-only impression jumps with flat "
                   "clicks and flat mobile were non-human. Read impression trends on mobile only, or "
                   "exclude these days." if sd else ""))
    if cur and base and "device" in cur.by_dim and "device" in base.by_dim:
        k = (cur.days / base.days) if cur.days and base.days else 1.0
        dc, db = cur.by_dim["device"].get("desktop", M()), base.by_dim["device"].get("desktop", M()).scaled(k)
        mc, mb = cur.by_dim["device"].get("mobile", M()), base.by_dim["device"].get("mobile", M()).scaled(k)
        di, mi, dcl = pct(dc.imps, db.imps), pct(mc.imps, mb.imps), pct(dc.clicks, db.clicks)
        mcl = pct(mc.clicks, mb.clicks)
        # desktop impressions moved very differently from mobile, while desktop clicks moved like mobile clicks
        found = (None not in (di, mi, dcl, mcl) and abs(di - mi) > 0.30 and abs(dcl - mcl) < 0.15
                 and abs(di - dcl) > 0.25)
        all_i = pct(cur.total.imps, base.total.imps * k)
        traps.append(trap(
            "desktop_only_shift", "Desktop-only impression change between periods", True, found,
            {"desktop_impressions_change": r(di), "mobile_impressions_change": r(mi),
             "desktop_clicks_change": r(dcl), "mobile_clicks_change": r(mcl),
             "all_devices_impressions_change": r(all_i),
             "mobile_only_view": r(mi)},
            detail="Desktop impressions %s, mobile impressions %s; desktop clicks %s, mobile clicks %s (baseline "
                   "scaled to current length)." % (fmt_pct(di), fmt_pct(mi), fmt_pct(dcl), fmt_pct(mcl)),
            advice=("The impression change is a desktop-only effect (desktop clicks moved like mobile clicks); mobile shows %s "
                    "instead of %s. Use the mobile view for impression trends." % (fmt_pct(mi), fmt_pct(all_i)))
            if found else ""))

    # 5. concentration --------------------------------------------------------
    for p in (cur, base):
        if p is None:
            continue
        c, thr = concentration(p)
        hit = c is not None and c > thr
        traps.append(trap(
            "concentration", "Impressions concentrated in a few days (%s)" % p.name, c is not None,
            hit, {"top6_day_share": r(c), "threshold": r(thr, 3)},
            detail=("Top 6 days hold %.0f%% of impressions (flag above %.0f%%)." % (c * 100, thr * 100)) if c is not None
            else "Needs at least 14 days.",
            advice="Re-read the period without the top days (or without the spike days above) before comparing."
            if hit else ""))

    # 6. window mismatch -----------------------------------------------------
    if cur and base and cur.days and base.days:
        wd_c = [0] * 7
        wd_b = [0] * 7
        for i in range(cur.days):
            wd_c[(cur.start + timedelta(i)).weekday()] += 1
        for i in range(base.days):
            wd_b[(base.start + timedelta(i)).weekday()] += 1
        len_diff = cur.days != base.days
        wd_diff = [round(a / cur.days - b / base.days, 3) for a, b in zip(wd_c, wd_b)]
        mix = max(abs(x) for x in wd_diff) > 0.03
        overlap = not (cur.end < base.start or base.end < cur.start)
        missing_c = cur.days - len(cur.daily) if cur.daily else 0
        missing_b = base.days - len(base.daily) if base.daily else 0
        traps.append(trap(
            "window_mismatch", "Windows of different length or weekday mix", True,
            len_diff or mix or overlap or missing_c or missing_b,
            {"current_days": cur.days, "baseline_days": base.days, "weekday_share_diff_mon_to_sun": wd_diff,
             "overlap": overlap, "missing_days_current": missing_c, "missing_days_baseline": missing_b},
            detail="Current %s..%s (%d days), baseline %s..%s (%d days)%s%s%s." % (
                cur.start, cur.end, cur.days, base.start, base.end, base.days,
                "; weekday mix differs" if mix else "", "; periods overlap" if overlap else "",
                "; days without data inside a period" if (missing_c or missing_b) else ""),
            advice="Compare equal-length windows that start on the same weekday (e.g. Sat-Fri x4), all on "
                   "final data. The report also gives per-day and weekday-adjusted changes."
            if (len_diff or mix or overlap) else ""))
    # 7. season ---------------------------------------------------------------
    if cur and base and cur.start and base.start:
        mid_c = cur.start + (cur.end - cur.start) / 2
        mid_b = base.start + (base.end - base.start) / 2
        gap = (mid_c - mid_b).days
        yoy = 350 <= gap <= 380
        months = (mid_c.year * 12 + mid_c.month) - (mid_b.year * 12 + mid_b.month)
        traps.append(trap(
            "season", "Seasonal demand shift (baseline not year over year)", True, False,
            {"days_between_midpoints": gap, "is_year_over_year": yoy, "calendar_months_apart": months},
            detail="Midpoints are %d days apart%s." % (gap, " (year over year)" if yoy else
                                                        "; seasonality cannot be ruled out by this comparison"),
            advice=""))
    # 8. filters in UI export -------------------------------------------------
    for p in (cur, base):
        if p is None or not p.filters:
            continue
        nondate = [f for f in p.filters if norm_header(f["filter"]) not in ("date", "日付", "search type", "検索タイプ")]
        traps.append(trap("export_filters", "Filters applied in the export (%s)" % p.name, True, bool(nondate),
                          {"filters": p.filters},
                          detail="; ".join("%s: %s" % (f["filter"], f["value"]) for f in p.filters),
                          advice="Totals are filtered; both periods must use the same filters." if nondate else ""))
    return traps, ctx


# --------------------------------------------------------------------------
# Decomposition
# --------------------------------------------------------------------------
def effects(m1: M, m0: M):
    """clicks change = impression effect + CTR effect (exact)."""
    d = m1.clicks - m0.clicks
    imp_eff = (m1.imps - m0.imps) * m0.ctr
    ctr_eff = m1.imps * (m1.ctr - m0.ctr)
    return d, imp_eff, ctr_eff


def compare_dim(cur_d: Dict[str, M], base_d: Dict[str, M], k: float, top=10):
    keys = sorted(set(cur_d) | set(base_d))
    rows = []
    for key in keys:
        m1 = cur_d.get(key, M())
        m0 = base_d.get(key, M()).scaled(k)
        d, ie, ce = effects(m1, m0)
        rows.append({"key": key, "clicks_cur": round(m1.clicks, 1), "clicks_base": round(m0.clicks, 1),
                     "clicks_change": round(d, 1), "impr_cur": round(m1.imps, 1), "impr_base": round(m0.imps, 1),
                     "impression_effect": round(ie, 1), "ctr_effect": round(ce, 1),
                     "pos_cur": r(m1.pos, 2), "pos_base": r(m0.pos, 2)})
    losers = sorted([x for x in rows if x["clicks_change"] < 0], key=lambda x: (x["clicks_change"], x["key"]))
    gainers = sorted([x for x in rows if x["clicks_change"] > 0], key=lambda x: (-x["clicks_change"], x["key"]))
    total_loss = sum(x["clicks_change"] for x in losers)
    total_gain = sum(x["clicks_change"] for x in gainers)
    top_loss = sum(x["clicks_change"] for x in losers[:top])
    return {"rows": len(rows), "total_loss": round(total_loss, 1), "total_gain": round(total_gain, 1),
            "top%d_loss_share" % top: r(top_loss / total_loss if total_loss else None),
            "top_losers": losers[:top], "top_gainers": gainers[:top]}


def merge_pages(pages: Dict[str, M]) -> Dict[str, M]:
    """Group '#' rows into their base URL: clicks summed, impressions/position from the base row."""
    out = {}
    anchors = {}
    for u, m in pages.items():
        if "#" in u:
            anchors.setdefault(base_url(u), []).append(m)
        else:
            out[u] = M(m.clicks, m.imps, m.pos_sum)
    for bu, ms in anchors.items():
        extra = sum(m.clicks for m in ms)
        if bu in out:
            out[bu].clicks += extra
        else:
            big = max(ms, key=lambda m: m.imps)
            out[bu] = M(extra, big.imps, big.pos_sum)
    return out


def clusters(pages: Dict[str, M], depth: int) -> Dict[str, M]:
    out = {}
    for u, m in pages.items():
        out.setdefault(cluster_of(u, depth), M()).addm(m)
    return out


def demand_vs_rank(cur_q: Dict[str, M], base_q: Dict[str, M], k: float):
    """Split impression loss into 'rank stable' (demand/season) and 'rank moved'."""
    stable_loss = moved_loss = vanished_loss = 0.0
    gain_new = 0.0
    for q in sorted(set(cur_q) | set(base_q)):
        m1 = cur_q.get(q, M())
        m0 = base_q.get(q, M()).scaled(k)
        di = m1.imps - m0.imps
        if m0.imps == 0:
            gain_new += m1.imps
            continue
        if di >= 0:
            continue
        if m1.imps == 0:
            vanished_loss += -di
        elif m0.pos is not None and m1.pos is not None and abs(m1.pos - m0.pos) <= 1.0:
            stable_loss += -di
        else:
            moved_loss += -di
    tot = stable_loss + moved_loss + vanished_loss
    return {"impression_loss": round(tot, 1),
            "loss_at_stable_rank_share": r(stable_loss / tot if tot else None),
            "loss_with_rank_move_share": r(moved_loss / tot if tot else None),
            "loss_query_vanished_share": r(vanished_loss / tot if tot else None),
            "impressions_from_new_queries": round(gain_new, 1),
            "note": "Rank-stable = average position moved by 1.0 or less. Vanished queries may be "
                    "seasonal, deindexed pages, or rows that fell under the table cap."}


def position_mix(cur_q: Dict[str, M], base_q: Dict[str, M]):
    def avg(d):
        i = sum(m.imps for m in d.values())
        return sum(m.pos_sum for m in d.values()) / i if i else None
    p1, p0 = avg(cur_q), avg(base_q)
    if p1 is None or p0 is None:
        return None
    common = [q for q in cur_q if q in base_q and cur_q[q].imps and base_q[q].imps]
    w = sum(base_q[q].imps for q in common)
    lfl = sum(base_q[q].imps * (cur_q[q].pos - base_q[q].pos) for q in common) / w if w else None
    new = {q: m for q, m in cur_q.items() if q not in base_q or not base_q[q].imps}
    lost = {q: m for q, m in base_q.items() if q not in cur_q or not cur_q[q].imps}
    def cw(d):
        c = sum(m.clicks for m in d.values())
        return sum(m.clicks * m.pos for m in d.values() if m.pos is not None) / c if c else None
    cw1, cw0 = cw(cur_q), cw(base_q)
    cwd = cw1 - cw0 if None not in (cw1, cw0) else None
    overall = p1 - p0
    mix = overall - lfl if lfl is not None else None
    found = abs(overall) >= 0.5 and ((lfl is not None and abs(mix) > 0.5 * abs(overall)) or
                                     (cwd is not None and abs(cwd) < 0.5 * abs(overall)))
    return {"avg_position_base": r(p0, 2), "avg_position_cur": r(p1, 2), "overall_change": r(overall, 2),
            "like_for_like_change": r(lfl, 2), "mix_effect": r(mix, 2), "found": found,
            "click_weighted_position_base": r(cw0, 2), "click_weighted_position_cur": r(cw1, 2),
            "click_weighted_change": r(cwd, 2),
            "new_queries": len(new), "new_queries_avg_position": r(avg(new), 2) if new else None,
            "new_queries_impressions": round(sum(m.imps for m in new.values()), 1),
            "lost_queries": len(lost), "lost_queries_avg_position": r(avg(lost), 2) if lost else None}


def new_lost(cur_q: Dict[str, M], base_q: Dict[str, M], cur_capped_min: Optional[float], top=10):
    new = sorted(((q, m) for q, m in cur_q.items() if q not in base_q), key=lambda x: (-x[1].imps, x[0]))
    lost = sorted(((q, m) for q, m in base_q.items() if q not in cur_q), key=lambda x: (-x[1].clicks, x[0]))
    def row(q, m, lostflag=False):
        d = {"query": q, "clicks": round(m.clicks, 1), "impressions": round(m.imps, 1), "position": r(m.pos, 2)}
        if lostflag and cur_capped_min is not None:
            d["possibly_truncated"] = m.imps <= cur_capped_min * 1.5
        return d
    return {"new_count": len(new), "new_clicks": round(sum(m.clicks for _, m in new), 1),
            "new_impressions": round(sum(m.imps for _, m in new), 1),
            "lost_count": len(lost), "lost_clicks_in_baseline": round(sum(m.clicks for _, m in lost), 1),
            "lost_impressions_in_baseline": round(sum(m.imps for _, m in lost), 1),
            "top_new": [row(q, m) for q, m in new[:top]], "top_lost": [row(q, m, True) for q, m in lost[:top]]}


def brand_split(cur_q, base_q, terms, k):
    tn = [norm_text(t) for t in terms if t.strip()]
    def split(d):
        b, nb = M(), M()
        for q, m in d.items():
            (b if any(t in norm_text(q) for t in tn) else nb).addm(m)
        return b, nb
    b1, n1 = split(cur_q)
    b0, n0 = split(base_q)
    b0, n0 = b0.scaled(k), n0.scaled(k)
    return {"terms": terms,
            "brand": {"clicks_cur": round(b1.clicks, 1), "clicks_base": round(b0.clicks, 1),
                      "clicks_change": r(pct(b1.clicks, b0.clicks)), "impressions_change": r(pct(b1.imps, b0.imps))},
            "non_brand": {"clicks_cur": round(n1.clicks, 1), "clicks_base": round(n0.clicks, 1),
                          "clicks_change": r(pct(n1.clicks, n0.clicks)), "impressions_change": r(pct(n1.imps, n0.imps))},
            "note": "Only queries visible in the query table; anonymized queries are in neither group."}


def adjusted_changes(cur: Period, base: Period, ctx):
    out = {}
    if not (cur.daily and base.daily):
        return out
    for metric, attr in (("clicks", "clicks"), ("impressions", "imps")):
        raw = pct(getattr(cur.total, attr), getattr(base.total, attr))
        c_pd = sum(getattr(m, attr) for m in cur.daily.values()) / len(cur.daily)
        b_pd = sum(getattr(m, attr) for m in base.daily.values()) / len(base.daily)
        ex_c = set(ctx["exclude_cur"])
        ex_b = set(ctx["exclude_base"])
        if metric == "impressions":
            ex_c |= ctx["spike_cur"]
            ex_b |= ctx["spike_base"]
        wc = weekday_mean(cur, attr, ex_c)
        wb = weekday_mean(base, attr, ex_b)
        common = [d for d in wc if d in wb]
        clean = None
        if common:
            clean = pct(sum(wc[d] for d in common) / len(common), sum(wb[d] for d in common) / len(common))
        out[metric] = {"apparent_total_change": r(raw), "per_day_change": r(pct(c_pd, b_pd)),
                       "cleaned_change": r(clean),
                       "cleaned_excludes": sorted(ex_c | ex_b),
                       "artifact_share_of_apparent_change": r((raw - clean) / raw if raw and clean is not None
                                                               and raw < 0 else None)}
    return out


# --------------------------------------------------------------------------
# Events / change points
# --------------------------------------------------------------------------
def load_events(paths: List[str]):
    evs = []
    for path in paths or []:
        if not os.path.isfile(path):
            raise InputError("events file not found: %s" % path)
        with open(path, "rb") as f:
            text = read_text(f.read(), path)
        rd = csv.reader(io.StringIO(text))
        header = [norm_header(h) for h in next(rd, [])]
        if "date" not in header or "label" not in header:
            raise InputError("%s: events file needs columns date,label (got %s)" % (path, header))
        di, li = header.index("date"), header.index("label")
        ei = header.index("end") if "end" in header else None
        for ln, row in enumerate(rd, start=2):
            if not row or not row[di].strip():
                continue
            try:
                d = parse_date(row[di])
                e = parse_date(row[ei]) if ei is not None and ei < len(row) and row[ei].strip() else None
            except ValueError as ex:
                raise InputError("%s line %d: %s" % (path, ln, ex))
            evs.append({"date": d, "end": e, "label": row[li].strip()})
    return sorted(evs, key=lambda x: x["date"])


def change_point(series: List[Tuple[date, float]]):
    """Single best mean shift (least squares). Returns (date, before_mean, after_mean)."""
    if len(series) < 8:
        return None
    vals = [v for _, v in series]
    best = None
    for i in range(3, len(vals) - 2):
        a, b = vals[:i], vals[i:]
        ma, mb = sum(a) / len(a), sum(b) / len(b)
        sse = sum((x - ma) ** 2 for x in a) + sum((x - mb) ** 2 for x in b)
        if best is None or sse < best[0]:
            best = (sse, i, ma, mb)
    _, i, ma, mb = best
    tot_mean = sum(vals) / len(vals)
    sse0 = sum((x - tot_mean) ** 2 for x in vals)
    gain = 1 - best[0] / sse0 if sse0 else 0
    return {"date": series[i][0], "before_mean": ma, "after_mean": mb, "change": pct(mb, ma), "fit_gain": gain}


def event_alignment(cur: Period, base: Optional[Period], events, ctx, depth, top_pages):
    if not events:
        return None
    series_src = {}
    allday = {}
    for p in (base, cur):
        if p is None:
            continue
        for d, m in p.daily.items():
            allday[d] = m.clicks
    excl = ctx["exclude_cur"] | ctx["exclude_base"]
    series_src["site (all pages)"] = allday
    pages_daily = {}
    for p in (base, cur):
        if p is None or not p.daily_page:
            continue
        for u, dd in p.daily_page.items():
            tgt = pages_daily.setdefault(base_url(u), {})
            for d, m in dd.items():
                tgt[d] = tgt.get(d, 0.0) + m.clicks
    if pages_daily:
        cl = {}
        for u, dd in pages_daily.items():
            c = cluster_of(u, depth)
            tgt = cl.setdefault(c, {})
            for d, v in dd.items():
                tgt[d] = tgt.get(d, 0.0) + v
        tot = {c: sum(v.values()) for c, v in cl.items()}
        for c in sorted(tot, key=lambda c: (-tot[c], c))[:8]:
            series_src["cluster " + c] = cl[c]
        for u in top_pages[:5]:
            if u in pages_daily:
                series_src["page " + u] = pages_daily[u]
    days_all = sorted(allday)
    lo, hi = (days_all[0], days_all[-1]) if days_all else (None, None)
    results = []
    for name, dd in series_src.items():
        ser = [(d, dd.get(d, 0.0)) for d in days_all if d.isoformat() not in excl]
        cp = change_point(ser)
        if cp is None:
            continue
        near = []
        for e in events:
            lag = (cp["date"] - e["date"]).days
            if -2 <= lag <= 7:
                near.append({"event": e["label"], "event_date": e["date"].isoformat(), "days_after_event": lag})
        clear = cp["change"] is not None and abs(cp["change"]) >= 0.10 and cp["fit_gain"] >= 0.25
        results.append({"series": name, "change_starts": cp["date"].isoformat(), "change": r(cp["change"]),
                        "clear_shift": clear,
                        "before_daily_mean": round(cp["before_mean"], 1), "after_daily_mean": round(cp["after_mean"], 1),
                        "fit_gain": r(cp["fit_gain"], 3), "events_near_start": near})
    steps = []
    for e in events:
        in_range = lo is not None and lo <= e["date"] <= hi
        row = {"event": e["label"], "date": e["date"].isoformat(), "in_data_range": in_range, "series": []}
        if e.get("end") and cur.end:
            row["end"] = e["end"].isoformat()
            row["rollout_overlaps_current"] = e["date"] <= cur.end and e["end"] >= cur.start
            # judge only after completion + about a week
            row["too_early_to_judge"] = row["rollout_overlaps_current"] and cur.end < e["end"] + timedelta(7)
        if in_range:
            for name, dd in series_src.items():
                before = [dd.get(e["date"] - timedelta(i), 0.0) for i in range(1, 8)
                          if (e["date"] - timedelta(i)) in allday and (e["date"] - timedelta(i)).isoformat() not in excl]
                after = [dd.get(e["date"] + timedelta(i), 0.0) for i in range(0, 7)
                         if (e["date"] + timedelta(i)) in allday and (e["date"] + timedelta(i)).isoformat() not in excl]
                if len(before) >= 3 and len(after) >= 3:
                    row["series"].append({"series": name, "before_7d_mean": round(sum(before) / len(before), 1),
                                          "after_7d_mean": round(sum(after) / len(after), 1),
                                          "change": r(pct(sum(after) / len(after), sum(before) / len(before)))})
        steps.append(row)
    return {"change_points": results, "event_steps": steps,
            "caveat": "Timing alignment only. A change that starts after an event is correlated with it, not "
                      "proven to be caused by it. GSC dates are in US Pacific time.",
            "excluded_days": sorted(excl)}


# --------------------------------------------------------------------------
# Main analysis
# --------------------------------------------------------------------------
def analyse(args):
    cur = Period("current", load_tables(args.current), parse_range(args.current_range))
    base = Period("baseline", load_tables(args.baseline), parse_range(args.baseline_range)) if args.baseline else None
    if not cur.tables or (cur.total.imps == 0 and cur.total.clicks == 0):
        raise InputError("current period has no rows (check --current-range against the dates in the file)")
    if base is not None and base.total.imps == 0 and base.total.clicks == 0:
        raise InputError("baseline period has no rows (check --baseline-range against the dates in the file)")

    limits = []
    status = "ok"
    if base is None:
        status = "insufficient"
        limits.append("No baseline period: a drop cannot be measured, only the sanity of the current export.")
    for p in (cur, base):
        if p is None:
            continue
        if not p.daily:
            limits.append("%s: no daily data (Dates.csv or date column) - partial-day, spike, concentration, "
                          "window and event checks are not possible." % p.name)
            status = "limited" if status == "ok" else status
        elif p.days and p.days < 14:
            limits.append("%s: only %d days - weekly noise is large; concentration check skipped." % (p.name, p.days))
            status = "limited" if status == "ok" else status
        for d in ("query", "page", "device", "country"):
            if d not in p.by_dim:
                limits.append("%s: no %s data - %s breakdown not possible." % (p.name, d, d))
        if p.daily and not p.daily_complete:
            limits.append("%s: daily totals exclude anonymized queries (summed from query/page rows)." % p.name)
    if base is not None:
        missing_both = [d for d in ("query", "page") if d not in cur.by_dim or d not in base.by_dim]
        if len(missing_both) == 2:
            status = "limited" if status == "ok" else status

    traps, ctx = run_traps(cur, base, args)
    out = {"tool": "search-drop-diagnoser", "version": VERSION, "status": status,
           "periods": {"current": cur.info(), "baseline": base.info() if base else None},
           "traps": traps, "data_limits": limits}
    if base is None:
        return out

    k = (cur.days / base.days) if cur.days and base.days else 1.0
    if not (cur.days and base.days):
        limits.append("Period lengths unknown: baseline not scaled to current length.")
    b_tot = base.total.scaled(k)
    d, ie, ce = effects(cur.total, b_tot)
    summary = {"baseline_scale_factor": r(k, 4),
               "clicks_cur": round(cur.total.clicks, 1), "clicks_base_scaled": round(b_tot.clicks, 1),
               "clicks_change": round(d, 1), "clicks_change_pct": r(pct(cur.total.clicks, b_tot.clicks)),
               "impressions_cur": round(cur.total.imps, 1), "impressions_base_scaled": round(b_tot.imps, 1),
               "impressions_change_pct": r(pct(cur.total.imps, b_tot.imps)),
               "ctr_cur": r(cur.total.ctr, 5), "ctr_base": r(b_tot.ctr, 5),
               "position_cur": r(cur.total.pos, 2), "position_base": r(b_tot.pos, 2),
               "impression_effect": round(ie, 1), "ctr_effect": round(ce, 1),
               "raw_clicks_change_pct_unscaled": r(pct(cur.total.clicks, base.total.clicks)),
               "raw_impressions_change_pct_unscaled": r(pct(cur.total.imps, base.total.imps))}
    out["summary"] = summary
    out["adjusted"] = adjusted_changes(cur, base, ctx)

    # Decomposition: drop flagged artifact days when the tables carry dates (API-style input).
    ex_c = ctx["exclude_cur"] | ctx["spike_cur"]
    ex_b = ctx["exclude_base"] | ctx["spike_base"]
    views = {}
    cleaned_dims = []
    for dim in ("page", "query", "device", "country"):
        if dim in cur.by_dim and dim in base.by_dim:
            cd = cur.dim_agg(dim, ex_c) if (ex_c or ex_b) else None
            bd = base.dim_agg(dim, ex_b) if (ex_c or ex_b) else None
            if cd is not None and bd is not None:
                views[dim] = (cd, bd)
                cleaned_dims.append(dim)
            else:
                views[dim] = (cur.by_dim[dim], base.by_dim[dim])
    kc = k
    if cleaned_dims and cur.days and base.days:
        kc = (cur.days - len(ex_c)) / float(base.days - len(ex_b))
    basis = {"cleaned_dimensions": cleaned_dims, "excluded_days_current": sorted(ex_c),
             "excluded_days_baseline": sorted(ex_b), "scale_factor": r(kc, 4),
             "note": ("Breakdowns exclude the flagged artifact days." if cleaned_dims else
                      "Breakdowns use raw totals (%s)." % ("UI tables carry no dates, so flagged days could not be removed"
                                                          if (ex_c or ex_b) else "no artifact days flagged"))}
    out["decomposition_basis"] = basis
    if (ex_c or ex_b) and not cleaned_dims:
        limits.append("Per-page/query breakdowns still contain the flagged partial/spike days (UI tables have no "
                      "dates); read them as upper bounds of the real change.")

    def kk(dim):
        return kc if dim in cleaned_dims else k

    dec = {}
    for dim, (cd, bd) in views.items():
        if dim == "page":
            cd, bd = merge_pages(cd), merge_pages(bd)
        dec[dim] = compare_dim(cd, bd, kk(dim))
    if "page" in dec:
        cm, bm = merge_pages(views["page"][0]), merge_pages(views["page"][1])
        dec["page_cluster"] = compare_dim(clusters(cm, args.cluster_depth), clusters(bm, args.cluster_depth),
                                          kk("page"), top=8)
        dec["page_cluster"]["depth"] = args.cluster_depth
    out["decomposition"] = dec

    season = next((t for t in traps if t["id"] == "season"), None)
    if "query" in views:
        cq, bq = views["query"]
        capped_min = None
        if cur.dim_from_single.get("query") and cur.dim_rows.get("query", 0) >= 1000:
            capped_min = min(m.imps for m in cur.by_dim["query"].values())
        out["queries_new_lost"] = new_lost(cq, bq, capped_min)
        dvr = demand_vs_rank(cq, bq, kk("query"))
        out["demand_vs_rank"] = dvr
        base_imps = sum(m.imps for m in bq.values()) * kk("query")
        stable_loss = (dvr["loss_at_stable_rank_share"] or 0) * dvr["impression_loss"]
        stable_share_of_base = stable_loss / base_imps if base_imps else 0
        if season is not None:
            season["effect"]["stable_rank_impression_loss_share_of_baseline"] = r(stable_share_of_base)
            if not season["effect"]["is_year_over_year"] and stable_share_of_base >= 0.05:
                season["found"] = True
                season["detail"] += (" %.0f%% of baseline query impressions were lost at an unchanged rank "
                                     "(demand, not ranking)." % (stable_share_of_base * 100))
                season["advice"] = ("Demand fell while rank held: typical of a seasonal swap or a trend. Compare "
                                    "with the same weeks last year (GSC keeps 16 months) before calling it a ranking drop.")
        pm = position_mix(cq, bq)
        if pm:
            day_pos = None
            if cur.daily and base.daily:
                def dpos(p, ex):
                    i = sum(m.imps for d, m in p.daily.items() if d.isoformat() not in ex)
                    return sum(m.pos_sum for d, m in p.daily.items() if d.isoformat() not in ex) / i if i else None
                a0, a1 = dpos(base, ex_b), dpos(cur, ex_c)
                if None not in (a0, a1):
                    day_pos = {"base": r(a0, 2), "cur": r(a1, 2), "change": r(a1 - a0, 2)}
                    pm["site_position_excluding_flagged_days"] = day_pos
                    raw_site = (cur.total.pos or 0) - (base.total.pos or 0)
                    if (ex_c or ex_b) and abs(raw_site) >= 0.5 and abs(a1 - a0) < 0.5 * abs(raw_site):
                        pm["found"] = True
                        pm["site_position_change_all_days"] = r(raw_site, 2)
            traps.append(trap("position_mix", "Average-position change driven by low-ranking impressions or query mix",
                              True, pm["found"], pm,
                              detail=("Impression-weighted average position %s -> %s (%+.2f); like-for-like on common "
                                      "queries %s; click-weighted %s -> %s%s." %
                                      (pm["avg_position_base"], pm["avg_position_cur"], pm["overall_change"],
                                       "n/a" if pm["like_for_like_change"] is None else "%+.2f" % pm["like_for_like_change"],
                                       pm["click_weighted_position_base"], pm["click_weighted_position_cur"],
                                       "" if not day_pos else "; site position without flagged days %s -> %s"
                                       % (day_pos["base"], day_pos["cur"]))),
                              advice="The average moved because of impressions that rank deep and get no clicks (new "
                                     "low-ranking queries, lost top queries, or bot impressions), not because the "
                                     "queries that bring clicks ranked differently. Judge rank on click-weighted or "
                                     "like-for-like positions." if pm["found"] else ""))
        if args.brand:
            out["brand"] = brand_split(cq, bq, [t for t in args.brand.split(",")], kk("query"))
    else:
        limits.append("Query tables missing in one period: no new/lost, demand-vs-rank, position-mix or brand split.")
        if season is not None and not season["effect"]["is_year_over_year"]:
            season["detail"] += " No query data to test demand vs rank."

    top_pages = [x["key"] for x in dec.get("page", {}).get("top_losers", [])]
    ea = event_alignment(cur, base, load_events(args.events), ctx, args.cluster_depth, top_pages)
    if ea is not None:
        out["events"] = ea
        if not (cur.daily_page or base.daily_page):
            limits.append("Event alignment is site-level only (no date x page rows; UI exports have none).")
    out["traps"] = traps
    return out


# --------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------
def md_table(rows, cols, heads):
    if not rows:
        return "_none_\n"
    s = "| " + " | ".join(heads) + " |\n|" + "---|" * len(heads) + "\n"
    for x in rows:
        vals = []
        for c in cols:
            v = x.get(c)
            if isinstance(v, float) and c.endswith(("change_pct", "_share")):
                v = fmt_pct(v)
            vals.append(str(v).replace("|", "\\|"))
        s += "| " + " | ".join(vals) + " |\n"
    return s


def to_markdown(res):
    L = []
    L.append("# Search drop diagnosis (machine report)\n")
    L.append("Generated by search-drop-diagnoser %s. Status: **%s**. This is the raw script output; the "
             "final human report is written from it with assets/report-template.md.\n" % (res["version"], res["status"]))
    L.append("## Periods\n")
    for k in ("current", "baseline"):
        p = res["periods"].get(k)
        if not p:
            L.append("- %s: _not provided_" % k)
            continue
        t = p["totals"]
        L.append("- %s: %s..%s (%s days, %s with data), source=%s, clicks=%s, impressions=%s, CTR=%.2f%%, position=%s"
                 % (k, p["start"], p["end"], p["days"], p["days_with_data"], p["source"], t["clicks"],
                    t["impressions"], t["ctr"] * 100, t["position"]))
    L.append("")
    if "summary" in res:
        s = res["summary"]
        L.append("## Apparent vs cleaned change\n")
        L.append("- Clicks: %s (baseline scaled x%s to current length; unscaled %s)" %
                 (fmt_pct(s["clicks_change_pct"]), s["baseline_scale_factor"], fmt_pct(s["raw_clicks_change_pct_unscaled"])))
        L.append("- Impressions: %s (unscaled %s)" % (fmt_pct(s["impressions_change_pct"]),
                                                     fmt_pct(s["raw_impressions_change_pct_unscaled"])))
        L.append("- Clicks change %+.1f = impression effect %+.1f + CTR effect %+.1f" %
                 (s["clicks_change"], s["impression_effect"], s["ctr_effect"]))
        for m, a in res.get("adjusted", {}).items():
            L.append("- %s cleaned (artifact days removed, weekday-balanced): %s (apparent %s, per-day %s); "
                     "artifact share of apparent change: %s; excluded days: %s" %
                     (m, fmt_pct(a["cleaned_change"]), fmt_pct(a["apparent_total_change"]), fmt_pct(a["per_day_change"]),
                      "n/a" if a["artifact_share_of_apparent_change"] is None else "%.0f%%" % (a["artifact_share_of_apparent_change"] * 100),
                      ", ".join(a["cleaned_excludes"]) or "none"))
        L.append("")
    L.append("## Data sanity (trap checks)\n")
    L.append("| check | found | detail |\n|---|---|---|")
    for t in res["traps"]:
        f = "n/a" if t["found"] is None else ("**YES**" if t["found"] else "no")
        L.append("| %s | %s | %s |" % (t["title"], f, t["detail"].replace("|", "\\|")))
    L.append("")
    adv = [t for t in res["traps"] if t["found"] and t["advice"]]
    if adv:
        L.append("Advice from checks that fired:\n")
        for t in adv:
            L.append("- **%s**: %s" % (t["title"], t["advice"]))
        L.append("")
    dec = res.get("decomposition", {})
    if res.get("decomposition_basis"):
        b = res["decomposition_basis"]
        L.append("## Breakdown basis\n")
        L.append("- %s Baseline scale factor %s." % (b["note"], b["scale_factor"]))
        L.append("")
    for dim in ("page_cluster", "page", "query", "device", "country"):
        if dim not in dec:
            continue
        x = dec[dim]
        share = [v for kk, v in x.items() if kk.endswith("_loss_share")]
        L.append("## By %s\n" % dim.replace("_", " "))
        L.append("Total loss %s, total gain %s, share of loss in the top losers: %s\n" %
                 (x["total_loss"], x["total_gain"], "n/a" if not share or share[0] is None else "%.0f%%" % (share[0] * 100)))
        cols = ["key", "clicks_base", "clicks_cur", "clicks_change", "impression_effect", "ctr_effect", "pos_base", "pos_cur"]
        heads = [dim, "clicks base", "clicks cur", "change", "impr. effect", "CTR effect", "pos base", "pos cur"]
        L.append("Top losers:\n")
        L.append(md_table(x["top_losers"], cols, heads))
        L.append("Top gainers:\n")
        L.append(md_table(x["top_gainers"][:5], cols, heads))
    if "demand_vs_rank" in res:
        d = res["demand_vs_rank"]
        L.append("## Demand vs rank (query impressions)\n")
        L.append("- Impression loss %s: at stable rank %s, with rank move %s, query vanished %s; new-query impressions %s"
                 % (d["impression_loss"], fmt_share(d["loss_at_stable_rank_share"]), fmt_share(d["loss_with_rank_move_share"]),
                    fmt_share(d["loss_query_vanished_share"]), d["impressions_from_new_queries"]))
        L.append("")
    if "queries_new_lost" in res:
        n = res["queries_new_lost"]
        L.append("## New and lost queries\n")
        L.append("- New: %d queries, %s clicks, %s impressions" % (n["new_count"], n["new_clicks"], n["new_impressions"]))
        L.append("- Lost: %d queries that had %s clicks in baseline\n" % (n["lost_count"], n["lost_clicks_in_baseline"]))
        L.append(md_table(n["top_lost"], ["query", "clicks", "impressions", "position", "possibly_truncated"],
                          ["lost query", "clicks (base)", "impr (base)", "pos (base)", "possibly truncated"]))
    if "brand" in res:
        b = res["brand"]
        L.append("## Brand vs non-brand\n")
        L.append("- Brand (%s): clicks %s -> %s (%s)" % (", ".join(b["terms"]), b["brand"]["clicks_base"],
                                                        b["brand"]["clicks_cur"], fmt_pct(b["brand"]["clicks_change"])))
        L.append("- Non-brand: clicks %s -> %s (%s)\n" % (b["non_brand"]["clicks_base"], b["non_brand"]["clicks_cur"],
                                                         fmt_pct(b["non_brand"]["clicks_change"])))
    if "events" in res:
        e = res["events"]
        L.append("## Event alignment (correlation only)\n")
        L.append(e["caveat"] + "\n")
        L.append("Strongest single shift per series (clear = at least 10% and explains at least 25% of the variance).\n")
        L.append("| series | change starts | change | clear? | before/day | after/day | events near start |\n|---|---|---|---|---|---|---|")
        for c in e["change_points"]:
            near = "; ".join("%s (%s, %+d d)" % (x["event"], x["event_date"], x["days_after_event"]) for x in c["events_near_start"]) or "none"
            L.append("| %s | %s | %s | %s | %s | %s | %s |" % (c["series"], c["change_starts"], fmt_pct(c["change"]),
                                                       "yes" if c["clear_shift"] else "no", c["before_daily_mean"], c["after_daily_mean"], near.replace("|", "\\|")))
        L.append("")
        outside = [x for x in e["event_steps"] if not x["in_data_range"]]
        if outside:
            L.append("- Outside the data range (%d events): %s" % (
                len(outside), "; ".join("%s %s" % (x["date"], x["event"]) for x in outside)))
        for s in e["event_steps"]:
            if not s["in_data_range"]:
                continue
            parts = ", ".join("%s %s" % (x["series"], fmt_pct(x["change"])) for x in s["series"][:6])
            L.append("- %s (%s): 7 days after vs 7 days before: %s%s" % (
                s["event"], s["date"], parts or "n/a",
                " - rollout ends %s; TOO EARLY to judge (wait until end + 7 days)" % s["end"]
                if s.get("too_early_to_judge") else ""))
        L.append("")
    L.append("## Data limits\n")
    for x in res["data_limits"] or ["none recorded"]:
        L.append("- " + x)
    for k in ("current", "baseline"):
        p = res["periods"].get(k)
        if p:
            for n in p["notes"]:
                L.append("- %s: %s" % (k, n))
    return "\n".join(L) + "\n"


def default_json(o):
    if isinstance(o, (date, datetime)):
        return o.isoformat()
    if isinstance(o, set):
        return sorted(o)
    raise TypeError(type(o))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Diagnose a Google Search traffic drop from GSC exports (offline).")
    ap.add_argument("--current", required=True, help="current period: GSC UI export folder/zip, or API-style CSV")
    ap.add_argument("--baseline", help="baseline period (same formats). Omit only for a sanity-only run.")
    ap.add_argument("--current-range", help="YYYY-MM-DD:YYYY-MM-DD filter for the current file")
    ap.add_argument("--baseline-range", help="YYYY-MM-DD:YYYY-MM-DD filter for the baseline file")
    ap.add_argument("--out", required=True, help="output directory (created if missing)")
    ap.add_argument("--brand", help="comma-separated brand terms (substring, case-insensitive)")
    ap.add_argument("--events", action="append", help="CSV with date,label[,end]; may be given more than once")
    ap.add_argument("--cluster-depth", type=int, default=1, help="URL path segments that define a page cluster")
    ap.add_argument("--partial-threshold", type=float, default=0.6,
                    help="a trailing day below this share of its usual level counts as partial (default 0.6)")
    args = ap.parse_args(argv)
    try:
        res = analyse(args)
    except InputError as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 2
    os.makedirs(args.out, exist_ok=True)
    jp = os.path.join(args.out, "diagnosis.json")
    mp = os.path.join(args.out, "diagnosis.md")
    with open(jp, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2, default=default_json)
    with open(mp, "w", encoding="utf-8") as f:
        f.write(to_markdown(res))
    fired = [t["id"] for t in res["traps"] if t["found"]]
    s = res.get("summary", {})
    print("status=%s clicks_change=%s impressions_change=%s traps_found=%s" %
          (res["status"], fmt_pct(s.get("clicks_change_pct")), fmt_pct(s.get("impressions_change_pct")),
           ",".join(fired) or "none"))
    print("wrote %s and %s" % (jp, mp))
    return 0


if __name__ == "__main__":
    sys.exit(main())
