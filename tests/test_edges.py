import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

base = Path(__file__).resolve().parents[1]
exe = [sys.executable, str(base / "submission" / "analyze.py")]
ver = [sys.executable, str(base / "submission" / "verify.py")]


class Pipeline(unittest.TestCase):
    def call(self, *cmd, ok=True):
        r = subprocess.run(cmd, capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 0 if ok else 2, r.stdout + r.stderr)
        return r

    def test_all_chart_types(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "source.csv").write_text(
                "x,y,category,group\n0,2,c1,a\n1,4,c1,a\n2,6,c1,b\n2,6,c1,b\n3,bad,c2,b\n4,10,c2,b\n",
                encoding="utf-8",
            )
            for kind in ["scatter", "histogram", "boxplot", "bar", "line"]:
                using_group = kind != "histogram"
                chart = {
                    "type": kind,
                    "x": "category" if kind in {"boxplot", "bar"} else "x",
                    "x_label": "Independent",
                    "y_label": "Response",
                }
                if using_group:
                    chart.update(y="y", group="group")
                spec = p / f"{kind}.json"
                out = p / kind
                spec.write_text(
                    json.dumps({"case_id": "synthetic", "source": "source.csv", "chart": chart}),
                    encoding="utf-8",
                )
                self.call(*exe, str(spec), "--out", str(out), ok=kind != "line")
                if kind == "line":
                    self.assertEqual(list(out.iterdir()), [])
                    continue
                a = json.loads(self.call(*ver, str(spec), str(out)).stdout)
                self.assertEqual(a["included"], 6 if kind == "histogram" else 5)
                self.assertEqual(a["excluded"], 0 if kind == "histogram" else 1)
                r = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
                self.assertEqual(r["duplicate_rows_retained"], 1)
                self.call(*exe, str(spec), "--out", str(out), ok=False)
                (out / "plot-data.csv").write_text("tampered\n", encoding="utf-8")
                self.call(*ver, str(spec), str(out), ok=False)

    def test_valid_line(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "input.csv").write_text("x,y\n2,4\n0,0\n1,2\n", encoding="utf-8")
            spec = p / "line.json"
            out = p / "line"
            spec.write_text(
                '{"source":"input.csv","chart":{"type":"line","x":"x","y":"y"}}', encoding="utf-8"
            )
            self.call(*exe, str(spec), "--out", str(out))
            self.call(*ver, str(spec), str(out))


if __name__ == "__main__":
    unittest.main(verbosity=2)
