# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "pillow", "reportlab"]
# ///
"""把 extract_lines.py 切出的行图按系统裁好,排成可直接演奏的 A4 谱。

用法:
    uv run --script scripts/make_pdf.py <lines_dir> -o score.pdf
    uv run --script scripts/make_pdf.py <lines_dir> -o score.pdf --debug

输入 <lines_dir>/segments.json 与 NNN.png(不修改它们)。

处理:
1. 每张行图用五线谱线检测出系统(大谱表),按墨迹行向外扩展,把和弦名、小节号、8va、踏板、
   加线音符、指法等谱外内容并入最近的系统;一张图有多个系统时在两者之间最空的一行切开。
2. 首屏系统上方不相连的文字块作为标题块,放在第一页顶部居中;其余与系统相距较远的墨迹(水印等)丢弃。
3. 转灰度,背景按众数灰度线性拉到纯白;视频画框(贯穿全宽的深色横带及其上的水印、贯穿全高的深色竖线)
   在检测与裁切前置白;谱线偏灰(浅色或发虚)的行图再做单调的灰度曲线(gamma),
   把谱线灰度压到接近黑、纯白不变、抗锯齿过渡保留。不二值化、不锐化、不重采样,像素无损嵌入。
4. A4,全曲一个缩放比例(谱表大小一致),各系统谱线左端对齐,"最左谱外内容到最右墨迹"刚好占满版心宽,
   右边缘允许不齐;按墨迹边界算间距,优先常规间距,能减少页数才收紧间距,页内余量均分到间距(有上限),
   最后一页用前面各页的间距,不拉伸;页脚居中页码。
   方向默认自动:竖版下谱表高度(中位数)低于 CFG["landscape_below_mm"] 时整份改用横版,其余规则不变。
"""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image

MM = 72 / 25.4
PAGE_MARGIN = 12 * MM      # 页边距
FOOTER = 8 * MM            # 页脚区高度(页码)
GAP_MIN = 5 * MM           # 常规系统间距下限
GAP_MAX = 12 * MM          # 余量均分后间距上限
TITLE_GAP = 8 * MM         # 标题块与第一个系统的间距
ATTACH_GAP = 2.5           # 墨迹行间空白 < 2.5 个 staff space 视为相连
FAR_ATTACH = 6             # 不相连的墨迹块离系统 <= 6 个 staff space 仍并入(非首屏的上方、所有屏的下方)
PAD = 1.0                  # 裁切四周白边(staff space)

CFG = dict(
    landscape_below_mm=5.5,  # auto:竖版谱表高度(中位数)低于它则改横版
    line_target=40,          # 对比度:谱线灰度比它浅时,用 gamma 曲线把谱线灰度映射到它(0 黑 .. 255 白)
    # 画框(播放器黑边等):深色(< frame_dark)像素占行宽 >= frame_frac 的连续行,厚度 >= frame_band_h × 图高
    #   或贴着图的上/下边缘(行图裁切后只剩一窄条),是横带;深色像素占列高 >= frame_frac 的列是竖线/竖带。
    #   二者外扩 frame_pad 像素后当作背景
    frame_dark=160, frame_frac=0.9, frame_band_h=0.02, frame_pad=2,
    # 横带两侧 max(横带厚度, halo_h × 图高) 内,浅色(>= halo_light)且离较深像素(< halo_light)超过
    #   halo_keep 像素的像素也置白:去掉横带附近压在白底上的浅色水印,谱面符号的抗锯齿边缘(紧挨深色笔画)保留
    halo_light=200, halo_keep=2, halo_h=0.1,
)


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


def line_level(gray):
    """谱线灰度:各行 30% 分位灰度的最小值(谱线占行宽 > 30%,谱线所在行的 30% 分位就是谱线的灰度)。"""
    return int(np.percentile(gray, 30, axis=1).min())


def ink_threshold(gray):
    """墨迹阈值(灰度低于它算墨迹)。背景 bg = 亮部(>= 128)众数,谱线灰度 L 见 line_level。
    深色谱线(L < 64)沿用 128;浅灰或发虚的谱线取 L 与 bg 的中点。"""
    lvl = line_level(gray)
    if lvl < 64:
        return 128
    hist = np.bincount(gray.ravel(), minlength=256)
    bg = int(np.argmax(hist[128:])) + 128
    return (lvl + bg) / 2


