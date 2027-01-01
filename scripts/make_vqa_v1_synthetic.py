"""Render the generated half of the vqa_v1 image set (NOTES_PIPELINE_HARNESS.md section 52): charts, diagrams and UI
mockups drawn from known data, so each question has an exact answer.

Needs Pillow and the DejaVu fonts of the session's Linux VM (like scripts/make_ocr_v1_synthetic.py); on Windows the
script is not needed: the PNGs are committed and pinned by sha256 in tasks/vqa_v1/synthetic.yaml. No model calls.

Every answer is computed from the same data the picture is drawn from (see the asserts), never typed separately.

Run from the project root: python3 scripts/make_vqa_v1_synthetic.py
Writes tasks/vqa_v1/synthetic/<id>.png and tasks/vqa_v1/synthetic.yaml (id, file, sha256, kind, question, accepted).
"""
import hashlib
import math
from pathlib import Path

import yaml
from PIL import Image, ImageDraw, ImageFont

FONTS = Path("/usr/share/fonts/truetype/dejavu")
SANS = FONTS / "DejaVuSans.ttf"
BOLD = FONTS / "DejaVuSans-Bold.ttf"
OUT_DIR = Path("tasks/vqa_v1/synthetic")
MANIFEST = Path("tasks/vqa_v1/synthetic.yaml")

WHITE, BLACK, GREY, LGREY = (255, 255, 255), (25, 25, 25), (120, 120, 120), (225, 225, 225)
BLUE, ORANGE, GREEN, RED = (52, 101, 164), (230, 126, 34), (56, 142, 60), (198, 40, 40)
DARK_BG, DARK_FG, DARK_PANEL = (37, 37, 38), (220, 220, 220), (60, 60, 62)


def font(size, bold=False):
    return ImageFont.truetype(str(BOLD if bold else SANS), size)


def canvas(w=640, h=420, bg=WHITE):
    im = Image.new("RGB", (w, h), bg)
    return im, ImageDraw.Draw(im)


def centre_text(d, xy, text, f, fill=BLACK):
    d.text(xy, text, font=f, fill=fill, anchor="mm")


def arrow(d, p0, p1, fill=BLACK, width=2, head=10):
    d.line([p0, p1], fill=fill, width=width)
    ang = math.atan2(p1[1] - p0[1], p1[0] - p0[0])
    left = (p1[0] - head * math.cos(ang - 0.4), p1[1] - head * math.sin(ang - 0.4))
    right = (p1[0] - head * math.cos(ang + 0.4), p1[1] - head * math.sin(ang + 0.4))
    d.polygon([p1, left, right], fill=fill)


def box(d, cx, cy, w, h, text, f, fill=WHITE, outline=BLACK, text_fill=BLACK, radius=6):
    d.rounded_rectangle([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], radius=radius, fill=fill,
                        outline=outline, width=2)
    centre_text(d, (cx, cy), text, f, text_fill)
    return (cx, cy, w, h)


def edge_point(b, toward):
    """Where the line from box b's centre toward a point leaves the box."""
    cx, cy, w, h = b
    dx, dy = toward[0] - cx, toward[1] - cy
    if dx == 0 and dy == 0:
        return (cx, cy)
    sx = (w / 2) / abs(dx) if dx else float("inf")
    sy = (h / 2) / abs(dy) if dy else float("inf")
    s = min(sx, sy)
    return (cx + dx * s, cy + dy * s)


