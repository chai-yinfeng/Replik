# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy", "mido"]
# ///
"""无 ground truth 的样本:每行时间窗内的 AMT 音符数分布、两模型一致性,以及指定行(如华彩段)的音域走向。

uv run --script experiments/p0/amt/c_analysis.py <sample> [--lines 23 24 25]
"""
import argparse
import json

import numpy as np

import amtlib as L

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sample", help="样本 id(data/samples.toml 的表名)")
    ap.add_argument("--lines", type=int, nargs="*", default=[], help="要看音域走向的行号(如华彩段)")
    args = ap.parse_args()
    segs = json.loads((L.DATA / f"lines/{args.sample}/segments.json").read_text())["segments"]
    wins = [(s["index"], s["start_s"], segs[i + 1]["start_s"] if i + 1 < len(segs) else s["end_s"]) for i, s in enumerate(segs)]
    amts = {e: L.load_midi(L.DATA / f"amt/{e}/{args.sample}.mid") for e in L.ENGINES}
    per = {e: [] for e in L.ENGINES}
    for e, amt in amts.items():
        for i, t0, t1 in wins:
            ns = [a for a in amt if t0 <= a.onset < t1]
            per[e].append(ns)
        cnt = np.array([len(x) for x in per[e]])
        dens = np.array([len(x) / (t1 - t0) for x, (_, t0, t1) in zip(per[e], wins)])
        print(f"{e}: 总音数 {len(amt)};每行音数 min={cnt.min()} p25={np.percentile(cnt,25):.0f} "
              f"median={np.median(cnt):.0f} p75={np.percentile(cnt,75):.0f} max={cnt.max()};"
              f"音/秒 median={np.median(dens):.1f} max={dens.max():.1f}")
    # 两模型逐行一致性(音高多重集 F1,把 transkun 当参照)
    f1s = []
    for a, b in zip(per["transkun"], per["bytedance"]):
        tp = L.multiset_tp([x.midi for x in a], [x.midi for x in b])
        f1s.append(2 * tp / (len(a) + len(b)) if a or b else 1.0)
    f1s = np.array(f1s)
    print(f"两模型逐行音高多重集一致度 F1: median={np.median(f1s):.3f} min={f1s.min():.3f}(行 {int(f1s.argmin())})"
          f" <0.8 的行: {[int(i) for i in np.where(f1s < 0.8)[0]]}")
    print("\n行 | 时间窗 | transkun 音数 | bytedance 音数 | 一致度")
    for (i, t0, t1), a, b, f in zip(wins, per["transkun"], per["bytedance"], f1s):
        print(f"{i:03d} | {t0:6.2f}-{t1:6.2f} | {len(a):3d} | {len(b):3d} | {f:.2f}")
    print("\n指定行:")
    for e in L.ENGINES:
        for li in args.lines:
            ns = per[e][li]
            if not ns:
                print(f"  {e} {li:03d}: 无音")
                continue
            t = np.array([n.onset for n in ns])
            p = np.array([n.midi for n in ns])
            thirds = np.array_split(np.argsort(t), 3)
            med = [L.pname(int(np.median(p[ix]))) if len(ix) else "-" for ix in thirds]
            slope = np.polyfit(t - t[0], p, 1)[0] if len(ns) > 2 else float("nan")
            seq = " ".join(L.pname(n.midi) for n in ns)
            print(f"  {e} {li:03d}: {len(ns)} 音, 音域 {L.pname(p.min())}–{L.pname(p.max())}, "
                  f"前/中/后三分之一音高中位数 {med}, 斜率 {slope:+.1f} 半音/秒")
            print(f"      序列: {seq}")


if __name__ == "__main__":
    main()
