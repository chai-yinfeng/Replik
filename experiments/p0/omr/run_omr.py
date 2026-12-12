# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "pillow"]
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

video 条件下两个引擎都有输出后,homr 整屏输出不可信(多个 part 或小节数与 copisteria 不同)且屏上有多个系统的,
逐系统重跑 homr 并拼接(见 rerun_by_system),中间文件与整屏原始输出在 homr 输出目录的 systems/ 下。
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "data"
ENVS = DATA / "envs"
COP_SRC = DATA / "vendor" / "copisteria"

sys.path.insert(0, str(ROOT / "experiments" / "p0"))
import make_pdf  # noqa: E402  系统检测与切行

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


def part_sizes(xml):
    """各 part 的小节数。"""
    return [len(p.findall("measure")) for p in ET.parse(xml).getroot().findall("part")]


def split_systems(png, out_dir):
    """按系统裁开一屏(原图像素、保留全宽),写 out_dir/NNN_sK.png,返回路径列表(自上而下)。"""
    im = Image.open(png)
    gray = make_pdf.remove_frame(make_pdf.whiten(np.asarray(im.convert("L"))))
    blocks, _ = make_pdf.cut_image(gray, first=False)
    paths = []
    if len(blocks) < 2:
        return paths
    out_dir.mkdir(exist_ok=True)
    for k, b in enumerate(blocks):
        r0, r1 = b["rows"]
        pad = round(b["space"])
        p = out_dir / f"{png.stem}_s{k}.png"
        im.crop((0, max(0, r0 - pad), im.width, min(im.height, r1 + pad + 1))).save(p)
        paths.append(p)
    return paths


def join_systems(xmls, dst):
    """把各系统的 homr 输出(各 1 个 part)按顺序接成一个 part。

    每个系统的 divisions 原样保留。后续系统行首重申的调号、谱号与上文相同则去掉。
    homr 没读到拍号时会自己补一个,写在含 <divisions> 的那个 <attributes> 里(读到的拍号另起一个),
    后续系统里补的拍号去掉;读到的拍号与上文相同也去掉。
    """
    tree = ET.parse(xmls[0])
    part = tree.getroot().find("part")
    state = {}  # 生效的 time / key / staves / 各谱表 clef

    def sig(el):
        return [(c.tag, (c.text or "").strip()) for c in el]

    for k, xml in enumerate(xmls):
        src = part if k == 0 else ET.parse(xml).getroot().find("part")
        for i, m in enumerate(src.findall("measure")):
            before_notes = True
            for el in list(m):
                if el.tag == "note":
                    before_notes = False
                if el.tag != "attributes":
                    continue
                invented = el.find("divisions") is not None
                for c in list(el):
                    if c.tag not in ("time", "key", "clef", "staves", "part-symbol"):
                        continue
                    name = (c.tag, c.get("number", "1"))
                    val = sig(c) or c.text
                    if k and i == 0 and before_notes and (state.get(name) == val or (c.tag == "time" and invented)):
                        el.remove(c)
                    else:
                        state[name] = val
                if len(el) == 0:
                    m.remove(el)
            if k:
                if i == 0:
                    m.insert(0, ET.Element("print", {"new-system": "yes"}))
                part.append(m)
    for n, m in enumerate(part.findall("measure"), 1):
        m.set("number", str(n))
    tree.write(dst, encoding="utf-8", xml_declaration=True)


def rerun_by_system(sample, names, redone, timeout):
    """homr 一屏多系统时偶尔把系统拆成多个 part 或漏小节线:逐系统重跑并拼接。

    条件:整屏输出有多个 part,或小节数与 copisteria 不同;且检测到 >= 2 个系统。
    采用:每个系统恰好 1 个 part,且合并后的小节数比整屏结果更接近 copisteria(整屏是多 part 的只要求不差)。
    整屏结果的小节数按第一个 part 计(融合只读它)。处理过的屏记在 systems/log.json,不重复跑;
    redone = {本次重新识别过的屏: 引擎},这些屏的记录作废。
    """
    out = DATA / "omr" / "homr" / "video" / sample
    cop_dir = DATA / "omr" / "copisteria" / "video" / sample
    sysdir = out / "systems"
    lpath = sysdir / "log.json"
    log = json.loads(lpath.read_text()) if lpath.exists() else {}
    for name in names:
        xml, cop = out / f"{name}.musicxml", cop_dir / f"{name}.musicxml"
        if not xml.exists() or not cop.exists() or (name in log and name not in redone):
            continue
        full = sysdir / f"{name}_full.musicxml"
        if log.pop(name, {}).get("adopted") and redone.get(name) != "homr":
            shutil.copyfile(full, xml)  # 只重跑了 copisteria:从整屏原始输出重新判断
        sizes, nc = part_sizes(xml), part_sizes(cop)[0]
        if len(sizes) == 1 and sizes[0] == nc:
            continue
        pngs = split_systems(out / f"{name}.png", sysdir)
        if not pngs:
            continue
        shutil.copyfile(xml, full)
        parts, seconds = [], 0.0
        for p in pngs:
            x = p.with_suffix(".musicxml")
            x.unlink(missing_ok=True)
            rc, dt, text = run_engine("homr", p, timeout)
            p.with_suffix(".log").write_text(text)
            seconds += dt
            parts.append(part_sizes(x) if rc == 0 and x.exists() else [])
        n = sum(p[0] for p in parts if p)
        d_full, d_sys = abs(sizes[0] - nc), abs(n - nc)
        adopted = all(len(p) == 1 for p in parts) and (d_sys < d_full or (len(sizes) > 1 and d_sys == d_full))
        if adopted:
            join_systems([p.with_suffix(".musicxml") for p in pngs], xml)
        log[name] = dict(full=sizes, systems=parts, copisteria=nc, adopted=adopted, seconds=round(seconds, 2))
        lpath.write_text(json.dumps(log, indent=1, sort_keys=True))
        print(f"homr video {sample} {name}: 逐系统重跑,各 part 小节数 整屏 {sizes} / 逐系统 {parts} / "
              f"copisteria {nc} -> {'采用逐系统结果' if adopted else '保留整屏结果'}", flush=True)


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
            redone = {}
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
                redone[name] = a.engine
            if cond == "video":
                names = [n for n, _ in srcs if not a.only or n in a.only]
                rerun_by_system(sample, names, redone, a.timeout)


if __name__ == "__main__":
    main()