def connect(d, a, b, fill=BLACK, label=None, f=None):
    p0 = edge_point(a, (b[0], b[1]))
    p1 = edge_point(b, (a[0], a[1]))
    arrow(d, p0, p1, fill)
    if label:
        mx, my = (p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2
        tw = d.textlength(label, font=f)
        d.rectangle([mx - tw / 2 - 3, my - 9, mx + tw / 2 + 3, my + 9], fill=WHITE)
        centre_text(d, (mx, my), label, f)


# ── charts ────────────────────────────────────────────────────────────────────

def axes(d, x0, y0, x1, y1, ymax, step, f, fg=BLACK, grid=LGREY):
    """Plot area (x0,y0)-(x1,y1); y from 0 to ymax with gridlines and labels every step. Returns y->pixel."""
    def ypix(v):
        return y1 - (y1 - y0) * v / ymax
    for v in range(0, ymax + 1, step):
        y = ypix(v)
        d.line([(x0, y), (x1, y)], fill=grid, width=1)
        d.text((x0 - 8, y), str(v), font=f, fill=fg, anchor="rm")
    d.line([(x0, y0), (x0, y1), (x1, y1)], fill=fg, width=2)
    return ypix


def bar_chart(title, labels, values, ymax, step, value_labels=False, colour=BLUE, bg=WHITE, fg=BLACK):
    im, d = canvas(bg=bg)
    f, ft = font(14), font(17, True)
    d.text((320, 22), title, font=ft, fill=fg, anchor="mm")
    x0, y0, x1, y1 = 70, 50, 610, 370
    ypix = axes(d, x0, y0, x1, y1, ymax, step, f, fg, LGREY if bg == WHITE else DARK_PANEL)
    n = len(values)
    slot = (x1 - x0) / n
    for i, (lab, v) in enumerate(zip(labels, values)):
        cx = x0 + slot * (i + 0.5)
        d.rectangle([cx - slot * 0.3, ypix(v), cx + slot * 0.3, y1 - 1], fill=colour)
        d.text((cx, y1 + 16), lab, font=f, fill=fg, anchor="mm")
        if value_labels:
            d.text((cx, ypix(v) - 10), str(v), font=f, fill=fg, anchor="mm")
    return im


def hbar_chart(title, labels, values, xmax, step):
    im, d = canvas(h=400)
    f, ft = font(14), font(17, True)
    d.text((320, 22), title, font=ft, fill=BLACK, anchor="mm")
    x0, y0, x1, y1 = 120, 50, 600, 360
    for v in range(0, xmax + 1, step):
        x = x0 + (x1 - x0) * v / xmax
        d.line([(x, y0), (x, y1)], fill=LGREY)
        d.text((x, y1 + 14), str(v), font=f, fill=BLACK, anchor="mm")
    slot = (y1 - y0) / len(values)
    for i, (lab, v) in enumerate(zip(labels, values)):
        cy = y0 + slot * (i + 0.5)
        x = x0 + (x1 - x0) * v / xmax
        d.rectangle([x0, cy - slot * 0.3, x, cy + slot * 0.3], fill=ORANGE)
        d.text((x0 - 8, cy), lab, font=f, fill=BLACK, anchor="rm")
        d.text((x + 6, cy), str(v), font=f, fill=BLACK, anchor="lm")
    d.line([(x0, y0), (x0, y1)], fill=BLACK, width=2)
    return im


def grouped_bars(title, labels, series, ymax, step):
    im, d = canvas()
    f, ft = font(14), font(17, True)
    d.text((320, 22), title, font=ft, fill=BLACK, anchor="mm")
    x0, y0, x1, y1 = 70, 60, 610, 370
    ypix = axes(d, x0, y0, x1, y1, ymax, step, f)
    colours = [BLUE, ORANGE]
    slot = (x1 - x0) / len(labels)
    for i, lab in enumerate(labels):
        cx = x0 + slot * (i + 0.5)
        for j, (name, vals) in enumerate(series):
            left = cx - slot * 0.32 + j * slot * 0.32
            d.rectangle([left, ypix(vals[i]), left + slot * 0.3, y1 - 1], fill=colours[j])
        d.text((cx, y1 + 16), lab, font=f, fill=BLACK, anchor="mm")
    for j, (name, _) in enumerate(series):  # legend
        lx = 450 + j * 80
        d.rectangle([lx, 40, lx + 14, 54], fill=colours[j])
        d.text((lx + 20, 47), name, font=f, fill=BLACK, anchor="lm")
    return im


def line_chart(title, labels, series, ymax, step, point_labels=False, bg=WHITE, fg=BLACK, legend=True):
    im, d = canvas(bg=bg)
    f, ft = font(14), font(17, True)
    d.text((320, 22), title, font=ft, fill=fg, anchor="mm")
    x0, y0, x1, y1 = 70, 60, 610, 370
    ypix = axes(d, x0, y0, x1, y1, ymax, step, f, fg, LGREY if bg == WHITE else DARK_PANEL)
    n = len(labels)
    xs = [x0 + 20 + (x1 - x0 - 40) * i / (n - 1) for i in range(n)]
    for x, lab in zip(xs, labels):
        d.text((x, y1 + 16), lab, font=f, fill=fg, anchor="mm")
    colours = [RED, BLUE, GREEN]
    for j, (name, vals) in enumerate(series):
        pts = [(x, ypix(v)) for x, v in zip(xs, vals)]
        d.line(pts, fill=colours[j], width=3)
        for (x, y), v in zip(pts, vals):
            d.ellipse([x - 4, y - 4, x + 4, y + 4], fill=colours[j])
            if point_labels:
                d.text((x, y - 14), str(v), font=f, fill=fg, anchor="mm")
        if legend:
            lx = 420 + j * 100
            d.line([(lx, 47), (lx + 20, 47)], fill=colours[j], width=3)
            d.text((lx + 26, 47), name, font=f, fill=fg, anchor="lm")
    return im


# ── UI mockups ────────────────────────────────────────────────────────────────

def window(title, w=560, h=380, dark=False):
    bg, fg, bar = (DARK_BG, DARK_FG, DARK_PANEL) if dark else ((246, 246, 246), BLACK, (220, 224, 230))
    im, d = canvas(w, h, bg)
    d.rectangle([0, 0, w, 34], fill=bar)
    d.text((14, 17), title, font=font(15, True), fill=fg, anchor="lm")
    d.text((w - 20, 17), "x", font=font(15), fill=fg, anchor="mm")
    return im, d, fg


def button(d, x, y, text, enabled=True, primary=False, w=96):
    fill = (210, 210, 210) if not enabled else ((52, 101, 164) if primary else WHITE)
    tfill = (165, 165, 165) if not enabled else (WHITE if primary else BLACK)
    outline = (190, 190, 190) if not enabled else (120, 120, 120)
    d.rounded_rectangle([x, y, x + w, y + 32], radius=5, fill=fill, outline=outline, width=1)
    centre_text(d, (x + w / 2, y + 16), text, font(14), tfill)


def table(d, x, y, headers, rows, widths, fg=BLACK, row_h=30):
    f, fb = font(14), font(14, True)
    cx = x
    for h, w in zip(headers, widths):
        d.text((cx + 8, y + row_h / 2), h, font=fb, fill=fg, anchor="lm")
        cx += w
    d.line([(x, y + row_h), (x + sum(widths), y + row_h)], fill=GREY, width=2)
    for i, row in enumerate(rows):
        ry = y + row_h * (i + 1)
        if i % 2:
            d.rectangle([x, ry + 1, x + sum(widths), ry + row_h], fill=(236, 239, 243))
        cx = x
        for cell, w in zip(row, widths):
            d.text((cx + 8, ry + row_h / 2), str(cell), font=f, fill=fg, anchor="lm")
            cx += w


# ── items ─────────────────────────────────────────────────────────────────────

def build():
    items = []

    def add(iid, kind, im, question, accepted):
        items.append((iid, kind, im, question, [str(a) for a in accepted]))

    # Charts
    days, v = ["Mon", "Tue", "Wed", "Thu", "Fri"], [34, 52, 47, 61, 29]
    top = days[v.index(max(v))]
    assert top == "Thu"
    add("v01", "bar_chart", bar_chart("Daily build count", days, v, 70, 10),
        "Which day has the highest value?", ["Thu", "Thursday"])

    langs, v = ["Python", "Rust", "Go", "C++", "Java", "TypeScript"], [48, 17, 23, 31, 26, 39]
    second = sorted(zip(v, langs), reverse=True)[1][1]
    assert second == "TypeScript"
    add("v02", "bar_chart", hbar_chart("Repositories by language", langs, v, 60, 10),
        "Which language has the second-highest value?", ["TypeScript"])

    labs, v = list("ABCDEFG"), [44, 58, 51, 50, 73, 39, 66]
    n_above = sum(1 for x in v if x > 50)
    assert n_above == 4
    add("v03", "bar_chart", bar_chart("Scores per team", labs, v, 80, 20, value_labels=True, colour=GREEN),
        "How many bars have a value above 50?", [n_above, "four"])

    q, s25, s26 = ["Q1", "Q2", "Q3", "Q4"], [20, 35, 41, 28], [26, 39, 37, 33]
    higher = [lab for lab, a, b in zip(q, s25, s26) if a > b]
    assert higher == ["Q3"]
    add("v04", "bar_chart", grouped_bars("Orders per quarter", q, [("2025", s25), ("2026", s26)], 50, 10),
        "In which quarter was 2025 higher than 2026?", ["Q3"])

    reg, v = ["North", "East", "South", "West"], [300, 500, 200, 400]
    add("v05", "bar_chart", bar_chart("Units shipped by region", reg, v, 600, 100, bg=DARK_BG, fg=DARK_FG,
                                      colour=ORANGE),
        "What is the value of the East bar?", [v[reg.index("East")]])

    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    v = [12, 15, 19, 24, 28, 33, 37, 35, 29, 22, 16, 13]
    peak = months[v.index(max(v))]
    assert peak == "Jul"
    add("v06", "line_chart", line_chart("Average temperature", months, [("temp", v)], 40, 10, legend=False),
        "In which month does the line reach its highest point?", ["Jul", "July"])

    t, v = ["t1", "t2", "t3", "t4", "t5", "t6", "t7", "t8"], [10, 14, 12, 18, 16, 15, 22, 25]
    downs = sum(1 for a, b in zip(v, v[1:]) if b < a)
    assert downs == 3
    add("v07", "line_chart", line_chart("Request latency (ms)", t, [("latency", v)], 30, 5),
        "How many times does the line go down from one point to the next?", [downs, "three"])

    week = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    train, test = [70, 66, 62, 58, 55, 52, 50], [60, 58, 55, 57, 59, 62, 64]
    assert test[2] < train[2]
    add("v08", "line_chart", line_chart("Error rate", week, [("train", train), ("test", test)], 80, 10),
        "Which series has the lower value on Wed?", ["test"])

    labs, v = ["v1", "v2", "v3", "v4", "v5"], [120, 95, 140, 180, 110]
    spread = max(v) - min(v)
    assert spread == 85
    add("v09", "line_chart", line_chart("Model size (MB)", labs, [("size", v)], 200, 50, point_labels=True,
                                        bg=DARK_BG, fg=DARK_FG, legend=False),
        "What is the difference between the highest and the lowest point?", [spread])

    # Diagrams
    im, d = canvas(640, 460)
    f = font(14)
    a = box(d, 320, 40, 140, 40, "Start", f, fill=(230, 240, 250))
    b = box(d, 320, 120, 160, 40, "Load config", f)
    d.polygon([(320, 175), (400, 215), (320, 255), (240, 215)], fill=(255, 248, 225), outline=BLACK)
    centre_text(d, (320, 215), "Valid?", f)
    c = (320, 215, 160, 80)
    yes = box(d, 150, 330, 150, 40, "Run tests", f)
    no = box(d, 490, 330, 150, 40, "Show error", f)
    connect(d, a, b)
    connect(d, b, c)
    arrow(d, (240, 215), (150, 310))
    d.text((180, 250), "yes", font=f, fill=BLACK, anchor="mm")
    arrow(d, (400, 215), (490, 310))
    d.text((460, 250), "no", font=f, fill=BLACK, anchor="mm")
    add("v10", "flowchart", im, "In this flowchart, which step comes after 'Valid?' when the answer is no?",
        ["Show error"])

    im, d = canvas(640, 380)
    f = font(14)
    fetch = box(d, 100, 190, 120, 44, "Fetch", f)
    parse = box(d, 300, 190, 120, 44, "Parse", f)
    store = box(d, 520, 110, 120, 44, "Store", f)
    log = box(d, 520, 280, 120, 44, "Log", f)
    edges = [(fetch, parse), (parse, store), (parse, log)]
    for e0, e1 in edges:
        connect(d, e0, e1)
    names = {fetch: "Fetch", parse: "Parse", store: "Store", log: "Log"}
    outdeg = {}
    for e0, _ in edges:
        outdeg[names[e0]] = outdeg.get(names[e0], 0) + 1
    two = [k for k, n in outdeg.items() if n == 2]
    assert two == ["Parse"]
    add("v11", "flowchart", im, "Which box has two outgoing arrows?", two)

    im, d = canvas(640, 360)
    f = font(14)
    req = box(d, 90, 120, 120, 44, "Request", f)
    wait = box(d, 280, 120, 120, 44, "Wait", f)
    chk = box(d, 470, 120, 120, 44, "Check", f)
    done = box(d, 470, 270, 120, 44, "Done", f, fill=(225, 245, 225))
    retry = box(d, 90, 270, 120, 44, "Retry", f, fill=(250, 230, 230))
    connect(d, req, wait)
    connect(d, wait, chk)
    connect(d, chk, done, label="ok", f=f)
    connect(d, chk, retry, label="timeout", f=f)
    connect(d, retry, req)
    add("v12", "flowchart", im, "Where does the arrow from 'Retry' point?", ["Request"])

    im, d = canvas(660, 420)
    f = font(13)
    client = box(d, 80, 210, 110, 44, "Client", f)
    gw = box(d, 250, 210, 130, 44, "API Gateway", f, fill=(235, 235, 250))
    auth = box(d, 440, 110, 130, 44, "Auth Service", f)
    orders = box(d, 440, 310, 140, 44, "Orders Service", f)
    redis = box(d, 600, 110, 90, 44, "Redis", f, fill=(250, 235, 235))
    pg = box(d, 600, 310, 90, 44, "Postgres", f, fill=(235, 245, 250))
    for e0, e1 in [(client, gw), (gw, auth), (gw, orders), (auth, redis), (orders, pg)]:
        connect(d, e0, e1)
    add("v13", "architecture", im, "Which service connects to Postgres?", ["Orders Service", "Orders"])

    im, d = canvas(660, 420, DARK_BG)
    f = font(13)
    q_ = box(d, 330, 210, 120, 60, "Job Queue", f, fill=DARK_PANEL, outline=DARK_FG, text_fill=DARK_FG)
    producers = [box(d, 90, y, 130, 40, n, f, fill=DARK_PANEL, outline=DARK_FG, text_fill=DARK_FG)
                 for y, n in [(110, "Upload API"), (210, "Scheduler"), (310, "Webhook")]]
    consumers = [box(d, 570, y, 130, 40, n, f, fill=DARK_PANEL, outline=DARK_FG, text_fill=DARK_FG)
                 for y, n in [(150, "Thumbnailer"), (270, "Indexer")]]
    for p in producers:
        connect(d, p, q_, fill=DARK_FG)
    for c_ in consumers:
        connect(d, q_, c_, fill=DARK_FG)
    add("v14", "architecture", im, "How many services send messages into the Job Queue?",
        [len(producers), "three"])

    im, d = canvas(640, 400)
    f = font(14)
    draft = box(d, 100, 120, 120, 44, "Draft", f, radius=20)
    sub = box(d, 320, 120, 130, 44, "Submitted", f, radius=20)
    appr = box(d, 540, 120, 120, 44, "Approved", f, radius=20, fill=(225, 245, 225))
    rej = box(d, 320, 300, 120, 44, "Rejected", f, radius=20, fill=(250, 230, 230))
    trans = [(draft, sub), (sub, appr), (sub, rej), (rej, draft)]
    for e0, e1 in trans:
        connect(d, e0, e1)
    into_rej = [e0 for e0, e1 in trans if e1 is rej]
    assert into_rej == [sub]
    add("v15", "state_machine", im, "From which state can you go directly to 'Rejected'?", ["Submitted"])

    im, d = canvas(640, 400)
    f = font(14)
    root = box(d, 320, 50, 100, 40, "Root", f)
    kids = {"A": box(d, 140, 170, 80, 40, "A", f), "B": box(d, 320, 170, 80, 40, "B", f),
            "C": box(d, 500, 170, 80, 40, "C", f)}
    grand = {"A1": (kids["A"], box(d, 80, 300, 80, 40, "A1", f)),
             "A2": (kids["A"], box(d, 200, 300, 80, 40, "A2", f)),
             "C1": (kids["C"], box(d, 500, 300, 80, 40, "C1", f))}
    for k in kids.values():
        connect(d, root, k)
    for parent, child in grand.values():
        connect(d, parent, child)
    parents = {p for p, _ in grand.values()}
    leaves = len(grand) + sum(1 for k in kids.values() if k not in parents)
    assert leaves == 4
    add("v16", "tree", im, "How many boxes in this tree have no children?", [leaves, "four"])

    # UI mockups
    im, d, fg = window("Export Settings")
    f = font(14)
    d.text((30, 60), "Format", font=font(14, True), fill=fg, anchor="lm")
    formats, sel = ["PNG", "JPEG", "TIFF", "EXR"], "JPEG"
    for i, name in enumerate(formats):
        y = 95 + i * 34
        d.ellipse([34, y - 9, 52, y + 9], outline=GREY, width=2, fill=WHITE)
        if name == sel:
            d.ellipse([39, y - 4, 47, y + 4], fill=BLUE)
        d.text((64, y), name, font=f, fill=fg, anchor="lm")
    button(d, 330, 320, "Cancel")
    button(d, 440, 320, "Export", primary=True)
    add("v17", "ui", im, "Which format is selected?", [sel])

    im, d, fg = window("Bake Options", dark=True)
    f = font(14)
    opts = [("Normals", True), ("Ambient occlusion", False), ("Curvature", True), ("Thickness", False),
            ("Position", True), ("ID map", False)]
    for i, (name, on) in enumerate(opts):
        y = 70 + i * 40
        d.rectangle([34, y - 9, 52, y + 9], outline=DARK_FG, width=2, fill=(BLUE if on else DARK_PANEL))
        if on:
            d.line([(37, y), (42, y + 5), (50, y - 6)], fill=WHITE, width=3)
        d.text((66, y), name, font=f, fill=fg, anchor="lm")
    n_on = sum(1 for _, on in opts if on)
    assert n_on == 3
    add("v18", "ui", im, "How many options are checked?", [n_on, "three"])

    im, d, fg = window("Test results", w=600, h=320)
    rows = [("test_parse", "PASSED", "0.12 s"), ("test_store", "FAILED", "0.40 s"), ("test_fetch", "PASSED", "1.05 s"),
            ("test_retry", "SKIPPED", "-"), ("test_auth", "FAILED", "0.33 s"), ("test_log", "PASSED", "0.02 s"),
            ("test_cache", "PASSED", "0.21 s")]
    table(d, 20, 48, ["Test", "Status", "Time"], rows, [240, 180, 140])
    n_failed = sum(1 for r in rows if r[1] == "FAILED")
    assert n_failed == 2
    add("v19", "ui_table", im, "How many rows have the status FAILED?", [n_failed, "two"])

    im, d, fg = window("Render Settings")
    f = font(14)
    tabs, active = ["General", "Render", "Output", "Advanced"], "Render"
    x = 20
    for name in tabs:
        w = d.textlength(name, font=f) + 30
        if name == active:
            d.rectangle([x, 44, x + w, 76], fill=WHITE, outline=(190, 190, 190))
            d.line([(x, 76), (x + w, 76)], fill=BLUE, width=3)
        d.text((x + w / 2, 60), name, font=(font(14, True) if name == active else f), fill=fg, anchor="mm")
        x += w + 6
    d.text((30, 110), "Samples", font=f, fill=fg, anchor="lm")
    d.rectangle([160, 98, 260, 122], fill=WHITE, outline=GREY)
    d.text((168, 110), "256", font=f, fill=fg, anchor="lm")
    add("v20", "ui", im, "Which tab is active?", [active])

    im, d, fg = window("Unsaved changes", w=520, h=220)
    d.text((24, 80), "Apply changes to 3 objects before closing?", font=font(14), fill=fg, anchor="lm")
    button(d, 110, 160, "Cancel")
    button(d, 220, 160, "Apply", enabled=False)
    button(d, 330, 160, "OK", primary=True)
    add("v21", "ui", im, "Which button is disabled?", ["Apply"])

    im, d, fg = window("Layer Properties", h=260)
    f = font(13)
    d.text((30, 80), "Opacity", font=font(14, True), fill=fg, anchor="lm")
    x0, x1, yv, val = 60, 500, 140, 75
    d.line([(x0, yv), (x1, yv)], fill=GREY, width=4)
    d.line([(x0, yv), (x0 + (x1 - x0) * val / 100, yv)], fill=BLUE, width=4)
    for tick in range(0, 101, 25):
        tx = x0 + (x1 - x0) * tick / 100
        d.line([(tx, yv + 10), (tx, yv + 18)], fill=GREY, width=2)
        d.text((tx, yv + 32), str(tick), font=f, fill=fg, anchor="mm")
    hx = x0 + (x1 - x0) * val / 100
    d.ellipse([hx - 10, yv - 10, hx + 10, yv + 10], fill=WHITE, outline=BLUE, width=3)
    add("v22", "ui", im, "What value is the Opacity slider set to?", [val])

    im, d, fg = window("Uploads", h=300)
    f = font(14)
    files = [("scene_v3.ma", 0.45), ("report.pdf", 1.0), ("textures.zip", 0.8), ("notes.txt", 0.15)]
    for i, (name, frac) in enumerate(files):
        y = 70 + i * 52
        d.text((24, y), name, font=f, fill=fg, anchor="lm")
        d.rectangle([180, y - 8, 520, y + 8], fill=(220, 220, 220))
        d.rectangle([180, y - 8, 180 + 340 * frac, y + 8], fill=(GREEN if frac >= 1 else BLUE))
    finished = [n for n, fr in files if fr >= 1]
    assert finished == ["report.pdf"]
    add("v23", "ui", im, "Which file has finished uploading?", ["report.pdf", "report"])

    im, d, fg = window("Create account", h=400)
    f = font(14)
    fields = [("Name", True), ("Email", True), ("Phone", False), ("Company", False), ("Password", True)]
    for i, (name, req_) in enumerate(fields):
        y = 70 + i * 58
        d.text((30, y), name + (" *" if req_ else ""), font=f, fill=fg, anchor="lm")
        d.rectangle([30, y + 12, 400, y + 40], fill=WHITE, outline=GREY)
    d.text((30, 370), "* required", font=font(12), fill=GREY, anchor="lm")
    n_req = sum(1 for _, r in fields if r)
    assert n_req == 3
    add("v24", "ui", im, "How many fields are required?", [n_req, "three"])

    im, d, fg = window("Parts", w=520, h=240)
    parts = [("Bolt", 120, "0.25"), ("Nut", 340, "0.10"), ("Washer", 90, "0.05"), ("Bracket", 15, "3.40")]
    table(d, 20, 48, ["Item", "Qty", "Price"], parts, [180, 140, 140])
    top_price = max(parts, key=lambda r: r[1])[2]
    assert top_price == "0.10"
    add("v25", "ui_table", im, "What is the price of the item with the highest quantity?", [top_price, "0.1"])

    return items


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    manifest = []
    for iid, kind, im, question, accepted in build():
        path = OUT_DIR / f"{iid}.png"
        im.save(path, optimize=False)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        manifest.append({"id": iid, "file": path.as_posix(), "sha256": sha, "kind": kind,
                         "question": question, "accepted": accepted})
    MANIFEST.write_text(yaml.safe_dump({"items": manifest}, sort_keys=False, allow_unicode=True), encoding="utf-8")
    print(f"{len(manifest)} items -> {MANIFEST}")


if __name__ == "__main__":
    main()
