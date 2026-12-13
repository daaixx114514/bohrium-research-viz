"""Ordering, statistics and print proofs shared by the chart and batch tools."""

import math
import re
from decimal import Decimal
from pathlib import Path

PROOFS = {"figure.pdf", "proof.png"}
ERROR_NAMES = {
    "sd": "sample SD (ddof=1)",
    "sem": "SEM (sample SD / sqrt(n))",
    "ci95": "two-sided 95% Student t CI for independent observations",
    "none": "none",
}


def ordered(values, requested=None):
    keys = sorted(set(values))
    if requested is not None:
        if not isinstance(requested, list) or sorted(map(str, requested)) != keys:
            raise ValueError("category_order needs each observed non-missing category exactly once")
        return list(map(str, requested)), "specified"
    if keys and all(re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", s) for s in keys):
        return sorted(keys, key=lambda a: (Decimal(a), a)), "numeric"
    return keys, "lexical"


def tick_names(keys, rule):
    if rule == "numeric":
        plain = [s.split(".")[0] if re.fullmatch(r"-?(?:0|[1-9]\d*)\.0+", s) else s for s in keys]
        if len(set(plain)) == len(keys):
            return plain
    return keys


def error_size(style, sd, n):
    if style not in ERROR_NAMES:
        raise ValueError("error must be sd, sem, ci95 or none")
    if style == "none" or sd is None:
        return None
    if style == "sd":
        return sd
    if style == "sem":
        return sd / math.sqrt(n)
    from scipy.stats import t

    return float(t.ppf(0.975, n - 1)) * sd / math.sqrt(n)


def font_for(labels):
    from matplotlib import font_manager as fm
    from matplotlib.ft2font import FT2Font

    needed = {ord(c) for s in (*labels, "0123456789.−(n=)") for c in s if c != "\n"}
    if any(c < 32 for c in needed):
        raise ValueError("Control character in label")
    available = sorted({f.name for f in fm.fontManager.ttflist})
    for family in dict.fromkeys(
        ["DejaVu Sans", "Noto Sans CJK SC", "Microsoft YaHei", "SimHei"] + available
    ):
        if family not in available:
            continue
        try:
            path = fm.findfont(fm.FontProperties(family=[family]), fallback_to_default=False)
            if needed <= FT2Font(path).get_charmap().keys():
                return family
        except (OSError, ValueError, RuntimeError):
            continue
    raise ValueError(
        "No installed font covers the labels. Install a supported font or use approved alternative labels."
    )


def save_figure(fig, out, dpi=300):
    import matplotlib as mpl

    if type(dpi) is not int or dpi not in (300, 450, 600):
        raise ValueError("dpi must be 300, 450 or 600")
    with mpl.rc_context(
        {
            "pdf.fonttype": 42,
            "pdf.use14corefonts": False,
            "svg.fonttype": "none",
            "svg.hashsalt": "evidence-plot-v13",
        }
    ):
        fig.savefig(out / "figure.svg", metadata={"Date": None})
        fig.savefig(out / "figure.png", dpi=dpi, metadata={"Software": "evidence-plot"})
        fig.savefig(out / "figure.pdf", metadata={"CreationDate": None, "ModDate": None})
    inspect_pdf(out / "figure.pdf")
    proof(out / "figure.png").save(out / "proof.png")


def inspect_pdf(path):
    pdf = Path(path).read_bytes()
    if not (
        pdf.startswith(b"%PDF-")
        and pdf.rstrip().endswith(b"%%EOF")
        and re.search(rb"/FontFile[23]?\s+\d+\s+\d+\s+R", pdf)
    ):
        raise ValueError("No embedded font stream reference found in PDF")
    if re.search(rb"/Subtype\s*/Type3\b", pdf):
        raise ValueError("Type 3 fonts found in PDF")


def proof(path):
    """Left is grayscale. Right uses Machado et al. 2009, deuteranopia, severity 1.0.
    https://www.inf.ufrgs.br/~oliveira/pubs_files/CVD_Simulation/CVD_Simulation.html
    """
    import numpy as np
    from PIL import Image, ImageDraw, ImageOps

    with Image.open(path) as src:
        thumb = src.convert("RGB")
    thumb.thumbnail((820, 1000), Image.Resampling.LANCZOS)
    rgb = np.asarray(thumb, dtype=np.float32) / 255.0
    lin = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    mat = np.array(
        [
            [0.367322, 0.860646, -0.227968],
            [0.280085, 0.672501, 0.047413],
            [-0.011820, 0.042940, 0.968881],
        ],
        dtype=np.float32,
    )
    sim = np.clip(lin @ mat.T, 0, 1)
    encoded = np.where(sim <= 0.0031308, 12.92 * sim, 1.055 * sim ** (1 / 2.4) - 0.055)
    w, h = thumb.size
    canvas = Image.new("RGB", (2 * w + 12, h + 28), "white")
    canvas.paste(ImageOps.grayscale(thumb), (0, 28))
    canvas.paste(Image.fromarray(np.rint(encoded * 255).astype("uint8")), (w + 12, 28))
    d = ImageDraw.Draw(canvas)
    d.text((10, 6), "Grayscale", fill="#303030")
    d.text((w + 22, 6), "Deuteranopia simulation", fill="#303030")
    return canvas


def chinese(chart):
    language = chart.get("language")
    if language not in (None, "zh", "en"):
        raise ValueError("language must be zh or en")
    if language:
        return language == "zh"
    return any(re.search("[一-鿿]", str(v)) for v in chart.values())


def caption_zh(chart, metrics, x_label, y_label, series_name, source):
    kind = chart["type"]
    labels = {
        "scatter": "散点图",
        "line": "折线图",
        "histogram": "直方图",
        "bar": "均值柱状图",
        "boxplot": "箱线图",
    }
    notes = [
        f"**{labels[kind]}。** 横轴为{x_label}，纵轴为{y_label}，共纳入 {metrics['included_rows']} 条记录。"
    ]
    if kind == "bar":
        style = metrics["error"]
        meaning = {
            "sd": "样本标准差（SD）",
            "sem": "均值标准误（SEM）",
            "ci95": "按独立样本 t 分布计算的均值 95% 置信区间",
        }
        notes.append("柱高表示算术平均值。")
        notes.append(
            f"误差线表示{meaning[style]}，n = 1 时省略。" if style != "none" else "未绘制误差线。"
        )
    if kind == "scatter":
        overlap = sum(v["overlapping_records"] for v in metrics["groups"].values())
        notes.append(f"每点代表一条记录，组内有 {overlap} 条记录与已有点重合。")
        if chart.get("fit"):
            notes.append("直线为各组在观测范围内的最小二乘拟合。横坐标无变化的组不拟合。")
    if kind == "histogram":
        notes.append("各组共用等宽分箱，区间左闭右开，最后一箱含右端点。")
    if kind == "boxplot":
        notes.append(
            "箱体表示第 25 至 75 百分位数，横线表示中位数。须延伸到 1.5 倍四分位距界限内的最远观测值或箱体边缘，保留离群点。"
        )
    if kind == "line":
        notes.append("组内按横坐标升序连接原始点。")
    if series_name:
        notes.append(
            f"按{series_name}分组，"
            + "、".join("{}（n = {}）".format(k, v["n"]) for k, v in metrics["groups"].items())
            + "。"
        )
    if "category_order" in metrics:
        for k, v in metrics["groups"].items():
            ns = "，".join("{} 组 n = {}".format(t, b["n"]) for t, b in v["by_category"].items())
            notes.append((k + " 中" if series_name else "") + ns + "。")
    notes.append("数据来自 " + source + "。")
    return "".join(notes)