def find_systems(gray):
    """在灰度图里找系统。返回 [{top, bottom, space, staves:[[5 条线的 y]], x0, x1}],自上而下。

    谱线 = 墨迹占行宽 > 30% 的细行(与符杠连成的稍厚段取墨迹最多的一行;很厚的深色带如键盘不算);
    等距的 5 条为一个谱表(重叠的候选取谱线更长的);
    相邻谱表之间有一列几乎全黑(小节线)则属于同一系统。
    """
    h, w = gray.shape
    ink = gray < ink_threshold(gray)
    frac = ink.mean(axis=1)
    max_thick = max(4, h // 200)
    thin = []
    for a, b in true_runs(frac > 0.3):
        if b - a + 1 <= max_thick:
            thin.append(((a + b) / 2, frac[a:b + 1].max()))
        elif b - a + 1 <= 3 * max_thick:  # 谱线与紧贴的符杠连成一段:取墨迹最多的一行
            thin.append((a + float(np.argmax(frac[a:b + 1])), frac[a:b + 1].max()))
    # 候选:连续 5 条等距细行;按 5 条里最短一条的长度从高到低取,互不重叠
    # (长符杠、成排加线也可能凑成等距的几条,但比真谱线短)
    cand = []
    for i in range(len(thin) - 4):
        ys = [y for y, _ in thin[i:i + 5]]
        g = np.diff(ys)
        if g.min() >= 4 and g.max() <= h / 10 and g.max() - g.min() <= max(2, 0.2 * np.median(g)):
            cand.append((min(f for _, f in thin[i:i + 5]), i, ys))
    staves, used = [], set()
    for _, i, ys in sorted(cand, key=lambda c: -c[0]):
        if used.isdisjoint(range(i, i + 5)):
            staves.append(ys)
            used.update(range(i, i + 5))
    staves.sort()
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


def contrast_lut(gray):
    """对比度曲线(256 项查找表)。谱线灰度 L(line_level)<= line_target 时为恒等;
    否则 v -> 255 * (v/255)^g,g 使 L 映射到 line_target:0 与 255 不动,单调、平滑。"""
    lvl, t = line_level(gray), CFG["line_target"]
    x = np.arange(256) / 255.0
    if lvl <= t:
        return np.arange(256, dtype=np.uint8)
    g = np.log(t / 255.0) / np.log(lvl / 255.0)
    return np.clip(np.rint(255.0 * x ** g), 0, 255).astype(np.uint8)


def frame_mask(gray):
    """视频画框类的非谱面区域(要置白的像素):贯穿全宽的实心深色横带(连同附近的浅色水印)、贯穿全高的深色竖线。
    谱线虽贯穿全宽但很细,小节线、符干不贯穿全高,都不受影响。没有画框时返回 None。extract_lines 也用。"""
    h, w = gray.shape
    dark = gray < CFG["frame_dark"]
    pad = CFG["frame_pad"]
    rows, halo = np.zeros(h, bool), np.zeros(h, bool)
    for a, b in true_runs(dark.mean(axis=1) >= CFG["frame_frac"]):
        if b - a + 1 >= CFG["frame_band_h"] * h or a == 0 or b == h - 1:
            rows[max(a - pad, 0):b + pad + 1] = True
            t = max(b - a + 1, int(CFG["halo_h"] * h))
            halo[max(a - pad - t, 0):b + pad + t + 1] = True
    cols = np.zeros(w, bool)
    for a, b in true_runs(dark.mean(axis=0) >= CFG["frame_frac"]):
        cols[max(a - pad, 0):b + pad + 1] = True
    if not rows.any() and not cols.any():
        return None
    mask = np.zeros((h, w), bool)
    if halo.any():
        k = CFG["halo_keep"]
        deep = np.pad(gray < CFG["halo_light"], k)
        near = np.zeros_like(gray, bool)
        for dy in range(2 * k + 1):
            for dx in range(2 * k + 1):
                near |= deep[dy:dy + h, dx:dx + w]
        mask |= ~near
        mask[~halo] = False
    mask[rows] = True
    mask[:, cols] = True
    return mask


def remove_frame(gray):
    """把 frame_mask 的像素置白。返回新图(无画框时原样返回)。"""
    mask = frame_mask(gray)
    if mask is None:
        return gray
    out = gray.copy()
    out[mask] = 255
    return out


def _bbox_cols(ink, r0, r1):
    cols = np.flatnonzero(ink[r0:r1 + 1].sum(axis=0) >= 2)
    return (int(cols[0]), int(cols[-1])) if len(cols) else None


def _crop(gray, r0, r1, c0, c1, pad, lim=(0, None)):
    """裁 [r0..r1]x[c0..c1] 外加 pad 白边;超出原图的部分补白。
    lim = (首行, 末行):pad 白边不越过它(与相邻系统之间的切线),越过的行补白。"""
    h, w = gray.shape
    R0, R1, C0, C1 = r0 - pad, r1 + pad, c0 - pad, c1 + pad
    out = np.full((R1 - R0 + 1, C1 - C0 + 1), 255, np.uint8)
    lo, hi = lim[0], h - 1 if lim[1] is None else lim[1]
    sr0, sr1, sc0, sc1 = max(R0, 0, lo), min(R1, h - 1, hi), max(C0, 0), min(C1, w - 1)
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
    # 相邻系统落在同一簇:在两者谱线之间墨迹最少的行切开(多个最少取中间);lims 记切线,裁切白边不越过它
    lims = [[0, None] for _ in systems]
    for k in range(len(systems) - 1):
        if ext[k][1] >= systems[k + 1]["top"] or ext[k + 1][0] <= systems[k]["bottom"]:
            a, b = systems[k]["bottom"] + 1, systems[k + 1]["top"] - 1
            cnt = ink[a:b + 1].sum(axis=1)
            mins = np.flatnonzero(cnt == cnt.min())
            cut = a + int(mins[len(mins) // 2])
            ext[k][1] = min(ext[k][1], cut - 1)
            ext[k + 1][0] = max(ext[k + 1][0], cut + 1)
            lims[k][1], lims[k + 1][0] = cut, cut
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
    for s, (r0, r1), lim in zip(systems, ext, lims):
        cb = _bbox_cols(ink, r0, r1)
        if cb is None:
            continue
        img = _crop(gray, r0, r1, cb[0], cb[1], pad, lim)
        blocks.append(dict(img=img, ink_top=pad, ink_bottom=pad + r1 - r0, space=s["space"],
                           staff_h_px=4 * s["space"], rows=(r0, r1), staff_x=s["x0"] - cb[0] + pad))
    tblock = None
    if title:
        cb = _bbox_cols(ink, title[0], title[1])
        if cb is not None:
            img = _crop(gray, title[0], title[1], cb[0], cb[1], pad)
            tblock = dict(img=img, ink_top=pad, ink_bottom=pad + title[1] - title[0])
    return blocks, tblock


def collect(lines_dir):
    """读行图目录,返回 (系统块列表, 标题块)。每块附 src(文件名)与 start_s。"""
    segs = json.loads((lines_dir / "segments.json").read_text())["segments"]
    blocks, title = [], None
    for n, s in enumerate(segs):
        name = f"{s['index']:03d}.png"
        gray = remove_frame(whiten(np.asarray(Image.open(lines_dir / name).convert("L"))))
        bs, t = cut_image(gray, first=(n == 0))
        lut = contrast_lut(gray)
        for b in bs + ([t] if t is not None else []):
            b["img"] = lut[b["img"]]
        if t is not None and title is None:
            title = t
        for b in bs:
            b["src"], b["start_s"] = name, s["start_s"]
        blocks += bs
    return blocks, title


# ---------------------------------------------------------------- 排版

def layout(blocks, title, page_w, page_h):
    """返回 (pages, 每页系统数, 各满页的间距)。pages = [[(block, x, y_top, w, h)]],单位 pt,y 从页顶向下。"""
    W = page_w - 2 * PAGE_MARGIN
    # 全曲一个缩放比例:各系统谱线左端对齐到同一竖线,"最左的谱外内容 .. 最右的墨迹"整体刚好等于版心宽
    left = max(b["staff_x"] for b in blocks)
    right = max(b["img"].shape[1] - b["staff_x"] for b in blocks)
    scale = W / (left + right)
    for b in blocks:
        b["scale"] = scale
        b["x"] = PAGE_MARGIN + (left - b["staff_x"]) * scale
        b["ink_h"] = (b["ink_bottom"] - b["ink_top"]) * scale
    top0 = PAGE_MARGIN
    avail_bottom = page_h - PAGE_MARGIN - FOOTER
    if title is not None:
        ts = min(scale, W / title["img"].shape[1])
        title["scale"] = ts
        title["ink_h"] = (title["ink_bottom"] - title["ink_top"]) * ts

    def paginate(min_gap, title_gap):
        start = top0 + (title["ink_h"] + title_gap if title is not None else 0)
        groups = [(start, [])]
        y = start
        for block in blocks:
            row = groups[-1][1]
            need = block["ink_h"] + (min_gap if row else 0)
            if row and y + need > avail_bottom:
                row = []
                groups.append((top0, row))
                y, need = top0, block["ink_h"]
            if y + need > avail_bottom:
                return None
            row.append(block)
            y += need
        return groups

    groups = paginate(GAP_MIN, TITLE_GAP)
    if groups is None or len(groups) > 1:
        compact = paginate(3 * MM, 4 * MM)
        if compact is None:
            raise ValueError("单个系统或标题超出版心，请检查裁切和页面方向")
        if groups is None or len(compact) < len(groups):
            groups = compact
    # 末页只有一行时，能容纳就从上一页移一行，保持阅读顺序。
    if len(groups) > 1 and len(groups[-1][1]) == 1:
        prev, last = groups[-2][1], groups[-1][1]
        if len(prev) >= 3 and top0 + prev[-1]["ink_h"] + GAP_MIN + last[0]["ink_h"] <= avail_bottom:
            last.insert(0, prev.pop())
    pages, gaps = [], []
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
            items.append((b, b["x"], yy - b["ink_top"] * b["scale"], w, h))
            yy += b["ink_h"] + gap
        pages.append(items)
    return pages, [len(g) for _, g in groups], gaps


def make_pdf(lines_dir, out, debug=False, orientation="auto"):
    """生成 PDF,返回统计 dict。
    orientation:portrait / landscape / auto(竖版谱表高度中位数 < CFG["landscape_below_mm"] 则横版)。"""
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    blocks, title = collect(lines_dir)
    if not blocks:
        raise SystemExit(f"{lines_dir}: 行图里没有检测到系统")
    pagesize = A4
    if orientation == "landscape":
        pagesize = landscape(A4)
    elif orientation == "auto":
        layout(blocks, title, *A4)
        if np.median([b["staff_h_px"] * b["scale"] / MM for b in blocks]) < CFG["landscape_below_mm"]:
            pagesize = landscape(A4)
    page_w, page_h = pagesize
    pages, per_page, gaps = layout(blocks, title, page_w, page_h)
    out.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(out), pagesize=pagesize)
    c.setTitle(out.stem)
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
    rights = [b["x"] + b["img"].shape[1] * b["scale"] for b in blocks]
    # 决定缩放比例的系统(左侧谱外内容最宽、谱线右侧最长)及其超出中位数的量,便于发现异常宽的行
    lefts = [b["staff_x"] for b in blocks]
    spans = [b["img"].shape[1] - b["staff_x"] for b in blocks]
    kl, kr = int(np.argmax(lefts)), int(np.argmax(spans))
    return dict(orientation="landscape" if page_w > page_h else "portrait", systems=len(blocks), pages=len(pages), per_page=per_page, title=title is not None,
                staff_mm=(round(min(staff_mm), 2), round(max(staff_mm), 2)),
                dpi=round(72 / blocks[0]["scale"]),
                gap_mm=(round(min(gaps) / MM, 1), round(max(gaps) / MM, 1)) if gaps else None,
                right_ragged_mm=round((max(rights) - min(rights)) / MM, 1),
                widest_left=(blocks[kl]["src"], int(lefts[kl] - np.median(lefts))),
                widest_right=(blocks[kr]["src"], int(spans[kr] - np.median(spans))))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("lines_dir", type=Path, help="extract_lines.py 输出的 lines 目录")
    ap.add_argument("-o", "--out", type=Path, required=True, help="输出 PDF 路径")
    ap.add_argument("--debug", action="store_true", help="在每个系统下印行图文件名与起始秒数")
    ap.add_argument("--orientation", choices=["auto", "portrait", "landscape"], default="auto",
                    help="纸张方向;auto 在竖版谱表过小时改横版")
    a = ap.parse_args()
    info = make_pdf(a.lines_dir, a.out, a.debug, a.orientation)
    print(a.out, json.dumps(info, ensure_ascii=False))


if __name__ == "__main__":
    main()
