"""Describe actual source records and execute explicit read-only analyses on static snapshots."""

import csv
import json
import re
import sqlite3
import statistics as st
from collections import Counter
from contextlib import closing
from pathlib import Path

from analyze import dump, summary
from sourcecheck import _snapshot, digest, finite, load

SOURCE_KEYS = ("source", "table", "columns", "header", "delimiter")


def source_options(plan):
    return {k: plan[k] for k in SOURCE_KEYS if k in plan}


def read(spec):
    return load(
        spec["source"],
        spec.get("table"),
        spec.get("columns"),
        delimiter=spec.get("delimiter", ","),
        no_header=not spec.get("header", True),
    )


def profile(raw, numeric, out):
    fields, rows = raw["columns"], raw["rows"]
    if not isinstance(numeric, list) or len(set(numeric)) != len(numeric) or set(numeric) - set(fields):
        raise ValueError("numeric must list distinct known measurement fields")
    issues = list(raw["issues"])
    stats = {}
    for k in fields:
        known = [r[k] for r in rows if r[k] is not None]
        counts = Counter(known)
        field = stats[k] = {"missing": len(rows) - len(known), "distinct_raw": len(counts)}
        if k in numeric:
            valid = []
            for i, r in enumerate(rows, 1):
                if r[k] is None:
                    continue
                try:
                    valid.append(finite(r[k]))
                except ValueError as err:
                    issues.append(
                        {
                            "row": i,
                            "column": k,
                            "value": str(r[k]),
                            "kind": "invalid_numeric",
                            "reason": str(err),
                        }
                    )
            field.update(summary(valid), invalid=len(known) - len(valid), zero_count=valid.count(0))
            if len(valid) >= 2:
                q1, _, q3 = st.quantiles(valid, n=4, method="inclusive")
                field.update(q1=q1, q3=q3)
        elif len(counts) <= 30:
            field["counts"] = [{"value": v, "n": n} for v, n in counts.most_common()]
    repeats = Counter(tuple(r[c] for c in fields) for r in rows)
    report = {
        "rows": len(rows),
        "duplicate_rows_retained": len(rows) - len(repeats),
        "duplicate_groups": sum(n > 1 for n in repeats.values()),
        "rows_in_duplicate_groups": sum(n for n in repeats.values() if n > 1),
        "distinct_rows": len(repeats),
        "columns": stats,
        "rules": [
            "Empty or whitespace-only cells and SQL NULL are missing. Treat other tokens according to the dictionary.",
            "Declared measurements use finite binary64. Quartiles are inclusive, SD uses n−1.",
            "Identical records retained. No imputation, outlier removal or unit changes.",
        ],
    }
    dump(out / "profile.json", report)
    dump(out / "issues.json", issues)
    dump(out / "source.json", {k: v for k, v in raw.items() if k != "rows"})
    return {
        "rows": len(rows),
        "duplicate_rows_retained": report["duplicate_rows_retained"],
        "issues": len(issues),
    }


def reconcile(left, right, numeric, aliases):
    """Compare full mapped records with multiplicity, not independently sorted columns."""
    cols = left["columns"]
    mapped = [aliases.get(c, c) for c in cols]
    if set(aliases) - set(cols) or len(set(mapped)) != len(cols) or set(mapped) != set(right["columns"]):
        raise ValueError(
            "Mirror fields differ. Supply a one-to-one map or reconcile explicit projections separately."
        )

    def token(value, number):
        if value is None:
            return ("null", None)
        if number:
            try:
                return ("number", finite(value))
            except ValueError:
                return ("invalid", str(value))
        return ("text", str(value))

    def as_counter(raw, names):
        return Counter(
            tuple(token(row[k], src in numeric) for src, k in zip(cols, names)) for row in raw["rows"]
        )

    a, b = as_counter(left, cols), as_counter(right, mapped)

    def tell(diff):
        return {
            "count": sum(diff.values()),
            "examples": [
                {"values": dict(zip(cols, key)), "copies": n} for key, n in diff.most_common(5)
            ],
        }

    return {
        "equal": a == b,
        "primary_sha256": left["sha256"],
        "mirror_sha256": right["sha256"],
        "primary_rows": left["row_count"],
        "mirror_rows": right["row_count"],
        "map": dict(zip(cols, mapped)),
        "numeric": numeric,
        "primary_only": tell(a - b),
        "mirror_only": tell(b - a),
    }


def exact_columns(con, sql):
    # In older SQLite a misspelled double-quoted column can evaluate as literal
    # text. Guard the whitespace ambiguity even where setconfig is unavailable.
    if hasattr(con, "setconfig") and hasattr(sqlite3, "SQLITE_DBCONFIG_DQS_DML"):
        con.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)
    if '"' not in sql:
        return
    schema = set()
    for (name,) in con.execute("SELECT name FROM sqlite_schema WHERE type IN ('table','view')"):
        schema.add(name)
        schema.update(r[0] for r in con.execute("SELECT name FROM pragma_table_xinfo(?)", (name,)))
    tokens = re.findall(
        r"""'(?:(?:'')|[^'])*'|--[^\n]*|/\*.*?\*/|"(?:""|[^"])*" """.strip(), sql, re.DOTALL
    )
    for token in tokens:
        if not token.startswith('"'):
            continue
        key = token[1:-1].replace('""', '"')
        if key in schema:
            continue
        near = sorted(
            n for n in schema if n.strip().lower() == key.strip().lower() and n.lower() != key.lower()
        )
        if near:
            raise ValueError(
                f"Ambiguous SQL identifier {key!r}. Preserve whitespace, use the exact name {near!r} or an unambiguous alias"
            )


