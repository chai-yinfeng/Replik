# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "pillow", "reportlab"]
# ///
"""兜底 PDF:把 data/lines/<S>/ 的行图按系统裁好,排成可直接演奏的 A4 谱。

用法:
    uv run --script experiments/p0/make_pdf.py A B C
    uv run --script experiments/p0/make_pdf.py A -o out.pdf --debug

输入 data/lines/<S>/segments.json 与 NNN.png(不修改它们),默认输出 data/fusion/<S>/fallback.pdf。

处理:
1. 每张行图用五线谱线检测出系统(大谱表),按墨迹行向外扩展,把和弦名、小节号、8va、踏板、
   加线音符、指法等谱外内容并入最近的系统;一张图有多个系统时在两者之间最空的一行切开。
2. 首屏系统上方不相连的文字块作为标题块,放在第一页顶部居中;其余与系统相距较远的墨迹(水印等)丢弃。
3. 转灰度,背景按众数灰度线性拉到纯白;不锐化、不重采样,像素原样无损嵌入。
4. A4 竖版,系统统一缩放到版心宽度;按墨迹边界算间距,每页尽量放满,页内余量均分到间距(有上限),
   最后一页用前面各页的间距,不拉伸;页脚居中页码。
"""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"

MM = 72 / 25.4
PAGE_MARGIN = 12 * MM      # 页边距
FOOTER = 8 * MM            # 页脚区高度(页码)
GAP_MIN = 5 * MM           # 系统墨迹之间的最小间距
GAP_MAX = 12 * MM          # 余量均分后间距上限
TITLE_GAP = 8 * MM         # 标题块与第一个系统的间距
ATTACH_GAP = 2.5           # 墨迹行间空白 < 2.5 个 staff space 视为相连
FAR_ATTACH = 6             # 不相连的墨迹块离系统 <= 6 个 staff space 仍并入(非首屏的上方、所有屏的下方)
PAD = 1.0                  # 裁切四周白边(staff space)


# ---------------------------------------------------------------- 系统检测(extract_lines 也用)

def true_runs(mask):
    """一维布尔数组的连续 True 段 [(start, end_inclusive)]。"""
    idx = np.flatnonzero(mask)
    if not len(idx):
        return []
    cut = np.flatnonzero(np.diff(idx) > 1)
    starts = np.r_[idx[0], idx[cut + 1]]
    ends = np.r_[idx[cut], idx[-1]]
    return list(zip(starts.tolist(), ends.tolist()))


