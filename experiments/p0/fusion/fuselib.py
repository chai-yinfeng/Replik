"""融合原型的公共函数:路径、读屏信息与 Transkun 结果、屏内音频对齐与逐音判定、音高拼写。

fuse.py、verify.py、evaluate.py 共用。复用 experiments/p0/amt/amtlib.py(DTW 与匹配)
和 experiments/p0/omr/evaluate.py(MusicXML 解析、小节对齐、评测口径)。
"""
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
P0 = HERE.parent
ROOT = P0.parents[1]
DATA = ROOT / "data"
OUT = DATA / "fusion"
MSCORE = "/Applications/MuseScore 4.app/Contents/MacOS/mscore"

sys.path.insert(0, str(P0 / "amt"))
import amtlib as L  # noqa: E402
import gt as gtmod  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


E = _load("omr_evaluate", P0 / "omr" / "evaluate.py")  # 口径与解析沿用 OMR 评测

NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
STEP_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}

# 音频判定参数(沿用 AMT 实测的取值,未在有 GT 的样本上另行调参)
AUDIO = dict(
    win=1.0,         # 屏窗口外延(秒),DTW 两端可免费跳过的范围
    tol=0.2,         # 同音高匹配容差(秒)
    near=0.2,        # 找 ±1 / ±12 候选的时间容差(秒)
)


def pname(m):
    return f"{NAMES[m % 12]}{m // 12 - 1}"


def load_screens(sample):
    """每屏:name、显示起止秒(终点统一用下一屏起点)、行图文件名。"""
    segs = json.loads((DATA / "lines" / sample / "segments.json").read_text())["segments"]
    out = []
    for s in segs:
        name = f"{s['index']:03d}"
        out.append(dict(index=s["index"], name=name, start=s["start_s"], end=s["end_s"],
                        png=f"{sample}/{name}.png"))
    for a, b in zip(out, out[1:]):
        a["end"] = b["start"]
    return out


def load_amt(sample):
    return L.load_midi(DATA / "amt" / "transkun" / f"{sample}.mid")


# ---------------------------------------------------------------- 屏内对齐与逐音判定

def align_screen(notes, amt, start, end, win=None):
    """notes:带 onset_q(屏内或整曲四分音符位置)、midi、arp 属性的对象。
    返回 (本屏候选 AMT 音, {id(note): 时间}, [(q, t)] 锚点表)。"""
    win = AUDIO["win"] if win is None else win
    an = [a for a in amt if start - win <= a.onset < end + win]
    ev = L.gt_events(notes)
    ts = L.dtw_times(ev, L.amt_clusters(an), core=(start, end)) if ev else []
    times, qt = {}, []
    for (q, ns), t in zip(ev, ts):
        for n in ns:
            times[id(n)] = t
        qt.append((q, t))
    return an, times, qt


def q2t_fn(qt, start, end):
    """四分音符位置 -> 秒。锚点不足时在屏起止之间线性插值。"""
    q = np.array([x for x, t in qt if not np.isnan(t)])
    t = np.array([t for _, t in qt if not np.isnan(t)])
    if len(q) < 2:
        qs = [x for x, _ in qt] or [0.0, 1.0]
        q0, q1 = min(qs), max(max(qs), min(qs) + 1)
        return lambda x: start + (x - q0) / (q1 - q0) * (end - start)
    return lambda x: float(np.interp(x, q, t, left=t[0] + (x - q[0]) * (t[1] - t[0]) / max(q[1] - q[0], 1e-6),
                                     right=t[-1] + (x - q[-1]) * (t[-1] - t[-2]) / max(q[-1] - q[-2], 1e-6)))


def judge(notes, times, an, tol=None, near=None):
    """逐音判定。返回 (matched {id(n): AMT 音}, cands {id(n): [(|dt|, AMT 音)]}, 未匹配 AMT 音列表)。
    cands 是"附近未被匹配的 AMT 音"(任意音高),由调用方决定怎么用。"""
    tol = AUDIO["tol"] if tol is None else tol
    near = AUDIO["near"] if near is None else near
    m = L.match(notes, times, an, tol=tol)
    used = {id(a) for a in m.values()}
    un = [a for a in an if id(a) not in used]
    cands = {}
    for n in notes:
        if id(n) in m:
            continue
        t = times.get(id(n))
        if t is None or np.isnan(t):
            cands[id(n)] = []
            continue
        cands[id(n)] = sorted(((abs(a.onset - t), a) for a in un if abs(a.onset - t) <= near), key=lambda x: x[0])
    return m, cands, un


