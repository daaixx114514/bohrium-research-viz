"""Pairwise correlations. Each annotation, n and cell colour is checked against a second calculation."""

import csv
import math
import statistics
import xml.etree.ElementTree as ET

from analyze import dump
from extras import chinese, font_for, inspect_pdf, save_figure
from sourcecheck import digest, load
from verify import SVG, near, read_json, require, text_lines


def ranks(x):
    # Midranks, applied only after pairwise exclusion.
    pos = sorted(range(len(x)), key=x.__getitem__)
    result = [0.0] * len(x)
    a = 0
    while a < len(x):
        b = a + 1
        while b < len(x) and x[pos[b]] == x[pos[a]]:
            b += 1
        for i in pos[a:b]:
            result[i] = (a + b + 1) / 2
        a = b
    return result


def pair(rows, a, b, method, independent=False):
    selected = [
        (i, row[a], row[b]) for i, row in enumerate(rows, 1) if row[a] is not None and row[b] is not None
    ]
    n = len(selected)
    value, status = None, "insufficient" if n < 2 else "constant"
    if n >= 2:
        _ids, x, y = zip(*selected)
        if min(x) != max(x) and min(y) != max(y):
            if method == "spearman":
                if independent:

                    def alt(v):
                        # Mean occupied rank, expressed as counts below + half tied.
                        from bisect import bisect_left, bisect_right

                        s = sorted(v)
                        return [(bisect_left(s, t) + 1 + bisect_right(s, t)) / 2 for t in v]

                    x, y = alt(x), alt(y)
                else:
                    x, y = ranks(x), ranks(y)
            if independent:
                value = statistics.correlation(x, y)
            else:
                import numpy as np

                value = float(np.corrcoef(x, y)[0, 1])
            require(math.isfinite(value), "Nonfinite correlation, check scaling")
            status = "ok"
    return {"row_field": a, "column_field": b, "n": n, "coefficient": value, "status": status}


def label(r):
    if r is None:
        return "NA"
    return f"{0 if abs(r) < 0.005 else r:.2f}"


def color(r):
    from matplotlib import colormaps
    from matplotlib.colors import to_hex

    return "#e2e5e8" if r is None else to_hex(colormaps["RdBu_r"]((r + 1.0) / 2.0))