def multiplicity(snapshot, db, folder):
    """Count raw SQL duplicates with exact field names, including trailing spaces."""
    from sourcecheck import _quoted

    columns = ", ".join("src." + _quoted(n) + " COLLATE BINARY" for n in snapshot["raw_columns"])
    table = _quoted(snapshot["table"])
    sql = (
        f"WITH copies AS (SELECT COUNT(*) AS k FROM main.{table} AS src GROUP BY {columns}) "
        "SELECT SUM(k) AS n,COUNT(*) AS distinct_rows,SUM(k>1) AS duplicate_groups, "
        "SUM(k-1) AS extra_rows,SUM(CASE WHEN k>1 THEN k ELSE 0 END) AS rows_in_groups FROM copies"
    )
    query(
        db,
        {"sql": sql, "purpose": "Complete raw database rows, BINARY collation, including duplicates"},
        folder,
    )
    info = json.loads((folder / "result-set.json").read_text(encoding="utf8"))
    return dict(zip(info["columns"], info["records"][0]))


def query(db, job, target):
    path = Path(db).resolve(strict=True)
    if set(job) - {"sql", "params", "purpose"}:
        raise ValueError("Unknown SQL option")
    sql = job["sql"]
    params = job.get("params", [])
    if not isinstance(params, (list, dict)):
        raise TypeError("params must be a list or object")
    if sql.lstrip().split(None, 1)[0].upper() not in {"SELECT", "WITH"}:
        raise ValueError("Only a single read-only SELECT or WITH query is supported")
    _snapshot(path)
    sha = digest(path)
    target.mkdir()
    (target / "query.sql").write_text(sql + "\n", encoding="utf8")
    dump(target / "parameters.json", params)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as con:
        con.execute("PRAGMA query_only=ON")
        con.execute("PRAGMA trusted_schema=OFF")
        exact_columns(con, sql)
        allowed = {
            sqlite3.SQLITE_SELECT,
            sqlite3.SQLITE_READ,
            sqlite3.SQLITE_FUNCTION,
            sqlite3.SQLITE_RECURSIVE,
        }
        con.set_authorizer(
            lambda action, *args: sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY
        )
        ticks = 0

        def limit():
            nonlocal ticks
            ticks += 1
            return int(ticks > 5000)

        con.set_progress_handler(limit, 10000)
        cur = con.execute(sql, params)
        names = [x[0] for x in cur.description]
        if len(set(names)) != len(names):
            raise ValueError("Duplicate result field, add an alias")
        rows = cur.fetchmany(100001)
        if len(rows) > 100000:
            raise ValueError("Over 100000 rows, narrow or aggregate the query")
    _snapshot(path)
    if digest(path) != sha:
        raise ValueError("SQLite snapshot changed during query")
    result = {
        "source": path.name,
        "sha256": sha,
        "purpose": job.get("purpose"),
        "sql": sql,
        "params": params,
        "row_count": len(rows),
        "columns": names,
        "sqlite": sqlite3.sqlite_version,
    }
    dump(target / "result-set.json", dict(**result, records=rows))
    with (target / "result-set.csv").open("w", newline="", encoding="utf8") as f:
        writer = csv.writer(f)
        writer.writerow(names)
        writer.writerows(rows)
    return {"row_count": len(rows), "sha256": sha, "columns": names}


def catalog(path):
    """Report only real snapshot tables and their columns. Does not convert a CSV into a database."""
    p = Path(path).resolve(strict=True)
    _snapshot(p)
    if sqlite3.sqlite_version_info < (3, 37):
        raise ValueError("SQLite 3.37+ needed")
    with closing(sqlite3.connect(p.as_uri() + "?mode=ro&immutable=1", uri=True)) as con:
        con.execute("PRAGMA query_only=ON")
        con.execute("PRAGMA trusted_schema=OFF")
        return {
            r[1]: [
                {"name": c[1], "type": c[2], "primary_key_order": c[5]}
                for c in con.execute("SELECT * FROM pragma_table_xinfo(?)", (r[1],))
            ]
            for r in con.execute("PRAGMA main.table_list")
            if r[0] == "main" and r[2] == "table" and not r[1].lower().startswith("sqlite_")
        }


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(
        description="Inspect a static SQLite catalog without writing to the database."
    )
    ap.add_argument("database", type=Path)
    print(json.dumps(catalog(ap.parse_args().database), ensure_ascii=False, indent=2))
