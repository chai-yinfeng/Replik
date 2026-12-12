# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow"]
# ///
"""P0 OMR 实测:准备三种输入条件并调用 homr / copisteria。

用法:
    uv run --script experiments/p0/omr/run_omr.py --engine homr --cond video --sample <sample>...
    uv run --script experiments/p0/omr/run_omr.py --engine copisteria --cond gt_render --sample <sample>...

引擎装在 data/envs/<engine>/(见 README.md)。每张输入图单独起一个进程,
记录墙钟耗时(含模型加载)。输出到 data/omr/<engine>/<cond>/<sample>/:
    NNN.png          实际喂给引擎的输入图
    NNN.musicxml     引擎输出(失败则缺失)
    NNN.log          引擎 stdout/stderr
    timing.json      {NNN: {"seconds": .., "returncode": .., "ok": ..}}
已有 NNN.musicxml 的图会跳过(--force 重跑)。
"""

import argparse
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "data"
ENVS = DATA / "envs"
COP_SRC = DATA / "vendor" / "copisteria"

CONDS = ["gt_render", "video", "video_2x"]


def source_images(cond, sample):
    """返回 [(名字, 源图路径)]。"""
    if cond == "gt_render":
        return [(p.stem, p) for p in sorted((DATA / "gt").glob(f"{sample}-*.png"))]
    return [(p.stem, p) for p in sorted((DATA / "lines" / sample).glob("[0-9][0-9][0-9].png"))]


def prepare(cond, src, dst):
    """gt_render:RGBA 压到白底 RGB;video:原样(转 RGB);video_2x:Lanczos 放大 2 倍。"""
    im = Image.open(src)
    if im.mode in ("RGBA", "LA"):
        bg = Image.new("RGB", im.size, "white")
        bg.paste(im, mask=im.getchannel("A"))
        im = bg
    im = im.convert("RGB")
    if cond == "video_2x":
        im = im.resize((im.width * 2, im.height * 2), Image.LANCZOS)
    im.save(dst)


def run_engine(engine, png, timeout):
    out_dir = png.parent
    if engine == "homr":
        cmd = [str(ENVS / "homr" / "bin" / "homr"), "--no-title", str(png)]
        cwd = out_dir
    elif engine == "copisteria":
        cmd = [str(ENVS / "copisteria" / "bin" / "python"), "-m", "copisteria.pipeline",
               str(png), "--out", str(out_dir)]
        cwd = COP_SRC  # copisteria 从仓库根找 models/
    else:
        raise SystemExit(f"unknown engine {engine}")
    t0 = time.perf_counter()
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, "PYTHONUNBUFFERED": "1"})
        rc, log = p.returncode, p.stdout + "\n--- stderr ---\n" + p.stderr
    except subprocess.TimeoutExpired as e:
        rc, log = -9, f"TIMEOUT after {timeout}s\n{e.stdout or ''}\n{e.stderr or ''}"
    dt = time.perf_counter() - t0
    return rc, dt, log


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", required=True, choices=["homr", "copisteria"])
    ap.add_argument("--cond", nargs="+", default=CONDS, choices=CONDS)
    ap.add_argument("--sample", nargs="+", required=True, help="样本 id(data/samples.toml 的表名)")
    ap.add_argument("--only", nargs="*", help="只跑这些名字(如 001 <sample>-1)")
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()

    for cond in a.cond:
        for sample in a.sample:
            srcs = source_images(cond, sample)
            if not srcs:
                continue
            out = DATA / "omr" / a.engine / cond / sample
            out.mkdir(parents=True, exist_ok=True)
            tpath = out / "timing.json"
            timing = json.loads(tpath.read_text()) if tpath.exists() else {}
            for name, src in srcs:
                if a.only and name not in a.only:
                    continue
                png, xml = out / f"{name}.png", out / f"{name}.musicxml"
                if xml.exists() and not a.force:
                    continue
                if a.force:  # copisteria 会把检测结果缓存在输入图旁,重跑前清掉
                    for f in out.glob(f"{name}.dets_*.json"):
                        f.unlink()
                prepare(cond, src, png)
                rc, dt, log = run_engine(a.engine, png, a.timeout)
                (out / f"{name}.log").write_text(log)
                ok = rc == 0 and xml.exists()
                timing[name] = {"seconds": round(dt, 2), "returncode": rc, "ok": ok}
                tpath.write_text(json.dumps(timing, indent=1, sort_keys=True))
                print(f"{a.engine} {cond} {sample} {name}: rc={rc} ok={ok} {dt:.1f}s", flush=True)


if __name__ == "__main__":
    main()
