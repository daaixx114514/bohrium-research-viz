"""Evidence-first snapshot to figure; no case answers embedded."""

import argparse
import csv
import hashlib
import itertools
import json
import math
import os
import platform
import sqlite3
import statistics as st
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

from extras import (
    ERROR_NAMES,
    caption_zh,
    category_ticks,
    chinese,
    error_size,
    font_for,
    save_figure,
)
from extras import ordered as levels
from sourcecheck import finite as parse_number

VERSION = "1.6.3"


def dump(path, data):
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(131072), b""):
            h.update(block)
    return h.hexdigest()


def measure(value, idx, field, issues):
    if value is None:
        return None
    try:
        return parse_number(value)
    except ValueError as error:
        issues.append({"row": idx, "column": field, "reason": str(error)})
        return None


def box_summary(values):
    # Linear quantiles (type 7). Use exact decimal ratios to keep a point ON
    # a Tukey fence from becoming a flier due to binary subtraction error.
    ordered = sorted(Fraction(str(x)) for x in values)

    def quartile(k):
        i, rem = divmod((len(ordered) - 1) * k, 4)
        if not rem:
            return ordered[i]
        return ordered[i] + (ordered[i + 1] - ordered[i]) * rem / 4

    q1, med, q3 = map(quartile, (1, 2, 3))
    distance = (q3 - q1) * 3 / 2
    inside = [v for v in ordered if q1 - distance <= v <= q3 + distance]
    return {
        "q1": float(q1),
        "med": float(med),
        "q3": float(q3),
        "whislo": float(min(q1, inside[0])),
        "whishi": float(max(q3, inside[-1])),
        "fliers": [float(v) for v in ordered if v < inside[0] or v > inside[-1]],
    }


def summary(values):
    if not values:
        return {
            "n": 0,
            "mean": None,
            "sd_sample": None,
            "median": None,
            "minimum": None,
            "maximum": None,
        }
    return {
        "n": len(values),
        "mean": st.fmean(values),
        "sd_sample": st.stdev(values) if len(values) > 1 else None,
        "median": st.median(values),
        "minimum": min(values),
        "maximum": max(values),
    }


def check_layout(fig, ax, categories):
    """Check drawable text at final width; rotate only when labels need room."""

    def boxes(labels):
        renderer = fig.canvas.get_renderer()
        return [
            label.get_window_extent(renderer)
            for label in labels
            if label.get_visible() and label.get_text()
        ]

    def overlaps(ticks):
        return any(a.overlaps(b) for a, b in itertools.pairwise(ticks))

    def visible_ticks(axis):
        lo, hi = axis.get_view_interval()
        return [t.label1 for t in axis.get_major_ticks() if lo <= t.get_loc() <= hi]

    fig.canvas.draw()
    if categories and overlaps(boxes(visible_ticks(ax.xaxis))):
        for label in ax.get_xticklabels():
            label.set_rotation(90)
            label.set_horizontalalignment("center")
            label.set_fontsize(8)
        fig.canvas.draw()
    xt = boxes(visible_ticks(ax.xaxis))
    yt = boxes(visible_ticks(ax.yaxis))
    all_boxes = (
        xt
        + yt
        + boxes(
            [
                ax.title,
                ax.xaxis.label,
                ax.yaxis.label,
                ax.xaxis.get_offset_text(),
                ax.yaxis.get_offset_text(),
            ]
        )
    )
    outside = any(
        b.x0 < -0.5 or b.y0 < -0.5 or b.x1 > fig.bbox.width + 0.5 or b.y1 > fig.bbox.height + 0.5
        for b in all_boxes
    )
    if outside or overlaps(xt) or overlaps(yt) or ax.bbox.height < fig.dpi * 0.5:
        raise ValueError(
            "Clipped or crowded plot text: shorten labels/title, facet categories or increase width_mm"
        )


