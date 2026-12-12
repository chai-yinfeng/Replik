# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "mido"]
# ///
"""用 Transkun 结果检查任意一份 MusicXML(例如在 MuseScore 里改完后导出的),报告仍与音频不一致的位置。

    uv run --script experiments/p0/fusion/verify.py <score.musicxml> <样本名> [--json out.json] [--all]

- 小节按文件里的顺序数(1 起,与 fusion.json 的 num 一致);首小节是弱起(implicit)时,打印的小节号减 1,
  与谱上印出的编号一致(弱起为第 0 小节)。
- 屏与小节的对应:优先用 data/fusion/<S>/fusion.json(融合时记录),没有则用 data/lines/<S>/measures.json。
- 每屏把谱面起拍序列 DTW 对齐到该屏显示时间段的 Transkun 音符(复用 amtlib),逐音判定:
  听到 / 差半音(给出音频音高)/ 差八度 / 没听到;再列出音频里多出来、不像 AMT 自身多报的音(可能漏音)。
- 默认只列"差半音、差八度、可能漏音"这几类较可信的问题;"没听到"(低音区、内声部、踏板下 AMT 本身漏得多)
  只计数,加 --all 才逐条列出。
"""
import argparse
import json
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict

import fuselib as F


def screen_ranges(sample):
    fj = F.OUT / sample / "fusion.json"
    screens = F.load_screens(sample)
    if fj.exists():
        rng = {s["name"]: (s["first"], s["last"]) for s in json.loads(fj.read_text())["screens"]}
    else:
        mj = json.loads((F.DATA / "lines" / sample / "measures.json").read_text())
        names = sorted(mj["systems"])
        firsts = [mj["systems"][n][0] for n in names]
        ends = [f - 1 for f in firsts[1:]] + [mj["total_measures"]]
        rng = dict(zip(names, zip(firsts, ends)))
    for s in screens:
        s["first"], s["last"] = rng.get(s["name"], (None, None))
    return [s for s in screens if s["first"] is not None]


def verify(path, sample, min_vel=35):
    notes, mstarts = F.gtmod.parse(path)
    amt = F.load_amt(sample)
    items = []
    stats = Counter()
    per = []
    for s in screen_ranges(sample):
        ns = [n for n in notes if s["first"] <= n.measure <= s["last"]]
        if not ns:
            continue
        an, times, qt = F.align_screen(ns, amt, s["start"], s["end"])
        m, cands, un = F.judge(ns, times, an)
        per.append((s, ns, times, qt, m, cands, un))
    global_used = {id(a) for p in per for a in p[4].values()}  # 换屏前后被相邻屏匹配掉的音
    for s, ns, times, qt, m, cands, un in per:
        q2t = F.q2t_fn(qt, s["start"], s["end"])
        lab = F.label_unmatched([n for n in ns if id(n) not in m], cands)
        for n in ns:
            beat = n.onset_q - mstarts[n.measure - 1] + 1
            where = dict(measure=n.measure, beat=round(beat, 3), png=s["png"], pitch=F.pname(n.midi))
            if id(n) in m:
                stats["听到"] += 1
            elif id(n) in lab:
                kind, a = lab[id(n)]
                k = "差半音" if kind == "semi" else "差八度"
                stats[k] += 1
                items.append(dict(where, kind=k, audio=F.pname(a.midi)))
            else:
                stats["没听到"] += 1
                items.append(dict(where, kind="没听到"))
        used = [a for kind, a in lab.values()]
        for a in F.unexplained_amt(un, ns, times, q2t, min_vel, used):
            if not (s["start"] <= a.onset < s["end"]) or id(a) in global_used:
                continue
            # 按时间找最近的谱面音所在小节
            best = min(ns, key=lambda n: abs(times.get(id(n), 1e9) - a.onset))
            stats["可能漏音"] += 1
            items.append(dict(measure=best.measure, beat=None, png=s["png"], pitch=F.pname(a.midi),
                              kind="可能漏音", audio=F.pname(a.midi), t=round(a.onset, 2)))
    return items, stats, len(notes)


def label_offset(path):
    """首小节是弱起(implicit="yes")时,印出的小节号比顺序号小 1。"""
    m = ET.parse(path).getroot().find("part/measure")
    return 1 if m is not None and m.get("implicit") == "yes" else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("score")
    ap.add_argument("sample")
    ap.add_argument("--json")
    ap.add_argument("--all", action="store_true", help="也逐条列出'没听到'")
    a = ap.parse_args()
    items, stats, n = verify(a.score, a.sample)
    print(f"{a.score}:{n} 个音;" + "、".join(f"{k} {v}" for k, v in stats.most_common()))
    by_m = defaultdict(list)
    for it in items:
        if it["kind"] == "没听到" and not a.all:
            continue
        by_m[it["measure"]].append(it)
    print(f"需要看的小节 {len(by_m)} 个:")
    off = label_offset(a.score)
    for mnum in sorted(by_m):
        parts = []
        for it in sorted(by_m[mnum], key=lambda x: (x["beat"] is None, x["beat"] or 0)):
            if it["kind"] in ("差半音", "差八度"):
                parts.append(f"第 {it['beat']:g} 拍 {it['pitch']} {it['kind']}(音频 {it['audio']})")
            elif it["kind"] == "可能漏音":
                parts.append(f"可能漏音 {it['audio']}({it['t']}s)")
            else:
                parts.append(f"第 {it['beat']:g} 拍 {it['pitch']} 没听到")
        print(f"  第 {mnum - off} 小节 [{by_m[mnum][0]['png']}]:" + ";".join(parts))
    if a.json:
        with open(a.json, "w") as f:
            json.dump(dict(stats=stats, items=items), f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