def label_unmatched(notes, cands):
    """给未匹配音分配 ±1 / ±12 候选(每个 AMT 音只用一次,近者优先)。
    返回 {id(n): ("semi"|"oct", AMT 音)}。"""
    pairs = []
    for n in notes:
        for dt, a in cands.get(id(n), []):
            d = abs(a.midi - n.midi)
            if d == 1:
                pairs.append((0, dt, id(n), a))
            elif d == 12:
                pairs.append((1, dt, id(n), a))
    pairs.sort(key=lambda x: (x[0], x[1]))
    out, used = {}, set()
    for kind, dt, nid, a in pairs:
        if nid in out or id(a) in used:
            continue
        out[nid] = ("semi" if kind == 0 else "oct", a)
        used.add(id(a))
    return out


def unexplained_amt(un, notes, times, q2t, min_vel, exclude=()):
    """未被匹配、也不像 AMT 自身多报的音(可能漏音提示用)。
    排除:力度低于 min_vel;0.3s 内有同音高读数(时间偏差);同音高读数正在延续(重新触发);
    0.1s 内有读数在其下方 12/19/24 半音(泛音);exclude 里的(已用作 ±1/±12 建议的)。"""
    ex = {id(a) for a in exclude}
    spans = []
    for n in notes:
        t = times.get(id(n))
        if t is None or np.isnan(t):
            continue
        spans.append((n.midi, t, max(q2t(n.onset_q + max(n.dur_q, 0.25)), t + 0.1)))
    out = []
    for a in un:
        if id(a) in ex or a.vel < min_vel:
            continue
        if any(m == a.midi and (abs(t0 - a.onset) <= 0.3 or t0 <= a.onset <= t1) for m, t0, t1 in spans):
            continue
        if any(abs(t0 - a.onset) <= 0.1 and a.midi - m in (12, 19, 24) for m, t0, _ in spans):
            continue
        out.append(a)
    return out


# ---------------------------------------------------------------- 拼写

KEY_ORDER_SHARP = "FCGDAEB"
KEY_ORDER_FLAT = "BEADGCF"


def key_alters(fifths):
    alt = dict.fromkeys("CDEFGAB", 0)
    if fifths > 0:
        for s in KEY_ORDER_SHARP[:fifths]:
            alt[s] = 1
    elif fifths < 0:
        for s in KEY_ORDER_FLAT[:-fifths]:
            alt[s] = -1
    return alt


def spell(midi, fifths):
    """按调号的简单拼写:调内音用调内拼写;调外音在升号调用升号、降号调用降号,
    C 大调用 C# Eb F# Ab Bb。返回 (step, alter, octave)。"""
    pc = midi % 12
    alt = key_alters(fifths)
    for s in "CDEFGAB":
        if (STEP_PC[s] + alt[s]) % 12 == pc:
            step, a = s, alt[s]
            break
    else:
        if fifths > 0:
            table = {1: ("C", 1), 3: ("D", 1), 6: ("F", 1), 8: ("G", 1), 10: ("A", 1)}
        elif fifths < 0:
            table = {1: ("D", -1), 3: ("E", -1), 6: ("G", -1), 8: ("A", -1), 10: ("B", -1)}
        else:
            table = {1: ("C", 1), 3: ("E", -1), 6: ("F", 1), 8: ("A", -1), 10: ("B", -1)}
        # 调内音已改变的情形(如降 B 调里的 B 还原):用还原
        nat = {STEP_PC[s]: s for s in "CDEFGAB"}
        if pc in nat:
            step, a = nat[pc], 0
        else:
            step, a = table[pc]
    octave = (midi - a) // 12 - 1
    return step, a, octave
