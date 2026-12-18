"""Read small, static, local CSV/SQLite snapshots without changing their source."""

import argparse
import csv
import hashlib
import json
import math
import re
import sqlite3
from contextlib import closing
from decimal import Decimal, InvalidOperation
from pathlib import Path


def finite(value):
    """Finite binary64 measurement, not an identifier or Python numeric literal."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError("expected a decimal measurement")  # noqa: TRY004 - one conversion failure for all invalid cells
    if isinstance(value, str):
        value = value.strip()
        if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value):
            raise ValueError("not a decimal measurement")
    try:
        x = float(value)
        if not math.isfinite(x):
            raise ValueError("non-finite number")
        # Floats are already binary64. For original integers/decimal text, do not
        # invent zero by underflow or silently alias distinct large integers.
        if (
            not isinstance(value, float)
            and (x == 0 or abs(x) >= 2**53)
            and Decimal(value) != Decimal.from_float(x)
        ):
            raise ValueError("underflow to zero" if x == 0 else "loss of integer precision")
    except (OverflowError, InvalidOperation) as e:
        raise ValueError("outside the supported numeric range") from e
    return x


def digest(p):
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(131072), b""):
            h.update(chunk)
    return h.hexdigest()


def names(columns):
    if not isinstance(columns, (list, tuple)) or not all(isinstance(s, str) for s in columns):
        raise ValueError("expected an ordered list of field names")
    out = [s.strip() for s in columns]
    if not out or not all(out) or len(set(out)) != len(out) or any("\0" in s for s in out):
        raise ValueError("empty, NUL-containing or duplicated field name")
    return out


def _snapshot(p):
    if any(Path(str(p) + s).exists() for s in ("-wal", "-shm", "-journal")):
        raise ValueError("use a standalone SQLite snapshot, not a live database")


def _quoted(ident):
    return '"' + ident.replace('"', '""') + '"'


def _database(p, table):
    if sqlite3.sqlite_version_info < (3, 37):
        raise ValueError("SQLite 3.37+ required to distinguish ordinary tables")
    _snapshot(p)
    with closing(sqlite3.connect(p.as_uri() + "?mode=ro&immutable=1", uri=True)) as con:
        con.execute("PRAGMA query_only=ON")
        con.execute("PRAGMA trusted_schema=OFF")
        tables = [
            r[1]
            for r in con.execute("PRAGMA main.table_list")
            if r[0] == "main" and r[2] == "table" and not r[1].lower().startswith("sqlite_")
        ]
        if table is None and len(tables) == 1:
            table = tables[0]
        if table not in tables:
            raise ValueError("select a real table: " + repr(sorted(tables)))
        # Interpolate only identifiers selected from the catalog, double-quoted.
        ident = _quoted(table)
        schema = [
            {"name": r[1], "declared_type": r[2], "pk": r[5], "generated": r[6] in (2, 3)}
            for r in con.execute(f"PRAGMA main.table_xinfo({ident})")
            if r[6] != 1
        ]
        raw_fields = [r["name"] for r in schema]
        keys = [r["name"] for r in sorted(schema, key=lambda r: r["pk"]) if r["pk"]]
        # Nullable composite keys and NOCASE/RTRIM collations can otherwise tie
        # distinct rows. Keep duplicates, breaking numeric ties by storage class.
        order = keys + [s for s in raw_fields if s not in keys]
        sort = [_quoted(s) + " COLLATE BINARY" for s in order]
        sort.extend("typeof(" + _quoted(s) + ")" for s in order)
        sql = f"SELECT * FROM main.{ident} ORDER BY " + ", ".join(sort)
        cur = con.execute(sql)
        if [d[0] for d in cur.description] != raw_fields:
            raise ValueError("inconsistent SQLite schema")
        records = cur.fetchall()
    _snapshot(p)
    audit = {
        "sql": sql,
        "parameters": [],
        "schema": schema,
        "primary_key": keys,
        "sqlite_version": sqlite3.sqlite_version,
    }
    return table, raw_fields, order, records, audit


def _csv(p, expected, delimiter, no_header):
    if no_header and expected is None:
        raise ValueError("--no-header requires --columns")
    if not isinstance(delimiter, str) or len(delimiter) != 1 or delimiter in '\r\n\0"':
        raise ValueError("expected one non-quote field delimiter")
    records, lines, blanks = [], [], []
    raw_fields = expected if no_header else None
    header = None
    with p.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, delimiter=delimiter, strict=True)
        start = 1
        for row in reader:
            span = [start, reader.line_num]
            start = reader.line_num + 1
            if not row:  # Empty physical line only; quoted "" or ,,, are real records.
                blanks.append(span[0])
            elif raw_fields is None:
                raw_fields, header = row, span
            else:
                records.append(row)
                lines.append(span)
    if raw_fields is None:
        raise ValueError("missing CSV header")
    audit = {
        "encoding": "utf-8-sig",
        "delimiter": delimiter,
        "header_lines": header,
        "data_lines": lines,
        "blank_lines": blanks,
    }
    return raw_fields, records, audit


def _excel(path, sheet, expected, no_header):
    """Load one rectangular sheet. Reject ambiguous tabs and non-scalar table content."""

    def choose(tabs):
        if sheet is None and len(tabs) != 1:
            raise ValueError(f"Select an Excel sheet with table from {tabs}")
        if sheet is not None and sheet not in tabs:
            raise ValueError(f"No sheet {sheet!r} among {tabs}")
        return sheet if sheet is not None else tabs[0]

    if path.suffix.lower() == ".xls":
        import xlrd

        book = xlrd.open_workbook(str(path), on_demand=True)
        try:
            tabs = book.sheet_names()
            if sheet is None and len(tabs) > 1:
                tabs = [t for t in tabs if book.sheet_by_name(t).nrows > 0]
            name = choose(tabs)
            tab = book.sheet_by_name(name)
            rows = []
            for i in range(tab.nrows):
                if any(v not in (0, 1, 2, 6) for v in tab.row_types(i)):
                    raise ValueError(f"Excel row {i + 1}: convert dates, errors or flags explicitly")
                rows.append(tab.row_values(i))
            reader = "xlrd " + xlrd.__version__ + " (stored cell results)"
        finally:
            book.release_resources()
    else:
        import openpyxl

        book = openpyxl.load_workbook(path, read_only=True, data_only=False)
        try:
            name = choose(book.sheetnames)
            rows = []
            for i, line in enumerate(book[name].iter_rows(), 1):
                if any(
                    c.value is not None and (c.data_type not in ("n", "s", "inlineStr") or c.is_date)
                    for c in line
                ):
                    raise ValueError(
                        f"Excel row {i}: resolve formulas, dates, errors or flags explicitly"
                    )
                rows.append([c.value for c in line])
            reader = "openpyxl " + openpyxl.__version__
        finally:
            book.close()
    if not rows or (no_header and not expected):
        raise ValueError("Empty worksheet or headerless worksheet without columns")
    columns = expected if no_header else rows[0]
    data, numbers, blanks = [], [], []
    for i, row in enumerate(rows, 1):
        if i == 1 and not no_header:
            continue
        if all(v is None or v == "" for v in row):
            blanks.append(i)
            continue
        numbers.append(i)
        data.append(row)
    return (
        name,
        columns,
        data,
        {"reader": reader, "sheet": name, "data_rows": numbers, "blank_rows": blanks},
    )


def load(path, table=None, columns=None, numeric=(), delimiter=",", no_header=False):
    if type(no_header) is not bool:
        raise ValueError("no_header must be boolean")
    p = Path(path).resolve(strict=True)
    if not p.is_file():
        raise ValueError("expected regular file")
    before = digest(p)
    with p.open("rb") as f:
        db = f.read(16) == b"SQLite format 3\0"
    expected = names(columns) if columns is not None else None
    order = None
    excel = not db and p.suffix.lower() in (".xls", ".xlsx")
    if excel:
        if delimiter != ",":
            raise ValueError("delimiter is a text input option")
        table, raw_fields, records, audit = _excel(p, table, expected, no_header)
    elif db:
        if no_header or delimiter != ",":
            raise ValueError("CSV options on SQLite input")
        table, raw_fields, order, records, audit = _database(p, table)
    else:
        if table is not None or p.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
            raise ValueError("missing SQLite header")
        raw_fields, records, audit = _csv(p, expected, delimiter, no_header)
    fields = names(raw_fields)
    if expected is not None and fields != expected:
        raise ValueError("schema/order mismatch: " + repr(fields))
    numeric = set(numeric)
    if numeric.difference(fields):
        raise ValueError("unknown numeric fields: " + repr(sorted(numeric.difference(fields))))
    if digest(p) != before:
        raise ValueError("source changed during read")
    rows, issues = [], []
    for i, record in enumerate(records, 1):
        if len(record) != len(fields):
            raise ValueError(f"field count mismatch at data record {i}")
        row = {}
        for key, v in zip(fields, record):
            kind = reason = None
            if isinstance(v, bytes):
                raise TypeError(f"unexpected BLOB at data record {i}, field {key}")
            if v is None or (isinstance(v, str) and not v.strip()):
                kind = "missing"
            elif key in numeric or isinstance(v, float):
                try:
                    v = finite(v)
                except ValueError as e:
                    kind, reason = "invalid_numeric", str(e)
            if kind:
                issue = {"row": i, "column": key, "kind": kind, "value": None if v is None else str(v)}
                if reason:
                    issue["reason"] = reason
                issues.append(issue)
                v = None
            row[key] = v
        rows.append(row)
    if not rows:
        raise ValueError("no data rows")
    return {
        "source": p.name,
        "sha256": before,
        "table": table,
        "sort_columns": order,
        "raw_columns": raw_fields,
        "columns": fields,
        "rows": rows,
        "issues": issues,
        "row_count": len(rows),
        "numeric_columns": sorted(numeric),
        "format": "sqlite" if db else ("excel" if excel else "csv"),
        "audit": audit,
    }


def _columns(s):
    try:
        return names(next(csv.reader([s], strict=True), []))
    except (csv.Error, ValueError) as e:
        raise argparse.ArgumentTypeError(str(e)) from e


def main():
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("path")
    a.add_argument("--table")
    a.add_argument("--columns", type=_columns)
    a.add_argument("--numeric", type=_columns, default=())
    a.add_argument("--delimiter", default=",")
    a.add_argument("--no-header", action="store_true")
    try:
        print(json.dumps(load(**vars(a.parse_args())), ensure_ascii=False, allow_nan=False))
    except (ValueError, TypeError, csv.Error, OSError, sqlite3.Error) as e:
        a.exit(2, f"sourcecheck: {e}\n")


if __name__ == "__main__":
    main()
