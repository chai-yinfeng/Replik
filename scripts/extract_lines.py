# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy>=2.5.5", "opencv-python-headless>=5.1.0.95", "pillow>=13.0.0"]
# ///
"""从"整行切换"式曲谱视频切出逐行谱面图;也支持两个系统半屏交替更新的版式(--layout)。

用法:
    uv run --script scripts/extract_lines.py <video> -o <out_dir>
    uv run --script scripts/extract_lines.py <video> -o <out_dir> --layout alternate

输出到 <out_dir>/lines/(会先删掉其中上次生成的 NNN.png):
    NNN.png            每段多帧逐像素 median 合成的谱面图
    segments.json      每段起止时间(秒)、采样帧数、裁剪框、估计的五线谱线间距
    contact_sheet.jpg  缩略总览图,便于人工目检
"""

import argparse
import json
from collections import Counter
from pathlib import Path

import cv2
import numpy as np
from make_pdf import find_systems, frame_mask, ink_threshold, line_level, true_runs  # 同目录;五线谱/系统检测与 make_pdf 共用

SMALL_W = 480  # 差分用的缩小宽度


def binarize_small(frame):
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    small = cv2.resize(gray, (SMALL_W, int(h * SMALL_W / w)), interpolation=cv2.INTER_AREA)
    return small < 128


def sample_frames(path, fps):
    """按固定间隔采样,返回 [(时间秒, 缩小二值图)]。"""
    cap = cv2.VideoCapture(str(path))
    src_fps = cap.get(cv2.CAP_PROP_FPS)
    step = max(1, round(src_fps / fps))
    out, idx = [], 0
    while True:
        ok = cap.grab()
        if not ok:
            break
        if idx % step == 0:
            ok, frame = cap.retrieve()
            if ok:
                out.append((idx / src_fps, binarize_small(frame)))
        idx += 1
    cap.release()
    return out, src_fps


def split_segments(samples, diff_thr, min_len):
    """相邻采样帧二值差分比例 < diff_thr 视为同一稳定段。"""
    segs, cur = [], [0]
    for i in range(1, len(samples)):
        d = np.mean(samples[i][1] != samples[i - 1][1])
        if d < diff_thr:
            cur.append(i)
        else:
            segs.append(cur)
            cur = [i]
    segs.append(cur)
    return [s for s in segs if len(s) >= min_len]


def median_image(path, times, max_frames):
    cap = cv2.VideoCapture(str(path))
    if len(times) > max_frames:
        times = [times[int(i)] for i in np.linspace(0, len(times) - 1, max_frames)]
    frames = []
    for t in times:
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, frame = cap.read()
        if ok:
            frames.append(frame)
    cap.release()
    return np.median(np.stack(frames), axis=0).astype(np.uint8)


def crop_panel(img):
    """深色背景上的白色谱面框:裁到最大白色连通块。整屏白底则不裁剪。"""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    white = (gray > 200).astype(np.uint8)
    if white.mean() > 0.7:
        return img, None
    n, _, stats, _ = cv2.connectedComponentsWithStats(white)
    if n <= 1:
        return img, None
    k = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    x, y, w, h = stats[k, :4]
    if w * h < 0.1 * img.shape[0] * img.shape[1]:
        return img, None
    return img[y:y + h, x:x + w], [int(x), int(y), int(w), int(h)]


