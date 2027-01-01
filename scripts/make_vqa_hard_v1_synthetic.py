"""Render the generated part of the vqa_hard_v1 image set (NOTES_PIPELINE_HARNESS.md section 53): harder charts,
diagrams and UI mockups drawn from known data. vqa_v1 (section 52) hit its ceiling; its misses were almost all
counting and cross-referencing items, so these items mostly need conditional counts, sums, multi-step tracing and
comparisons in dense layouts. Item design uses only the finished vqa_v1 results, never a model's answer to these items.

Reuses the drawing helpers of scripts/make_vqa_v1_synthetic.py. Needs Pillow and the DejaVu fonts of the session's
Linux VM; on Windows the PNGs are committed and pinned. No model calls. Every answer is computed from the drawn data.

Run from the project root: python3 scripts/make_vqa_hard_v1_synthetic.py
Writes tasks/vqa_hard_v1/synthetic/<id>.png and tasks/vqa_hard_v1/synthetic.yaml.
"""
import calendar
import hashlib
import math
import sys
from collections import deque
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_vqa_v1_synthetic as base  # noqa: E402
from make_vqa_v1_synthetic import (BLACK, BLUE, DARK_BG, DARK_FG, DARK_PANEL, GREEN, GREY, LGREY, ORANGE, RED,  # noqa: E402
                                   WHITE, arrow, axes, bar_chart, box, canvas, centre_text, connect, edge_point,
                                   font, hbar_chart, line_chart, table, window)

OUT_DIR = Path("tasks/vqa_hard_v1/synthetic")
MANIFEST = Path("tasks/vqa_hard_v1/synthetic.yaml")
PURPLE, TEAL, YELLOW = (123, 82, 171), (0, 137, 123), (240, 190, 40)


def dashed(d, p0, p1, fill=GREY, dash=8, gap=6, width=2):
    length = math.dist(p0, p1)
    ux, uy = (p1[0] - p0[0]) / length, (p1[1] - p0[1]) / length
    t = 0.0
    while t < length:
        e = min(t + dash, length)
        d.line([(p0[0] + ux * t, p0[1] + uy * t), (p0[0] + ux * e, p0[1] + uy * e)], fill=fill, width=width)
        t += dash + gap


def connect_offset(d, a, b, off, label=None, f=None, fill=BLACK):
    """Arrow a->b shifted sideways by off pixels (for two arrows between the same pair)."""
    p0, p1 = edge_point(a, (b[0], b[1])), edge_point(b, (a[0], a[1]))
    ang = math.atan2(p1[1] - p0[1], p1[0] - p0[0])
    nx, ny = -math.sin(ang) * off, math.cos(ang) * off
    q0, q1 = (p0[0] + nx, p0[1] + ny), (p1[0] + nx, p1[1] + ny)
    arrow(d, q0, q1, fill)
    if label:
        mx, my = (q0[0] + q1[0]) / 2 + nx * 1.6, (q0[1] + q1[1]) / 2 + ny * 1.6
        tw = d.textlength(label, font=f)
        d.rectangle([mx - tw / 2 - 3, my - 9, mx + tw / 2 + 3, my + 9], fill=WHITE)
        centre_text(d, (mx, my), label, f)


def diamond(d, cx, cy, w, h, text, f):
    d.polygon([(cx, cy - h / 2), (cx + w / 2, cy), (cx, cy + h / 2), (cx - w / 2, cy)], fill=(255, 248, 225),
              outline=BLACK)
    centre_text(d, (cx, cy), text, f)
    return (cx, cy, w * 0.7, h * 0.7)


