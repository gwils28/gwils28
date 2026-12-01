"""Render the GitHub activity and analysis cards of the profile README.

Draws assets/{stats,analysis}-{light,dark}.svg with the same palette
and fonts as the other cards (Mousse scheme from gwils28.github.io). Data comes
from the GraphQL API; fonts are subset by Google Fonts and inlined, because
GitHub renders README images without loading any external resource.

Standard library only, so the workflow needs no install step.
    GITHUB_TOKEN=... python .github/scripts/github_stats.py
"""

import base64
import datetime as dt
import json
import math
import os
import random
import re
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path
from xml.sax.saxutils import escape

USER = os.environ.get("STATS_USER", "gwils28")
OUT = Path(__file__).resolve().parents[2] / "assets"

# Notebooks store outputs and base64 images: counted at full weight they
# would bury every other language under bytes that are not code (270 MB of
# notebooks against 7 MB of Python at the time of writing).
LANG_WEIGHT = {"Jupyter Notebook": 0.01}
LANG_IGNORE = {"Makefile", "Dockerfile", "Procfile"}

THEMES = {
    "light": {
        "bg": "#FFFFFF", "border": "#D7DDD5", "tile": "#F7F8F6",
        "text": "#0F110D", "muted": "#687463", "kicker": "#9B5E0D",
        "accent": "#2E6218", "bar": "#C9E5BD", "tag_bg": "#FDF0D3", "tag_fg": "#9B5E0D",
        "langs": ["#2E6218", "#54A630", "#9B5E0D", "#EC9C13", "#9FD18A", "#919C8B"],
    },
    "dark": {
        "bg": "#181D16", "border": "#272D25", "tile": "#0F110D",
        "text": "#F7F8F6", "muted": "#919C8B", "kicker": "#F3B73F",
        "accent": "#73C251", "bar": "#2D4A22", "tag_bg": "#5C330A", "tag_fg": "#F3B73F",
        "langs": ["#73C251", "#418523", "#F3B73F", "#C57D11", "#C9E5BD", "#687463"],
    },
}

QUERY = """
query($login: String!) {
  user(login: $login) {
    repositories(ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC, first: 100) {
      totalCount
      nodes {
        stargazerCount
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges { size node { name } }
        }
      }
    }
    contributionsCollection {
      totalCommitContributions
      totalPullRequestContributions
      totalPullRequestReviewContributions
      totalIssueContributions
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
  }
}
"""

W, PAD = 1200, 48
INNER = W - 2 * PAD
MONO_ADV = 0.6  # IBM Plex Mono advance width, in em