def clear_frame(img):
    """视频画框(贯穿全宽的深色横带及附近水印、贯穿全高的深色竖线,见 make_pdf.frame_mask)置白。无画框时原样返回。"""
    mask = frame_mask(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
    if mask is None:
        return img
    img = img.copy()
    img[mask] = 255
    return img


def staff_lines(img):
    """返回疑似五线谱线的行号(行内墨迹占比高)。"""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    ink = gray < ink_threshold(gray)
    frac = ink.mean(axis=1)
    rows = np.where(frac > 0.4)[0]
    # 合并相邻行(一条线可能 2–3 px 粗)
    lines = []
    for r in rows:
        if lines and r - lines[-1][-1] <= 1:
            lines[-1].append(r)
        else:
            lines.append([r])
    return [float(np.mean(l)) for l in lines]


def staff_space(lines):
    """相邻线间距的中位数(只取同一谱表内的间距:去掉过大的间隔)。"""
    if len(lines) < 5:
        return None
    gaps = np.diff(lines)
    med = np.median(gaps)
    inner = gaps[gaps < 1.5 * med]
    return round(float(np.median(inner)), 1) if len(inner) else None


def contact_sheet(images, out_path, cols=4, thumb_w=480):
    thumbs = []
    for i, img in enumerate(images):
        h, w = img.shape[:2]
        t = cv2.resize(img, (thumb_w, int(h * thumb_w / w)), interpolation=cv2.INTER_AREA)
        cv2.rectangle(t, (0, 0), (thumb_w - 1, t.shape[0] - 1), (128, 128, 128), 1)
        cv2.putText(t, f"{i:03d}", (6, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 255), 2)
        thumbs.append(t)
    th = max(t.shape[0] for t in thumbs)
    rows = []
    for r in range(0, len(thumbs), cols):
        row = [np.pad(t, ((0, th - t.shape[0]), (0, 0), (0, 0)), constant_values=255) for t in thumbs[r:r + cols]]
        row += [np.full((th, thumb_w, 3), 255, np.uint8)] * (cols - len(row))
        rows.append(np.hstack(row))
    cv2.imwrite(str(out_path), np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 85])


def process_full(video, out, args):
    """整屏切换版式。"""
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("[0-9][0-9][0-9]*.png"):
        old.unlink()

    samples, _ = sample_frames(video, args.fps)
    segs = split_segments(samples, args.diff, args.min_len)
    dt = 1 / args.fps

    cands = []
    for seg in segs:
        times = [samples[i][0] for i in seg]
        img = median_image(video, times, args.max_frames)
        img, box = crop_panel(img)
        img = clear_frame(img)
        lines = staff_lines(img)
        if len(lines) < 5:
            continue  # 无谱面(片头片尾、纯黑、纯标题)
        cands.append((times, img, box, lines, line_level(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))))
    # 淡入淡出帧:谱线明显比本视频其余各段浅(浅灰谱线的阈值是自适应的,半透明的谱面也能凑出 5 条线)
    ref = float(np.median([c[4] for c in cands])) if cands else 0.0
    kept, meta, prev_bin = [], [], None
    for times, img, box, lines, lvl in cands:
        if lvl > ref + 64:
            continue
        b = binarize_small(img)
        if prev_bin is not None and b.shape == prev_bin.shape and np.mean(b != prev_bin) < args.dup:
            # 与上一段重复:并入上一段
            meta[-1]["end_s"] = round(times[-1] + dt, 2)
            meta[-1]["n_frames"] += len(times)
            continue
        prev_bin = b
        kept.append(img)
        meta.append({
            "index": len(meta),
            "start_s": round(times[0], 2),
            "end_s": round(times[-1] + dt, 2),
            "n_frames": len(times),
            "crop": box,
            "size": [int(img.shape[1]), int(img.shape[0])],
            "staff_lines": len(lines),
            "staff_space_px": staff_space(lines),
        })

    for m, img in zip(meta, kept):
        cv2.imwrite(str(out / f"{m['index']:03d}.png"), img)
    (out / "segments.json").write_text(json.dumps(
        {"video": video.name, "sample_fps": args.fps, "segments": meta}, indent=2, ensure_ascii=False))
    if kept:
        contact_sheet(kept, out / "contact_sheet.jpg")
    print(f"{video.name}: {len(samples)} samples, {len(segs)} stable runs, {len(meta)} lines kept")


# ================================================================ 半屏交替("蛙跳")版式
# 屏上同时有两个系统;光标从一个系统走到另一个系统时,刚播完的那个被换成再下一个系统。

EVENT_DIFF = 0.03    # 区域内二值差分比例超过它视为该区域换了内容
COLOR_DELTA = 40     # max(RGB) - min(RGB) 超过它的像素视为彩色(光标、高亮音符)
CURSOR_FRAC = 0.002  # 区域内彩色像素占比超过它视为光标在该系统上


