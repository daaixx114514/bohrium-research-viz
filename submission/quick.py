"""Compile a concise chart request to an editable portable recipe. No network or dataset presets."""

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from analyze import dump
from run_case import execute, source_path
from sourcecheck import _quoted, finite, load
from verify import read_json


def parse():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("inputs", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--source", help="Path relative to input. Defaults to dictionary.source.")
    p.add_argument("--table", help="Worksheet or primary SQL table")
    p.add_argument("--mirror", help="SQLite copy of the same records, relative to input")
    p.add_argument("--db-table")
    p.add_argument("--columns", help="Ordered header names, comma separated")
    p.add_argument("--no-header", action="store_true")
    p.add_argument("--delimiter", choices=["comma", "tab", "semicolon"])
    p.add_argument(
        "--inspect", action="store_true", help="Print column numbers and a short profile only"
    )
    p.add_argument("--plot", help="interval, bar, boxplot, scatter, line, or comma separated list")
    for opt in ("x", "y", "group"):
        p.add_argument("--" + opt, help="Column name or 1-based column number")
    for opt in (
        "xlabel",
        "ylabel",
        "legend",
        "title",
        "limits",
        "note",
        "order",
        "labels",
        "grid",
        "sql",
        "stats",
    ):
        p.add_argument("--" + opt)
    p.add_argument("--integer-keys", action="store_true")
    p.add_argument("--ols", action="store_true")
    p.add_argument("--log-x", action="store_true")
    p.add_argument("--log-y", action="store_true")
    p.add_argument("--mean", action="store_true")
    p.add_argument("--error", choices=["none", "sd", "sem", "ci95"])
    p.add_argument("--width", type=float, default=100)
    p.add_argument("--dpi", type=int, choices=[300, 450, 600], default=300)
    p.add_argument("--cols", type=int)
    p.add_argument("--language", choices=["zh", "en"], default="zh")
    p.add_argument("--no-snapshot", action="store_true")
    p.add_argument("--plan-only", type=Path, help="Save JSON for edits instead of rendering")
    return p.parse_args()


def inputs(a):
    meta = read_json(a.inputs / "case.json").get("dictionary", {})
    if not isinstance(meta, dict):
        meta = {}
    name = a.source or meta.get("source")
    if not isinstance(name, str):
        raise TypeError("Specify --source relative to inputs")
    file = source_path(a.inputs, name)
    cfg = {"source": name}
    if a.table:
        cfg["table"] = a.table
    if a.delimiter or file.suffix.lower() == ".tsv":
        cfg["delimiter"] = {"comma": ",", "tab": "\t", "semicolon": ";"}[a.delimiter or "tab"]
    exact = meta.get("source", name) == name
    fmt = str(meta.get("format", "")).lower() if exact else ""
    headerless = a.no_header or (
        exact
        and (
            meta.get("header") is False
            or re.search(r"\b(no header|headerless|without header)\b|无表头", fmt)
        )
    )
    if a.columns or headerless:
        columns = a.columns.split(",") if a.columns else meta.get("fields")
        if not isinstance(columns, list) or not all(isinstance(x, str) for x in columns):
            raise ValueError("Supply --columns 'x,y,group' for a headerless source")
        cfg.update(columns=columns, header=not bool(headerless))
    raw = load(
        file,
        cfg.get("table"),
        cfg.get("columns"),
        delimiter=cfg.get("delimiter", ","),
        no_header=bool(headerless),
    )
    if raw["table"]:
        cfg["table"] = raw["table"]
    return cfg, raw


def is_number(values):
    if not values:
        return False
    try:
        for value in values:
            finite(value)
            if isinstance(value, str) and re.match(r"0\d", value):
                return False
    except (TypeError, ValueError, OverflowError):
        return False
    return True


def pick(value, keys):
    if not value:
        raise ValueError("Use --x and --y. Available: " + str(keys))
    if value in keys:
        return value
    if value.isdigit() and 1 <= int(value) <= len(keys):
        return keys[int(value) - 1]
    raise ValueError(f"Unknown column {value}; choices: {keys}")


def overview(raw):
    summary = {}
    for i, k in enumerate(raw["columns"], 1):
        vals = [row[k] for row in raw["rows"] if row[k] is not None]
        uniq = set(vals)
        summary[k] = {
            "index": i,
            "n": len(vals),
            "missing": len(raw["rows"]) - len(vals),
            "distinct": len(uniq),
            "numeric": is_number(vals),
            "sample_values": [str(v)[:60] for v in sorted(uniq, key=str)[:4]],
        }
    return summary


def sql_plan(a, cfg, raw, x, y, group, numeric):
    db = raw if raw["format"] == "sqlite" else None
    if a.mirror:
        if db:
            raise ValueError("Use a full plan when both sources are databases")
        db = load(source_path(a.inputs, a.mirror), a.db_table)
        if db["format"] != "sqlite":
            raise ValueError("--mirror needs a real SQLite duplicate")
        if set(db["columns"]) != set(raw["columns"]):
            raise ValueError("Different source fields; inspect before matching")
        cfg["mirror"] = {"source": a.mirror, "table": db["table"]}
    if db is None:
        if a.sql or a.db_table:
            raise ValueError("Specify SQLite source or --mirror")
        return
    cols = {key: "s." + _quoted(original) for key, original in zip(db["columns"], db["raw_columns"])}
    table = "main." + _quoted(db["table"]) + " AS s"
    checks = ["COUNT(*) AS rows_total"]
    for i, key in enumerate(db["columns"], 1):
        c = cols[key]
        checks.append(f"SUM({c} IS NULL) AS null_{i}")
        if key in numeric:
            checks.append(f"SUM(CASE WHEN {c}=0 THEN 1 ELSE 0 END) AS zero_{i}")
    queries = [
        {
            "purpose": "Null and zero counts by 1-based database column index",
            "sql": "SELECT " + ", ".join(checks) + " FROM " + table,
        }
    ]
    if (
        group
        and y in numeric
        and all(v is None or type(v) in (int, float) for v in [r[y] for r in db["rows"]])
    ):
        c = cols[group]
        v = cols[y]
        filters = [f"{c} IS NOT NULL", f"{v} IS NOT NULL"]
        if group != x:
            filters.append(f"{cols[x]} IS NOT NULL")
        condition = " AND ".join(filters)
        queries.append(
            {
                "purpose": "Recompute counts and means for each raw category",
                "sql": f"SELECT {c} AS category, COUNT({v}) AS n, AVG({v}) AS mean_y FROM {table} WHERE {condition} GROUP BY {c} COLLATE BINARY ORDER BY {c} COLLATE BINARY",
            }
        )
    if a.sql:
        queries.append({"purpose": "Additional requested analysis", "sql": a.sql})
    cfg["queries"] = queries


def axis_text(label, keys, index, fallback, is_log, mixed):
    """Axes may use the same measurement but require different scale descriptions."""
    parts = label.split("|") if label else [fallback]
    if len(parts) not in (1, len(keys)) or any(not p.strip() for p in parts):
        raise ValueError("Supply one axis label or one per panel separated by |")
    value = parts[0 if len(parts) == 1 else index]
    if not mixed:
        return value
    # Only remove *scale annotations*, never rewrite a variable such as log(concentration).
    annotation = r"(?:log(?:10|arithmic)?\s*(?:scale|axis)|对数(?:轴|刻度|坐标))"
    if is_log:
        if label and len(parts) == 1 and not re.search(annotation, value, re.IGNORECASE):
            return value + ("（对数轴）" if re.search("[一-鿿]", value) else " [log scale]")
        return value
    if len(parts) == 1:
        value = re.sub(
            r"[，,;；]\s*" + annotation + r"(?=\s*(?:[)）\]]|$))", "", value, flags=re.IGNORECASE
        )
        value = re.sub(r"\s*[(（\[]\s*" + annotation + r"\s*[)）\]]", "", value, flags=re.IGNORECASE)
    if re.search(annotation, value, re.IGNORECASE):
        raise ValueError("Linear/categorical panel has a log label. Supply separate axis labels using |")
    return value


def recipe(a):
    cfg, raw = inputs(a)
    profile = overview(raw)
    if a.inspect:
        print(
            json.dumps(
                {"rows": len(raw["rows"]), "columns": profile, "table": raw["table"]}, ensure_ascii=False
            )
        )
        return None
    kinds = (a.plot or "").split(",")
    cats = {"interval", "bar", "boxplot"}
    if not set(kinds) <= cats | {"scatter", "line"}:
        raise ValueError("Select --plot interval,bar,boxplot,scatter,line")
    if len(set(kinds)) != len(kinds):
        raise ValueError("Use a custom plan for repeated panel types")
    keys = raw["columns"]
    x = pick(a.x, keys)
    y = pick(a.y, keys)
    g = pick(a.group, keys) if a.group else None
    if len({x, y, g}) != 3:
        raise ValueError("Choose distinct axes and group")
    if a.legend and not g:
        raise ValueError("Legend requires group")
    if a.ols and "scatter" not in kinds:
        raise ValueError("Only scatter supports OLS")
    if a.error and not set(kinds) & {"interval", "bar", "line"}:
        raise ValueError("Requested errors not supported for these charts")
    if (a.grid or a.mean) and "line" not in kinds:
        raise ValueError("Use --grid or --mean on a line")
    if (a.log_x or a.log_y) and not {"line", "scatter"} & set(kinds):
        raise ValueError("Log axis needs a scatter or line")
    if a.cols is not None and not (1 <= a.cols <= min(4, len(kinds))):
        raise ValueError("Choose between 1 and 4 occupied columns")
    if a.labels and not set(kinds) & cats:
        raise ValueError("--labels requires a categorical x axis")
    if a.order and not g and not set(kinds) & cats:
        raise ValueError("No eligible grouping axis for --order")
    titles = a.title.split("|") if a.title else []
    if titles and len(titles) != len(kinds):
        raise ValueError("Use one title per panel, separated by |")
    default = {
        "scatter": "Observations",
        "interval": "Observations and means",
        "bar": "Group means",
        "boxplot": "Distributions",
        "line": "Trend",
    }
    charts = []
    for i, k in enumerate(kinds):
        ch = {
            "type": k,
            "x": x,
            "y": y,
            "title": titles[i] if titles else default[k],
            "language": a.language,
            "x_label": axis_text(
                a.xlabel, kinds, i, x, k not in cats and a.log_x, a.log_x and bool(cats & set(kinds))
            ),
            "y_label": axis_text(
                a.ylabel, kinds, i, y, k not in cats and a.log_y, a.log_y and bool(cats & set(kinds))
            ),
            "width_mm": a.width,
            "dpi": a.dpi,
        }
        if g:
            ch.update(group=g, group_label=a.legend or g)
        if a.order and (g or k in cats):
            ch["group_order" if g else "category_order"] = a.order.split(",")
        if k in cats:
            if a.labels:
                pairs = [v.split("=", 1) for v in a.labels.split(",")]
                if not all(len(p) == 2 for p in pairs) or len(dict(pairs)) != len(pairs):
                    raise ValueError("Use --labels 'original=display,other=label'")
                ch["category_labels"] = dict(pairs)
            if k != "boxplot":
                ch.update(error=a.error or "sd")
        else:
            if a.log_x:
                ch["xscale"] = "log"
            if a.log_y:
                ch["yscale"] = "log"
            if k == "scatter" and a.ols:
                ch["fit"] = "ols"
            if k == "line":
                if a.grid:
                    ch["x_grid"] = [finite(z) for z in a.grid.split(",")]
                if a.mean:
                    ch["aggregate"] = "mean"
                if a.error:
                    ch["error"] = a.error
        charts.append(ch)
    multi = len(kinds) > 1
    cfg.update(
        charts=charts,
        numeric=[k for k, v in profile.items() if v["numeric"] and k != g],
        snapshot=not a.no_snapshot,
    )
    if multi:
        cfg.update(panel_columns=a.cols or min(2, len(kinds)), panel_width_mm=a.width, panel_dpi=a.dpi)
    elif a.cols:
        raise ValueError("Use --cols for multiple panels")
    main = kinds[-1]
    if g and main in cats:
        raise ValueError("For grouped categorical summaries specify each series in a full recipe")
    sql_plan(a, cfg, raw, x, y, x if main in cats else g, cfg["numeric"])
    fields = {"n": "n"}
    if main == "boxplot":
        fields.update(median="median", q1="box/q1", q3="box/q3")
    elif main in cats:
        fields.update(mean="mean", low="low", high="high")
    elif main == "scatter":
        fields.update(r="pearson_r")
        if a.ols:
            fields.update(slope="ols/slope")
    elif main == "line":
        fields.update(points="points")
    if a.stats:
        mapping = {
            "sd": "sd_sample",
            "q1": "box/q1",
            "q3": "box/q3",
            "r": "pearson_r",
            "slope": "ols/slope",
            "intercept": "ols/intercept",
            "r_squared": "ols/r_squared",
        }
        fields = {k: mapping.get(k, k) for k in a.stats.split(",")}
    stats = {"$groups": len(charts), "fields": fields}
    if a.integer_keys:
        stats["keys"] = "integer"
    prefix = "evidence/panels" if multi else "evidence/figure-01/figure"
    caption = [{"$caption": "panels" if multi else 1}]
    if a.note:
        caption.append(" " + a.note)
    limitations = a.limits or (
        "观测关联不能确立因果。"
        if a.language == "zh"
        else "Observational associations do not imply causation."
    )
    cfg["result"] = dict(
        status="ok",
        n={"$ref": [f"figure-{len(charts):02d}/metrics.json", "/included_rows"]},
        statistics=stats,
        caption={"$text": caption},
        limitations=limitations,
        sources={"$sources": True},
        **{ext: prefix + "." + ext for ext in ("png", "pdf", "svg")},
    )
    from sourcecheck import digest

    cfg["text_sources"] = {"primary": raw["sha256"]}
    if "mirror" in cfg:
        cfg["text_sources"]["mirror"] = digest(source_path(a.inputs, cfg["mirror"]["source"]))
    cfg["verify_exports"] = True
    return cfg


def main():
    a = parse()
    a.inputs = a.inputs.resolve(strict=True)
    cfg = recipe(a)
    if cfg is None:
        return 0
    if a.plan_only:
        if a.plan_only.exists():
            raise ValueError("Use a new recipe file")
        dump(a.plan_only, cfg)
        print(a.plan_only)
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "recipe.json"
        dump(f, cfg)
        result = execute(a.inputs, a.output, f)
    if not result["errors"]:
        from acceptance import relocation

        try:
            result["relocated_files"] = relocation(a.inputs, a.output)
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as err:
            result["review"].append(str(err))
            result["status"] = "review"
        dump(a.output / "review.json", result)
        obj = read_json(a.output / "result.json")
        result["preview"] = {k: obj[k] for k in ("n", "png", "caption", "limitations", "statistics")}
    if len(json.dumps(result, ensure_ascii=False)) > 4800:
        result.pop("preview", None)
        result["full_results"] = "See result.json and review.json"
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return {"checked": 0, "review": 1, "failed": 2}[result["status"]]


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, TypeError, KeyError, RuntimeError) as exc:
        print(f"quick: {exc}", file=sys.stderr)
        sys.exit(2)
