"""Check the actual exported files, source coverage and relocated entry point."""

import math
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from analyze import dump
from sourcecheck import digest
from verify import read_json


def require(condition, what):
    if not condition:
        raise ValueError(what)


def inspect_exports(out, result, width, dpi):
    from PIL import Image

    png, pdf, svg = [out / result[k] for k in ("png", "pdf", "svg")]
    root = ET.parse(svg).getroot()
    box = [float(v) for v in root.get("viewBox").split()]
    texts = [t for t in root.iter("{http://www.w3.org/2000/svg}text") if "".join(t.itertext()).strip()]
    require(texts and abs(box[2] * 25.4 / 72 - width) < 0.1, "SVG text/width")
    with Image.open(png) as im:
        require(all(abs(d - dpi) < 0.15 for d in im.info.get("dpi", [0, 0])), "PNG dpi")
        require(abs(im.width * 25.4 / dpi - width) < 0.12, "PNG physical width")
        size = im.size
    gray = png.with_name(png.stem + "-gray.png")
    with Image.open(gray) as im:
        require(im.mode == "L" and im.size == size, "Grayscale proof dimensions")
    meta = {
        "width_mm": width,
        "dpi": dpi,
        "px": list(size),
        "svg_text": len(texts),
        "gray": gray.relative_to(out).as_posix(),
    }
    try:
        import fitz
    except ImportError:
        meta["review"] = "Install PyMuPDF to check PDF text size and geometry"
        return meta
    with fitz.open(pdf) as doc:
        require(len(doc) == 1, "Expected one PDF page")
        p = doc[0]
        spans = [
            s
            for b in p.get_text("dict", flags=0)["blocks"]
            for line in b.get("lines", [])
            for s in line["spans"]
            if s["text"].strip()
        ]
        require(
            spans and all("\ufffd" not in s["text"] for s in spans),
            "Unreadable PDF glyph or missing text",
        )
        small = min(s["size"] for s in spans)
        require(small >= 6.99, "PDF font below 7 pt")
        require(
            abs(p.rect.width - box[2]) < 0.05 and abs(p.rect.height - box[3]) < 0.05,
            "PDF and SVG size differ",
        )
        drawings = len(p.get_drawings())
        require(drawings > 2, "No vector plot geometry in PDF")
        meta.update(min_pt=round(small, 3), vectors=drawings)
    return meta


def sql_means(ev, recipe):
    """Compare independent SQL aggregates to plotting stats without coercing identifiers."""
    p = ev / "query-02/result-set.json"
    if (
        not p.exists()
        or read_json(p).get("purpose") != "Recompute counts and means for each raw category"
    ):
        return None
    d = read_json(p)
    c = recipe["charts"][-1]
    m = read_json(ev / f"figure-{len(recipe['charts']):02d}/metrics.json")
    if "category_order" in m:
        groups = m["groups"]["All"]["by_category"]
    else:
        groups = {k: g["y"] for k, g in m["groups"].items()}
    if m["numeric_issues"]:
        return {
            "review": "Invalid numeric cells need an explicit cleaning rule before comparing SQL groups."
        }
    numeric = c["x"] in recipe.get("numeric", []) and "category_order" in m

    def key(value):
        return float(value) if numeric else str(value).strip()

    actual = {key(k): (a["n"], a["mean"]) for k, a in groups.items()}
    external = {key(k): (n, mean) for k, n, mean in d["records"]}
    if m["excluded_rows"] and (
        set(actual) != set(external) or any(actual[k][0] != external[k][0] for k in actual)
    ):
        return {
            "review": "Exclusions and SQL groups have different denominators. Check NULL and empty fields."
        }
    require(
        len(actual) == len(groups) and len(external) == d["row_count"] and set(actual) == set(external),
        "Ambiguous or missing SQL groups",
    )
    for k, (n, v) in actual.items():
        nn, vv = external[k]
        require(
            nn == n and math.isclose(v, vv, rel_tol=1e-10, abs_tol=1e-12),
            f"SQL mean/count mismatch at {k}",
        )
    return {"matched": len(groups), "query": "evidence/query-02/query.sql"}


