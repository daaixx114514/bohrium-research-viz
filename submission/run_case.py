"""Re-create a submission from a case directory and a declarative analysis recipe."""

import argparse
import copy
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIB = HERE if (HERE / "study.py").is_file() else HERE / "evidence" / "code"
sys.path.insert(0, str(LIB))
from analyze import dump
from deliver import check, pointer
from sourcecheck import digest
from study import run
from verify import read_json


def escape(s):
    return str(s).replace("~", "~0").replace("/", "~1")


def source_path(base, name):
    rel = Path(name)
    target = (base / rel).resolve(strict=True)
    if rel.is_absolute() or not target.is_relative_to(base) or not target.is_file():
        raise ValueError(f"Use an input-relative file path: {name}")
    return target


def figure(n):
    if type(n) != int or n <= 0:
        raise ValueError("Figures use indices starting at 1")
    return f"figure-{n:02d}"


def output_keys(keys, mode):
    result = {}
    for k in keys:
        if mode == "raw":
            result[k] = k
        elif mode == "integer" and re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.0+)?", k):
            result[k] = str(int(k.split(".")[0]))
        else:
            raise ValueError(f"Cannot use key mode {mode!r} for {k!r}. Keep raw identifiers.")
    if len(set(result.values())) != len(result):
        raise ValueError("Integer key collision. Keep raw identifiers.")
    return result


def fill(template, ev):
    inventory = read_json(ev / "inventory.json")
    links = {}
    cache = {}

    def read(name):
        if name not in inventory or not name.endswith(".json"):
            raise ValueError(f"Unrecorded data: {name}")
        if name not in cache:
            file = source_path(ev, name)
            if digest(file) != inventory[name]:
                raise ValueError("Changed input " + name)
            cache[name] = read_json(file)
        return cache[name]

    def mapped(name, ptr, key):
        value = pointer(read(name), ptr)
        if type(value) in (int, float):
            links[key] = [name, ptr]
        return value

    def build(obj, path):
        if isinstance(obj, list):
            return [build(v, path + "/" + str(i)) for i, v in enumerate(obj)]
        if not isinstance(obj, dict):
            return obj
        if set(obj) == {"$sources"}:
            if obj["$sources"] is not True:
                raise ValueError("$sources expects true")
            sources = []
            for name in ["source.json", "mirror-source.json"]:
                if name in inventory:
                    data = read(name)
                    sources.append(
                        data["source"] + (" [" + data["table"] + "]" if data.get("table") else "")
                    )
            for name in sorted(inventory):
                if name in {
                    "profile.json",
                    "issues.json",
                    "comparison.json",
                    "panels.json",
                    "run.json",
                } or name.endswith(
                    (
                        "/query.sql",
                        "/result-set.json",
                        "/metrics.json",
                        "/plot-data.csv",
                        "/verification.json",
                    )
                ):
                    sources.append("evidence/" + name)
            return sources
        if set(obj) == {"$text"}:
            parts = obj["$text"]
            if not isinstance(parts, list) or not parts:
                raise ValueError(
                    "$text requires a nonempty list of strings, captions or data references"
                )
            chunks = []
            for part in parts:
                if isinstance(part, str):
                    chunks.append(part)
                elif isinstance(part, dict) and set(part) == {"$caption"}:
                    chunks.append(build(part, path))
                elif isinstance(part, dict) and set(part) == {"$ref"}:
                    name, sel = part["$ref"]
                    value = pointer(read(name), sel)
                    if type(value) not in (str, int, float):
                        raise ValueError(f"Cannot insert a missing value or object at {sel}")
                    chunks.append(format(value, ".7g") if type(value) == float else str(value))
                else:
                    raise ValueError("Invalid $text component")
            return "".join(chunks)
        if set(obj) == {"$ref"}:
            name, selector = obj["$ref"]
            return mapped(name, selector, path)
        if set(obj) == {"$caption"}:
            tile = obj["$caption"]
            name = "panels.md" if tile == "panels" else figure(tile) + "/report.md"
            if name not in inventory:
                raise ValueError("Missing caption")
            text = source_path(ev, name).read_text(encoding="utf8")
            return text.strip() if tile == "panels" else text.split("\n\n")[1]
        if "$groups" in obj:
            if set(obj) - {"$groups", "fields", "group", "keys"}:
                raise ValueError("Unknown grouping option")
            name = figure(obj["$groups"]) + "/metrics.json"
            m = read(name)
            root = "/groups"
            if "category_order" in m:
                group = obj.get("group", "All")
                root += "/" + escape(group) + "/by_category"
            elif "group" in obj:
                raise ValueError("group is only for nested categorical data")
            if not obj.get("fields"):
                raise ValueError("Select fields explicitly")
            if root == "/groups" and "groups" not in m:
                raise ValueError(
                    "No grouped fields on this chart. For matrices select /cells through $ref."
                )
            names = output_keys(pointer(m, root), obj.get("keys", "raw"))
            for name1, fields in pointer(m, root).items():
                for selector in obj["fields"].values():
                    try:
                        pointer(fields, "/" + selector)
                    except (KeyError, TypeError, ValueError, IndexError) as ex:
                        raise ValueError(
                            f"Missing {selector!r} in {name}, group {name1}. Available fields: {list(fields)}"
                        ) from ex
            return {
                names[g]: {
                    alias: mapped(
                        name,
                        root + "/" + escape(g) + "/" + selector,
                        path + "/" + escape(names[g]) + "/" + escape(alias),
                    )
                    for alias, selector in obj["fields"].items()
                }
                for g in pointer(m, root)
            }
        if any(k.startswith("$") for k in obj):
            raise ValueError(f"Unsupported directive at {path}")
        return {k: build(v, path + "/" + escape(k)) for k, v in obj.items()}

    return build(template, ""), links