def graphql(token):
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": QUERY, "variables": {"login": USER}}).encode(),
        headers={"Authorization": f"bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        payload = json.load(r)
    if "errors" in payload:
        raise RuntimeError(payload["errors"])
    return payload["data"]["user"]


def font_face(name, family, weight, text):
    """Inline a Google Fonts subset holding only the glyphs of `text`."""
    query = urllib.parse.urlencode({"family": f"{family}:wght@{weight}", "text": "".join(sorted(set(text)))})
    ua = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"}
    with urllib.request.urlopen(urllib.request.Request(f"https://fonts.googleapis.com/css2?{query}", headers=ua)) as r:
        css = r.read().decode()
    url = re.search(r"src:\s*url\(([^)]+)\)", css).group(1)
    with urllib.request.urlopen(urllib.request.Request(url, headers=ua)) as r:
        b64 = base64.b64encode(r.read()).decode()
    return f"@font-face{{font-family:'{name}';src:url(data:font/woff2;base64,{b64}) format('woff2');}}"


def streaks(days):
    longest = run = 0
    for d in days:
        run = run + 1 if d["contributionCount"] else 0
        longest = max(longest, run)
    # Today still counts as "in progress": a streak only breaks on a past day.
    tail = days[:-1] if days and not days[-1]["contributionCount"] else days
    current = 0
    for d in reversed(tail):
        if not d["contributionCount"]:
            break
        current += 1
    return current, longest


def languages(repos):
    sizes = Counter()
    for repo in repos:
        for e in repo["languages"]["edges"]:
            name = e["node"]["name"]
            if name not in LANG_IGNORE:
                sizes[name] += e["size"] * LANG_WEIGHT.get(name, 1)
    total = sum(sizes.values()) or 1
    top = sizes.most_common(5)
    rest = total - sum(s for _, s in top)
    rows = [(n, s / total) for n, s in top]
    if rest / total >= 0.005:
        rows.append(("Other", rest / total))
    return rows


def collect(user):
    cc = user["contributionsCollection"]
    weeks = cc["contributionCalendar"]["weeks"]
    days = [d for w in weeks for d in w["contributionDays"]]
    current, longest = streaks(days)
    return {
        "kpis": [
            (f"{cc['contributionCalendar']['totalContributions']:,}", "contributions"),
            (f"{cc['totalCommitContributions']:,}", "commits"),
            (f"{cc['totalPullRequestContributions'] + cc['totalPullRequestReviewContributions']:,}", "pull requests & reviews"),
            (f"{longest} d", "longest streak", f"now {current} d"),
        ],
        "langs": languages(user["repositories"]["nodes"]),
        "updated": dt.date.fromisoformat(days[-1]["date"]),
        "days": [(dt.date.fromisoformat(d["date"]), d["contributionCount"]) for d in days],
    }


def text(x, y, s, font, size, fill, anchor="start", spacing=None):
    ls = f' letter-spacing="{spacing}"' if spacing is not None else ""
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-family="{font}" font-size="{size}" fill="{fill}" '
            f'text-anchor="{anchor}"{ls}>{escape(s)}</text>')


def render(data, t, fonts):
    out = []
    used = {"heading": "", "mono": ""}

    def put(x, y, s, font, size, fill, anchor="start", spacing=None):
        used[font] += s
        out.append(text(x, y, s, font, size, fill, anchor, spacing))

    # Header: title on the left, refresh date as an amber tag on the right.
    put(PAD, 66, "GitHub activity", "heading", 34, t["text"], spacing=-0.5)
    tag = f"UPDATED {data['updated'].strftime('%d %b %Y').upper()}"
    tag_w = len(tag) * (14 * MONO_ADV + 1.2) + 28
    out.append(f'<rect x="{W - PAD - tag_w:.1f}" y="40" width="{tag_w:.1f}" height="30" rx="15" fill="{t["tag_bg"]}"/>')
    put(W - PAD - tag_w + 14, 60, tag, "mono", 14, t["tag_fg"], spacing=1.2)

    # KPI tiles
    gap, y0, h = 16, 100, 104
    tw = (INNER - 3 * gap) / 4
    for i, (value, label, *note) in enumerate(data["kpis"]):
        x = PAD + i * (tw + gap)
        out.append(f'<rect x="{x:.1f}" y="{y0}" width="{tw:.1f}" height="{h}" rx="14" fill="{t["tile"]}" stroke="{t["border"]}" stroke-width="1.5"/>')
        put(x + 22, y0 + 54, value, "heading", 40, t["accent"])
        put(x + 22, y0 + 84, label, "mono", 16, t["muted"])
        if note:
            # Secondary figure, right-aligned on the value line so the label stays short.
            put(x + tw - 22, y0 + 52, note[0], "mono", 16, t["muted"], anchor="end")

    # Languages: one stacked bar, then a mono legend that wraps.
    y = 262
    put(PAD, y, "LANGUAGES · PUBLIC REPOS", "mono", 15, t["kicker"], spacing=1.2)
    y += 22
    out.append(f'<clipPath id="bar"><rect x="{PAD}" y="{y}" width="{INNER}" height="14" rx="7"/></clipPath><g clip-path="url(#bar)">')
    x = PAD
    for (name, share), color in zip(data["langs"], t["langs"]):
        out.append(f'<rect x="{x:.1f}" y="{y}" width="{INNER * share + 1:.1f}" height="14" fill="{color}"/>')
        x += INNER * share
    out.append("</g>")
    x, y = PAD, y + 48
    for (name, share), color in zip(data["langs"], t["langs"]):
        label = f"{name} {share * 100:.0f}%" if share >= 0.01 else f"{name} <1%"
        width = 22 + len(label) * 17 * MONO_ADV
        if x + width > W - PAD:
            x, y = PAD, y + 32
        out.append(f'<circle cx="{x + 6}" cy="{y - 5}" r="6" fill="{color}"/>')
        put(x + 20, y, label, "mono", 17, t["text"])
        x += width + 32

    height = y + 40
    title = "GitHub activity: " + ", ".join(f"{v} {l}" + "".join(f" ({x})" for x in n) for v, l, *n in data["kpis"]) + "; languages: " + \
        ", ".join(f"{n} {s * 100:.0f}%" for n, s in data["langs"])
    style = "".join(fonts(name, chars) for name, chars in used.items())
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {height:.0f}" width="{W}" height="{height:.0f}" role="img">'
            f"<title>{escape(title)}</title><style>{style}</style>"
            f'<rect x="1" y="1" width="{W - 2}" height="{height - 2:.0f}" rx="24" fill="{t["bg"]}" stroke="{t["border"]}" stroke-width="2"/>'
            + "".join(out) + "</svg>")


