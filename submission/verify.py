"""Verify source -> rows -> statistics -> actual Matplotlib SVG coordinates."""

import argparse
import csv
import itertools
import json
import math
import re
import sqlite3
import statistics as stats
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

from extras import ERROR_NAMES, PROOFS, error_size, inspect_pdf, tick_names
from extras import ordered as levels
from sourcecheck import digest, finite, load

ARTIFACTS = {
    "figure.svg",
    "figure.png",
    "plot-data.csv",
    "excluded.csv",
    "report.md",
    "metrics.json",
    "plot-spec.json",
}
ARTIFACTS.update(PROOFS)
SCRIPTS = {"analyze.py", "sourcecheck.py", "verify.py", "extras.py"}
PT_TOL = 0.01  # SVG viewBox in points, ~0.042 pixels at 300 dpi.
SVG = "{http://www.w3.org/2000/svg}"


def require(ok, why):
    if not ok:
        raise ValueError(why)


def read_json(path):
    def strict(pairs):
        d = dict(pairs)
        require(len(d) == len(pairs), f"Duplicate JSON key: {path.name}")
        return d

    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=strict)
    json.dumps(data, allow_nan=False)  # Also rejects 1e999 parsed as infinity.
    return data


def readnum(value):
    try:
        return finite(value)
    except (TypeError, ValueError, OverflowError):
        return None


def near(actual, wanted, label):
    if wanted is None:
        ok = actual is None
    else:
        ok = type(actual) in (int, float) and math.isclose(actual, wanted, rel_tol=1e-10, abs_tol=1e-12)
    require(ok, f"{label}: expected {wanted}, got {actual}")


def check_summary(d, seq, label):
    avg = stats.mean(seq)
    sd = stats.stdev(seq) if len(seq) > 1 else None
    require(d["n"] == len(seq), f"{label}: wrong n")
    for k, v in [
        ("mean", avg),
        ("median", stats.median(seq)),
        ("sd_sample", sd),
        ("minimum", min(seq)),
        ("maximum", max(seq)),
    ]:
        near(d[k], v, f"{label}/{k}")
    return avg, sd


def check_box(q, seq, label):
    # Inclusive quartiles with exact decimal fence comparisons, even at 1.5 IQR.
    v = sorted(Fraction(str(a)) for a in seq)
    lo, med, hi = stats.quantiles(v, n=4, method="inclusive") if len(v) > 1 else v * 3
    span = (hi - lo) * Fraction(3, 2)
    low = min(lo, min(a for a in v if a >= lo - span))
    high = max(hi, max(a for a in v if a <= hi + span))
    values = tuple(map(float, (lo, med, hi, low, high)))
    for key, val in zip(("q1", "med", "q3", "whislo", "whishi"), values):
        near(q[key], val, f"{label}/{key}")
    fliers = [float(a) for a in v if a < low or a > high]
    require(sorted(q["fliers"]) == fliers, f"{label}/fliers")
    return (*values, fliers)