def precise_result(path, result):
    """Keep full round-trip accuracy and display six significant figures on measured floats."""

    def encode(value, depth=0):
        if type(value) is float:
            text = json.dumps(value, allow_nan=False)
            head, sep, exp = text.partition("e")
            length = len(head.replace(".", "").lstrip("-0")) or 1
            if length < 6:
                if "." not in head:
                    head += "."
                head += "0" * (6 - length)
            return head + sep + exp
        if isinstance(value, (dict, list)) and value:
            if isinstance(value, dict):
                opening, closing = "{", "}"
                items = [
                    json.dumps(str(k), ensure_ascii=False) + ": " + encode(v, depth + 1)
                    for k, v in value.items()
                ]
            else:
                opening, closing = "[", "]"
                items = [encode(v, depth + 1) for v in value]
            pad = "  " * depth
            return opening + "\n" + ",\n".join(pad + "  " + v for v in items) + "\n" + pad + closing
        return json.dumps(value, ensure_ascii=False, allow_nan=False)

    text = encode(result)
    if json.loads(text) != result:
        raise ValueError("Number serialization changed a value")
    path.write_text(text + "\n", encoding="utf8")


def input_scope(recipe, ev):
    if "text_sources" not in recipe:
        return True
    return recipe["text_sources"] == {
        role: read_json(ev / name)["sha256"]
        for role, name in (("primary", "source.json"), ("mirror", "mirror-source.json"))
        if (ev / name).is_file()
    }


def current_limits(ev, recipe):
    """Rebuild design cautions from chart semantics without assuming new data have the old effects."""
    parts = []
    zh = recipe["charts"][0].get("language", "zh") == "zh"
    for index, c in enumerate(recipe["charts"], 1):
        m = read_json(ev / f"figure-{index:02d}/metrics.json")
        if "pooled" in m:
            r = m["pooled"]["pearson_r"]
            if r is not None:
                sign = "正" if r > 0 else ("负" if r < 0 else "零")
                parts.append(
                    f"本次合并 Pearson r 为{sign}（{r:.5g}）。合并结果混合组内和组间差异，应分别解释。"
                    if zh
                    else f"Pooled Pearson r = {r:.5g}. Separate within-group associations from differences among groups."
                )
        if c.get("error") in ("sem", "ci95"):
            parts.append(
                "标准误或区间的推断以观测相互独立为前提。"
                if zh
                else "Standard errors and intervals assume independent observations."
            )
        if "category_order" in m:
            parts.append(
                "组间分布不能直接作为同一个体的纵向轨迹。"
                if zh
                else "Group distributions do not establish individual trajectories."
            )
    parts.append(
        "仅作描述性比较。输入已更新，原数据的补充说明已停用，需按新数据核实研究设计与适用范围。"
        if zh
        else "Descriptive only. Input changed. Recheck the study design before reusing previous comments."
    )
    return " ".join(dict.fromkeys(parts))


def assemble(case, recipe, ev, report):
    spec = recipe["result"]
    if not input_scope(recipe, ev):
        spec = copy.deepcopy(spec)
        if "limitations" in spec:
            spec["limitations"] = current_limits(ev, recipe)
        if "caption" in spec:
            spec["caption"] = {"$caption": "panels" if len(recipe["charts"]) > 1 else 1}
    result, links = fill(spec, ev)
    if not isinstance(result, dict):
        raise TypeError("result must be an object")
    result["case_id"] = case["case_id"]
    if report["status"] != "ok":
        result.update(status="partial", failed_stages=report["errors"])
    return result, links


