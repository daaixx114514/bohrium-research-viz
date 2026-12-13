"""Check the actual result without generating or filling any answers."""

import argparse
import json
import re
import sys
from pathlib import Path

from sourcecheck import digest
from verify import read_json

TYPES = {
    "string": (str,),
    "array": (list,),
    "object": (dict,),
    "number": (int, float),
    "integer": (int,),
    "boolean": (bool,),
    "null": (type(None),),
}
ALIASES = {
    "list": "array",
    "dict": "object",
    "str": "string",
    "int": "integer",
    "float": "number",
    "bool": "boolean",
}


def check(case_path, result_path, evidence=None, files=()):
    case = read_json(case_path)
    result = read_json(result_path)
    root = result_path.resolve().parent
    errors, manual, paths, checked = [], [], [], []
    if not isinstance(result, dict) or not isinstance(case, dict):
        raise TypeError("case and result must be objects")
    if (
        "case_id" not in result
        or case.get("case_id") is None
        or type(case["case_id"]) != type(result["case_id"])
        or case["case_id"] != result["case_id"]
    ):
        errors.append("Missing or different case_id")

    def fields(value, required, properties, where):
        if not isinstance(value, dict):
            errors.append(f"{where} expects an object")
            return
        for key in required:
            if key not in value:
                errors.append(f"Missing {where}.{key}")
        for key, sub in properties.items():
            if key in value:
                visit(value[key], sub, f"{where}.{key}")

    def visit(v, spec, where):
        if isinstance(spec, str):
            name = ALIASES.get(spec.lower(), spec.lower())
            if name not in TYPES:
                manual.append(where + " descriptive text")
                return
            spec = {"type": name}
        if not isinstance(spec, dict):
            manual.append(where + " unrecognized constraint")
            return
        typ = spec.get("type")
        if typ is not None:
            opts = typ if isinstance(typ, list) else [typ]
            names = [ALIASES.get(str(k).lower(), str(k).lower()) for k in opts]
            if all(x in TYPES for x in names):
                if not any(type(v) in TYPES[x] for x in names):
                    errors.append(f"{where} expected {typ}, got {type(v).__name__}")
                    return
            else:
                manual.append(where + " unrecognized type")
        if "enum" in spec and not any(type(v) == type(c) and v == c for c in spec["enum"]):
            errors.append(where + " outside enum")
        if v is None and typ is not None:
            return
        if "items" in spec and isinstance(v, list):
            for i, item in enumerate(v):
                visit(item, spec["items"], f"{where}[{i}]")
        props = spec.get("properties", {})
        req = spec.get("required", [])
        if isinstance(req, bool):
            req = []
        if props or req or spec.get("additionalProperties") is False:
            fields(v, req, props, where)
            if isinstance(v, dict) and spec.get("additionalProperties") is False:
                for k in set(v) - set(props):
                    errors.append(f"Unexpected {where}.{k}")
        extra = set(spec) - {
            "type",
            "description",
            "title",
            "required",
            "properties",
            "items",
            "enum",
            "$schema",
        }
        if type(spec.get("additionalProperties")) == bool:
            extra.discard("additionalProperties")
        if extra:
            manual.append(where + " review: " + ", ".join(sorted(extra)))
        checked.append(where)

    contract = case.get("output_contract")

    def flat(spec):
        if isinstance(spec, list) and all(isinstance(k, str) for k in spec):
            fields(result, spec, {}, "$")
            checked.extend("$." + k for k in spec if k in result)
        elif isinstance(spec, list) and all(isinstance(k, dict) and "name" in k for k in spec):
            flat({k["name"]: {f: v for f, v in k.items() if f != "name"} for k in spec})
        elif isinstance(spec, dict):
            req = [
                k for k, v in spec.items() if not isinstance(v, dict) or v.get("required") is not False
            ]
            fields(result, req, spec, "$")
        else:
            manual.append("Review field definitions directly in case.json")

    if isinstance(contract, dict) and (
        "properties" in contract or "required" in contract or contract.get("type") == "object"
    ):
        visit(result, contract, "$")
    elif isinstance(contract, dict) and ("required_fields" in contract or "fields" in contract):
        for key in ("required_fields", "fields"):
            if key in contract:
                flat(contract[key])
        if set(contract) - {"fields", "required_fields"}:
            manual.append("Review remaining contract instructions")
    elif contract:
        flat(contract)
    else:
        manual.append("No machine-readable output_contract found")

    def confirm(base, name, sha=None):
        p = (base / name).resolve()
        if not p.is_relative_to(base) or not p.is_file() or not p.stat().st_size:
            errors.append(f"Missing, empty or out-of-scope evidence: {name}")
        elif sha is not None and digest(p) != sha:
            errors.append(f"Changed evidence: {name}")
        else:
            paths.append(str(p.relative_to(root)))

    def scan(value):
        if isinstance(value, dict):
            for child in value.values():
                scan(child)
        elif isinstance(value, list):
            for child in value:
                scan(child)
        elif isinstance(value, str) and re.fullmatch(
            r"[^\n\r:?#]+\.(?:png|svg|pdf|md|txt|sql|csv|tsv|json|py|xlsx|jpg|tif|html)",
            value,
            re.IGNORECASE,
        ):
            if (
                value.startswith(("/input/", "/app/work/"))
                or Path(value).is_absolute()
                and not Path(value).resolve().is_relative_to(root)
            ):
                manual.append("External reference: " + value)
            elif (root / value).is_file() or "/" in value or "\\" in value or " " not in value:
                confirm(root, value)
            else:
                manual.append("Potential reference: " + value)

    # Inspect file-bearing result fields. Source citations often name files outside output.
    for key, value in result.items():
        if re.search(
            r"file|artifact|path|figure|chart|deliverable|output|appendix|图表|附录|文件",
            key,
            re.IGNORECASE,
        ):
            scan(value)
    for path in files:
        confirm(root, path)
    if evidence:
        base = evidence.resolve()
        if not base.is_relative_to(root):
            raise ValueError("Evidence directory must be inside the output directory")
        inventory = read_json(base / "inventory.json")
        if not {"run.json", "plan.json", "source.json"} <= set(inventory):
            errors.append("Incomplete evidence inventory")
        for path, sha in inventory.items():
            confirm(base, path, sha)
        run = read_json(base / "run.json")
        if run.get("case_id") != case.get("case_id"):
            errors.append("Evidence case_id mismatch")
        if run["status"] != "ok":
            manual.append("Incomplete plan stages: " + str(run["errors"]))
            if str(result.get("status", "")).lower() in ("success", "ok", "complete", "completed"):
                errors.append("Unresolved failures conflict with claimed success")
    return {
        "status": "failed" if errors else ("review" if manual else "checked"),
        "errors": errors,
        "review": sorted(set(manual)),
        "fields_checked": len(set(checked)),
        "files_checked": len(set(paths)),
        "limits": "Only recognized constraints and selected file references checked. Review task-specific meaning and evidence.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", type=Path)
    parser.add_argument("result", type=Path)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--file", action="append", default=[])
    args = parser.parse_args()
    try:
        verdict = check(args.case, args.result, args.evidence, args.file)
        print(json.dumps(verdict, ensure_ascii=False, indent=2))
        sys.exit(2 if verdict["errors"] else (1 if verdict["review"] else 0))
    except (OSError, TypeError, ValueError, KeyError) as err:
        print("Cannot evaluate contract: " + str(err), file=sys.stderr)
        sys.exit(2)
