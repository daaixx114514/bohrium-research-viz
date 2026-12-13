"""Synthetic consistency checks with deliberately REHASHED corruptions. No network."""

import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "submission"))
from analyze import analyze
from verify import SVG, verify


class Evidence(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.out = self.home / "out"
        self.out.mkdir()
        self.sp = self.home / "spec.json"

    def make(self, chart, data=None):
        if data is not None:
            (self.home / "input.csv").write_text(data, encoding="utf-8")
        self.sp.write_text(
            json.dumps({"source": "input.csv" if data else "input.db", "chart": chart}), encoding="utf-8"
        )
        analyze(self.sp, self.out)
        return verify(self.sp, self.out)

    def reject(self, filename, update, message):
        p = self.out / filename
        mp = self.out / "manifest.json"
        original, before = p.read_bytes(), mp.read_bytes()
        try:
            if filename.endswith(".json"):
                obj = json.loads(original)
                update(obj)
                p.write_text(json.dumps(obj), encoding="utf-8")
            elif filename.endswith(".svg"):
                obj = ET.fromstring(original)
                update(obj)
                ET.ElementTree(obj).write(p, encoding="utf-8")
            else:
                p.write_bytes(update(original))
            self.assertNotEqual(p.read_bytes(), original)
            if p != mp:
                manifest = json.loads(before)
                manifest["artifacts"][filename] = hashlib.sha256(p.read_bytes()).hexdigest()
                mp.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, message):
                verify(self.sp, self.out)
        finally:
            p.write_bytes(original)
            mp.write_bytes(before)

    def test_shifted_point_and_omitted_hash(self):
        v = self.make({"type": "scatter", "x": "input", "y": "output"}, "input,output\n1,2\n2,4\n3,7\n")
        self.assertEqual(v["svg_geometry"]["vertices"], 3)

        def moved(root):
            mark = root.find(".//*[@id='svgmark-0']//" + SVG + "use")
            mark.set("x", str(float(mark.get("x")) + 5))

        self.reject("figure.svg", moved, "SVG coordinate mismatch")
        self.reject(
            "figure.svg",
            lambda root: root.find(".//*[@id='axes_1']").set("transform", "translate(5,0)"),
            "transformed",
        )
        self.reject("metrics.json", lambda m: m["groups"]["All"].update(pearson_r=1), "Pearson")
        self.reject("manifest.json", lambda m: m["artifacts"].pop("figure.svg"), "inventory")
        self.reject(
            "manifest.json",
            lambda m: m["source_metadata"]["audit"]["data_lines"].clear(),
            "Source metadata",
        )

    def test_bar_negative_and_singleton(self):
        self.make(
            {"type": "bar", "x": "cat", "y": "y", "group": "g"}, "cat,y,g\na,-4,_A\na,-2,_A\nb,0,B\n"
        )

        def move_error(root):
            e = root.find(".//*[@id='svgmark-1-0-error']/" + SVG + "path")
            tokens = e.get("d").split()
            tokens[-1] = str(float(tokens[-1]) + 4)
            e.set("d", " ".join(tokens))

        self.reject("figure.svg", move_error, "SVG coordinate mismatch")
        self.reject(
            "metrics.json",
            lambda d: d["groups"]["_A"]["by_category"]["a"].update(sd_sample=0),
            "sd_sample",
        )

    def test_fence_and_flier(self):
        self.make(
            {"type": "boxplot", "x": "cat", "y": "y"},
            "cat,y\na,0\na,0.1\na,0.2\na,0.3\na,0.6\nb,1\nb,1\nb,1\nb,1\nb,8\n",
        )
        stats = json.loads((self.out / "metrics.json").read_bytes())["groups"]["All"]["by_category"]
        self.assertEqual(stats["a"]["box"]["fliers"], [])
        self.assertEqual(stats["a"]["box"]["whishi"], 0.6)
        self.assertEqual(stats["b"]["box"]["fliers"], [8])
        self.reject(
            "metrics.json",
            lambda m: m["groups"]["All"]["by_category"]["b"]["box"].update(fliers=[]),
            "fliers",
        )

    def test_bins_and_omissions(self):
        v = self.make(
            {"type": "histogram", "x": "x", "bins": 2}, "x\n0\n1\n2\n1e-1000\n9007199254740993\n"
        )
        self.assertEqual(v["excluded"], 2)
        self.assertEqual(
            json.loads((self.out / "metrics.json").read_bytes())["groups"]["All"]["bin_counts"], [1, 2]
        )
        self.reject("metrics.json", lambda m: m.update(bin_edges=[0, 0.99, 2]), "Bin edges")
        self.reject("excluded.csv", lambda b: b.replace(b"invalid", b"fabricated"), "excluded.csv")

    def test_sql_and_line(self):
        con = sqlite3.connect(self.home / "input.db")
        try:
            con.execute("create table s(x integer primary key,y real)")
            con.executemany("insert into s values(?,?)", [(2, 3), (0, 1), (1, 1)])
            con.commit()
        finally:
            con.close()
        self.make({"type": "line", "x": "x", "y": "y"})
        self.reject(
            "manifest.json",
            lambda m: m["source_metadata"]["audit"].update(sql="SELECT 0"),
            "Source metadata",
        )
        self.reject(
            "figure.svg",
            lambda root: root.find(".//*[@id='svgmark-0']/" + SVG + "path").set("d", "M 2 3"),
            "SVG vertex count",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