def review(casefile, out, recipe):
    ev = out / "evidence"
    case = read_json(casefile)
    result = read_json(out / "result.json")
    links = read_json(out / "links.json")
    verdict = check(casefile, out / "result.json", ev, links=links or None)
    expected, matched = assemble(case, recipe, ev, read_json(ev / "run.json"))
    if "text_sources" in recipe:
        verdict["commentary_scope"] = (
            "original" if input_scope(recipe, ev) else "regenerated_for_changed_inputs"
        )
    if result != expected:
        verdict["errors"].append("Final result differs from recipe and evidence")
    if links != matched:
        verdict["errors"].append("Numeric bindings differ from recipe")
    for role, spec in [("primary", recipe), ("mirror", recipe.get("mirror"))]:
        if spec is None:
            continue
        origin = source_path(casefile.parent, spec["source"])
        src = read_json(ev / ("source.json" if role == "primary" else "mirror-source.json"))
        if digest(origin) != src["sha256"]:
            verdict["errors"].append("Input changed: " + role)
    source_plan = read_json(ev / "plan.json")
    job = {k: v for k, v in recipe.items() if k not in ("result", "verify_exports", "text_sources")}
    job = copy.deepcopy(job)
    job["case_id"] = case["case_id"]
    for role, opts in [("primary", job), ("mirror", job.get("mirror"))]:
        if opts:
            original = source_path(casefile.parent, opts["source"])
            opts["source"] = (
                ("inputs/" + role + "/" + original.name) if job.get("snapshot", True) else str(original)
            )
    if job != source_plan:
        verdict["errors"].append("Recipe no longer matches executed plan")
    if verdict["errors"]:
        verdict["status"] = "failed"
    return verdict


def execute(inputs, out, recipe_file):
    inputs = inputs.resolve(strict=True)
    out = out.resolve()
    casefile = inputs / "case.json"
    case = read_json(casefile)
    recipe = read_json(recipe_file)
    if not isinstance(recipe.get("result"), dict):
        raise TypeError("Add a result object matching the case output contract")
    job = copy.deepcopy(
        {k: v for k, v in recipe.items() if k not in ("result", "verify_exports", "text_sources")}
    )
    job["case_id"] = case["case_id"]
    for obj in [job] + ([job["mirror"]] if "mirror" in job else []):
        obj["source"] = str(source_path(inputs, obj["source"]))
    out.mkdir(exist_ok=True, parents=True)
    if any(out.iterdir()):
        raise ValueError("Choose an empty output directory")
    dump(out / "recipe.json", recipe)
    shutil.copyfile(Path(__file__), out / "run_case.py")
    (out / "REPLAY.txt").write_text(
        "From this folder use the same Python environment as evidence/run.json.\n"
        "python -B run_case.py INPUT_DIR NEW_OUTPUT_DIR\n"
        "python -B run_case.py INPUT_DIR . --check\n",
        encoding="utf8",
    )
    ev = out / "evidence"
    try:
        with tempfile.TemporaryDirectory() as td:
            jobfile = Path(td) / "job.json"
            dump(jobfile, job)
            report = run(jobfile, ev)
        result, links = assemble(case, recipe, ev, report)
        dump(out / "links.json", links)
        precise_result(out / "result.json", result)
        quality = None
        if recipe.get("verify_exports") and not report["errors"]:
            from acceptance import accept

            quality = accept(out, recipe)
        verdict = review(casefile, out, recipe)
        if quality:
            verdict["quality"] = quality
            if quality.get("group_counts_and_means", {}).get("review"):
                verdict["review"].append(quality["group_counts_and_means"]["review"])
                if not verdict["errors"]:
                    verdict["status"] = "review"
            if quality["export"].get("review"):
                verdict["review"].append(quality["export"]["review"])
                if not verdict["errors"]:
                    verdict["status"] = "review"
        if verdict["errors"] and result.get("status") in ("ok", "success", "completed", "complete"):
            result.update(status="partial", validation_errors=verdict["errors"])
            dump(out / "result.json", result)
        if report["errors"]:
            verdict["status"] = "failed"
        dump(out / "review.json", verdict)
        return verdict
    except Exception as exc:  # noqa: BLE001 - retain completed evidence and an honest partial status
        problem = f"{type(exc).__name__}: {exc}"
        if (ev / "run.json").exists():
            stages = read_json(ev / "run.json")["stages"]
            problem += " " + str({k: v.get("message") for k, v in stages.items() if v["status"] != "ok"})
        partial = read_json(out / "result.json") if (out / "result.json").exists() else {}
        partial.update(case_id=case["case_id"], status="partial", failure=problem)
        dump(out / "result.json", partial)
        verdict = {"status": "failed", "errors": [problem], "review": []}
        dump(out / "review.json", verdict)
        return verdict


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("inputs", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--recipe", type=Path, default=HERE / "recipe.json")
    p.add_argument("--check", action="store_true")
    a = p.parse_args()
    try:
        if a.check:
            verdict = review(
                a.inputs.resolve() / "case.json", a.output.resolve(), read_json(a.output / "recipe.json")
            )
        else:
            verdict = execute(a.inputs, a.output, a.recipe)
        print(json.dumps(verdict, ensure_ascii=False, indent=2))
        sys.exit({"checked": 0, "review": 1, "failed": 2}[verdict["status"]])
    except Exception as e:  # noqa: BLE001 - CLI boundary
        sys.exit(f"Check failed: {type(e).__name__}: {e}")