def colored_mask(img):
    return (img.max(axis=2).astype(int) - img.min(axis=2).astype(int)) > COLOR_DELTA


def probe_geometry(video, n=30):
    """均匀抽 n 帧找系统,取出现最多的系统个数,返回各系统谱线位置/水平范围的中位数与非谱面带。

    非谱面带(系统区域不能越过):
    - 过半抽样帧里墨迹占行宽 > 30% 且很厚的行(如虚拟键盘的黑键);
    - 在有谱面的抽样帧之间恒定不变、又不是空白底色的行(如键盘白键、页眉条)。比较时忽略彩色像素(亮键)。
    谱面行在抽样帧之间会换内容,空白行虽恒定但是底色,都不算。
    """
    cap = cv2.VideoCapture(str(video))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    per, thick, frames, shape = [], [], [], None
    for k in range(n):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int((k + 0.5) * total / n))
        ok, frame = cap.read()
        if not ok:
            continue
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        shape = gray.shape
        per.append(find_systems(gray))
        frames.append((gray, colored_mask(frame)))
        frac = (gray < 128).mean(axis=1) > 0.3
        mask = np.zeros(len(frac), bool)
        for a, b in true_runs(frac):
            if b - a + 1 > max(4, gray.shape[0] // 200):
                mask[a:b + 1] = True
        thick.append(mask)
    cap.release()
    counts = Counter(len(s) for s in per if s)
    if not counts:
        return None
    m = max(counts, key=lambda c: (counts[c], c))
    chosen = [i for i, s in enumerate(per) if len(s) == m]
    systems = [{key: float(np.median([per[j][i][key] for j in chosen])) for key in ("top", "bottom", "space", "x0", "x1")}
               for i in range(m)]
    blocked = np.mean(thick, axis=0) > 0.5
    if len(chosen) >= 3:
        changed, nonblank = [], []
        for j0, j1 in zip(chosen, chosen[1:]):
            (g0, c0), (g1, c1) = frames[j0], frames[j1]
            valid = ~(c0 | c1)
            diff = (np.abs(g0.astype(int) - g1.astype(int)) > 30) & valid
            changed.append(diff.sum(axis=1) / np.maximum(valid.sum(axis=1), 1))
        for j in chosen:
            g = frames[j][0]
            bg = int(np.argmax(np.bincount(g.ravel(), minlength=256)))
            nonblank.append((np.abs(g.astype(int) - bg) > 20).mean(axis=1))
        blocked |= (np.median(changed, axis=0) < 0.002) & (np.median(nonblank, axis=0) > 0.01)
    return {"systems": systems, "shape": shape, "blocked": blocked}


def system_bands(geom):
    """每个系统的行范围 [y0, y1):相邻系统之间取谱线中点;最上/最下延伸到非谱面带或画面边缘。"""
    h = geom["shape"][0]
    blocked = np.flatnonzero(geom["blocked"])
    sy = geom["systems"]
    bands = []
    for i, s in enumerate(sy):
        y0 = (sy[i - 1]["bottom"] + s["top"]) / 2 if i > 0 else 0
        y1 = (s["bottom"] + sy[i + 1]["top"]) / 2 if i < len(sy) - 1 else h
        m = s["space"] / 2  # 谱线本身也是恒定行,留出半个间距
        above = blocked[(blocked >= y0) & (blocked < s["top"] - m)]
        below = blocked[(blocked > s["bottom"] + m) & (blocked < y1)]
        if len(above):
            y0 = above.max() + 1
        if len(below):
            y1 = below.min()
        bands.append((int(y0), int(y1)))
    return bands


def emptiest_row(gray, a, b):
    """[a, b] 行里墨迹最少的一行(并列取中间),用来在相邻两个系统之间切开。"""
    cnt = (gray[a:b + 1] < 160).sum(axis=1)
    rows = np.flatnonzero(cnt == cnt.min())
    return a + int(rows[len(rows) // 2])


def sample_bands(video, fps, bands, xs):
    """按固定间隔采样,每个系统区域记录:与上一采样的二值差分比例、光标是否在其上、是否浅色底。

    差分只看谱线水平范围内(两侧的 Next 标签等不算);深色底(谱面结束后的瀑布流等)的采样不算换内容,
    也不参与 median。
    """
    cap = cv2.VideoCapture(str(video))
    src_fps = cap.get(cv2.CAP_PROP_FPS)
    step = max(1, round(src_fps / fps))
    times, diffs, cursor, light, prev, prev_light, idx = [], [], [], [], None, None, 0
    while True:
        ok = cap.grab()
        if not ok:
            break
        if idx % step == 0:
            ok, frame = cap.retrieve()
            if ok:
                cur_bin, d, c, li = [], [], [], []
                for (y0, y1), (x0, x1) in zip(bands, xs):
                    band = frame[y0:y1]
                    col = colored_mask(band)
                    gray = cv2.cvtColor(band, cv2.COLOR_BGR2GRAY)
                    li.append(bool(gray.mean() > 128))
                    gray[col] = 255  # 光标/高亮不参与内容差分
                    b = binarize_small(cv2.cvtColor(gray[:, x0:x1 + 1], cv2.COLOR_GRAY2BGR))
                    cur_bin.append(b)
                    k = len(cur_bin) - 1
                    both = prev is not None and li[k] and prev_light[k]
                    d.append(float(np.mean(b != prev[k])) if both else 0.0)
                    c.append(bool(col.mean() > CURSOR_FRAC))
                times.append(idx / src_fps)
                diffs.append(d)
                cursor.append(c)
                light.append(li)
                prev, prev_light = cur_bin, li
        idx += 1
    cap.release()
    return times, np.array(diffs), np.array(cursor), np.array(light)


def is_alternate(diffs):
    """换内容的时刻里,大多数(>= 70%)只有一个区域在变 -> 半屏交替。"""
    if diffs.shape[1] < 2:
        return False, 0, 0
    big = diffs > EVENT_DIFF
    events = np.flatnonzero(big.any(axis=1))
    single = int(sum(big[i].sum() == 1 for i in events))
    return len(events) >= 4 and single >= 0.7 * len(events), len(events), single


def process_alternate(video, out, args, geom, bands, times, diffs, cursor, light):
    """每个系统区域按"换内容"切成时段;时段内光标在其上的采样 = 演奏中,其余 = 等待中。

    谱线水平范围内用等待帧 median(没有光标),范围外用演奏帧 median(等待时两侧有 Next 标签);
    与相邻系统之间在该时段画面里墨迹最少的一行切开;
    没有等待帧的系统只用演奏帧 median(光标逐像素停留时间短,median 可去掉)。
    没有光标经过或没有五线谱的时段(标题页、谱面结束后的画面)丢弃。
    """
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("[0-9][0-9][0-9]*.png"):
        old.unlink()
    dt = 1 / args.fps
    w = geom["shape"][1]
    found = []
    sy = geom["systems"]
    for bi in range(len(bands)):
        cuts = [0] + [i for i in range(1, len(times)) if diffs[i, bi] > EVENT_DIFF] + [len(times)]
        for a, b in zip(cuts, cuts[1:]):
            inner = list(range(a + 1, b - 1)) if b - a > 4 else list(range(a, b))  # 去掉切换边界上的采样
            inner = [i for i in inner if light[i, bi]]
            play = [i for i in inner if cursor[i, bi]]
            wait = [i for i in inner if not cursor[i, bi]]
            if len(play) < 2:
                continue
            full = median_image(video, [times[i] for i in play], args.max_frames)
            if len(wait) >= 2:
                # 谱线水平范围取演奏帧画面(没有 Next 标签)
                ps = find_systems(cv2.cvtColor(full[bands[bi][0]:bands[bi][1]], cv2.COLOR_BGR2GRAY))
                if not ps:
                    continue
                x0, x1 = min(q["x0"] for q in ps), max(q["x1"] for q in ps)
                play_full = full
                full = median_image(video, [times[i] for i in wait], args.max_frames)
                full[:, :x0] = play_full[:, :x0]
                full[:, x1 + 1:] = play_full[:, x1 + 1:]
            # 与相邻系统之间按本时段画面里墨迹最少的一行切开(谱外记号就近归属)
            gray = cv2.cvtColor(full, cv2.COLOR_BGR2GRAY)
            y0, y1 = bands[bi]
            if bi > 0:
                y0 = emptiest_row(gray, int(sy[bi - 1]["bottom"]) + 1, int(sy[bi]["top"]) - 1) + 1
            if bi < len(bands) - 1:
                y1 = emptiest_row(gray, int(sy[bi]["bottom"]) + 1, int(sy[bi + 1]["top"]) - 1)
            img = full[y0:y1]
            if not find_systems(gray[y0:y1]):
                continue
            img = clear_frame(img)
            lines = staff_lines(img)
            found.append((times[play[0]], img, {
                "start_s": round(times[play[0]], 2),
                "end_s": round(times[play[-1]] + dt, 2),
                "n_frames": len(play) + len(wait),
                "play_frames": len(play),
                "wait_frames": len(wait),
                "band": bi,
                "crop": [0, y0, int(w), int(y1 - y0)],
                "size": [int(img.shape[1]), int(img.shape[0])],
                "staff_lines": len(lines),
                "staff_space_px": staff_space(lines),
                "colored_px": int(colored_mask(img).sum()),
            }))
    found.sort(key=lambda f: f[0])
    meta, kept = [], []
    for _, img, m in found:
        meta.append({"index": len(meta), **m})
        kept.append(img)
    for m, img in zip(meta, kept):
        cv2.imwrite(str(out / f"{m['index']:03d}.png"), img)
    (out / "segments.json").write_text(json.dumps(
        {"video": video.name, "sample_fps": args.fps, "layout": "alternate", "segments": meta},
        indent=2, ensure_ascii=False))
    if kept:
        contact_sheet(kept, out / "contact_sheet.jpg")
    resid = sum(1 for m in meta if m["colored_px"] > 0)
    print(f"{video.name}: alternate, {len(times)} samples, {len(bands)} bands, {len(meta)} systems kept, "
          f"{resid} with colored pixels left")


def process(video, out, args):
    layout = args.layout
    if layout != "full":
        geom = probe_geometry(video)
        bands = system_bands(geom) if geom else []
        if layout == "auto" and len(bands) < 2:
            layout = "full"
        else:
            xs = [(int(s["x0"]), int(s["x1"])) for s in geom["systems"]]
            times, diffs, cursor, light = sample_bands(video, args.fps, bands, xs)
            if layout == "auto":
                alt, n_ev, n_single = is_alternate(diffs)
                print(f"{video.name}: {len(bands)} systems per screen, {n_ev} change events, {n_single} single-band")
                layout = "alternate" if alt else "full"
            if layout == "alternate":
                process_alternate(video, out, args, geom, bands, times, diffs, cursor, light)
                return
    process_full(video, out, args)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("video", type=Path, help="视频文件")
    p.add_argument("-o", "--out", type=Path, required=True, help="输出目录;行图写到其下的 lines/")
    p.add_argument("--fps", type=float, default=4, help="采样帧率")
    p.add_argument("--diff", type=float, default=0.004, help="相邻帧二值差分比例阈值,低于它视为同一段")
    p.add_argument("--min-len", type=int, default=2, help="稳定段最少采样帧数")
    p.add_argument("--dup", type=float, default=0.004, help="与上一段差分比例低于它视为重复")
    p.add_argument("--max-frames", type=int, default=9, help="每段参与 median 的最多帧数")
    p.add_argument("--layout", choices=["auto", "full", "alternate"], default="auto",
                   help="版式:整屏切换 full、两个系统半屏交替 alternate;auto 自动判别")
    args = p.parse_args()
    if not cv2.VideoCapture(str(args.video)).isOpened():
        p.error(f"打不开视频:{args.video}")
    process(args.video, args.out / "lines", args)


if __name__ == "__main__":
    main()
