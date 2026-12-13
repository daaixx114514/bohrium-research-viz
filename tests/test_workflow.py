"""Offline synthetic checks for the batch workflow. Tests never contact a scoring service."""

import csv
import hashlib
import sqlite3
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "submission"))
from analyze import analyze, dump
from audit import catalog
from deliver import check
from extras import ordered, tick_names
from study import run
from verify import SVG, read_json, verify


class Workflow(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.base = Path(td.name)
        self.data = self.base / "sample.csv"
        self.db = self.base / "sample.sqlite"
        self.out = self.base / "evidence"
        self.plan = self.base / "plan.json"
        self.result = self.base / "result.json"
        self.case = self.base / "case.json"
        self.rows = [
            (1, 2, "A"),
            (3, 4, "A"),
            (3, 4, "A"),
            (7, 8, "B"),
            (14, 15, "B"),
            (14, None, "B"),
            (100, 101, "A"),
            (3, 6, "B"),
        ]
        with self.data.open("w", newline="", encoding="utf8") as f:
            w = csv.writer(f)
            w.writerow(["day", "signal", "arm"])
            w.writerows(self.rows)
        conn = sqlite3.connect(self.db)
        conn.execute("CREATE TABLE readings (day INTEGER, signal REAL, arm TEXT)")
        conn.executemany("INSERT INTO readings VALUES (?,?,?)", self.rows)
        conn.commit()
        conn.close()
        self.cfg = {
            "case_id": "sample",
            "source": "sample.csv",
            "numeric": ["day", "signal"],
            "mirror": {"source": "sample.sqlite", "table": "readings"},
        }

    def study(self, **kwargs):
        dump(self.plan, dict(**self.cfg, **kwargs))
        return run(self.plan, self.out)

    def single(self, **opts):
        dump(self.plan, {"source": "sample.csv", "chart": opts})
        self.out.mkdir()
        analyze(self.plan, self.out)
        verify(self.plan, self.out)
        return read_json(self.out / "metrics.json")

    def test_source_and_order(self):
        self.assertEqual(catalog(self.db)["readings"][0]["name"], "day")
        info = self.study(
            charts=[{"type": "bar", "x": "day", "y": "signal", "error": "sem"}],
            queries=[
                {
                    "sql": "SELECT day,COUNT(signal) AS n,AVG(signal) AS average FROM readings WHERE day>=? GROUP BY day ORDER BY day",
                    "params": [3],
                }
            ],
        )
        self.assertEqual(info["status"], "ok", info)
        self.assertEqual(info["stages"]["source"]["result"]["duplicate_rows_retained"], 1)
        self.assertTrue(read_json(self.out / "comparison.json")["equal"])
        self.assertEqual(read_json(self.out / "query-01/result-set.json")["records"][0], [3, 3, 14 / 3])
        m = read_json(self.out / "figure-01/metrics.json")
        self.assertEqual(m["category_order"], ["1", "3", "7", "14", "100"])
        self.assertAlmostEqual(m["groups"]["All"]["by_category"]["3"]["error_half_width"], 2 / 3)
        self.assertIsNone(m["groups"]["All"]["by_category"]["14"]["error_half_width"])
        self.assertEqual(m["excluded_rows"], 1)
        self.assertTrue(read_json(self.out / "figure-01/verification.json")["render_replay"])

    def test_exact_order(self):
        self.assertEqual(ordered(["z", "a"], ["z", "a"])[0], ["z", "a"])
        with self.assertRaises(ValueError):
            ordered(["z", "a"], ["z", "z"])
        keys, rule = ordered(["1.0", "1", "02", "0", "-1", "1e-1", "100"])
        self.assertEqual(tick_names(keys, rule), ["-1", "0", "1e-1", "1", "1.0", "02", "100"])

    def test_constant_and_ranks(self):
        data = "a,b,c\n1,2,5\n1,2,5\n2,1,5\n3,bad,5\n4,,5\n"
        self.data.write_text(data, encoding="utf8")
        self.cfg.pop("mirror")
        self.cfg["numeric"] = ["a", "b", "c"]
        r = self.study(charts=[{"type": "correlation", "method": "spearman", "fields": ["a", "b", "c"]}])
        self.assertEqual(r["status"], "ok", r)
        cells = read_json(self.out / "figure-01/metrics.json")["cells"]
        self.assertAlmostEqual(cells[1]["coefficient"], -1.0)
        self.assertEqual(cells[1]["n"], 3)
        self.assertEqual(cells[2]["status"], "constant")
        self.assertIsNone(cells[2]["coefficient"])

    def test_panels_ols_and_pdf(self):
        r = self.study(
            charts=[
                {"type": "scatter", "x": "day", "y": "signal", "group": "arm", "fit": "ols"},
                {"type": "boxplot", "x": "arm", "y": "signal", "category_order": ["B", "A"]},
            ],
            panel_columns=2,
        )
        self.assertEqual(r["status"], "ok", r)
        m = read_json(self.out / "figure-01/metrics.json")["groups"]["A"]
        self.assertAlmostEqual(m["ols"]["slope"], 1)
        self.assertAlmostEqual(m["ols"]["intercept"], 1)
        self.assertAlmostEqual(m["ols"]["r_squared"], 1)
        self.assertEqual(m["overlapping_records"], 1)
        self.assertEqual(read_json(self.out / "figure-02/metrics.json")["category_order"], ["B", "A"])
        self.assertTrue((self.out / "panels.png").exists())
        self.assertIn(b"/FontFile2", (self.out / "figure-01/figure.pdf").read_bytes())

    def test_confidence_limits(self):
        try:
            __import__("scipy")
        except ImportError:
            self.skipTest("SciPy only needed for the t interval")
        self.data.write_text("g,y\na,1\na,3\nb,2\n", encoding="utf8")
        m = self.single(type="bar", x="g", y="y", error="ci95", dpi=600)
        stats = m["groups"]["All"]["by_category"]
        self.assertAlmostEqual(stats["a"]["error_half_width"], 12.706204736, places=6)
        self.assertIsNone(stats["b"]["error_half_width"])
        self.assertEqual(read_json(self.out / "manifest.json")["dpi"], 600)

    def test_partial_retains_verified_charts(self):
        r = self.study(
            charts=[{"type": "line", "x": "day", "y": "signal"}, {"type": "histogram", "x": "signal"}],
            panel_columns=2,
            queries=[{"sql": "DELETE FROM readings"}],
        )
        self.assertEqual(r["errors"], ["query-01", "figure-01"])
        self.assertEqual(r["stages"]["panels"]["status"], "skipped")
        self.assertTrue((self.out / "figure-02/verification.json").exists())
        self.assertFalse((self.out / "panels.png").exists())
        self.assertEqual(r["stages"]["source_recheck"]["status"], "ok")

    def test_difference_not_deduplicated(self):
        with self.data.open("a", encoding="utf8") as f:
            f.write("3,4,A\n")
        r = self.study()
        self.assertEqual(r["errors"], ["comparison"])
        report = read_json(self.out / "comparison.json")
        self.assertFalse(report["equal"])
        self.assertEqual(report["primary_only"]["count"], 1)

    def test_delivery_guard(self):
        self.study()
        dump(
            self.case,
            {
                "case_id": "sample",
                "output_contract": {
                    "type": "object",
                    "properties": {
                        "case_id": {"type": "string"},
                        "figures": {"type": "array", "items": {"type": "string"}},
                        "nested": {
                            "type": "object",
                            "required": ["n"],
                            "properties": {"n": {"type": "integer"}},
                        },
                    },
                    "required": ["nested", "figures"],
                },
            },
        )
        dump(
            self.result, {"case_id": "sample", "figures": ["evidence/profile.json"], "nested": {"n": 8}}
        )
        self.assertEqual(check(self.case, self.result, self.out)["status"], "checked")
        dump(self.result, {"case_id": "other", "figures": ["missing.png"], "nested": {"n": True}})
        (self.out / "profile.json").write_text("{}", encoding="utf8")
        issues = check(self.case, self.result, self.out)["errors"]
        self.assertGreaterEqual(len(issues), 4, issues)
        self.result.write_text('{"case_id":1,"case_id":2}', encoding="utf8")
        with self.assertRaises(ValueError):
            check(self.case, self.result)

    def test_caption_language_and_legend(self):
        self.single(
            type="bar",
            x="day",
            y="signal",
            group="arm",
            group_label="Trial arm",
            language="zh",
            error="sem",
        )
        legend = ET.parse(self.out / "figure.svg").find(".//*[@id='legend_1']")
        self.assertIn("Trial arm", "".join(legend.itertext()))
        caption = (self.out / "report.md").read_text(encoding="utf8").split("\n\n")[1]
        self.assertIn("均值标准误", caption)
        self.assertIn("Trial arm", caption)

    def test_tick_mutation(self):
        self.single(type="scatter", x="day", y="signal")
        path = self.out / "figure.svg"
        svg = ET.parse(path)
        axis = svg.find(".//*[@id='xtick_1']//" + SVG + "text")
        axis.text = "54321"
        svg.write(path, encoding="utf8")
        manifest = read_json(self.out / "manifest.json")
        manifest["artifacts"][path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
        dump(self.out / "manifest.json", manifest)
        with self.assertRaisesRegex(ValueError, "numeric tick"):
            verify(self.plan, self.out)

    def test_replay_detects_wrong_png(self):
        self.single(type="scatter", x="day", y="signal")
        from PIL import Image

        path = self.out / "figure.png"
        with Image.open(path) as img:
            tmp = img.convert("RGB")
        tmp.putpixel((0, 0), (3, 4, 5))
        tmp.save(path, dpi=(300, 300))
        manifest = read_json(self.out / "manifest.json")
        manifest["artifacts"][path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
        dump(self.out / "manifest.json", manifest)
        with self.assertRaisesRegex(ValueError, "Render replay mismatch"):
            verify(self.plan, self.out, True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