def accept(out, recipe):
    out = Path(out)
    meta = read_json(out / "result.json")
    ev = out / "evidence"
    charts = recipe["charts"]
    width = recipe.get("panel_width_mm", charts[0].get("width_mm", 90))
    dpi = recipe.get("panel_dpi", charts[0].get("dpi", 300))
    exported = inspect_exports(out, meta, width, dpi)
    prof = read_json(ev / "profile.json")
    summary = {
        "rows": prof["rows"],
        "excluded": prof["rows"] - meta["n"],
        "extra_copies_kept": prof["duplicate_rows_retained"],
        "duplicate_groups": prof["duplicate_groups"],
        "zero_counts": {
            k: v["zero_count"] for k, v in prof["columns"].items() if v.get("zero_count", 0) > 0
        },
        "issues": len(read_json(ev / "issues.json")),
        "export": exported,
    }
    if (ev / "comparison.json").exists():
        summary["matched_with_multiplicity"] = read_json(ev / "comparison.json")["equal"]
        require(summary["matched_with_multiplicity"], "Mirror changed")
    figures = []
    for i, c in enumerate(charts, 1):
        folder = ev / f"figure-{i:02d}"
        v = read_json(folder / "verification.json")
        m = read_json(folder / "metrics.json")
        require(v["passed"] and v["render_replay"], "Unverified figure")
        item = {
            "kind": c["type"],
            "x_axis": [
                c.get("x_label", c["x"]),
                "categorical" if "category_order" in m else c.get("xscale", "linear"),
            ],
            "y_axis": [c.get("y_label", c["y"]), c.get("yscale", "linear")],
            "n": m["included_rows"],
            "dropped": m["excluded_rows"],
            "vertices": v["svg_geometry"]["vertices"],
            "order": m.get("category_order", m["group_order"]),
            "warnings": v.get("warnings", []),
        }
        if "pooled" in m:
            item["pooled_r"] = m["pooled"]["pearson_r"]
        if c["type"] == "boxplot":
            item["outliers_shown"] = sum(
                len(cat["box"]["fliers"])
                for g in m["groups"].values()
                for cat in g["by_category"].values()
            )
        if c["type"] == "scatter":
            item["coincident"] = sum(g["overlapping_records"] for g in m["groups"].values())
        figures.append(item)
    summary["figures"] = figures
    summary["sql"] = sorted(p.relative_to(out).as_posix() for p in ev.glob("*/query.sql"))
    if summary["sql"]:
        cols = read_json(ev / "query-01/result-set.json")
        require(cols["records"][0][0] == prof["rows"], "SQL row count differs")
        meta = read_json(ev / ("mirror-source.json" if recipe.get("mirror") else "source.json"))
        tally = dict(zip(cols["columns"], cols["records"][0]))
        summary["raw_sql_nulls"] = {
            name: tally[f"null_{i}"]
            for i, name in enumerate(meta["columns"], 1)
            if tally.get(f"null_{i}")
        }
        summary["raw_sql_zeros"] = {
            name: tally[f"zero_{i}"]
            for i, name in enumerate(meta["columns"], 1)
            if tally.get(f"zero_{i}")
        }
        if not summary["issues"]:
            require(
                summary["raw_sql_zeros"] == summary["zero_counts"],
                "SQL zero counts differ from parsed source. Check storage type and units",
            )
    grouped = sql_means(ev, recipe)
    if grouped:
        summary["group_counts_and_means"] = grouped
    dump(out / "quality.json", summary)
    return summary


def relocation(inputs, out):
    # Exercise the exact delivered code in a fresh process with just its relative
    # dependencies, using the original input directory and no mounted skill.
    out = Path(out).resolve()
    with tempfile.TemporaryDirectory() as t:
        base = Path(t)
        moved = base / "moved"
        moved.mkdir()
        shutil.copytree(out / "evidence/code", moved / "evidence/code")
        for name in ["run_case.py", "recipe.json"]:
            shutil.copyfile(out / name, moved / name)
        rebuilt = base / "rebuild"
        env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
        log = base / "replay.log"
        with log.open("wb") as stream:
            p = subprocess.run(
                [sys.executable, "-B", "run_case.py", str(inputs.resolve()), str(rebuilt)],
                cwd=moved,
                env=env,
                timeout=145,
                stdout=stream,
                stderr=stream,
                check=False,
            )
        if p.returncode not in (0, 1):
            raise ValueError(
                "Portable replay failed: " + log.read_text(encoding="utf8", errors="replace")[-380:]
            )
        files = ["result.json", "links.json", "quality.json"]
        ev = out / "evidence"
        for f in ev.rglob("*"):
            if f.is_file() and (
                f.suffix in (".png", ".pdf", ".svg", ".csv", ".sql")
                or f.name in ("metrics.json", "result-set.json", "report.md")
            ):
                files.append(f.relative_to(out).as_posix())
        hashes = {k: digest(out / k) for k in sorted(files)}
        for k, v in hashes.items():
            require(v == digest(rebuilt / k), "Relocated output differs: " + k)
    dump(out / "portable.json", {"identical_files": len(files), "sha256": hashes})
    return len(files)