def make_matrix(spec_path, out):
    import matplotlib as mpl
    import matplotlib.pyplot as plt
    from matplotlib.colors import to_rgb
    from matplotlib.patches import Rectangle

    cfg = read_json(spec_path)
    ch = cfg["chart"]
    require(
        not set(ch) - {"type", "fields", "method", "labels", "title", "width_mm", "dpi", "language"},
        "Unknown correlation option",
    )
    fields = ch["fields"]
    require(
        isinstance(fields, list) and 2 <= len(fields) <= 14 and len(set(fields)) == len(fields),
        "Use 2–14 unique measurement fields",
    )
    method = ch.get("method", "pearson")
    require(method in ("pearson", "spearman"), "Expected pearson or spearman")
    src = (spec_path.parent / cfg["source"]).resolve(strict=True)

    def read():
        return load(
            src,
            cfg.get("table"),
            cfg.get("columns"),
            fields,
            cfg.get("delimiter", ","),
            not cfg.get("header", True),
        )

    raw = read()
    keys = ch.get("labels", {})
    names = [keys.get(f, f) for f in fields]
    require(
        set(keys) <= set(fields)
        and len(set(names)) == len(names)
        and all(isinstance(s, str) and s.strip() and "\n" not in s for s in names),
        "Bad axis labels",
    )
    title = ch.get("title", method.title() + " correlation")
    width = float(ch.get("width_mm", max(95, 40 + 13 * len(fields))))
    require(65 <= width <= 330, "Correlation width_mm must be 65–330")
    dpi = ch.get("dpi", 300)
    font = font_for([title, *names, "NA"])
    mpl.rcParams.update(
        {"font.family": font, "font.size": 8, "text.parse_math": False, "axes.titlesize": 10}
    )
    n = len(fields)
    cells = [pair(raw["rows"], a, b, method) for a in fields for b in fields]
    fig, ax = plt.subplots(figsize=(width / 25.4, width / 25.4), layout="constrained")
    ax.set(xlim=(0, n), ylim=(n, 0), aspect="equal", title=title)
    ax.set_xticks([i + 0.5 for i in range(n)], names, rotation=45, ha="right", rotation_mode="anchor")
    ax.set_yticks([i + 0.5 for i in range(n)], names)
    ax.tick_params(length=0)
    for s in ax.spines.values():
        s.set_visible(False)
    texts = []
    for index, entry in enumerate(cells):
        i, j = divmod(index, n)
        value = entry["coefficient"]
        fill = color(value)
        artist = Rectangle(
            (j, i), 1, 1, facecolor=fill, edgecolor="white", linewidth=0.7, gid=f"cell-{i}-{j}"
        )
        ax.add_patch(artist)
        rgb = to_rgb(fill)
        luminance = sum(
            w * (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
            for w, v in zip((0.2126, 0.7152, 0.0722), rgb)
        )
        texts.append(
            ax.text(
                j + 0.5,
                i + 0.5,
                label(value) + "\nn=" + str(entry["n"]),
                va="center",
                ha="center",
                color="white" if luminance < 0.18 else "#101010",
                fontsize=8,
                linespacing=1.15,
                gid=f"value-{i}-{j}",
            )
        )
    fig.colorbar(
        mpl.cm.ScalarMappable(norm=mpl.colors.Normalize(-1, 1), cmap="RdBu_r"),
        ax=ax,
        orientation="horizontal",
        shrink=0.73,
        pad=0.04,
        fraction=0.046,
        ticks=[-1, -0.5, 0, 0.5, 1],
        label="Pearson r" if method == "pearson" else "Spearman rank correlation",
    )
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    for t in texts:
        bb = t.get_window_extent(renderer)
        require(
            bb.width <= ax.bbox.width / n * 0.96 and bb.height <= ax.bbox.height / n * 0.94,
            "Increase width_mm or compare fewer fields to avoid crowded annotations",
        )
    for t in [*ax.get_xticklabels(), *ax.get_yticklabels(), ax.title]:
        bb = t.get_window_extent(renderer)
        require(
            bb.x0 >= 0 and bb.y0 >= 0 and bb.x1 <= fig.bbox.width and bb.y1 <= fig.bbox.height,
            "Shorten labels/title or increase width_mm",
        )
    save_figure(fig, out, dpi)
    plt.close(fig)
    dump(
        out / "metrics.json",
        {
            "case_id": cfg.get("case_id"),
            "chart_type": "correlation",
            "method": method,
            "rows": raw["row_count"],
            "cells": cells,
            "source_sha256": raw["sha256"],
            "issues": raw["issues"],
            "field_labels": dict(zip(fields, names)),
        },
    )
    with (out / "plot-data.csv").open("w", encoding="utf8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["source_row_ordinal", *fields])
        for ordinal, row in enumerate(raw["rows"], 1):
            w.writerow([ordinal, *[row[c] for c in fields]])
    (out / "report.md").write_text(
        f"# {title}\n\n{method.title()} correlation across {len(raw['rows'])} records in {src.name}. "
        "Each cell gives the coefficient and complete-pair count. Grey NA denotes fewer than two pairs "
        "or a constant field. The fixed blue-to-red scale spans −1 to +1. "
        + ("Ties use mean ranks within each pair. " if method == "spearman" else "")
        + "No significance test. Pairwise subsets may differ. "
        + "Labels: "
        + ", ".join(f"{k} = {v}" for k, v in zip(names, fields))
        + ".\n",
        encoding="utf8",
    )
    if chinese(ch):
        msg = (
            f"# {title}\n\n**{method.title()} 相关性热图。** 共 {raw['row_count']} 条记录，每格显示相关系数和该对指标均有有效值的样本数。"
            "蓝色至红色对应 −1 至 +1。配对不足或变量为常数时以灰色 NA 表示。"
            + ("并列观测取平均秩。" if method == "spearman" else "")
            + f"数据来自 {src.name}。\n\n"
            + "，".join(f"{a} = {b}" for a, b in zip(names, fields))
            + "。\n"
        )
        (out / "report.md").write_text(msg, encoding="utf8")
    original = read()
    require(original["sha256"] == raw["sha256"], "Matrix input changed")
    svg = ET.parse(out / "figure.svg").getroot()
    inspect_pdf(out / "figure.pdf")
    from PIL import Image

    with Image.open(out / "figure.png") as img:
        require(
            abs(img.width - width * dpi / 25.4) < 2
            and all(abs(v - dpi) < 0.15 for v in img.info["dpi"]),
            "Matrix size/DPI mismatch",
        )
        img.load()
    for name in (1, 2):
        axis = svg.find(f".//*[@id='matplotlib.axis_{name}']")
        require(text_lines(axis) == names, "Matrix labels mismatch")
    saved = read_json(out / "metrics.json")["cells"]
    rect = svg.find(".//" + SVG + "clipPath/" + SVG + "rect")
    x, y, w, h = [float(rect.get(k)) for k in ("x", "y", "width", "height")]
    for index, entry in enumerate(saved):
        i, j = divmod(index, n)
        other = pair(original["rows"], fields[i], fields[j], method, True)
        ref = other.pop("coefficient")
        near(entry.pop("coefficient"), ref, "matrix r")
        require(entry == other, "Matrix fields, status or n mismatch")
        node = svg.find(f".//*[@id='value-{i}-{j}']")
        require(
            text_lines(node) == [label(cells[index]["coefficient"]), "n=" + str(entry["n"])],
            "Matrix annotation mismatch",
        )
        patch = svg.find(f".//*[@id='cell-{i}-{j}']/" + SVG + "path")
        require(color(cells[index]["coefficient"]) in patch.get("style", ""), "Incorrect cell fill")
        tokens = patch.get("d").split()
        expected = [(j, i), (j + 1, i), (j + 1, i + 1), (j, i + 1)]
        for k, (a, b) in enumerate(expected):
            require(
                abs(float(tokens[3 * k + 1]) - (x + w * a / n)) < 0.01
                and abs(float(tokens[3 * k + 2]) - (y + h * b / n)) < 0.01,
                "Matrix position mismatch",
            )
    inventory = {p.name: digest(p) for p in out.iterdir() if p.is_file()}
    dump(
        out / "manifest.json",
        {
            "source": src.name,
            "source_sha256": raw["sha256"],
            "spec_sha256": digest(spec_path),
            "artifacts": inventory,
            "width_mm": width,
            "dpi": dpi,
            "font": font,
        },
    )
    return {
        "passed": True,
        "checks": [
            "coefficients, n, fields, SVG cell coordinates, annotations and colors, PNG size and DPI, PDF font reference"
        ],
        "verified_cells": n * n,
        "undefined": sum(v["status"] != "ok" for v in cells),
    }