def log_axis(ax, key):
    """Plain numeric labels also make an independent SVG readback possible."""
    from matplotlib.ticker import FixedFormatter, FixedLocator, NullLocator

    axis = getattr(ax, key + "axis")
    getattr(ax, "set_" + key + "scale")("log", base=10)
    lo, hi = axis.get_view_interval()
    a, b = math.log10(lo), math.log10(hi)
    step = max(1, math.ceil((b - a) / 5))
    ticks = [
        float(f"{base}e{i}")
        for i in range(math.floor(a), math.ceil(b) + 1, step)
        for base in ([1, 2, 5] if b - a < 1.8 else [1])
    ]
    ticks = [v for v in ticks if lo <= v <= hi]
    if len(ticks) < 2:
        ticks = [10 ** (a + (b - a) * i / 4) for i in (1, 2, 3)]
    labels = [format(t, ".8g") for t in ticks]
    if len(set(labels)) != len(labels):
        raise ValueError("Log ticks too close to label reliably; use a linear scale")
    axis.set_major_locator(FixedLocator(ticks))
    axis.set_major_formatter(FixedFormatter(labels))
    axis.set_minor_locator(NullLocator())


def draw_trend(ax, chart, series, missing, name, color, style, marker, record):
    buckets = defaultdict(list)
    for row, x, y in series:
        buckets[x].append((row, y))
    aggregate = chart.get("aggregate")
    if aggregate != "mean" and any(len(v) > 1 for v in buckets.values()):
        raise ValueError(
            "Repeated x in series: declare aggregate=mean only if appropriate, or split subjects"
        )
    grid = chart.get("x_grid")
    if grid is not None:
        if not isinstance(grid, list) or not grid:
            raise ValueError("x_grid needs all scheduled x values")
        schedule = {parse_number(v) for v in grid}
        if len(schedule) != len(grid) or not (set(buckets) | missing) <= schedule:
            raise ValueError("x_grid must contain each observed time and have no duplicates")
    else:
        schedule = set(buckets) | missing
    gaps = sorted(schedule - set(buckets))
    record.update(missing_x=gaps, points=[])
    mode = chart.get("error", "none")
    segments = []
    part = []
    for x in sorted(schedule):
        if x not in buckets:
            part = []
            continue
        rows, vals = zip(*buckets[x])
        mean = st.fmean(vals)
        sd = st.stdev(vals) if len(vals) > 1 else None
        half = error_size(mode, sd, len(vals))
        pt = {"x": x, "y": mean, "n": len(vals), "rows": list(rows), "sd": sd, "half_width": half}
        if not part:
            segments.append(part)
        part.append((x, mean))
        pt["segment"] = len(segments)
        record["points"].append(pt)
        if half is not None:
            if chart.get("yscale") == "log" and mean - half <= 0:
                raise ValueError("An interval crosses zero; use a linear y-axis, do not clip")
            eb = ax.errorbar(x, mean, yerr=half, fmt="none", ecolor=color, elinewidth=0.9, capsize=2)
            eb.lines[2][0].set_gid(f"{name}-interval-{len(record['points'])}")
    for k, points in enumerate(segments):
        (line,) = ax.plot(
            *zip(*points),
            color=color,
            ls=style,
            marker=marker,
            markersize=4,
            lw=1.35,
            gid=name if k == 0 else f"{name}-part-{k}",
        )
        if k == 0:
            handle = line
    return handle