def find_systems(gray):
    """在灰度图里找系统。返回 [{top, bottom, space, staves:[[5 条线的 y]], x0, x1}],自上而下。

    谱线 = 墨迹占行宽 > 30% 的细行(粗的深色带如键盘不算);等距的 5 条为一个谱表;
    相邻谱表之间有一列几乎全黑(小节线)则属于同一系统。
    """
    h, w = gray.shape
    ink = gray < 128
    frac = ink.mean(axis=1)
    lines = [((a + b) / 2, b - a + 1) for a, b in true_runs(frac > 0.3)]
    max_thick = max(4, h // 200)
    thin = [y for y, t in lines if t <= max_thick]
    staves, i = [], 0
    while i + 5 <= len(thin):
        ys = thin[i:i + 5]
        g = np.diff(ys)
        if g.min() >= 4 and g.max() <= h / 10 and g.max() - g.min() <= max(2, 0.2 * np.median(g)):
            staves.append(ys)
            i += 5
        else:
            i += 1
    dark = gray < 160
    systems = []
    for st in staves:
        if systems:
            prev = systems[-1]["staves"][-1]
            a, b = int(round(prev[-1])), int(round(st[0]))
            if b > a + 1 and dark[a:b + 1].mean(axis=0).max() >= 0.95:
                systems[-1]["staves"].append(st)
                continue
        systems.append({"staves": [st]})
    for s in systems:
        ys = [y for st in s["staves"] for y in st]
        s["top"], s["bottom"] = int(min(ys)), int(max(ys))
        s["space"] = float(np.median([np.median(np.diff(st)) for st in s["staves"]]))
        # 谱线的水平范围:第一个谱表 5 条线中至少 4 条有墨迹的列
        rows = [int(round(y)) for y in s["staves"][0]]
        cols = np.flatnonzero(ink[rows].sum(axis=0) >= 4)
        runs = true_runs(np.isin(np.arange(w), cols))
        a, b = max(runs, key=lambda r: r[1] - r[0]) if runs else (0, w - 1)
        s["x0"], s["x1"] = int(a), int(b)
    return systems


# ---------------------------------------------------------------- 裁切

def whiten(gray):
    """背景(众数灰度)线性拉到 255,其余按比例,结果截断到 0..255。"""
    hist = np.bincount(gray.ravel(), minlength=256)
    bg = int(np.argmax(hist[128:])) + 128
    if bg >= 255:
        return gray
    out = gray.astype(np.float32) * (255.0 / bg)
    return np.clip(np.rint(out), 0, 255).astype(np.uint8)


def _bbox_cols(ink, r0, r1):
    cols = np.flatnonzero(ink[r0:r1 + 1].sum(axis=0) >= 2)
    return (int(cols[0]), int(cols[-1])) if len(cols) else None


def _crop(gray, r0, r1, c0, c1, pad):
    """裁 [r0..r1]x[c0..c1] 外加 pad 白边;超出原图的部分补白。"""
    h, w = gray.shape
    R0, R1, C0, C1 = r0 - pad, r1 + pad, c0 - pad, c1 + pad
    out = np.full((R1 - R0 + 1, C1 - C0 + 1), 255, np.uint8)
    sr0, sr1, sc0, sc1 = max(R0, 0), min(R1, h - 1), max(C0, 0), min(C1, w - 1)
    out[sr0 - R0:sr1 - R0 + 1, sc0 - C0:sc1 - C0 + 1] = gray[sr0:sr1 + 1, sc0:sc1 + 1]
    return out


def cut_image(gray, first):
    """一张行图 -> (系统块列表, 标题块或 None)。块 = dict(img, ink_top, ink_bottom, space, staff_h_px)。

    ink_top/ink_bottom 是墨迹在块内的行号(排版按墨迹算间距)。
    """
    systems = find_systems(gray)
    if not systems:
        return [], None
    ink = gray < 160
    rowink = ink.sum(axis=1) >= 2
    space = float(np.median([s["space"] for s in systems]))
    runs = true_runs(rowink)
    # 行墨迹段按空白 < ATTACH_GAP 合并成簇
    clusters = []
    for a, b in runs:
        if clusters and a - clusters[-1][1] - 1 < ATTACH_GAP * space:
            clusters[-1][1] = b
        else:
            clusters.append([a, b])
    # 每个系统的行范围:先取与其谱线重叠的簇
    ext = []
    for s in systems:
        cs = [c for c in clusters if c[0] <= s["bottom"] and c[1] >= s["top"]]
        ext.append([min(c[0] for c in cs), max(c[1] for c in cs)] if cs else [s["top"], s["bottom"]])
    # 相邻系统落在同一簇:在两者谱线之间墨迹最少的行切开(多个最少取中间)
    for k in range(len(systems) - 1):
        if ext[k][1] >= systems[k + 1]["top"] or ext[k + 1][0] <= systems[k]["bottom"]:
            a, b = systems[k]["bottom"] + 1, systems[k + 1]["top"] - 1
            cnt = ink[a:b + 1].sum(axis=1)
            mins = np.flatnonzero(cnt == cnt.min())
            cut = a + int(mins[len(mins) // 2])
            ext[k][1] = min(ext[k][1], cut - 1)
            ext[k + 1][0] = max(ext[k + 1][0], cut + 1)
    # 不与任何系统重叠的簇:系统之间的并入较近的一侧;上方/下方的按距离决定并入、标题或丢弃
    title = None
    for c in clusters:
        if any(c[0] <= e[1] and c[1] >= e[0] for e in ext):
            continue
        above = [k for k, e in enumerate(ext) if e[0] > c[1]]
        below = [k for k, e in enumerate(ext) if e[1] < c[0]]
        if above and below:
            ka, kb = above[0], below[-1]
            da, db = ext[ka][0] - c[1], c[0] - ext[kb][1]
            k = ka if da < db else kb
        elif above:  # 簇在第一个系统上方
            k = above[0]
            if first:
                title = [min(title[0], c[0]), max(title[1], c[1])] if title else list(c)
                continue
            if ext[k][0] - c[1] > FAR_ATTACH * space:
                continue
        else:  # 簇在最后一个系统下方
            k = below[-1]
            if c[0] - ext[k][1] > FAR_ATTACH * space:
                continue
        ext[k] = [min(ext[k][0], c[0]), max(ext[k][1], c[1])]
    pad = int(round(PAD * space))
    blocks = []
    for s, (r0, r1) in zip(systems, ext):
        cb = _bbox_cols(ink, r0, r1)
        if cb is None:
            continue
        img = _crop(gray, r0, r1, cb[0], cb[1], pad)
        blocks.append(dict(img=img, ink_top=pad, ink_bottom=pad + r1 - r0, space=s["space"],
                           staff_h_px=4 * s["space"], rows=(r0, r1)))
    tblock = None
    if title:
        cb = _bbox_cols(ink, title[0], title[1])
        if cb is not None:
            img = _crop(gray, title[0], title[1], cb[0], cb[1], pad)
            tblock = dict(img=img, ink_top=pad, ink_bottom=pad + title[1] - title[0])
    return blocks, tblock


def collect(sample):
    """读 data/lines/<S>/,返回 (系统块列表, 标题块)。每块附 src(文件名)与 start_s。"""
    d = DATA / "lines" / sample
    segs = json.loads((d / "segments.json").read_text())["segments"]
    blocks, title = [], None
    for n, s in enumerate(segs):
        name = f"{s['index']:03d}.png"
        gray = whiten(np.asarray(Image.open(d / name).convert("L")))
        bs, t = cut_image(gray, first=(n == 0))
        if t is not None and title is None:
            title = t
        for b in bs:
            b["src"], b["start_s"] = f"{sample}/{name}", s["start_s"]
        blocks += bs
    return blocks, title


# ---------------------------------------------------------------- 排版

def layout(blocks, title, page_w, page_h):
    """返回 (pages, 每页系统数, 各满页的间距)。pages = [[(block, x, y_top, w, h)]],单位 pt,y 从页顶向下。"""
    W = page_w - 2 * PAGE_MARGIN
    widths = np.array([b["img"].shape[1] for b in blocks])
    med = float(np.median(widths))
    for b in blocks:
        w = b["img"].shape[1]
        # 统一缩放到版心宽;明显短的系统(< 80% 中位宽,如半行)按中位宽的比例,不拉伸
        b["scale"] = W / (w if w >= 0.8 * med else med)
        b["ink_h"] = (b["ink_bottom"] - b["ink_top"]) * b["scale"]
    top0 = PAGE_MARGIN
    avail_bottom = page_h - PAGE_MARGIN - FOOTER
    pages, y = [], top0
    if title is not None:
        ts = min(float(np.median([b["scale"] for b in blocks])), W / title["img"].shape[1])
        title["scale"] = ts
        title["ink_h"] = (title["ink_bottom"] - title["ink_top"]) * ts
        y = top0 + title["ink_h"] + TITLE_GAP
    page_start = y
    # 先按最小间距贪心分页
    groups, g = [], []
    for b in blocks:
        need = b["ink_h"] + (GAP_MIN if g else 0)
        if g and y + need > avail_bottom:
            groups.append((page_start, g))
            g, y = [], top0
            page_start = top0
            need = b["ink_h"]
        g.append(b)
        y += need
    groups.append((page_start, g))
    gaps = []
    for gi, (start, g) in enumerate(groups):
        total = sum(b["ink_h"] for b in g)
        room = (avail_bottom - start - total) / (len(g) - 1) if len(g) > 1 else GAP_MAX
        if gi < len(groups) - 1 and len(g) > 1:
            gap = min(GAP_MAX, room)
            gaps.append(gap)
        else:  # 最后一页不拉伸:沿用前面各页的间距
            gap = min(float(np.median(gaps)) if gaps else GAP_MIN, room)
        items, yy = [], start
        if gi == 0 and title is not None:
            t = title
            tw, th = t["img"].shape[1] * t["scale"], t["img"].shape[0] * t["scale"]
            items.append((t, (page_w - tw) / 2, top0 - t["ink_top"] * t["scale"], tw, th))
        for b in g:
            w, h = b["img"].shape[1] * b["scale"], b["img"].shape[0] * b["scale"]
            items.append((b, PAGE_MARGIN, yy - b["ink_top"] * b["scale"], w, h))
            yy += b["ink_h"] + gap
        pages.append(items)
    return pages, [len(g) for _, g in groups], gaps


def make_pdf(sample, out, debug=False):
    """生成兜底 PDF,返回统计 dict。fuse.py 的 write_pdf 也调用这里。"""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    blocks, title = collect(sample)
    if not blocks:
        raise SystemExit(f"{sample}: 行图里没有检测到系统")
    page_w, page_h = A4
    pages, per_page, gaps = layout(blocks, title, page_w, page_h)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(out), pagesize=A4)
    c.setTitle(f"{sample} fallback")
    for pn, items in enumerate(pages, 1):
        for b, x, ytop, w, h in items:
            c.drawImage(ImageReader(Image.fromarray(b["img"])), x, page_h - ytop - h, width=w, height=h)
            if debug and "src" in b:
                c.setFont("Helvetica", 6)
                c.drawString(x, page_h - ytop - h - 6, f"{b['src']}  {b['start_s']:.1f}s")
        c.setFont("Helvetica", 9)
        c.drawCentredString(page_w / 2, PAGE_MARGIN, str(pn))
        c.showPage()
    c.save()
    staff_mm = [b["staff_h_px"] * b["scale"] / MM for b in blocks]
    dpi = [72 / b["scale"] for b in blocks]
    return dict(systems=len(blocks), pages=len(pages), per_page=per_page, title=title is not None,
                staff_mm=(round(min(staff_mm), 2), round(max(staff_mm), 2)),
                dpi=(round(min(dpi)), round(max(dpi))),
                gap_mm=(round(min(gaps) / MM, 1), round(max(gaps) / MM, 1)) if gaps else None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("samples", nargs="+", help="样本键,如 A B C")
    ap.add_argument("-o", "--out", help="输出路径(只给一个样本时可用),默认 data/fusion/<S>/fallback.pdf")
    ap.add_argument("--debug", action="store_true", help="在每个系统下印行图文件名与起始秒数")
    a = ap.parse_args()
    if a.out and len(a.samples) > 1:
        ap.error("-o 只能配一个样本")
    for s in a.samples:
        out = Path(a.out) if a.out else DATA / "fusion" / s / "fallback.pdf"
        info = make_pdf(s, out, a.debug)
        print(s, out, json.dumps(info, ensure_ascii=False))


if __name__ == "__main__":
    main()