def check_rows(raw, cfg, metrics, out):
    ch = cfg["chart"]
    x, y, g = ch["x"], ch.get("y"), ch.get("group")
    require(
        metrics["case_id"] == cfg.get("case_id")
        and metrics["chart_type"] == ch["type"]
        and metrics["mapping"] == {"x": x, "y": y, "group": g},
        "Case or field mapping mismatch",
    )
    plotted = [["source_row_ordinal", "series", x, y or "unused"]]
    omitted = [["source_row_ordinal", "raw_x", "raw_y", "raw_group", "reason"]]
    counts = Counter()
    numeric_issues = []
    series = defaultdict(list)
    numeric = ch["type"] not in {"bar", "boxplot"}

    def field(value):
        return str(value) if value is not None else ""

    for n, row in enumerate(raw["rows"], 1):
        xx = readnum(row[x]) if numeric else field(row[x]).strip()
        yy = readnum(row[y]) if y else None
        group = field(row[g]).strip() if g else "All"
        issues = []
        if xx is None or xx == "":
            issues.append(f"{x}: missing/invalid")
        if y and yy is None:
            issues.append(f"{y}: missing/invalid")
        if not group:
            issues.append(f"{g}: missing")
        for key in ([x] if numeric else []) + ([y] if y else []):
            if row[key] is not None:
                try:
                    finite(row[key])
                except ValueError as e:
                    numeric_issues.append({"row": n, "column": key, "reason": str(e)})
        if issues:
            omitted.append(
                [str(n), field(row[x]), field(row.get(y)), field(row.get(g)), "; ".join(issues)]
            )
            counts.update(issues)
        else:
            plotted.append([str(n), group, field(xx), field(yy)])
            series[group].append((xx, yy))
    require(series and set(metrics["groups"]) == set(series), "Group membership mismatch")
    for name, expected in [("plot-data.csv", plotted), ("excluded.csv", omitted)]:
        with (out / name).open(encoding="utf-8", newline="") as f:
            require(
                list(csv.reader(f, strict=True)) == expected,
                f"{name}: header, row values, order or reasons differ",
            )
    require(metrics["numeric_issues"] == numeric_issues, "Numeric diagnostic mismatch")
    nraw = len(raw["rows"])
    unique = {tuple(row[c] for c in raw["columns"]) for row in raw["rows"]}
    for key, target in [
        ("source_rows", nraw),
        ("included_rows", len(plotted) - 1),
        ("excluded_rows", len(omitted) - 1),
        ("exclusion_reasons", dict(counts)),
        ("duplicate_rows_retained", nraw - len(unique)),
    ]:
        require(metrics[key] == target, f"{key} mismatch")
    return series


def text_lines(element):
    return ["".join(a.itertext()) for a in element.iter(SVG + "text")]


def check_visible(nodes):
    for n in nodes:
        style = re.sub(r"\s+", "", n.get("style", "").lower())
        require(
            "transform" not in n.attrib
            and n.get("display") != "none"
            and n.get("visibility") != "hidden"
            and n.get("opacity") != "0"
            and not re.search(
                r"(?:^|;)(?:display:none|visibility:hidden|opacity:0(?:\.0*)?)(?:;|$)", style
            ),
            f"Hidden or transformed SVG geometry: {n.get('id')}",
        )


