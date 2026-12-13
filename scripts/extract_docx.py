"""Extract text (in document order, incl. tables) and images from a .docx file.

Usage: python extract_docx.py <path-to-docx> <out-dir>
Produces: <out-dir>/lecture.txt, <out-dir>/images/*.png|jpg
"""

import os
import sys
import zipfile
from xml.etree import ElementTree as ET

import docx
from docx.table import Table
from docx.text.paragraph import Paragraph

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "v": "urn:schemas-microsoft-com:vml",
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
}


def iter_block_items(parent):
    body = parent.element.body
    for child in body.iterchildren():
        if child.tag == f"{{{NS['w']}}}p":
            yield Paragraph(child, parent)
        elif child.tag == f"{{{NS['w']}}}tbl":
            yield Table(child, parent)


def main(path: str, out_dir: str) -> None:
    os.makedirs(os.path.join(out_dir, "images"), exist_ok=True)
    d = docx.Document(path)

    # 1) extract raw media files
    rels = d.part.rels
    rid_to_name = {}
    for rid, rel in rels.items():
        if "image" in rel.reltype:
            rid_to_name[rid] = os.path.basename(rel.target_part.partname)

    with zipfile.ZipFile(path) as z:
        media = [n for n in z.namelist() if n.startswith("word/media/")]
        for name in media:
            base = os.path.basename(name)
            with z.open(name) as src, open(os.path.join(out_dir, "images", base), "wb") as dst:
                dst.write(src.read())

    lines = []
    img_counter = 0
    used = []
    for block in iter_block_items(d):
        if isinstance(block, Paragraph):
            text = block.text
            # find images inside paragraph
            blips = block._p.findall(".//a:blip", NS)
            imgs = []
            for b in blips:
                rid = b.get(f"{{{NS['r']}}}embed")
                if rid and rid in rid_to_name:
                    imgs.append(rid_to_name[rid])
            if text.strip():
                style = block.style.name if block.style is not None else ""
                prefix = ""
                if style.lower().startswith("heading") or style.lower().startswith("заголовок"):
                    prefix = f"[{style.upper()}] "
                elif style.lower() == "list paragraph":
                    prefix = "- "
                lines.append(prefix + text)
            for im in imgs:
                img_counter += 1
                used.append(im)
                lines.append(f"<<IMAGE {img_counter}: images/{im}>>")
        else:  # Table
            lines.append("[TABLE START]")
            for row in block.rows:
                cells = []
                for c in row.cells:
                    cells.append(" ".join(p.text.strip() for p in c.paragraphs).strip())
                lines.append(" | ".join(cells))
            lines.append("[TABLE END]")

    out_txt = os.path.join(out_dir, "lecture.txt")
    with open(out_txt, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    print(f"text  -> {out_txt}")
    print(f"lines -> {len(lines)}")
    print(f"images found inline -> {img_counter}")
    print(f"media files extracted -> {len(media)}")
    print("unused media:", sorted(set(os.path.basename(m) for m in media) - set(used)))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
