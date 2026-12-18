"""Compose native SVG/PDF panels at print scale. Do not rasterize the vector originals."""

import re
import xml.etree.ElementTree as ET

from analyze import dump
from extras import inspect_pdf, proof
from sourcecheck import digest

SVG = "{http://www.w3.org/2000/svg}"
POINTS = 72 / 25.4


def grid(plan):
    cols = plan.get("panel_columns")
    total = plan.get("panel_width_mm")
    dpi = plan.get("panel_dpi", 300)
    if (
        type(cols) is not int
        or not 1 <= cols <= 4
        or not 2 <= len(plan["charts"]) <= 10
        or cols > len(plan["charts"])
    ):
        raise ValueError("Use 2-10 figures and 1-4 occupied columns")
    if (
        type(total) not in (int, float)
        or not 55 <= total <= 500
        or type(dpi) is not int
        or dpi not in (300, 450, 600)
    ):
        raise ValueError("Invalid panel_width_mm or panel_dpi")
    cell = (total - (cols + 1) * 2) / cols
    if not 55 <= cell <= 330:
        raise ValueError("Panel cell outside 55-330 mm. Change columns or total width.")
    return cols, total, cell, dpi


def add_vector(parent, fragment, label, dx, dy):
    # Local clipPath, marker and hatch names must stay unique between panels.
    ids = {e.get("id"): label + "-" + e.get("id") for e in fragment.iter() if "id" in e.attrib}
    layer = ET.SubElement(
        parent, SVG + "g", id="panel-" + label, transform=f"translate({dx:.7f} {dy:.7f})"
    )
    for elem in fragment.iter():
        for k, v in list(elem.attrib.items()):
            if k == "id":
                elem.set(k, ids[v])
            elif k.endswith("href") and v.startswith("#"):
                elem.set(k, "#" + ids[v[1:]])
            elif "url(#" in v:
                elem.set(k, re.sub(r"url\(#([^)]+)\)", lambda m: "url(#" + ids[m[1]] + ")", v))
    for item in fragment:
        if item.tag != SVG + "metadata":
            layer.append(item)


def export(names, out, plan):
    try:
        import fitz
    except ImportError as err:
        raise RuntimeError("Vector panels require PyMuPDF. Single figures remain available.") from err
    from matplotlib import font_manager
    from PIL import Image

    cols, total, cell, dpi = grid(plan)
    ET.register_namespace("", SVG[1:-1])
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    parts = [ET.parse(out / n / "figure.svg").getroot() for n in names]
    boxes = [list(map(float, p.get("viewBox").split())) for p in parts]
    if not all(abs(b[2] - cell * POINTS) < 0.01 for b in boxes):
        raise ValueError("Wrong panel width")
    band = 6 * POINTS
    heights = [
        max(b[3] for b in boxes[i : i + cols]) + band + 2 * POINTS for i in range(0, len(names), cols)
    ]
    w = total * POINTS
    h = sum(heights)
    if w * h * (dpi / 72) ** 2 > 60_000_000:
        raise ValueError("Panel exceeds 60 MP. Reduce size, dpi or split.")
    top = ET.Element(SVG + "svg", width=f"{w}pt", height=f"{h}pt", viewBox=f"0 0 {w} {h}", version="1.1")
    ET.SubElement(top, SVG + "rect", width=str(w), height=str(h), fill="white")
    captions = []
    items = []
    font = font_manager.findfont("DejaVu Sans:bold")
    with fitz.open() as doc:
        dest = doc.new_page(width=w, height=h)
        for i, (n, part, b) in enumerate(zip(names, parts, boxes)):
            label = chr(65 + i)
            x = (2 + i % cols * (cell + 2)) * POINTS
            row = sum(heights[: i // cols])
            y = row + band
            if b[2] + x > w + 0.01 or b[3] + y > h + 0.01:
                raise ValueError("Clipped panel")
            px = x + 2
            py = row + 12.5
            ET.SubElement(
                top,
                SVG + "text",
                x=str(px),
                y=str(py),
                style="font-size: 11px; font-weight: bold; font-family: 'DejaVu Sans'; fill: #142636",
            ).text = label
            add_vector(top, part, label, x, y)
            with fitz.open(out / n / "figure.pdf") as tile:
                if (
                    len(tile) != 1
                    or abs(tile[0].rect.width - b[2]) > 0.02
                    or abs(tile[0].rect.height - b[3]) > 0.02
                ):
                    raise ValueError("Panel source PDF/SVG sizes differ")
                dest.show_pdf_page(fitz.Rect(x, y, x + b[2], y + b[3]), tile, 0)
            dest.insert_text(
                (px, py),
                label,
                fontsize=11,
                fontfile=font,
                fontname="LabelBold",
                color=(0.08, 0.15, 0.21),
            )
            captions.append(
                "**"
                + label
                + "** "
                + (out / n / "report.md").read_text(encoding="utf8").split("\n\n")[1]
            )
            items.append(
                {
                    "letter": label,
                    "figure": n,
                    "rect_pt": [x, y, b[2], b[3]],
                    "svg_sha256": digest(out / n / "figure.svg"),
                    "pdf_sha256": digest(out / n / "figure.pdf"),
                }
            )
        doc.save(out / "panels.pdf", garbage=4, deflate=True, no_new_id=True)
    ET.ElementTree(top).write(out / "panels.svg", encoding="utf-8", xml_declaration=True)
    (out / "panels.md").write_text("\n\n".join(captions) + "\n", encoding="utf8")
    inspect_pdf(out / "panels.pdf")
    svg = ET.parse(out / "panels.svg").getroot()
    ids = [e.get("id") for e in svg.iter() if "id" in e.attrib]
    if len(ids) != len(set(ids)):
        raise ValueError("Repeated SVG id")
    with fitz.open(out / "panels.pdf") as doc:
        page = doc[0]
        spans = [
            s
            for b in page.get_text("dict", flags=0)["blocks"]
            for l in b.get("lines", [])
            for s in l["spans"]
            if s["text"].strip()
        ]
        if abs(page.rect.width - w) > 0.02 or abs(page.rect.height - h) > 0.02:
            raise ValueError("Panel PDF canvas")
        if not spans or min(s["size"] for s in spans) < 6.99:
            raise ValueError("Panel text below 7 pt")
        for rec in items:
            if not any(s["text"] == rec["letter"] for s in spans):
                raise ValueError("Missing panel label")
        page.get_pixmap(dpi=dpi, alpha=False).save(out / "panels.png")
    with Image.open(out / "panels.png") as im:
        if abs(im.width * 25.4 / dpi - total) > 0.1 or abs(im.info["dpi"][0] - dpi) > 0.1:
            raise ValueError("Panel PNG scale")
    from extras import gray_export

    gray_export(out, "panels")
    proof(out / "panels.png").save(out / "panels-proof.png")
    meta = {
        "columns": cols,
        "order": names,
        "width_mm": total,
        "height_mm": h / POINTS,
        "dpi": dpi,
        "min_font_pt": min(s["size"] for s in spans),
        "items": items,
        "files": {
            f: digest(out / f)
            for f in [
                "panels.png",
                "panels.svg",
                "panels.pdf",
                "panels-proof.png",
                "panels-gray.png",
                "panels.md",
            ]
        },
    }
    dump(out / "panels.json", meta)
    return meta