class Geometry:
    """Read only the simple linear, single-axis SVG subset emitted by analyze.py."""

    def __init__(self, path, metrics, chart, series, cats, width):
        root = ET.parse(path).getroot()
        require(root.tag == SVG + "svg", "Not an SVG document")
        x0, y0, w, h = map(float, root.attrib["viewBox"].split())
        require(x0 == y0 == 0 and h > 0 and abs(w - width * 72 / 25.4) < 0.01, "SVG canvas mismatch")
        self.size = (w, h)
        rects = root.findall(".//" + SVG + "clipPath/" + SVG + "rect")
        require(len(rects) == 1, "Expected one plot rectangle")
        self.left, self.top, self.w, self.h = (
            float(rects[0].attrib[k]) for k in ("x", "y", "width", "height")
        )
        require(
            0 <= self.left < self.left + self.w <= w + 0.01
            and 0 <= self.top < self.top + self.h <= h + 0.01,
            "Invalid SVG plot bounds",
        )
        self.x0, self.x1 = metrics["xlim"]
        self.y0, self.y1 = metrics["ylim"]
        require(self.x0 < self.x1 and self.y0 < self.y1, "Invalid axis limits")
        figure = root.find("./*[@id='figure_1']")
        require(figure is not None, "Missing figure")
        axes = figure.find("./*[@id='axes_1']")
        require(axes is not None, "Missing axes")
        check_visible((root, figure, axes))
        names = [n.get("id", "") for n in axes.iter() if n.get("id", "").startswith("svgmark-")]
        self.marks = {n.get("id"): n for n in axes if n.get("id", "").startswith("svgmark-")}
        require(len(names) == len(self.marks), "Duplicate SVG mark ids")
        self.vertices, self.elements, self.worst = 0, 0, 0.0
        self.ticks, self.offsets = 0, []
        xl = chart.get("x_label", chart["x"])
        yl = chart.get("y_label", chart.get("y") or "Count")
        title = chart.get("title") or (
            f"Distribution of {xl}" if chart["type"] == "histogram" else f"{yl} by {xl}"
        )
        for i, label in enumerate((xl, yl), 1):
            axis = axes.find(f"./*[@id='matplotlib.axis_{i}']")
            require(axis is not None, f"Missing axis {i}")
            labels = [s for n in axis if n.get("id", "").startswith("text_") for s in text_lines(n)]
            require(
                all(line in labels for line in label.splitlines()),
                f"Missing SVG axis {i} label: {label}",
            )
            if i == 1 and cats:
                ticks = [s for n in axis if n.get("id", "").startswith("xtick_") for s in text_lines(n)]
                require(
                    ticks == [s for c in metrics["tick_labels"] for s in c.splitlines()],
                    "SVG category order mismatch",
                )
            else:
                self.check_ticks(axis, i, labels, label)
        titles = [s for n in axes if n.get("id", "").startswith("text_") for s in text_lines(n)]
        require(all(line in titles for line in title.splitlines()), "SVG title mismatch")
        if chart.get("group"):
            legend = root.find(".//*[@id='legend_1']")
            labels = [f"{name} (n={len(series[name])})" for name in sorted(series)]
            require(
                legend is not None
                and text_lines(legend)
                == [
                    s
                    for t in [chart.get("group_label", chart["group"]), *labels]
                    for s in t.splitlines()
                ],
                "SVG legend labels/order mismatch",
            )

    def check_ticks(self, axis, i, labels, label):
        # Offset/scientific strings need a separate formatter. Use exact render replay there.
        offset = [s for s in labels if s not in label.splitlines()]
        if offset:
            self.offsets.append(offset)
            return
        prefix = "xtick_" if i == 1 else "ytick_"
        for tick in axis:
            if not tick.get("id", "").startswith(prefix):
                continue
            texts = text_lines(tick)
            require(len(texts) == 1, "Unexpected numeric tick label")
            val = finite(texts[0].replace("−", "-"))
            mark = tick.find(".//" + SVG + "use")
            require(mark is not None, "Missing tick mark")
            if i == 1:
                wanted = self.left + self.w * (val - self.x0) / (self.x1 - self.x0)
                actual = float(mark.get("x"))
            else:
                wanted = self.top + self.h * (self.y1 - val) / (self.y1 - self.y0)
                actual = float(mark.get("y"))
            require(abs(wanted - actual) <= PT_TOL, "SVG numeric tick mismatch")
            self.ticks += 1

    def match(self, name, points, uses=False, keep=False):
        """Reconstruct screen coordinates from source values, not plotted CSV or alleged pixel coordinates."""
        require(name in self.marks, f"Missing SVG mark {name}")
        mark = self.marks[name] if keep else self.marks.pop(name)
        check_visible(mark.iter())
        if uses:
            actual = [(float(n.attrib["x"]), float(n.attrib["y"])) for n in mark.iter(SVG + "use")]
        else:
            paths = mark.findall("./" + SVG + "path")
            require(len(paths) == 1, f"Missing or extra SVG paths: {name}")
            tokens = paths[0].attrib["d"].split()
            if tokens and tokens[-1] in ("z", "Z"):
                tokens.pop()
            require(
                len(tokens) % 3 == 0 and tokens[::3] == ["M"] + ["L"] * (len(tokens) // 3 - 1),
                f"Unexpected path: {name}",
            )
            actual = list(zip(map(float, tokens[1::3]), map(float, tokens[2::3])))
        require(len(actual) == len(points), f"SVG vertex count: {name} {len(actual)} != {len(points)}")
        for i, ((a, b), (x, y)) in enumerate(zip(actual, points)):
            px = self.left + self.w * ((x - self.x0) / (self.x1 - self.x0))
            py = self.top + self.h * ((self.y1 - y) / (self.y1 - self.y0))
            err = max(abs(a - px), abs(b - py))
            require(
                math.isfinite(a) and math.isfinite(b) and err <= PT_TOL,
                f"SVG coordinate mismatch: {name} vertex {i + 1}, expected ({px:.5f},{py:.5f}), got ({a},{b})",
            )
            require(
                self.left - PT_TOL <= a <= self.left + self.w + PT_TOL
                and self.top - PT_TOL <= b <= self.top + self.h + PT_TOL,
                f"Clipped mark: {name}",
            )
            self.worst = max(self.worst, err)
        self.vertices += len(actual)
        self.elements += not keep


def check_geometry(out, m, ch, series, width):
    kind = ch["type"]
    values = [x for pairs in series.values() for x, _ in pairs]
    cats = []
    if kind in {"bar", "boxplot"}:
        cats, rule = levels(values, ch.get("category_order"))
        require(
            m["category_order"] == cats
            and m["category_sort"] == rule
            and m["tick_labels"] == tick_names(cats, rule),
            "Incorrect category order or labels",
        )
        if rule == "numeric":
            require(
                all(float(a) <= float(b) for a, b in itertools.pairwise(cats)),
                "Non-monotone numeric categories",
            )
    if kind == "bar":
        mode = ch.get("error", "sd")
        require(m["error"] == mode, "Error definition mismatch")
        require(
            (ERROR_NAMES[mode] in m["method"]) if mode != "none" else "No error bars" in m["method"],
            "Incorrect caption error definition",
        )
    svg = Geometry(out / "figure.svg", m, ch, series, cats, width)
    if kind == "histogram":
        k = ch.get("bins", min(30, max(5, round(len(values) ** (1 / 3) * 2))))
        lo, hi = min(values), max(values)
        if lo == hi:
            lo, hi = lo - 0.5, hi + 0.5
        edges = [lo + (hi - lo) * (i / k) for i in range(k)] + [hi]
        require(
            m["bin_edges"] == edges and all(a < b for a, b in itertools.pairwise(edges)),
            "Bin edges mismatch",
        )
    for j, (group, pairs) in enumerate(sorted(series.items())):
        name = f"svgmark-{j}"
        d = m["groups"][group]
        require(d["n"] == len(pairs), f"{group}: sample size mismatch")
        xs, ys = zip(*pairs)
        if not cats:
            check_summary(d["x"], xs, group + "/x")
        if kind != "histogram":
            check_summary(d["y"], ys, group + "/y")
        if kind in {"scatter", "line"}:
            corr = None
            if min(xs) != max(xs) and min(ys) != max(ys):
                cx, cy = stats.fmean(xs), stats.fmean(ys)
                sx, sy = math.hypot(*(a - cx for a in xs)), math.hypot(*(b - cy for b in ys))
                corr = math.fsum(((a - cx) / sx) * ((b - cy) / sy) for a, b in pairs)
            near(d["pearson_r"], corr, group + "/Pearson r")
            ordered = sorted(pairs)
            if kind == "line":
                require(len(set(xs)) == len(xs), "Ambiguous line order")
                svg.match(name, ordered, keep=True)
            svg.match(name, ordered, uses=True)
            if kind == "scatter":
                require(
                    d["overlapping_records"] == len(pairs) - len(set(pairs)), "Overlap count mismatch"
                )
                if ch.get("fit") == "ols":
                    fit = d["ols"]
                    if min(xs) == max(xs):
                        require(fit["status"] == "undefined", "OLS with constant x")
                    else:
                        require(
                            fit["status"] == "ok" and fit["x_range"] == [min(xs), max(xs)],
                            "OLS range mismatch",
                        )
                        xm, ym = stats.mean(xs), stats.mean(ys)
                        slope = math.fsum((a - xm) * (b - ym) for a, b in pairs) / math.fsum(
                            (a - xm) ** 2 for a in xs
                        )
                        intercept = ym - xm * slope
                        near(fit["slope"], slope, "OLS slope")
                        near(fit["intercept"], intercept, "OLS intercept")
                        near(fit["r_squared"], None if corr is None else corr * corr, "OLS R squared")
                        svg.match(
                            name + "-ols", [(x, x * slope + intercept) for x in (min(xs), max(xs))]
                        )
        elif kind == "histogram":
            counts = [
                sum(a <= v < b or (v == b == hi) for v in xs) for a, b in itertools.pairwise(edges)
            ]
            require(d["bin_counts"] == counts and sum(counts) == len(xs), f"{group}: bin counts differ")
            step = [(a, n) for i, n in enumerate(counts) for a in edges[i : i + 2]]
            svg.match(name, [(lo, 0), *step, (hi, 0)])
        else:
            bycat = defaultdict(list)
            for x, y in pairs:
                bycat[x].append(y)
            require(set(d["by_category"]) == set(bycat), f"{group}: category coverage")
            w = 0.8 / len(series)
            for cat, seq in bycat.items():
                i = cats.index(cat)
                key = f"{name}-{i}"
                pos = i + (j - (len(series) - 1) / 2) * w
                catstats = d["by_category"][cat]
                avg, sd = check_summary(catstats, seq, group + "/" + cat)
                radius = w * (0.87 if kind == "bar" else 0.82) / 2
                a, b = pos - radius, pos + radius
                if kind == "bar":
                    svg.match(key, [(a, 0), (b, 0), (b, avg), (a, avg)])
                    half = error_size(mode, sd, len(seq))
                    near(catstats["error_half_width"], half, "Error bar")
                    if half is not None:
                        svg.match(key + "-error", [(pos, avg - half), (pos, avg + half)])
                elif kind == "boxplot":
                    lo, med, hi, low, high, fliers = check_box(catstats["box"], seq, key)
                    svg.match(key, [(a, lo), (b, lo), (b, hi), (a, hi), (a, lo)])
                    svg.match(key + "-median", [(a, med), (b, med)])
                    svg.match(key + "-whisker-0", [(pos, lo), (pos, low)])
                    svg.match(key + "-whisker-1", [(pos, hi), (pos, high)])
                    if fliers or key + "-fliers" in svg.marks:
                        svg.match(key + "-fliers", [(pos, v) for v in fliers], uses=True)
                else:
                    raise ValueError(f"Unknown geometry: {kind}")
    require(not svg.marks, f"Unexpected SVG marks: {list(svg.marks)}")
    return svg


def verify(sp, out, replay=False):
    cfg = read_json(sp)
    manifest = read_json(out / "manifest.json")
    require(digest(sp) == manifest["spec_sha256"], "Spec SHA-256 mismatch")
    for key, names, base in [
        ("artifacts", ARTIFACTS, out),
        ("code_sha256", SCRIPTS, Path(__file__).parent),
    ]:
        require(set(manifest[key]) == names, f"Incomplete or unexpected {key} inventory")
        for f in names:
            require(digest(base / f) == manifest[key][f], f"SHA-256 mismatch: {f}")
    require(read_json(out / "plot-spec.json") == cfg, "Saved specification mismatch")
    metrics = read_json(out / "metrics.json")
    src = (sp.parent / cfg["source"]).resolve()
    raw = load(
        src,
        table=cfg.get("table"),
        columns=cfg.get("columns"),
        delimiter=cfg.get("delimiter", ","),
        no_header=not cfg.get("header", True),
    )
    require(
        raw["sha256"] == manifest["source_sha256"] and src.name == manifest["source"], "Source mismatch"
    )
    warnings = []
    snapshot = {k: v for k, v in raw.items() if k != "rows"}
    if raw["format"] == "sqlite":
        old = manifest["source_metadata"]["audit"]["sqlite_version"]
        current = raw["audit"]["sqlite_version"]
        if current != old:
            warnings.append(f"SQLite runtime changed: {old} -> {current}; query and rows still checked")
            snapshot["audit"] = dict(raw["audit"], sqlite_version=old)
    require(snapshot == manifest["source_metadata"], "Source metadata mismatch")
    series = check_rows(raw, cfg, metrics, out)
    ch = cfg["chart"]
    width = float(ch.get("width_mm", 90))
    dpi = ch.get("dpi", 300)
    require(
        width == manifest["width_mm"] and manifest["dpi"] == dpi and dpi in (300, 450, 600),
        "Manifest size/DPI mismatch",
    )
    inspect_pdf(out / "figure.pdf")
    report = (out / "report.md").read_text(encoding="utf-8")
    counts = f"Rows: {len(raw['rows'])} read, {metrics['included_rows']} plotted, {metrics['excluded_rows']} excluded;"
    require(
        metrics["method"] and metrics["method"] in report and src.name in report and counts in report,
        "Caption/source or row count mismatch",
    )
    svg = check_geometry(out, metrics, ch, series, width)
    from PIL import Image

    if svg.offsets:
        warnings.append("Offset notation: tick labels checked only by replay")
    with Image.open(out / "proof.png") as proof:
        proof.verify()
    if replay:
        import tempfile

        import matplotlib
        from analyze import analyze

        with tempfile.TemporaryDirectory() as temp, matplotlib.rc_context():
            fresh = Path(temp)
            analyze(sp, fresh)
            for fname in ["figure.png", "proof.png"]:
                with Image.open(out / fname) as a, Image.open(fresh / fname) as b:
                    require(
                        a.size == b.size and a.mode == b.mode and a.tobytes() == b.tobytes(),
                        f"Render replay mismatch: {fname}",
                    )
            for fname in ["figure.svg", "figure.pdf", "report.md", "metrics.json"]:
                require(digest(out / fname) == digest(fresh / fname), f"Render replay mismatch: {fname}")
    with Image.open(out / "figure.png") as image:
        require(
            image.format == "PNG"
            and len(image.info.get("dpi", ())) == 2
            and all(abs(d - dpi) < 0.15 for d in image.info["dpi"]),
            "Unexpected PNG DPI",
        )
        require(
            all(abs(pt * dpi / 72 - px) < 2 for pt, px in zip(svg.size, image.size)),
            "PNG canvas mismatch",
        )
        image.load()
        lo, hi = image.convert("L").getextrema()
        require(hi - lo > 30, "Blank or near-blank PNG")
    return {
        "passed": True,
        "render_replay": replay,
        "numeric_ticks": svg.ticks,
        "warnings": warnings,
        "source_rows": len(raw["rows"]),
        "included": metrics["included_rows"],
        "excluded": metrics["excluded_rows"],
        "svg_geometry": {
            "elements": svg.elements,
            "vertices": svg.vertices,
            "max_error_pt": svg.worst,
            "tolerance_pt": PT_TOL,
        },
        "checks": [
            "complete source/spec/code/artifact inventories and hashes",
            "rows, omissions, duplicates and reasons",
            "group summaries and applicable Pearson r, OLS, bins, boxes or mean/error",
            "actual SVG geometry, title, axes and legend",
            "caption source and method",
            "PNG decoding, contrast range, DPI and dimensions",
        ],
        "not_verified": [
            "visual readability and color accessibility",
            "pixelwise PNG agreement with SVG",
            "case-specific statistics not rendered by this script",
            "Harbor score",
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--replay", action="store_true", help="Regenerate and compare same-environment figures and text"
    )
    ns = parser.parse_args()
    try:
        print(
            json.dumps(
                verify(ns.spec, ns.output, ns.replay), ensure_ascii=False, allow_nan=False, indent=2
            )
        )
    except (
        OSError,
        ValueError,
        LookupError,
        TypeError,
        ArithmeticError,
        csv.Error,
        sqlite3.Error,
        ET.ParseError,
        ImportError,
        AttributeError,
        SyntaxError,
        RuntimeError,
    ) as e:
        print(f"VERIFICATION FAILED: {e}", file=sys.stderr)
        sys.exit(2)