def analyze(spec_path, out):
    os.environ.setdefault("MPLCONFIGDIR", str(out / ".mpl"))
    os.environ.setdefault("XDG_CACHE_HOME", str(out / ".cache"))
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.ticker import MaxNLocator
    from sourcecheck import load

    def unique(pairs):
        if len(pairs) != len(dict(pairs)):
            raise ValueError("Duplicate JSON key in specification")
        return dict(pairs)

    cfg = json.loads(spec_path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    if (
        not isinstance(cfg, dict)
        or not isinstance(cfg.get("chart"), dict)
        or not isinstance(cfg.get("header", True), bool)
    ):
        raise TypeError(
            "Expected a specification object with a chart object and optional boolean header"
        )
    src = (spec_path.parent / cfg["source"]).resolve(strict=True)
    before = digest(src)
    source_meta = load(
        src,
        table=cfg.get("table"),
        columns=cfg.get("columns"),
        delimiter=cfg.get("delimiter", ","),
        no_header=not cfg.get("header", True),
    )
    headers, records = source_meta["columns"], source_meta.pop("rows")
    if before != digest(src):
        raise ValueError("Source changed during read")
    chart = cfg["chart"]
    kind, x, y, g = chart["type"], chart["x"], chart.get("y"), chart.get("group")
    if kind not in {"scatter", "line", "bar", "interval", "boxplot", "histogram"}:
        raise ValueError(f"Unknown chart type: {kind}")
    if kind == "histogram" and y is not None:
        raise ValueError("Histogram expects x only; frequency is not an input y column")
    if kind != "histogram" and not y:
        raise ValueError(f"{kind} requires y")
    if not isinstance(x, str) or not x or (g is not None and (not isinstance(g, str) or not g)):
        raise ValueError("x and any supplied group must name a column")
    for c in filter(None, (x, y, g)):
        if c not in headers:
            raise ValueError(f"Absent column: {c}; available={headers}")
    xl, yl = chart.get("x_label", x), chart.get("y_label", y or "Count")
    title = chart.get("title") or (f"{yl} by {xl}" if kind != "histogram" else f"Distribution of {xl}")
    if not all(isinstance(v, str) and v.strip() for v in (xl, yl, title)):
        raise ValueError("Axis labels and title must be nonempty strings")
    style = chart.get("error", "sd")
    fit = chart.get("fit")
    dpi = chart.get("dpi", 300)
    if fit is not None and (kind != "scatter" or fit != "ols"):
        raise ValueError('Only scatter supports fit, use "ols"')
    if kind == "line" and chart.get("aggregate", "raw") not in ("raw", "mean"):
        raise ValueError("aggregate must be mean or raw")
    if "error" in chart and (
        style not in ERROR_NAMES
        or not (kind in {"bar", "interval"} or (kind == "line" and chart.get("aggregate") == "mean"))
    ):
        raise ValueError("Use error only with a mean line, interval or bar: sd, sem, ci95 or none")
    scales = {k: chart.get(k + "scale", "linear") for k in ("x", "y")}
    if not set(scales.values()) <= {"linear", "log"}:
        raise ValueError("Use linear or log scales")
    if fit and "log" in scales.values():
        raise ValueError("OLS on log axes needs an explicit model and transformation")
    allowed = {
        "type",
        "x",
        "y",
        "group",
        "title",
        "x_label",
        "y_label",
        "dpi",
        "width_mm",
        "error",
        "fit",
        "language",
        "group_label",
        "group_order",
    }
    if kind in {"bar", "interval", "boxplot"}:
        allowed.update(["category_order", "category_labels"])
    if kind == "histogram":
        allowed.add("bins")
    if kind in ("line", "scatter"):
        allowed.update(["xscale", "yscale"])
    if kind == "line":
        allowed.update(["aggregate", "x_grid"])
    missing = defaultdict(set)
    if set(chart) - allowed:
        raise ValueError(f"Unsupported chart keys for {kind}: {sorted(set(chart) - allowed)}")
    grouped = defaultdict(list)
    excluded, counts = [], Counter()
    numeric_issues = []
    prev = Counter()
    labels_seen = {}

    def category(field, raw):
        if raw is None:
            return ""
        name = str(raw).strip()
        if labels_seen.setdefault((field, name), (type(raw), raw)) != (type(raw), raw):
            raise ValueError(
                f"Distinct labels collapse to {name!r} in {field}; normalize explicitly first"
            )
        return name

    for idx, row in enumerate(records, 1):
        prev[tuple(row.get(c) for c in headers)] += 1
        rawx, rawy, rawg = row[x], row.get(y), row.get(g)
        group = category(g, rawg)
        xv = (
            measure(rawx, idx, x, numeric_issues)
            if kind in {"scatter", "line", "histogram"}
            else category(x, rawx)
        )
        yv = measure(rawy, idx, y, numeric_issues) if y and kind != "histogram" else None
        issues = []
        if xv is None or xv == "":
            issues.append(f"{x}: missing/invalid")
        if y and kind != "histogram" and yv is None:
            issues.append(f"{y}: missing/invalid")
        if g and not group:
            issues.append(f"{g}: missing")
        if kind == "line" and xv is not None and yv is None and (group or not g):
            missing[group if g else "All"].add(xv)
        if not issues and any(scales[k] == "log" and v <= 0 for k, v in (("x", xv), ("y", yv))):
            raise ValueError(f"Log scale requires positive observations; inspect source row {idx}")
        if issues:
            excluded.append((idx, rawx, rawy, rawg, "; ".join(issues)))
            counts.update(issues)
        else:
            grouped[group if g else "All"].append((idx, xv, yv))
    if not grouped:
        raise ValueError("No valid plot rows; check numeric fields and missing values")
    if len(grouped) > 12:
        raise ValueError("More than 12 series: facet or choose a narrower comparison")
    if kind == "histogram" and len(grouped) > 4:
        raise ValueError("More than four overlaid histograms: facet to keep line patterns distinct")
    categories, ordering = (
        levels([b for series in grouped.values() for _, b, _ in series], chart.get("category_order"))
        if kind in {"bar", "interval", "boxplot"}
        else ([], None)
    )
    tick_labels = category_ticks(categories, ordering, chart)
    if len(categories) > 24:
        raise ValueError("More than 24 categories: facet or choose a more legible encoding")

    if "group_order" in chart and not g:
        raise ValueError("group_order requires group")
    series_order, series_rule = levels(grouped, chart.get("group_order"))
    group_title = chart.get("group_label", g)
    if "group_label" in chart and (not g or not isinstance(group_title, str) or not group_title.strip()):
        raise ValueError("group_label requires a group and nonempty label")
    labels = (xl, yl, title, group_title or "", *grouped, *tick_labels)
    font = font_for(labels)
    plt.rcParams.update(
        {
            "font.family": font,
            "font.size": 9,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "svg.hashsalt": "evidence-plot-v1",
            "svg.fonttype": "none",
            "axes.axisbelow": True,
            "text.parse_math": False,
            "path.simplify": False,
            "axes.titlesize": 10,
        }
    )
    colors = [
        "#0072B2",
        "#D55E00",
        "#009E73",
        "#CC79A7",
        "#E69F00",
        "#000000",
        "#56B4E9",
        "#8B5A2B",
        "#6A5ACD",
        "#006D77",
        "#A66300",
        "#555555",
    ]
    marks = ["o", "s", "^", "D", "v", "P", "X", "<", ">", "h", "*", "p"]
    styles = ["-", "--", ":", "-."]
    hatches = ["", "///", "\\\\", "xx", "..", "++", "oo", "**", "||", "--", "OO", "//.."]
    width = float(chart.get("width_mm", 90))
    if not math.isfinite(width) or not 55 <= width <= 330:
        raise ValueError("width_mm must be between 55 and 330")
    fig, ax = plt.subplots(figsize=(width / 25.4, width / 25.4 * 0.78), layout="constrained")
    metrics = {
        "case_id": cfg.get("case_id"),
        "chart_type": kind,
        "scales": scales,
        "mapping": {"x": x, "y": y, "group": g},
        "source_rows": len(records),
        "included_rows": sum(map(len, grouped.values())),
        "excluded_rows": len(excluded),
        "zero_y": sum(v == 0 for pts in grouped.values() for _, _, v in pts) if y else None,
        "exclusion_reasons": dict(counts),
        "numeric_issues": numeric_issues,
        "duplicate_rows_retained": sum(k - 1 for k in prev.values()),
        "groups": {},
        "group_order": series_order,
        "group_sort": series_rule,
    }
    if categories:
        metrics["category_order"] = categories
        metrics["category_sort"] = ordering
        metrics["tick_labels"] = tick_labels
    if kind in {"bar", "interval"}:
        metrics["error"] = style
    if kind == "line":
        metrics.update(
            aggregate=chart.get("aggregate", "raw"),
            error=chart.get("error", "none"),
            all_missing_series=sorted(set(missing) - set(grouped)),
        )
    plot_rows = []
    legend_handles, legend_labels = [], []
    all_x = [xx for series in grouped.values() for _, xx, _ in series]
    edges = None
    if kind == "histogram":
        k = chart.get("bins", min(30, max(5, round(len(all_x) ** (1 / 3) * 2))))
        if not isinstance(k, int) or not 2 <= k <= 150:
            raise ValueError("bins must be an integer from 2 to 150")
        lo, hi = min(all_x), max(all_x)
        if lo == hi:
            lo, hi = lo - 0.5, hi + 0.5
        edges = [lo + (hi - lo) * (i / k) for i in range(k)] + [hi]
        if any(not math.isfinite(v) for v in edges) or any(a >= b for a, b in itertools.pairwise(edges)):
            raise ValueError("Histogram bin edges collapse at this precision; rescale or reduce bins")
        metrics["bin_edges"] = edges

    if kind == "scatter" and g:
        xx = [x for records1 in grouped.values() for _, x, _ in records1]
        yy = [y for records1 in grouped.values() for _, _, y in records1]
        r = st.correlation(xx, yy) if len(set(xx)) > 1 and len(set(yy)) > 1 else None
        metrics["pooled"] = {"n": len(xx), "pearson_r": r}
    for j, group in enumerate(series_order):
        series = grouped[group]
        gid = f"svgmark-{j}"
        color = colors[j]
        xs = [r[1] for r in series]
        ys = [r[2] for r in series]
        plotspec = metrics["groups"][group] = {"n": len(series)}
        if kind in ("line", "scatter"):
            plotspec.update(color=color.lower(), marker=marks[j])
        if kind in {"scatter", "line", "histogram"}:
            plotspec["x"] = summary(xs)
        if y and kind != "histogram":
            plotspec["y"] = summary(ys)
        legend = f"{group} (n={len(series)})" if g else None
        handle = None
        if kind in {"scatter", "line"}:
            if len(xs) > 1 and min(xs) != max(xs) and min(ys) != max(ys):
                # Normalise before multiplication to avoid overflow of sums of squares.
                def unit(seq):
                    mean = st.fmean(seq)
                    centered = [v - mean for v in seq]
                    norm = math.hypot(*centered)
                    return [v / norm for v in centered]

                r = math.fsum(a * b for a, b in zip(unit(xs), unit(ys)))
                plotspec["pearson_r"] = max(-1.0, min(1.0, r))
            else:
                plotspec["pearson_r"] = None
            if kind == "line":
                handle = draw_trend(
                    ax, chart, series, missing[group], gid, color, styles[j % 4], marks[j], plotspec
                )
            else:
                sx, sy = zip(*sorted(zip(xs, ys)))
                handle = ax.scatter(
                    sx,
                    sy,
                    s=13 if len(sx) < 500 else 9,
                    alpha=0.64 if len(sx) < 500 else 0.42,
                    color=color,
                    marker=marks[j],
                    gid=gid,
                    linewidths=0.2,
                )
                plotspec["overlapping_records"] = len(sx) - len(set(zip(sx, sy)))
                if fit:
                    if len(sx) < 2 or sx[0] == sx[-1]:
                        plotspec["ols"] = {
                            "status": "undefined",
                            "reason": "fewer than two distinct x values",
                        }
                    else:
                        model = st.linear_regression(sx, sy)
                        fitted = [model.slope * t + model.intercept for t in (sx[0], sx[-1])]
                        ax.plot(
                            [sx[0], sx[-1]],
                            fitted,
                            ls=styles[j % 4],
                            lw=1.15,
                            color=color,
                            gid=gid + "-ols",
                        )
                        r = plotspec["pearson_r"]
                        plotspec["ols"] = {
                            "status": "ok",
                            "slope": model.slope,
                            "intercept": model.intercept,
                            "r_squared": None if r is None else r * r,
                            "x_range": [sx[0], sx[-1]],
                        }
        elif kind == "histogram":
            vals, _, patches = ax.hist(
                xs, bins=edges, histtype="step", color=color, linestyle=styles[j], linewidth=1.4
            )
            patches[0].set_gid(gid)
            handle = Line2D([], [], color=color, linestyle=styles[j], linewidth=1.4)
            plotspec["bin_counts"] = [int(v) for v in vals]
            if sum(plotspec["bin_counts"]) != len(series):
                raise RuntimeError("Histogram row count mismatch")
        else:
            w = 0.8 / len(grouped)
            data = defaultdict(list)
            for _, a, b in series:
                data[a].append(b)
            plotspec["by_category"] = {}
            for i, cat in enumerate(categories):
                vals = data[cat]
                if not vals:
                    continue
                artist_id = f"{gid}-{i}"
                pos = i + (j - (len(grouped) - 1) / 2) * w
                s = summary(vals)
                if kind == "boxplot":
                    s["box"] = box_summary(vals)
                plotspec["by_category"][cat] = s
                if kind == "interval":
                    # Separate raw records from the summary, preserve every y exactly.
                    ys1 = sorted(vals)
                    # Ties form centered rows instead of collapsing onto one point.
                    xx = []
                    for _, tied in itertools.groupby(ys1):
                        count = len(list(tied))
                        spacing = min(0.055, 0.54 / max(1, count - 1))
                        xx.extend(
                            pos + w * (-0.16 + spacing * (k - (count - 1) / 2)) for k in range(count)
                        )
                    handle = ax.scatter(
                        xx,
                        ys1,
                        s=5.5 if len(ys1) >= 25 else 10,
                        color=color,
                        marker=marks[j],
                        alpha=0.52,
                        linewidths=0.25,
                        gid=artist_id + "-raw",
                        zorder=2,
                    )
                    center = pos + 0.277 * w
                    half = s["error_half_width"] = error_size(style, s["sd_sample"], s["n"])
                    lower, upper = (None, None) if half is None else (s["mean"] - half, s["mean"] + half)
                    s.update(low=lower, high=upper)
                    if half is not None:
                        eb = ax.errorbar(
                            center,
                            s["mean"],
                            yerr=half,
                            fmt="none",
                            ecolor="#142636",
                            elinewidth=1.05,
                            capsize=3,
                            capthick=1.05,
                            zorder=3,
                        )
                        eb.lines[2][0].set_gid(artist_id + "-error")
                    ax.scatter(
                        [center],
                        [s["mean"]],
                        s=17,
                        color="#152c3c",
                        marker="D",
                        edgecolors="white",
                        linewidths=0.35,
                        gid=artist_id + "-mean",
                        zorder=4,
                    )
                elif kind == "bar":
                    handle = ax.bar(
                        pos,
                        s["mean"],
                        width=w * 0.87,
                        color=color,
                        edgecolor="black",
                        linewidth=0.4,
                        hatch=hatches[j],
                    )[0]
                    handle.set_gid(artist_id)
                    half = s["error_half_width"] = error_size(style, s["sd_sample"], s["n"])
                    s.update(
                        low=None if half is None else s["mean"] - half,
                        high=None if half is None else s["mean"] + half,
                    )
                    if half is not None:
                        eb = ax.errorbar(
                            pos,
                            s["mean"],
                            yerr=half,
                            fmt="none",
                            ecolor="black",
                            elinewidth=0.65,
                            capsize=2,
                        )
                        eb.lines[2][0].set_gid(artist_id + "-error")
                else:
                    v = ax.bxp(
                        [s["box"]],
                        positions=[pos],
                        widths=w * 0.82,
                        patch_artist=True,
                        manage_ticks=False,
                        boxprops={"facecolor": "white", "edgecolor": color, "hatch": hatches[j]},
                        medianprops={"color": "black"},
                        flierprops={"markersize": 3},
                    )
                    handle = v["boxes"][0]
                    handle.set_gid(artist_id)
                    v["medians"][0].set_gid(artist_id + "-median")
                    v["fliers"][0].set_gid(artist_id + "-fliers")
                    for index, whisker in enumerate(v["whiskers"]):
                        whisker.set_gid(f"{artist_id}-whisker-{index}")
            ax.set_xticks(range(len(categories)), tick_labels, rotation=0, ha="center")
        plot_rows.extend((idx, group, a, b) for idx, a, b in series)
        if g:
            legend_handles.append(handle)
            legend_labels.append(legend)

    for key, scale in scales.items():
        if scale == "log":
            log_axis(ax, key)
    ax.set(xlabel=xl, ylabel=yl, title=title)
    if categories:
        ax.set_xlim(-0.5, len(categories) - 0.5)
    ax.grid(axis="y", alpha=0.22)
    if kind == "histogram":
        ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    if kind == "bar":
        ax.axhline(0, color="#444", lw=0.5)
    if g:
        # Measure a dedicated legend band rather than covering observations.
        # Placeholder labels also keep '_' prefixed series on older Matplotlib.
        for ncol in range(min(len(grouped), 4), 0, -1):
            leg = fig.legend(
                legend_handles,
                ["series"] * len(grouped),
                title=group_title,
                loc="lower center",
                frameon=False,
                fontsize=8,
                title_fontsize=8,
                ncol=ncol,
                columnspacing=1,
            )
            for artist, label in zip(leg.get_texts(), legend_labels):
                artist.set_text(label)
            size = leg.get_window_extent(fig.canvas.get_renderer())
            if size.width < fig.bbox.width * 0.96:
                break
            leg.remove()
        else:
            raise ValueError("Legend exceeds figure width; use shorter labels or increase width_mm")
        pad = size.height / fig.dpi + 0.18
        fig.set_figheight(fig.get_figheight() + pad)
        fraction = pad / fig.get_figheight()
        fig.get_layout_engine().set(rect=(0, fraction, 1, 1 - fraction))
    check_layout(fig, ax, categories)
    metrics["xlim"] = list(ax.get_xlim())
    metrics["ylim"] = list(ax.get_ylim())
    methods = {
        "scatter": "Each marker is one input record; points may overlap. Pearson r is descriptive.",
        "line": "Points are sorted by numerical x per series; no interpolation used in calculations.",
        "boxplot": "Type-7 linear quartiles; whiskers extend to extreme observations inside inclusive 1.5×IQR fences (or the box edge). Fliers are displayed, not removed. Fences use exact ratios of round-trip decimals.",
        "histogram": "Shared equal-width bins; bins are left-closed/right-open except the final bin, which includes its upper edge.",
    }
    if kind in ("interval", "bar"):
        methods[kind] = (
            "Bar height = arithmetic mean. Zero baseline included. "
            if kind == "bar"
            else "Points show original values with horizontal offsets only. Diamonds on the right mark arithmetic means. "
        ) + (
            ("Error bars = " + ERROR_NAMES[style] + "; omitted at n=1.")
            if style != "none"
            else "No error bars."
        )
    if kind == "scatter":
        overlap = sum(gp["overlapping_records"] for gp in metrics["groups"].values())
        methods[kind] += f" Within series, {overlap} records share a preceding coordinate."
        if "pooled" in metrics and metrics["pooled"]["pearson_r"] is not None:
            methods[kind] += (
                f" Pooled Pearson r = {metrics['pooled']['pearson_r']:.4g}. Compare within-group trends separately."
            )
        if fit:
            methods[kind] += " Lines show separate descriptive OLS fits within the observed x ranges."
            skipped = [k for k, v in metrics["groups"].items() if v["ols"]["status"] != "ok"]
            if skipped:
                methods[kind] += " No fit for insufficient distinct x: " + ", ".join(skipped) + "."
    if kind == "line":
        methods[kind] = (
            "Arithmetic means by series and x. "
            if metrics["aggregate"] == "mean"
            else "Raw observations. "
        )
        methods[kind] += (
            "Intervals: " + ERROR_NAMES[metrics["error"]] + ", omitted at n=1. "
            if metrics["error"] != "none"
            else "No error bars. "
        )
        methods[kind] += (
            "Lines break at scheduled or recorded x with no valid y. Counts refer to valid observations."
        )
        for label, info in metrics["groups"].items():
            if info["missing_x"]:
                methods[kind] += f" Series {label}: no valid y at x = {info['missing_x']}."
            if metrics["aggregate"] == "mean":
                methods[kind] += (
                    f" Series {label} (x, n): "
                    + ", ".join(f"({p['x']:g}, {p['n']})" for p in info["points"])
                    + "."
                )
        if metrics["all_missing_series"]:
            methods[kind] += " No valid response: " + ", ".join(metrics["all_missing_series"]) + "."
    for key, scale in scales.items():
        if scale == "log":
            methods[kind] += f" Log10 {key}-axis, original values and units."
    if chart.get("category_labels"):
        methods[kind] += (
            " Category key: "
            + ", ".join(f"{b} = {a}" for a, b in zip(categories, tick_labels) if a != b)
            + "."
        )
    metrics["method"] = methods[kind]
    if len(plot_rows) + len(excluded) != len(records):
        raise RuntimeError("Row accounting mismatch")
    stage = out
    for name, data, fields in [
        ("plot-data.csv", sorted(plot_rows), ["source_row_ordinal", "series", x, y or "unused"]),
        ("excluded.csv", excluded, ["source_row_ordinal", "raw_x", "raw_y", "raw_group", "reason"]),
    ]:
        with (stage / name).open("w", encoding="utf-8", newline="") as f:
            ww = csv.writer(f)
            ww.writerow(fields)
            ww.writerows(data)
    dump(stage / "metrics.json", metrics)
    save_figure(fig, stage, dpi)
    plt.close(fig)
    series_text = ", ".join(f"{label} (n={v['n']})" for label, v in metrics["groups"].items())
    group_note = (
        f"Grouped by {group_title}: {series_text}. " if g else f"Effective sample: n={len(plot_rows)}. "
    )
    if categories:
        per_cat = "; ".join(
            f"{group}: " + ", ".join(f"{cat} n={v['n']}" for cat, v in stats["by_category"].items())
            for group, stats in metrics["groups"].items()
        )
        group_note += f"By category ({x}): {per_cat}. Absent combinations are not zero. "
    order_note = f" Category order: {ordering}." if categories else ""
    source_note = f"Source: {src.name}" + (
        (", worksheet " if source_meta["format"] == "excel" else ", SQLite table ")
        + source_meta["table"]
        + "."
        if source_meta.get("table")
        else "."
    )
    caption = f"**Figure.** {yl} by {xl} ({kind}). {methods[kind]} {group_note} {source_note}"
    if chinese(chart):
        source_label = src.name + (" / " + source_meta["table"] if source_meta.get("table") else "")
        caption = caption_zh(chart, metrics, xl, yl, group_title, source_label) + "\n\n" + methods[kind]
    (stage / "report.md").write_text(
        f"# {title}\n\n{caption}\n\n"
        f"Rows: {len(records)} read, {len(plot_rows)} plotted, {len(excluded)} excluded; duplicate records retained. "
        "See metrics.json for sample sizes and numeric conversion issues, plot-data.csv for plotted values, and excluded.csv for exclusions. "
        f"Numeric measurements use finite binary64. Outer label whitespace is trimmed.{order_note} "
        "Row ordinals are in reader order, not original primary keys unless source metadata says so. "
        "Associations are descriptive, not necessarily causal or significant.\n",
        encoding="utf-8",
    )
    dump(stage / "plot-spec.json", cfg)
    files = [
        "plot-data.csv",
        "excluded.csv",
        "metrics.json",
        "figure.svg",
        "figure.png",
        "report.md",
        "plot-spec.json",
    ]
    files += ["figure.pdf", "proof.png"]
    dump(
        stage / "manifest.json",
        {
            "version": VERSION,
            "python": platform.python_version(),
            "matplotlib": matplotlib.__version__,
            "font": font,
            "dpi": dpi,
            "width_mm": width,
            "source": src.name,
            "source_sha256": before,
            "source_metadata": source_meta,
            "spec_sha256": digest(spec_path),
            "code_sha256": {
                n: digest(Path(__file__).with_name(n))
                for n in ["analyze.py", "sourcecheck.py", "verify.py", "extras.py"]
            },
            "artifacts": {n: digest(stage / n) for n in files},
        },
    )


def main():
    import tempfile

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("spec", type=Path)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    try:
        if any(a.out.iterdir()):
            raise ValueError("Output directory must be empty; use a fresh directory for each run")
        with tempfile.TemporaryDirectory(dir=a.out) as tmp:
            stage = Path(tmp)
            analyze(a.spec.resolve(), stage)
            for f in stage.iterdir():
                if f.is_file():
                    f.replace(a.out / f.name)
    except (
        ValueError,
        OSError,
        LookupError,
        ArithmeticError,
        ImportError,
        RuntimeError,
        csv.Error,
        sqlite3.Error,
        TypeError,
    ) as e:
        print(f"Analysis failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