# ---------------------------------------------------------------------------
# Analysis card: the same daily series, read the way a statistician would.
# ---------------------------------------------------------------------------

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
# Log2 bins for the count distribution: the series is zero-inflated and skewed.
BINS = [(0, 0, "0"), (1, 1, "1"), (2, 3, "2-3"), (4, 7, "4-7"), (8, 15, "8-15"),
        (16, 31, "16-31"), (32, 63, "32-63"), (64, None, "64+")]
MAX_LAG = 21


def mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def variance(xs):
    m = mean(xs)
    return sum((x - m) ** 2 for x in xs) / (len(xs) - 1) if len(xs) > 1 else 0.0


def median(xs):
    xs = sorted(xs)
    n = len(xs)
    return (xs[(n - 1) // 2] + xs[n // 2]) / 2 if n else 0.0


def bootstrap_ci(xs, n_boot=2000, seed=28):
    """Percentile bootstrap 95% CI of the mean; seeded so the card is stable."""
    rng = random.Random(seed)
    k = len(xs)
    means = sorted(sum(rng.choice(xs) for _ in range(k)) / k for _ in range(n_boot))
    return means[int(0.025 * n_boot)], means[int(0.975 * n_boot) - 1]


def acf(xs, max_lag):
    m = mean(xs)
    dev = [x - m for x in xs]
    c0 = sum(d * d for d in dev) or 1.0
    return [sum(dev[i] * dev[i + k] for i in range(len(xs) - k)) / c0 for k in range(1, max_lag + 1)]


def analyse(days):
    counts = [c for _, c in days]
    # Complete Monday-to-Sunday weeks only, so no partial week drags the trend.
    start = next(i for i, (d, _) in enumerate(days) if d.weekday() == 0)
    weeks = [(days[i][0], sum(c for _, c in days[i:i + 7])) for i in range(start, len(days) - 6, 7)]
    totals = [w for _, w in weeks]
    trend = [mean(totals[max(0, i - 3):i + 1]) for i in range(len(totals))]  # trailing 4-week MA
    by_day = [[c for d, c in days if d.weekday() == k] for k in range(7)]
    hist = [sum(1 for c in counts if lo <= c and (hi is None or c <= hi)) for lo, hi, _ in BINS]
    active = [c for c in counts if c]
    return {
        "n": len(counts),
        "weeks": weeks, "trend": trend,
        "weekday": [(mean(xs), *bootstrap_ci(xs)) for xs in by_day],
        "acf": acf(counts, MAX_LAG), "acf_band": 1.96 / math.sqrt(len(counts)),
        "hist": hist,
        "active_share": len(active) / len(counts),
        "median_active": median(active),
        "dispersion": variance(counts) / (mean(counts) or 1),
    }


def nice_ceil(v):
    """Round an axis maximum up to 1, 2 or 5 times a power of ten."""
    if v <= 0:
        return 1
    e = 10 ** math.floor(math.log10(v))
    return next(m * e for m in (1, 2, 5, 10) if m * e >= v)


def render_analysis(a, t, fonts):
    out = []
    used = {"heading": "", "mono": ""}
    grid = t["border"]

    def put(x, y, s, font, size, fill, anchor="start", spacing=None):
        used[font] += s
        out.append(text(x, y, s, font, size, fill, anchor, spacing))

    put(PAD, 66, "Activity, read as data", "heading", 34, t["text"], spacing=-0.5)
    tag = f"DAILY SERIES · N = {a['n']} DAYS"
    tag_w = len(tag) * (14 * MONO_ADV + 1.2) + 28
    out.append(f'<rect x="{W - PAD - tag_w:.1f}" y="40" width="{tag_w:.1f}" height="30" rx="15" fill="{t["tag_bg"]}"/>')
    put(W - PAD - tag_w + 14, 60, tag, "mono", 14, t["tag_fg"], spacing=1.2)

    # --- Panel A: weekly totals with a trailing moving average --------------
    put(PAD, 122, "WEEKLY CONTRIBUTIONS · 4-WEEK MOVING AVERAGE", "mono", 15, t["kicker"], spacing=1.2)
    ax_l, ax_r, top, base = PAD + 44, W - PAD, 150, 330
    ymax = nice_ceil(max(w for _, w in a["weeks"]))
    for frac in (0, 0.5, 1):
        y = base - frac * (base - top)
        out.append(f'<line x1="{ax_l}" y1="{y:.1f}" x2="{ax_r}" y2="{y:.1f}" stroke="{grid}" stroke-width="1"/>')
        put(ax_l - 10, y + 5, f"{ymax * frac:g}", "mono", 13, t["muted"], anchor="end")
    n = len(a["weeks"])
    step = (ax_r - ax_l) / n
    bw = max(step - 2, 1)  # 2px surface gap between bars
    for i, (_, w) in enumerate(a["weeks"]):
        h = (base - top) * w / ymax
        if h > 0:
            x = ax_l + i * step + 1
            r = min(2, bw / 2, h)
            out.append(f'<path d="M{x:.1f} {base}v{-(h - r):.1f}q0 {-r:.1f} {r:.1f} {-r:.1f}h{bw - 2 * r:.1f}'
                       f'q{r:.1f} 0 {r:.1f} {r:.1f}v{h - r:.1f}z" fill="{t["bar"]}"/>')
    pts = " ".join(f"{ax_l + (i + 0.5) * step:.1f},{base - (base - top) * v / ymax:.1f}" for i, v in enumerate(a["trend"]))
    out.append(f'<polyline points="{pts}" fill="none" stroke="{t["accent"]}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>')
    lx, ly = ax_l + (n - 0.5) * step, base - (base - top) * a["trend"][-1] / ymax
    out.append(f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="5" fill="{t["accent"]}" stroke="{t["bg"]}" stroke-width="2"/>')
    # Month ticks on the first week of each month.
    last = None
    for i, (d, _) in enumerate(a["weeks"]):
        if d.month != last and i > 0:
            put(ax_l + (i + 0.5) * step, base + 24, d.strftime("%b"), "mono", 13, t["muted"], anchor="middle")
        last = d.month

    # --- Bottom row: three small panels ---------------------------------------
    gap = 40
    pw = (INNER - 2 * gap) / 3
    ky, top, base = 400, 428, 588
    xs = [PAD + i * (pw + gap) for i in range(3)]

    # Panel B: day-of-week means with bootstrap CIs.
    x0 = xs[0]
    put(x0, ky, "DAY OF WEEK · MEAN, 95% CI", "mono", 15, t["kicker"], spacing=1.2)
    ymax = nice_ceil(max(hi for _, _, hi in a["weekday"]))
    for frac in (0, 0.5, 1):
        y = base - frac * (base - top)
        out.append(f'<line x1="{x0 + 30}" y1="{y:.1f}" x2="{x0 + pw}" y2="{y:.1f}" stroke="{grid}" stroke-width="1"/>')
        put(x0 + 22, y + 5, f"{ymax * frac:g}", "mono", 13, t["muted"], anchor="end")
    cw = (pw - 30) / 7
    for k, (m, lo, hi) in enumerate(a["weekday"]):
        cx = x0 + 30 + (k + 0.5) * cw
        sy = lambda v: base - (base - top) * v / ymax
        out.append(f'<line x1="{cx:.1f}" y1="{sy(lo):.1f}" x2="{cx:.1f}" y2="{sy(hi):.1f}" stroke="{t["muted"]}" stroke-width="2" stroke-linecap="round"/>')
        for v in (lo, hi):
            out.append(f'<line x1="{cx - 6:.1f}" y1="{sy(v):.1f}" x2="{cx + 6:.1f}" y2="{sy(v):.1f}" stroke="{t["muted"]}" stroke-width="2" stroke-linecap="round"/>')
        out.append(f'<circle cx="{cx:.1f}" cy="{sy(m):.1f}" r="6" fill="{t["accent"]}" stroke="{t["bg"]}" stroke-width="2"/>')
        put(cx, base + 24, WEEKDAYS[k][:2], "mono", 13, t["muted"], anchor="middle")

    # Panel C: autocorrelation with the white-noise band.
    x0 = xs[1]
    put(x0, ky, "AUTOCORRELATION · LAGS 1-21", "mono", 15, t["kicker"], spacing=1.2)
    lim = max(0.5, math.ceil(max(abs(r) for r in a["acf"]) * 10) / 10)
    mid = (top + base) / 2
    sy = lambda v: mid - (base - top) / 2 * v / lim
    band = a["acf_band"]
    out.append(f'<rect x="{x0 + 30}" y="{sy(band):.1f}" width="{pw - 30:.1f}" height="{sy(-band) - sy(band):.1f}" fill="{t["tile"]}" stroke="{grid}" stroke-dasharray="4 4"/>')
    for v in (lim, -lim):
        out.append(f'<line x1="{x0 + 30}" y1="{sy(v):.1f}" x2="{x0 + pw}" y2="{sy(v):.1f}" stroke="{grid}" stroke-width="1"/>')
        put(x0 + 22, sy(v) + 5, f"{v:+.1f}", "mono", 13, t["muted"], anchor="end")
    out.append(f'<line x1="{x0 + 30}" y1="{mid:.1f}" x2="{x0 + pw}" y2="{mid:.1f}" stroke="{t["muted"]}" stroke-width="1"/>')
    put(x0 + 22, mid + 5, "0", "mono", 13, t["muted"], anchor="end")
    lw = (pw - 30) / MAX_LAG
    for k, r in enumerate(a["acf"], start=1):
        cx = x0 + 30 + (k - 0.5) * lw
        weekly = k % 7 == 0
        color = t["kicker"] if weekly else t["accent"]
        out.append(f'<line x1="{cx:.1f}" y1="{mid:.1f}" x2="{cx:.1f}" y2="{sy(r):.1f}" stroke="{color}" stroke-width="2"/>')
        out.append(f'<circle cx="{cx:.1f}" cy="{sy(r):.1f}" r="{4 if weekly else 3}" fill="{color}"/>')
        if weekly:
            put(cx, base + 24, str(k), "mono", 13, t["muted"], anchor="middle")
    put(x0 + 30, base + 24, "1", "mono", 13, t["muted"])

    # Panel D: distribution of daily counts on log2 bins.
    x0 = xs[2]
    put(x0, ky, "DAILY COUNTS · LOG2 BINS", "mono", 15, t["kicker"], spacing=1.2)
    ymax = nice_ceil(max(a["hist"]))
    for frac in (0, 0.5, 1):
        y = base - frac * (base - top)
        out.append(f'<line x1="{x0 + 34}" y1="{y:.1f}" x2="{x0 + pw}" y2="{y:.1f}" stroke="{grid}" stroke-width="1"/>')
        put(x0 + 26, y + 5, f"{ymax * frac:g}", "mono", 13, t["muted"], anchor="end")
    bw_ = (pw - 34) / len(BINS)
    for k, (h_, (_, _, label)) in enumerate(zip(a["hist"], BINS)):
        h = (base - top) * h_ / ymax
        x = x0 + 34 + k * bw_ + 1
        w = bw_ - 2
        fill = t["muted"] if k == 0 else t["accent"]
        if h > 0:
            r = min(4, w / 2, h)
            out.append(f'<path d="M{x:.1f} {base}v{-(h - r):.1f}q0 {-r:.1f} {r:.1f} {-r:.1f}h{w - 2 * r:.1f}'
                       f'q{r:.1f} 0 {r:.1f} {r:.1f}v{h - r:.1f}z" fill="{fill}"/>')
        put(x + w / 2, base + 24, label, "mono", 11, t["muted"], anchor="middle")

    # --- Takeaways: one line per panel, in plain text tokens -----------------
    y = 660
    lines = [
        f"{a['active_share'] * 100:.0f}% active days",
        f"median {a['median_active']:g} / active day",
        f"lag-1 ACF {a['acf'][0]:+.2f}",
        f"Var/mean {a['dispersion']:.1f}: overdispersed" if a["dispersion"] > 1.5 else f"Var/mean {a['dispersion']:.1f}",
    ]
    out.append(f'<line x1="{PAD}" y1="{y - 34}" x2="{W - PAD}" y2="{y - 34}" stroke="{grid}" stroke-width="1"/>')
    put(PAD, y, "  ·  ".join(lines), "mono", 16, t["text"])

    height = y + 40
    wd = a["weekday"]
    title = ("Contribution series analysis: weekly totals with a 4-week moving average; "
             "day-of-week means " + ", ".join(f"{WEEKDAYS[k]} {m:.1f}" for k, (m, _, _) in enumerate(wd)) +
             f"; lag-1 autocorrelation {a['acf'][0]:.2f}; " + "; ".join(lines[:2]) +
             f"; variance-to-mean ratio {a['dispersion']:.1f}.")
    style = "".join(fonts(name, chars) for name, chars in used.items())
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {height:.0f}" width="{W}" height="{height:.0f}" role="img">'
            f"<title>{escape(title)}</title><style>{style}</style>"
            f'<rect x="1" y="1" width="{W - 2}" height="{height - 2:.0f}" rx="24" fill="{t["bg"]}" stroke="{t["border"]}" stroke-width="2"/>'
            + "".join(out) + "</svg>")


def main():
    token = os.environ.get("GITHUB_TOKEN") or os.environ["GH_TOKEN"]
    data = collect(graphql(token))
    cards = {"stats": (render, data), "analysis": (render_analysis, analyse(data["days"]))}
    families = {"heading": ("Archivo", 800), "mono": ("IBM Plex Mono", 400)}
    # All cards and themes share one subset per font, so the files differ only in colours.
    chars = {"heading": "", "mono": ""}
    for fn, d in cards.values():
        for theme in THEMES:
            fn(d, THEMES[theme], lambda n, c: chars.__setitem__(n, chars[n] + c) or "")
    faces = {n: font_face(n, *families[n], chars[n]) for n in families}
    for name, (fn, d) in cards.items():
        for theme in THEMES:
            (OUT / f"{name}-{theme}.svg").write_text(fn(d, THEMES[theme], lambda n, c: faces[n]), encoding="utf-8")
    print(f"wrote stats and analysis cards ({data['kpis'][0][0]} contributions)")

if __name__ == "__main__":
    main()
