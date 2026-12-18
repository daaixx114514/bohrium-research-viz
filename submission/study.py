"""One reproducible plan for profile, source reconciliation, SQL, figures and verification."""

import argparse
import copy
import json
import platform
import shutil
import sqlite3
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from analyze import VERSION, analyze, dump
from audit import (
    SOURCE_KEYS,
    multiplicity,
    profile,
    query,
    read,
    reconcile,
    source_options,
)
from sourcecheck import _snapshot, digest
from verify import read_json, verify


def panels(verified, out, columns):
    from matplotlib import font_manager
    from PIL import Image, ImageDraw, ImageFont

    if (
        not 2 <= len(verified) <= 10
        or type(columns) is not int
        or not 1 <= columns <= min(4, len(verified))
    ):
        raise ValueError("Panel sheet needs 2–10 verified charts and 1–4 columns")
    pics = []
    for name in verified:
        with Image.open(out / name / "figure.png") as img:
            scale = 300 / img.info["dpi"][0]
            size = tuple(round(d * scale) for d in img.size)
            pics.append(img.convert("RGB").resize(size, Image.Resampling.LANCZOS))
    ww = max(a.width for a in pics) + 36
    hh = max(a.height for a in pics) + 80
    nrow = (len(pics) + columns - 1) // columns
    if ww * hh * nrow * columns > 60000000:
        raise ValueError("Panel sheet too large, reduce width_mm or number of panels")
    sheet = Image.new("RGB", (ww * columns, hh * nrow), "white")
    font = ImageFont.truetype(font_manager.findfont("DejaVu Sans:bold"), 42)
    draw = ImageDraw.Draw(sheet)
    caption = []
    for i, pic in enumerate(pics):
        left = ww * (i % columns)
        top = hh * (i // columns)
        x = left + (ww - pic.width) // 2
        y = top + 60
        sheet.paste(pic, (x, y))
        letter = chr(65 + i)
        draw.text((left + 14, top + 2), letter, fill="#18212c", font=font)
        caption.append(
            f"## {letter} · {verified[i]}\n\n"
            + (out / verified[i] / "report.md").read_text(encoding="utf8").split("\n\n")[1]
        )
        if sheet.crop((x, y, x + pic.width, y + pic.height)).tobytes() != pic.tobytes():
            raise ValueError("Panel crop mismatch")
    sheet.save(out / "panels.png", dpi=(300, 300))
    (out / "panels.md").write_text("\n\n".join(caption) + "\n", encoding="utf8")
    return {
        "order": verified,
        "columns": columns,
        "dpi": 300,
        "width_mm": round(sheet.width * 25.4 / 300, 2),
    }


def run(plan_file, out, replay=True):
    plan_file = plan_file.resolve(strict=True)
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise ValueError("Use a fresh output directory")
    plan = read_json(plan_file)
    allowed = set(SOURCE_KEYS) | {
        "case_id",
        "numeric",
        "mirror",
        "queries",
        "charts",
        "panel_columns",
        "panel_width_mm",
        "panel_dpi",
        "snapshot",
    }
    if set(plan) - allowed:
        raise ValueError(f"Unknown plan keys: {sorted(set(plan) - allowed)}")
    if not all(isinstance(plan.get(k, []), list) for k in ("queries", "charts", "numeric")):
        raise ValueError("queries, charts and numeric must be lists")

    def resolve(item):
        item["source"] = str((plan_file.parent / item["source"]).resolve())

    resolve(plan)
    if "mirror" in plan:
        resolve(plan["mirror"])
    portable = copy.deepcopy(plan)
    snapshot = plan.get("snapshot", True)
    if type(snapshot) is not bool:
        raise ValueError("snapshot must be true or false")
    if snapshot:
        for role, source, local in [
            ("primary", plan, portable),
            ("mirror", plan.get("mirror"), portable.get("mirror")),
        ]:
            if source is None:
                continue
            origin = Path(source["source"])
            _snapshot(origin)
            dest = out / "inputs" / role / origin.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            fingerprint = digest(origin)
            shutil.copyfile(origin, dest)
            _snapshot(origin)
            if fingerprint != digest(dest) or fingerprint != digest(origin):
                raise ValueError("Source changed during snapshot")
            local["source"] = dest.relative_to(out).as_posix()
    dump(out / "plan.json", portable)
    code = out / "code"
    code.mkdir()
    for name in (
        "analyze.py",
        "acceptance.py",
        "audit.py",
        "deliver.py",
        "extras.py",
        "matrix.py",
        "sourcecheck.py",
        "study.py",
        "compose.py",
        "verify.py",
    ):
        path = Path(__file__).resolve().with_name(name)
        shutil.copyfile(path, code / name)
    cmd = "python code/study.py plan.json --out replay" + ("" if replay else " --no-replay")
    (out / "RUN.txt").write_text(
        (
            "Run inside this folder. Source snapshots are under inputs/.\n"
            if snapshot
            else "Run from this folder with original source paths accessible.\n"
        )
        + cmd
        + f"\nOriginal Python {platform.python_version()} executable: {sys.executable}\n"
        + "If python points elsewhere, use the interpreter for the recorded environment.\n"
        + "PowerShell (set LABPY to the Python executable): & $env:LABPY -B "
        + cmd.removeprefix("python ")
        + '\nPOSIX shell (set PYTHON to the Python executable): "$PYTHON" -B '
        + cmd.removeprefix("python ")
        + "\nUse a fresh replay path each time. See run.json for versions.\n",
        encoding="utf8",
    )
    report = {
        "case_id": plan.get("case_id"),
        "version": VERSION,
        "status": "running",
        "runtime": {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version},
        "plan_sha256": digest(out / "plan.json"),
        "submitted_plan_sha256": digest(plan_file),
        "snapshot": snapshot,
        "command": cmd,
        "stages": {},
        "errors": [],
    }

    def save():
        dump(out / "run.json", report)

    def attempt(name, call):
        try:
            value = call()
            report["stages"][name] = {"status": "ok", "result": value}
            save()
            return True
        except Exception as e:  # noqa: BLE001 - preserve completed stages if a plotting backend fails
            report["errors"].append(name)
            report["stages"][name] = {
                "status": "failed",
                "exception": type(e).__name__,
                "message": str(e),
            }
            save()
            return False

    save()
    raw = {}

    def inspect():
        raw.update(read(plan))
        if raw["format"] == "excel":
            report["runtime"]["excel"] = raw["audit"]["reader"]
        return profile(raw, plan.get("numeric", []), out)

    attempt("source", inspect)
    mirror = {}

    def match():
        other = plan["mirror"]
        if set(other) - set(SOURCE_KEYS) - {"map"}:
            raise ValueError("Unknown mirror key")
        mirror.update(read(other))
        dump(out / "mirror-source.json", {k: v for k, v in mirror.items() if k != "rows"})
        data = reconcile(raw, mirror, plan.get("numeric", []), other.get("map", {}))
        dump(out / "comparison.json", data)
        if not data["equal"]:
            raise ValueError(
                "Source records differ. Inspect comparison.json before using either source."
            )
        return {"equal": True, "rows": data["primary_rows"]}

    if "mirror" in plan:
        attempt("comparison", match)

    def check_duplicates(source, opts, folder):
        info = multiplicity(source, opts["source"], out / folder)
        profile_json = read_json(out / "profile.json")
        info["same_extra_rows_as_primary"] = (
            info["extra_rows"] == profile_json["duplicate_rows_retained"]
        )
        info["same_groups_as_primary"] = info["duplicate_groups"] == profile_json["duplicate_groups"]
        info["basis"] = (
            "Raw database equality vs primary parsed rows. Empty strings, NULL and numeric spellings can differ."
        )
        dump(out / folder / "summary.json", info)
        return info

    for folder, src, opts in [
        ("sql-primary", raw, plan),
        ("sql-mirror", mirror, plan.get("mirror", {})),
    ]:
        if src.get("format") == "sqlite" and (out / "profile.json").exists():
            attempt(
                folder, lambda src=src, opts=opts, folder=folder: check_duplicates(src, opts, folder)
            )

    def run_query(job, target):
        db = plan if raw.get("format") == "sqlite" else plan.get("mirror", {})
        if "source" not in db:
            raise ValueError("Queries need a real SQLite source or mirror")
        return query(db["source"], job, target)

    for i, job in enumerate(plan.get("queries", []), 1):
        name = f"query-{i:02}"
        attempt(name, lambda job=job, name=name: run_query(job, out / name))

    def draw(chart, name):
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as np
        import PIL
        from matrix import make_matrix

        report["runtime"].update(
            matplotlib=matplotlib.__version__, numpy=np.__version__, pillow=PIL.__version__
        )
        if chart.get("error") == "ci95":
            import scipy

            report["runtime"]["scipy"] = scipy.__version__
        spec = out / (name + ".json")
        chart = dict(chart)
        if "panel_width_mm" in plan:
            from compose import grid

            _, _, cell, density = grid(plan)
            chart.update(width_mm=cell, dpi=density)
        selection = chart.pop("query", None)
        if selection is not None:
            if type(selection) is not int or not 1 <= selection <= len(plan.get("queries", [])):
                raise ValueError("query needs a one-based SQL index")
            stage = f"query-{selection:02}"
            if report["stages"][stage]["status"] != "ok":
                raise ValueError("Cannot plot a failed SQL result")
            relative = stage + "/result-set.csv"
            evidence = read_json(out / stage / "result-set.json")
            if any(isinstance(v, str) and not v.strip() for row in evidence["records"] for v in row):
                raise ValueError("SQL empty string would be confused with NULL; label explicitly")
            opts = {"source": relative}
            fingerprint = digest(out / relative)
        else:
            opts = source_options(portable)
            fingerprint = raw.get("sha256")
        dump(spec, dict(**opts, case_id=plan.get("case_id"), chart=chart))
        target = out / name
        target.mkdir()
        try:
            with matplotlib.rc_context():
                if chart["type"] == "correlation":
                    result = make_matrix(spec, target)
                    if replay:
                        with TemporaryDirectory() as td, matplotlib.rc_context():
                            rerun = Path(td)
                            make_matrix(spec, rerun)
                            for f in target.iterdir():
                                if f.is_file() and digest(f) != digest(rerun / f.name):
                                    raise ValueError("Matrix replay mismatch: " + f.name)
                        result["render_replay"] = True
                else:
                    analyze(spec, target)
                    result = verify(spec, target, replay)
            if fingerprint != read_json(target / "manifest.json")["source_sha256"]:
                raise ValueError("Figure source fingerprint changed")
            from extras import gray_export

            gray_export(target)
            dump(target / "verification.json", result)
            return {
                "source": opts["source"],
                "verification": name + "/verification.json",
                "metrics": name + "/metrics.json",
                "figure": name + "/figure.png",
                "caption": name + "/report.md",
                "passed": result["passed"],
                "order_review": result.get("order_review", []),
                "warnings": result.get("warnings", []),
            }
        finally:
            plt.close("all")

    verified = []
    charts = plan.get("charts", [])
    for i, chart in enumerate(charts, 1):
        name = f"figure-{i:02}"
        if attempt(name, lambda chart=chart, name=name: draw(chart, name)):
            verified.append(name)
    if "panel_columns" in plan or "panel_width_mm" in plan or "panel_dpi" in plan:
        if len(verified) != len(charts):
            report["stages"]["panels"] = {
                "status": "skipped",
                "message": "Fix failed charts first. Panel letters must not shift.",
            }
        else:
            if "panel_width_mm" in plan or "panel_dpi" in plan:
                from compose import export

                attempt("panels", lambda: export(verified, out, plan))
            else:
                attempt("panels", lambda: panels(verified, out, plan["panel_columns"]))

    def check_inputs():
        for t, v in [(plan, raw), (plan.get("mirror", {}), mirror)]:
            if "source" in t and v.get("sha256") != digest(Path(t["source"])):
                raise ValueError("Missing or changed source: " + t["source"])
        if snapshot:
            for local, meta in [(portable, raw), (portable.get("mirror", {}), mirror)]:
                if "source" in local and digest(out / local["source"]) != meta.get("sha256"):
                    raise ValueError("Source snapshot differs from the analyzed data")
        return {"unchanged": True}

    attempt("source_recheck", check_inputs)
    report["status"] = "partial" if report["errors"] else "ok"
    save()
    dump(
        out / "inventory.json",
        {
            p.relative_to(out).as_posix(): digest(p)
            for p in sorted(out.rglob("*"))
            if p.is_file() and "__pycache__" not in p.parts
        },
    )
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument(
        "--no-replay", action="store_true", help="Skip the second render, keep primary verification"
    )
    args = parser.parse_args()
    try:
        result = run(args.plan, args.out, not args.no_replay)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
        sys.exit(2 if result["errors"] else 0)
    except (OSError, ValueError, TypeError, LookupError, ImportError, RuntimeError) as e:
        sys.exit(f"Study failed: {type(e).__name__}: {e}")
