"""Legge il PDF dei turni (testo non estraibile -> OCR per celle) e restituisce righe strutturate."""
import subprocess, tempfile, glob, os, re, sys, json
import numpy as np
from PIL import Image
import pytesseract

COLS = ["data", "fascia", "funzionario", "tipologia", "localita", "cliente", "indirizzo"]

def render(pdf, dpi=250):
    d = tempfile.mkdtemp()
    subprocess.run(["pdftoppm", "-png", "-r", str(dpi), pdf, f"{d}/p"],
                   check=True, stderr=subprocess.DEVNULL)
    return sorted(glob.glob(f"{d}/p*.png"))

def runs(mask, min_len):
    """Indici centrali delle linee (sequenze di True) in una proiezione."""
    out, start = [], None
    for i, v in enumerate(mask):
        if v and start is None: start = i
        if not v and start is not None:
            out.append((start + i - 1) // 2); start = None
    if start is not None: out.append((start + len(mask) - 1) // 2)
    return out

def grid(img):
    g = np.array(img.convert("L")) < 140
    h, w = g.shape
    rows = runs(g.sum(axis=1) > w * 0.6, 1)     # linee orizzontali lunghe
    cols = runs(g.sum(axis=0) > h * 0.35, 1)    # linee verticali lunghe
    return rows, cols

def ocr_cell(img, box):
    x0, y0, x1, y1 = box
    c = img.crop((x0 + 3, y0 + 3, x1 - 3, y1 - 3))
    c = c.resize((c.width * 2, c.height * 2), Image.LANCZOS)
    t = pytesseract.image_to_string(c, lang="eng", config="--psm 6")
    return " ".join(t.split())

def parse(pdf):
    rows_out = []
    for page in render(pdf):
        img = Image.open(page)
        rows, cols = grid(img)
        # dedup linee vicine
        rows = [r for i, r in enumerate(rows) if i == 0 or r - rows[i-1] > 8]
        cols = [c for i, c in enumerate(cols) if i == 0 or c - cols[i-1] > 8]
        for r0, r1 in zip(rows[1:], rows[2:]):   # salta intestazione
            cells = [ocr_cell(img, (cols[i], r0, cols[i+1], r1)) for i in range(len(cols) - 1)]
            if len(cells) == len(COLS) and cells[2]:
                rows_out.append(dict(zip(COLS, cells)))
    return rows_out

if __name__ == "__main__":
    data = parse(sys.argv[1])
    print(json.dumps(data, ensure_ascii=False, indent=1))
    print(len(data), "righe", file=sys.stderr)
