"""P0 粗糙原型:从"整行切换"式曲谱视频切出逐行谱面图。

用法:
    uv run python experiments/p0/extract_lines.py A C
    uv run python experiments/p0/extract_lines.py A --fps 4 --diff 0.004

输入 data/videos/{K}.mp4,输出到 data/lines/{K}/:
    NNN.png            每段多帧逐像素 median 合成的谱面图
    segments.json      每段起止时间(秒)、采样帧数、裁剪框、估计的五线谱线间距
    contact_sheet.jpg  缩略总览图,便于人工目检
"""

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"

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


def staff_lines(img):
    """返回疑似五线谱线的行号(行内墨迹占比高)。"""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    ink = gray < 128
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


def process(key, args):
    video = DATA / "videos" / f"{key}.mp4"
    out = DATA / "lines" / key
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.png"):
        old.unlink()

    samples, _ = sample_frames(video, args.fps)
    segs = split_segments(samples, args.diff, args.min_len)
    dt = 1 / args.fps

    kept, meta, prev_bin = [], [], None
    for seg in segs:
        times = [samples[i][0] for i in seg]
        img = median_image(video, times, args.max_frames)
        img, box = crop_panel(img)
        lines = staff_lines(img)
        if len(lines) < 5:
            continue  # 无谱面(片头片尾、纯黑、纯标题)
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
        {"video": f"{key}.mp4", "sample_fps": args.fps, "segments": meta}, indent=2, ensure_ascii=False))
    if kept:
        contact_sheet(kept, out / "contact_sheet.jpg")
    print(f"{key}: {len(samples)} samples, {len(segs)} stable runs, {len(meta)} lines kept")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("keys", nargs="+", help="样本键,如 A B C")
    p.add_argument("--fps", type=float, default=4, help="采样帧率")
    p.add_argument("--diff", type=float, default=0.004, help="相邻帧二值差分比例阈值,低于它视为同一段")
    p.add_argument("--min-len", type=int, default=2, help="稳定段最少采样帧数")
    p.add_argument("--dup", type=float, default=0.004, help="与上一段差分比例低于它视为重复")
    p.add_argument("--max-frames", type=int, default=9, help="每段参与 median 的最多帧数")
    args = p.parse_args()
    for k in args.keys:
        process(k, args)


if __name__ == "__main__":
    main()