def build():
    items = []

    def add(iid, kind, im, question, accepted):
        items.append((iid, kind, im, question, [str(a) for a in accepted]))

    # ── Charts ────────────────────────────────────────────────────────────────
    labs = [f"P{i}" for i in range(1, 13)]
    v = [38, 41, 57, 60, 63, 40, 52, 35, 61, 48, 59, 44]
    n = sum(1 for x in v if 40 <= x <= 60)
    assert n == 8
    add("h01", "bar_chart", bar_chart("Tickets closed per person", labs, v, 70, 10, value_labels=True),
        "How many bars have a value from 40 to 60, including 40 and 60?", [n, "eight"])

    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun"]
    series = [("API", [30, 42, 25, 38, 46, 31]), ("Web", [35, 40, 41, 30, 52, 36]), ("CLI", [28, 45, 36, 41, 47, 30])]
    im, d = canvas(700, 420)
    f = font(14)
    d.text((350, 20), "Requests by client (thousands)", font=font(17, True), fill=BLACK, anchor="mm")
    x0, y0, x1, y1 = 60, 60, 680, 370
    ypix = axes(d, x0, y0, x1, y1, 60, 10, f)
    cols = [BLUE, ORANGE, GREEN]
    slot = (x1 - x0) / len(months)
    for i, m in enumerate(months):
        cx = x0 + slot * (i + 0.5)
        for j, (_, vals) in enumerate(series):
            left = cx - slot * 0.39 + j * slot * 0.26
            d.rectangle([left, ypix(vals[i]), left + slot * 0.24, y1 - 1], fill=cols[j])
        d.text((cx, y1 + 16), m, font=f, fill=BLACK, anchor="mm")
    for j, (name, _) in enumerate(series):
        lx = 470 + j * 70
        d.rectangle([lx, 38, lx + 14, 52], fill=cols[j])
        d.text((lx + 20, 45), name, font=f, fill=BLACK, anchor="lm")
    web_top = sum(1 for i in range(6) if series[1][1][i] > max(series[0][1][i], series[2][1][i]))
    assert web_top == 4
    add("h02", "bar_chart", im, "In how many months is the Web bar the tallest of the three?", [web_top, "four"])

    t = [f"t{i}" for i in range(1, 11)]
    cpu, gpu = [40, 55, 62, 48, 70, 58, 45, 66, 72, 50], [50, 48, 55, 60, 62, 65, 52, 58, 60, 57]
    above = sum(1 for a, b in zip(cpu, gpu) if a > b)
    assert above == 5 and min(abs(a - b) for a, b in zip(cpu, gpu)) >= 7
    add("h03", "line_chart", line_chart("Utilisation (%)", t, [("cpu", cpu), ("gpu", gpu)], 100, 20),
        "At how many of the time points is the cpu line above the gpu line?", [above, "five"])

    pts = [f"w{i}" for i in range(1, 13)]
    v = [20, 23, 22, 26, 29, 28, 31, 30, 33, 36, 35, 38]
    downs = sum(1 for a, b in zip(v, v[1:]) if b < a)
    assert downs == 4
    add("h04", "line_chart", line_chart("Weekly active users (hundreds)", pts, [("users", v)], 40, 10,
                                        point_labels=True, legend=False),
        "How many times does the value go down from one point to the next?", [downs, "four"])

    names = ["auth", "search", "billing", "users", "orders", "media", "mail", "export", "audit", "cache"]
    v = [48, 17, 63, 29, 55, 71, 34, 60, 22, 41]
    top3 = sum(sorted(v, reverse=True)[:3])
    assert top3 == 194
    add("h05", "bar_chart", hbar_chart("Requests per second by service", names, v, 80, 10),
        "What is the sum of the three largest values in this chart?", [top3])

    builds = ["b1", "b2", "b3", "b4", "b5"]
    segs = {"passed": [40, 35, 44, 30, 38], "skipped": [8, 10, 6, 9, 7], "errors": [6, 9, 4, 12, 7]}
    im, d = canvas()
    f = font(14)
    d.text((320, 20), "Test outcomes per build", font=font(17, True), fill=BLACK, anchor="mm")
    x0, y0, x1, y1 = 70, 60, 610, 370
    ypix = axes(d, x0, y0, x1, y1, 70, 10, f)
    scol = {"passed": GREEN, "skipped": YELLOW, "errors": RED}
    slot = (x1 - x0) / len(builds)
    for i, b in enumerate(builds):
        cx, bottom = x0 + slot * (i + 0.5), 0
        for s in ("passed", "skipped", "errors"):
            top = bottom + segs[s][i]
            d.rectangle([cx - slot * 0.3, ypix(top), cx + slot * 0.3, ypix(bottom)], fill=scol[s], outline=WHITE)
            bottom = top
        d.text((cx, y1 + 16), b, font=f, fill=BLACK, anchor="mm")
    for j, s in enumerate(("passed", "skipped", "errors")):
        lx = 380 + j * 80
        d.rectangle([lx, 38, lx + 14, 52], fill=scol[s])
        d.text((lx + 20, 45), s, font=f, fill=BLACK, anchor="lm")
    worst = builds[segs["errors"].index(max(segs["errors"]))]
    assert worst == "b4"
    add("h06", "stacked_bar", im, "Which build has the largest errors segment?", [worst])

    im, d = canvas(640, 420)
    f = font(13)
    d.text((320, 20), "Latency vs load (dashed line: 50 ms target)", font=font(16, True), fill=BLACK, anchor="mm")
    x0, y0, x1, y1 = 60, 50, 610, 380
    ypix = axes(d, x0, y0, x1, y1, 100, 20, f)
    ys = [62, 35, 71, 44, 58, 29, 80, 40, 66, 22, 57, 38]
    for i, y in enumerate(ys):
        x = x0 + 30 + i * 45
        d.ellipse([x - 6, ypix(y) - 6, x + 6, ypix(y) + 6], fill=PURPLE)
    dashed(d, (x0, ypix(50)), (x1, ypix(50)), fill=RED)
    above = sum(1 for y in ys if y > 50)
    assert above == 6 and min(abs(y - 50) for y in ys) >= 6
    add("h07", "scatter", im, "How many points are above the dashed line?", [above, "six"])

    slices = [("Docs", 32), ("Code", 24), ("Tests", 18), ("Build", 11), ("CI", 9), ("Other", 6)]
    assert sum(p for _, p in slices) == 100
    im, d = canvas(640, 400)
    f = font(14)
    d.text((320, 20), "Repository size by area", font=font(17, True), fill=BLACK, anchor="mm")
    pal = [BLUE, ORANGE, GREEN, RED, PURPLE, TEAL]
    start = -90.0
    for (name, p), c in zip(slices, pal):
        end = start + 360 * p / 100
        d.pieslice([60, 60, 360, 360], start, end, fill=c, outline=WHITE)
        start = end
    for i, ((name, p), c) in enumerate(zip(slices, pal)):
        y = 110 + i * 34
        d.rectangle([420, y - 8, 436, y + 8], fill=c)
        d.text((446, y), f"{name}  {p}%", font=f, fill=BLACK, anchor="lm")
    big = sum(1 for _, p in slices if p > 15)
    assert big == 3
    add("h08", "pie_chart", im, "How many slices are larger than 15%?", [big, "three"])

    sales, cost = [120, 135, 150, 128, 160, 142], [90, 100, 95, 110, 118, 96]
    im, d = canvas(900, 400)
    f = font(13)
    for k, (title, vals, col) in enumerate((("Sales", sales, BLUE), ("Cost", cost, ORANGE))):
        ox = k * 450
        d.text((ox + 225, 20), title + " (k$)", font=font(16, True), fill=BLACK, anchor="mm")
        ypix = axes(d, ox + 50, 50, ox + 430, 350, 200, 50, f)
        slot = 380 / 6
        for i, (m, val) in enumerate(zip(months, vals)):
            cx = ox + 50 + slot * (i + 0.5)
            d.rectangle([cx - slot * 0.3, ypix(val), cx + slot * 0.3, 349], fill=col)
            d.text((cx, ypix(val) - 10), str(val), font=f, fill=BLACK, anchor="mm")
            d.text((cx, 366), m, font=f, fill=BLACK, anchor="mm")
    diff = [s - c for s, c in zip(sales, cost)]
    best = months[diff.index(max(diff))]
    assert best == "Mar" and sorted(diff)[-1] - sorted(diff)[-2] >= 5
    add("h09", "two_charts", im, "In which month is sales minus cost the largest?", ["Mar", "March"])

    rows = {"alpha": [3, 7, 2, 5, 4], "beta": [6, 1, 8, 2, 5], "gamma": [4, 4, 4, 4, 3], "delta": [7, 6, 1, 3, 8],
            "epsilon": [2, 9, 5, 6, 1], "zeta": [5, 5, 6, 2, 4]}
    im, d = canvas(560, 360)
    f = font(14)
    d.text((280, 20), "Incidents per team and weekday", font=font(16, True), fill=BLACK, anchor="mm")
    for j, wd in enumerate(["Mon", "Tue", "Wed", "Thu", "Fri"]):
        d.text((180 + j * 70, 55), wd, font=font(14, True), fill=BLACK, anchor="mm")
    for i, (name, vals) in enumerate(rows.items()):
        y = 90 + i * 44
        d.text((100, y), name, font=f, fill=BLACK, anchor="rm")
        for j, val in enumerate(vals):
            shade = 255 - val * 22
            d.rectangle([148 + j * 70, y - 20, 212 + j * 70, y + 20], fill=(255, shade, shade), outline=WHITE)
            centre_text(d, (180 + j * 70, y), str(val), f)
    totals = {k: sum(v) for k, v in rows.items()}
    top = max(totals, key=totals.get)
    assert top == "delta" and sorted(totals.values())[-1] > sorted(totals.values())[-2]
    add("h10", "heatmap", im, "Which row has the highest total?", [top])

    # ── Diagrams ──────────────────────────────────────────────────────────────
    im, d = canvas(800, 560)
    f = font(14)
    req = box(d, 400, 40, 140, 40, "Request", f, fill=(230, 240, 250))
    hit = diamond(d, 400, 125, 170, 70, "Cache hit?", f)
    readc = box(d, 160, 230, 140, 40, "Read cache", f)
    qdb = box(d, 600, 230, 140, 40, "Query DB", f)
    valid = diamond(d, 600, 330, 150, 70, "Valid?", f)
    write = box(d, 440, 430, 140, 40, "Write cache", f)
    logerr = box(d, 700, 510, 130, 40, "Log error", f)
    ret = box(d, 160, 510, 130, 40, "Return", f, fill=(225, 245, 225))
    connect(d, req, hit)
    arrow(d, (315, 125), (160, 210)); d.text((215, 150), "yes", font=f, fill=BLACK, anchor="mm")
    arrow(d, (485, 125), (600, 210)); d.text((560, 150), "no", font=f, fill=BLACK, anchor="mm")
    connect(d, qdb, valid)
    arrow(d, (525, 330), (440, 410)); d.text((462, 355), "yes", font=f, fill=BLACK, anchor="mm")
    arrow(d, (675, 330), (700, 490)); d.text((706, 400), "no", font=f, fill=BLACK, anchor="mm")
    connect(d, readc, ret)
    connect(d, write, ret)
    connect(d, logerr, ret)
    add("h11", "flowchart", im,
        "If the answer to 'Cache hit?' is no and the answer to 'Valid?' is yes, which step runs right before 'Return'?",
        ["Write cache"])

    im, d = canvas(760, 420)
    f = font(14)
    pos = {"Fetch A": (100, 90), "Fetch B": (100, 300), "Lint": (300, 60), "Test": (300, 200), "Build": (300, 340),
           "Merge": (500, 160), "Deploy": (660, 250), "Notify": (660, 370)}
    bx = {k: box(d, x, y, 110, 40, k, f) for k, (x, y) in pos.items()}
    edges = [("Fetch A", "Lint"), ("Fetch A", "Test"), ("Fetch B", "Build"), ("Fetch B", "Test"), ("Lint", "Merge"),
             ("Test", "Merge"), ("Build", "Merge"), ("Merge", "Deploy"), ("Build", "Notify"), ("Deploy", "Notify")]
    for a, b in edges:
        connect(d, bx[a], bx[b])
    into = sum(1 for _, b in edges if b == "Merge")
    assert into == 3
    add("h12", "graph", im, "How many arrows point into 'Merge'?", [into, "three"])

    im, d = canvas(760, 400)
    f = font(15)
    pos = {"A": (70, 200), "B": (230, 90), "C": (400, 90), "D": (560, 90), "E": (230, 310), "F": (400, 200),
           "G": (400, 330), "H": (690, 200)}
    bx = {k: box(d, x, y, 60, 40, k, f) for k, (x, y) in pos.items()}
    edges = [("A", "B"), ("B", "C"), ("C", "D"), ("D", "H"), ("A", "E"), ("E", "F"), ("F", "C"), ("B", "F"),
             ("E", "G"), ("G", "F"), ("F", "D")]
    for a, b in edges:
        connect(d, bx[a], bx[b])
    adj = {}
    for a, b in edges:
        adj.setdefault(a, []).append(b)
    dist, q = {"A": 0}, deque(["A"])
    while q:
        u = q.popleft()
        for w in adj.get(u, []):
            if w not in dist:
                dist[w] = dist[u] + 1
                q.append(w)
    assert dist["H"] == 4
    add("h13", "graph", im, "Following the arrows, what is the fewest number of arrows needed to get from A to H?",
        [dist["H"], "four"])

    im, d = canvas(820, 460)
    f = font(13)
    pos = {"Web": (70, 150), "Mobile": (70, 310), "API": (230, 230), "Auth": (420, 50), "Users": (420, 140),
           "Orders": (420, 230), "Search": (420, 320), "Billing": (420, 410), "Cache": (650, 50), "DB": (650, 185),
           "Queue": (650, 280), "Index": (650, 360), "Stripe": (650, 430)}
    bx = {k: box(d, x, y, 100, 36, k, f) for k, (x, y) in pos.items()}
    edges = [("Web", "API"), ("Mobile", "API"), ("API", "Auth"), ("API", "Users"), ("API", "Orders"),
             ("API", "Search"), ("API", "Billing"), ("Auth", "Cache"), ("Users", "DB"), ("Orders", "DB"),
             ("Orders", "Queue"), ("Search", "Index"), ("Billing", "Stripe")]
    for a, b in edges:
        connect(d, bx[a], bx[b])
    out_api = sum(1 for a, _ in edges if a == "API")
    assert out_api == 5
    add("h14", "architecture", im, "How many components does 'API' send arrows to?", [out_api, "five"])

    tree = ["project/", "  docs/", "    index.md", "    setup.md", "  src/", "    main.py", "    utils/",
            "      a.py", "      b.py", "    models/", "      user.py", "      order.py", "      item.py",
            "  tests/", "    test_main.py", "  README.md"]
    im, d, fg = window("Explorer", w=420, h=560, dark=True)
    f = font(14)
    for i, line in enumerate(tree):
        depth = (len(line) - len(line.lstrip())) // 2
        name = line.strip()
        y = 60 + i * 30
        x = 24 + depth * 22
        if name.endswith("/"):
            d.text((x, y), "v", font=font(11), fill=GREY, anchor="lm")
            d.rectangle([x + 14, y - 6, x + 28, y + 6], fill=YELLOW)
            d.text((x + 36, y), name[:-1], font=f, fill=fg, anchor="lm")
        else:
            d.rectangle([x + 16, y - 7, x + 26, y + 7], outline=DARK_FG)
            d.text((x + 36, y), name, font=f, fill=fg, anchor="lm")
    src = tree.index("  src/")
    end = next(i for i in range(src + 1, len(tree)) if (len(tree[i]) - len(tree[i].lstrip())) <= 2)
    files = sum(1 for line in tree[src + 1:end] if not line.strip().endswith("/"))
    assert files == 6
    add("h15", "file_tree", im, "How many files (not folders) are inside the src folder, counting its subfolders?",
        [files, "six"])

    im, d = canvas(760, 460)
    f = font(14)
    st = {"Idle": box(d, 100, 100, 110, 44, "Idle", f, radius=20), "Running": box(d, 380, 100, 120, 44, "Running", f,
                                                                                     radius=20),
          "Paused": box(d, 380, 330, 120, 44, "Paused", f, radius=20),
          "Stopped": box(d, 660, 330, 120, 44, "Stopped", f, radius=20, fill=(235, 235, 235)),
          "Error": box(d, 660, 100, 110, 44, "Error", f, radius=20, fill=(250, 230, 230))}
    trans = [("Idle", "Running", "start", 0), ("Running", "Paused", "pause", -12), ("Paused", "Running", "resume", -12),
             ("Running", "Stopped", "stop", 0), ("Paused", "Stopped", "halt", 0), ("Running", "Error", "fail", 0)]
    for a, b, lab, off in trans:
        connect_offset(d, st[a], st[b], off, label=lab, f=f)
    d.line([(660, 78), (660, 40), (100, 40)], fill=BLACK, width=2)
    arrow(d, (100, 40), (100, 78)); d.rectangle([350, 31, 410, 49], fill=WHITE)
    centre_text(d, (380, 40), "reset", f)
    ev = [lab for a, b, lab, _ in trans if a == "Paused" and b == "Running"]
    assert ev == ["resume"]
    add("h16", "state_machine", im, "Which event moves the machine from Paused to Running?", ev)

    im, d = canvas(1000, 420)
    f, fb = font(12), font(13, True)
    tables = {"customer": ((110, 90), ["id", "name"]), "order": ((420, 90), ["id", "customer_id", "placed_at"]),
              "product": ((760, 90), ["id", "title"]), "payment": ((110, 330), ["id", "order_id", "amount"]),
              "shipment": ((300, 330), ["id", "order_id"]),
              "order_item": ((590, 330), ["order_id", "product_id", "qty"]),
              "review": ((900, 330), ["id", "product_id"])}
    tb = {}
    for name, ((cx, cy), cols) in tables.items():
        h = 26 + 20 * len(cols)
        top = cy - h / 2
        d.rectangle([cx - 80, top, cx + 80, top + h], fill=WHITE, outline=BLACK, width=2)
        d.rectangle([cx - 80, top, cx + 80, top + 24], fill=(220, 228, 240), outline=BLACK, width=2)
        centre_text(d, (cx, top + 12), name, fb)
        for i, c in enumerate(cols):
            d.text((cx - 70, top + 36 + i * 20), c, font=f, fill=BLACK, anchor="lm")
        tb[name] = (cx, cy, 160, h)
    fks = [("order", "customer"), ("order_item", "order"), ("order_item", "product"), ("payment", "order"),
           ("shipment", "order"), ("review", "product")]
    for a, b in fks:
        connect(d, tb[a], tb[b], fill=BLUE)
    counts = {}
    for _, b in fks:
        counts[b] = counts.get(b, 0) + 1
    most = max(counts, key=counts.get)
    assert most == "order" and counts["order"] == 3 and sorted(counts.values())[-2] == 2
    add("h17", "er_diagram", im, "Which table do the most foreign-key arrows point to?", [most])

    parts = ["User", "App", "API", "DB"]
    msgs = [("User", "App", "login"), ("App", "API", "POST /session"), ("API", "DB", "select user"),
            ("DB", "API", "row"), ("API", "App", "token"), ("App", "User", "welcome")]
    im, d = canvas(700, 460)
    f = font(13)
    xs = {p: 100 + i * 170 for i, p in enumerate(parts)}
    for p, x in xs.items():
        box(d, x, 40, 100, 36, p, font(14, True), fill=(235, 240, 250))
        dashed(d, (x, 58), (x, 440), fill=GREY, dash=6, gap=6, width=1)
    for i, (a, b, lab) in enumerate(msgs):
        y = 100 + i * 55
        arrow(d, (xs[a], y), (xs[b], y), fill=BLACK)
        centre_text(d, ((xs[a] + xs[b]) / 2, y - 12), lab, f)
    add("h18", "sequence_diagram", im, "Which participant sends the fourth message from the top?", [msgs[3][0]])

    im, d = canvas(760, 420)
    f = font(14)
    pos = {"core": (90, 210), "utils": (260, 110), "net": (260, 310), "ui": (440, 110), "cli": (440, 310),
           "app": (600, 110), "tests": (600, 310), "docs": (700, 210)}
    bx = {k: box(d, x, y, 90, 40, k, f) for k, (x, y) in pos.items()}
    edges = [("core", "utils"), ("core", "net"), ("utils", "ui"), ("net", "ui"), ("utils", "cli"), ("net", "cli"),
             ("ui", "app"), ("app", "tests"), ("cli", "tests"), ("tests", "docs")]
    for a, b in edges:
        connect(d, bx[a], bx[b])
    sources = [k for k in pos if all(b != k for _, b in edges)]
    assert sources == ["core"]
    add("h19", "graph", im, "Which box has no arrows pointing into it?", sources)

    im, d = canvas(860, 440)
    f = font(13)
    org = {"CEO": (430, 40), "CTO": (230, 140), "CFO": (650, 140), "Eng Lead": (80, 250), "QA Lead": (190, 250),
           "Infra Lead": (300, 250), "Data Lead": (410, 250), "Controller": (590, 250), "Payroll": (710, 250),
           "Dev 1": (60, 360), "Dev 2": (165, 360), "Dev 3": (270, 360), "Analyst": (410, 360)}
    bx = {k: box(d, x, y, 96, 36, k, f) for k, (x, y) in org.items()}
    reports = [("CEO", "CTO"), ("CEO", "CFO"), ("CTO", "Eng Lead"), ("CTO", "QA Lead"), ("CTO", "Infra Lead"),
               ("CTO", "Data Lead"), ("CFO", "Controller"), ("CFO", "Payroll"), ("Eng Lead", "Dev 1"),
               ("Eng Lead", "Dev 2"), ("QA Lead", "Dev 3"), ("Data Lead", "Analyst")]
    for a, b in reports:
        connect(d, bx[a], bx[b])
    direct = sum(1 for a, _ in reports if a == "CTO")
    assert direct == 4
    add("h20", "org_chart", im, "How many people report directly to the CTO?", [direct, "four"])

    # ── UI and tables ─────────────────────────────────────────────────────────
    runs = [("test_login", "PASSED", 0.8), ("test_upload", "FAILED", 3.2), ("test_cache", "PASSED", 1.1),
            ("test_search", "FAILED", 1.4), ("test_export", "FAILED", 2.6), ("test_email", "PASSED", 0.3),
            ("test_retry", "SKIPPED", 0.0), ("test_auth", "FAILED", 0.9), ("test_billing", "FAILED", 4.1),
            ("test_queue", "PASSED", 2.2), ("test_index", "FAILED", 2.0), ("test_media", "PASSED", 1.7),
            ("test_audit", "FAILED", 2.4), ("test_cli", "PASSED", 0.5)]
    im, d, fg = window("CI run #4821", w=560, h=500)
    table(d, 20, 44, ["Test", "Status", "Time (s)"], [(a, b, f"{c:.1f}") for a, b, c in runs], [230, 160, 130],
          row_h=30)
    slow_fail = sum(1 for _, s, tm in runs if s == "FAILED" and tm > 2.0)
    assert slow_fail == 4
    add("h21", "ui_table", im, "How many FAILED tests took longer than 2.0 seconds?", [slow_fail, "four"])

    inv = [("Hammer", "Hardware", 14), ("Paint", "Supplies", 30), ("Drill", "Hardware", 6), ("Gloves", "Safety", 50),
           ("Saw", "Hardware", 9), ("Tape", "Supplies", 75), ("Goggles", "Safety", 22), ("Wrench", "Hardware", 17),
           ("Brush", "Supplies", 40), ("Level", "Hardware", 5), ("Helmet", "Safety", 12)]
    im, d, fg = window("Inventory", w=520, h=420)
    table(d, 20, 44, ["Item", "Category", "Qty"], inv, [170, 190, 120], row_h=30)
    hw = sum(q for _, c, q in inv if c == "Hardware")
    assert hw == 51
    add("h22", "ui_table", im, "What is the total quantity of the items in the Hardware category?", [hw])

    roles = ["Admin", "Editor", "Viewer", "Guest"]
    perms = ["Read", "Write", "Delete", "Share", "Export"]
    grid = {"Admin": [1, 1, 1, 1, 1], "Editor": [1, 1, 0, 1, 0], "Viewer": [1, 0, 0, 0, 1], "Guest": [1, 0, 0, 0, 0]}
    im, d, fg = window("Role permissions", w=600, h=300)
    f = font(14)
    for j, p in enumerate(perms):
        d.text((200 + j * 85, 64), p, font=font(14, True), fill=fg, anchor="mm")
    for i, r in enumerate(roles):
        y = 110 + i * 44
        d.text((30, y), r, font=f, fill=fg, anchor="lm")
        for j, on in enumerate(grid[r]):
            x = 200 + j * 85
            d.rectangle([x - 10, y - 10, x + 10, y + 10], outline=GREY, width=2, fill=(BLUE if on else WHITE))
            if on:
                d.line([(x - 6, y), (x - 1, y + 5), (x + 7, y - 6)], fill=WHITE, width=3)
    ed = sum(grid["Editor"])
    assert ed == 3
    add("h23", "ui", im, "How many permissions does the Editor role have?", [ed, "three"])

    toggles = [("Auto-save", 1), ("Spell check", 0), ("Line numbers", 1), ("Word wrap", 1), ("Minimap", 0),
               ("Telemetry", 0), ("Format on save", 1), ("Bracket pairs", 1), ("Sticky scroll", 0), ("Ligatures", 1)]
    im, d, fg = window("Editor settings", w=460, h=500, dark=True)
    f = font(14)
    for i, (name, on) in enumerate(toggles):
        y = 66 + i * 42
        d.text((30, y), name, font=f, fill=fg, anchor="lm")
        x = 360
        d.rounded_rectangle([x, y - 11, x + 44, y + 11], radius=11, fill=(GREEN if on else DARK_PANEL),
                            outline=GREY)
        kx = x + 33 if on else x + 11
        d.ellipse([kx - 8, y - 8, kx + 8, y + 8], fill=WHITE)
    n_on = sum(on for _, on in toggles)
    assert n_on == 6
    add("h24", "ui", im, "How many of the toggles are switched on?", [n_on, "six"])

    listing = [("src", None), ("  bundle.js", "3.1 MB"), ("  styles.css", "88 KB"), ("assets", None),
               ("  logo.png", "820 KB"), ("  hero.jpg", "1.4 MB"), ("  icon.svg", "12 KB"), ("  bg.webp", "960 KB"),
               ("docs", None), ("  guide.pdf", "2.2 MB")]
    im, d, fg = window("Files", w=480, h=420)
    f = font(14)
    d.text((30, 54), "Name", font=font(14, True), fill=fg, anchor="lm")
    d.text((340, 54), "Size", font=font(14, True), fill=fg, anchor="lm")
    for i, (name, size) in enumerate(listing):
        y = 90 + i * 30
        if size is None:
            d.rectangle([30, y - 6, 44, y + 6], fill=YELLOW)
            d.text((52, y), name, font=font(14, True), fill=fg, anchor="lm")
        else:
            d.text((52, y), name.strip(), font=f, fill=fg, anchor="lm")
            d.text((340, y), size, font=f, fill=fg, anchor="lm")

    def kb(s):
        n_, u = s.split()
        return float(n_) * (1024 if u == "MB" else 1)
    start = listing.index(("assets", None)) + 1
    stop = listing.index(("docs", None))
    largest = max(listing[start:stop], key=lambda r: kb(r[1]))[0].strip()
    assert largest == "hero.jpg"
    add("h25", "ui", im, "What is the largest file in the assets folder?", [largest, "hero"])

    year, month = 2026, 4  # April 2026 starts on a Wednesday
    events = {2: ["Standup"], 7: ["Review"], 8: ["Demo", "1:1"], 13: ["Retro"], 15: ["Planning"], 16: ["Standup"],
              21: ["Release"], 22: ["Sync"], 28: ["Offsite"], 29: ["Retro", "Party"]}
    im, d = canvas(760, 520)
    f, fs = font(13, True), font(11)
    d.text((380, 22), "April 2026", font=font(17, True), fill=BLACK, anchor="mm")
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    cw, ch = 104, 80
    for j, wd in enumerate(days):
        centre_text(d, (20 + j * cw + cw / 2, 55), wd, f)
    weeks = calendar.Calendar(firstweekday=0).monthdayscalendar(year, month)
    for r, wk in enumerate(weeks):
        for j, day in enumerate(wk):
            x, y = 20 + j * cw, 70 + r * ch
            d.rectangle([x, y, x + cw, y + ch], outline=LGREY, fill=WHITE if day else (245, 245, 245))
            if day:
                d.text((x + 6, y + 12), str(day), font=fs, fill=GREY, anchor="lm")
                for k, ev in enumerate(events.get(day, [])):
                    d.rounded_rectangle([x + 6, y + 26 + k * 24, x + cw - 6, y + 46 + k * 24], radius=4,
                                        fill=(214, 228, 248))
                    d.text((x + 10, y + 36 + k * 24), ev, font=fs, fill=BLACK, anchor="lm")
    wed = sum(len(evs) for day, evs in events.items() if calendar.weekday(year, month, day) == 2)
    assert calendar.weekday(year, month, 1) == 2 and wed == 6
    add("h26", "calendar", im, "How many events are on Wednesdays in this calendar?", [wed, "six"])

    board = {"To Do": [("Fix login bug", "sam"), ("Write docs", "kim"), ("Add search", "lee")],
             "In Progress": [("Refactor API", "sam"), ("New icons", "kim"), ("Cache layer", "sam"),
                             ("Upgrade deps", "lee"), ("CSV export", "kim")],
             "Done": [("Setup CI", "sam"), ("Dark mode", "lee")]}
    im, d = canvas(780, 520, (236, 238, 242))
    f, fs = font(13), font(11)
    for c, (col, cards) in enumerate(board.items()):
        x = 20 + c * 255
        d.rounded_rectangle([x, 20, x + 240, 500], radius=8, fill=(222, 226, 232))
        d.text((x + 12, 40), f"{col} ({len(cards)})", font=font(14, True), fill=BLACK, anchor="lm")
        for k, (title, who) in enumerate(cards):
            y = 66 + k * 84
            d.rounded_rectangle([x + 10, y, x + 230, y + 72], radius=6, fill=WHITE, outline=(200, 204, 210))
            d.text((x + 22, y + 22), title, font=f, fill=BLACK, anchor="lm")
            d.text((x + 22, y + 50), "@" + who, font=fs, fill=BLUE, anchor="lm")
    sam = sum(1 for _, who in board["In Progress"] if who == "sam")
    assert sam == 2
    add("h27", "kanban", im, "How many cards in the In Progress column are assigned to @sam?", [sam, "two"])

    fields = [("Username", "new_user", None), ("Email", "tent@", "Enter a valid email"), ("Password", "******", None),
              ("Confirm password", "*****", "Passwords do not match"), ("Phone", "", None),
              ("Postcode", "12", "Postcode is too short")]
    im, d, fg = window("Sign up", w=480, h=560)
    f = font(14)
    for i, (name, val, err) in enumerate(fields):
        y = 60 + i * 80
        d.text((30, y), name, font=f, fill=fg, anchor="lm")
        d.rectangle([30, y + 12, 440, y + 42], fill=WHITE, outline=(RED if err else GREY), width=2)
        d.text((40, y + 27), val, font=f, fill=BLACK, anchor="lm")
        if err:
            d.text((30, y + 56), err, font=font(12), fill=RED, anchor="lm")
    n_err = sum(1 for *_, e in fields if e)
    assert n_err == 3
    add("h28", "ui", im, "How many fields show an error?", [n_err, "three"])

    tabs = [("Inbox", 12), ("Mentions", 3), ("Alerts", 0), ("Tasks", 7), ("Archive", 0), ("Reviews", 5)]
    im, d, fg = window("Notifications", w=720, h=200)
    f = font(14)
    x = 20
    for name, cnt in tabs:
        w = d.textlength(name, font=f) + (48 if cnt else 26)
        d.rectangle([x, 60, x + w, 96], fill=WHITE, outline=(200, 200, 200))
        d.text((x + 12, 78), name, font=f, fill=fg, anchor="lm")
        if cnt:
            bx_ = x + w - 22
            d.ellipse([bx_ - 11, 67, bx_ + 11, 89], fill=RED)
            centre_text(d, (bx_, 78), str(cnt), font(11, True), WHITE)
        x += w + 8
    total = sum(c for _, c in tabs)
    assert total == 27
    add("h29", "ui", im, "How many unread items are there in total across all the tabs?", [total])

    log = [("INFO", "server started on :8080"), ("INFO", "loaded 42 routes"), ("ERROR", "config key missing: SMTP"),
           ("INFO", "worker 1 ready"), ("WARN", "slow query 1240 ms"), ("INFO", "cache warmed"),
           ("ERROR", "upload failed: disk full"), ("INFO", "retrying upload"), ("ERROR", "retry failed"),
           ("WARN", "memory at 85%"), ("INFO", "gc completed"), ("ERROR", "worker 2 crashed"),
           ("INFO", "worker 2 restarted"), ("INFO", "health check ok")]
    im, d = canvas(720, 520, (24, 24, 26))
    f = font(13)
    colours = {"INFO": (150, 200, 150), "WARN": YELLOW, "ERROR": (240, 90, 90)}
    for i, (lvl, msg) in enumerate(log):
        y = 30 + i * 34
        d.text((20, y), f"10:{i + 2:02d}:1{i % 10}", font=f, fill=(140, 140, 140), anchor="lm")
        d.text((110, y), lvl, font=font(13, True), fill=colours[lvl], anchor="lm")
        d.text((180, y), msg, font=f, fill=(220, 220, 220), anchor="lm")
    first_warn = next(i for i, (lvl, _) in enumerate(log) if lvl == "WARN")
    after = sum(1 for lvl, _ in log[first_warn + 1:] if lvl == "ERROR")
    assert after == 3
    add("h30", "log", im, "How many ERROR lines come after the first WARN line?", [after, "three"])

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
