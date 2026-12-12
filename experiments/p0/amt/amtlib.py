"""AMT 评测公共函数:读 MIDI、读屏/小节映射、DTW 对齐、音符匹配。"""
import json
from dataclasses import dataclass
from pathlib import Path

import mido
import numpy as np

import gt as gtmod

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "data"
ENGINES = ["transkun", "bytedance"]
NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]


def pname(m):
    return f"{NAMES[m % 12]}{m // 12 - 1}"


@dataclass
class ANote:
    onset: float
    offset: float
    midi: int
    vel: int


def load_midi(path):
    mid = mido.MidiFile(path)
    t = 0.0
    on = {}
    notes = []
    for msg in mid:  # 合并所有 track,msg.time 已换算为秒
        t += msg.time
        if msg.type == "note_on" and msg.velocity > 0:
            on.setdefault(msg.note, []).append((t, msg.velocity))
        elif msg.type in ("note_off", "note_on"):
            if on.get(msg.note):
                st, v = on[msg.note].pop(0)
                notes.append(ANote(st, t, msg.note, v))
    notes.sort(key=lambda n: (n.onset, n.midi))
    return notes


def load_sample(k):
    notes, mstarts = gtmod.parse(DATA / f"gt/{k}.musicxml")
    segs = json.loads((DATA / f"lines/{k}/segments.json").read_text())["segments"]
    meas = json.loads((DATA / f"amt/measures_{k}.json").read_text())["screens"]
    screens = []
    for s, m in zip(segs, meas):
        assert s["index"] == m["index"]
        screens.append(dict(index=s["index"], start=s["start_s"], end=s["end_s"],
                            first=m["gt_first"], last=m["gt_last"]))
    # 相邻屏的起止时间有 0.01s 重叠,统一用下一屏起点作为本屏终点,避免边界音被计两次
    for a, b in zip(screens, screens[1:]):
        a["end"] = b["start"]
    return notes, mstarts, screens


def screen_of_measure(screens, measure):
    for i, s in enumerate(screens):
        if s["first"] <= measure <= s["last"]:
            return i
    raise ValueError(measure)


# ---------------- 口径一:按屏音高多重集 ----------------

def multiset_tp(a, b):
    from collections import Counter
    ca, cb = Counter(a), Counter(b)
    return sum(min(ca[x], cb[x]) for x in ca)


def coarse(gt_notes, amt, screens, tol=0.5, shift=0.0, transpose=0):
    tp = ng = na = 0
    per = []
    for i, s in enumerate(screens):
        g = [n.midi + transpose for n in gt_notes if s["first"] <= n.measure <= s["last"]]
        lo, hi = s["start"] - tol + shift, s["end"] + tol + shift
        a = [n.midi for n in amt if lo <= n.onset < hi]
        t = multiset_tp(g, a)
        per.append((len(g), len(a), t))
        tp += t
        ng += len(g)
        na += len(a)
    return prf(tp, na, ng), per


def prf(tp, n_est, n_ref):
    p = tp / n_est if n_est else 0.0
    r = tp / n_ref if n_ref else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return p, r, f


# ---------------- 口径二:DTW 对齐 + 音符匹配 ----------------

def gt_events(gt_notes):
    """按起拍位置分组 -> [(q, [notes])]"""
    ev = {}
    for n in gt_notes:
        ev.setdefault(round(n.onset_q, 5), []).append(n)
    return sorted(ev.items())


def amt_clusters(amt, gap=0.05):
    cl = []
    for n in amt:
        if cl and n.onset - cl[-1][0] <= gap:
            cl[-1][1].append(n)
        else:
            cl.append((n.onset, [n]))
    return cl


def _cost(G, A):
    """1 - 匹配度。音高完全一致记 1 分,只有音级一致(八度错)记 0.3 分。"""
    from collections import Counter
    cg, ca = Counter(G), Counter(A)
    exact = sum(min(cg[x], ca[x]) for x in cg)
    rg = cg - ca
    ra = ca - cg
    pg = Counter(x % 12 for x in rg.elements())
    pa = Counter(x % 12 for x in ra.elements())
    pc = sum(min(pg[x], pa[x]) for x in pg)
    return 1.0 - (exact + 0.3 * pc) / np.sqrt(len(G) * len(A))


def dtw_times(events, clusters, subsequence=True, core=None):
    """把 GT 起拍事件对齐到 AMT 起音簇,返回每个事件的估计时间(秒)。

    subsequence=True:AMT 一侧起止可以跳过若干簇(屏窗口带容差时两端有邻屏的音)。
    core=(t0, t1):只有落在 [t0, t1) 之外的簇可以免费跳过;核心窗口内被跳过的簇
    每个计 1 的代价(与路径内部未匹配簇同价),防止路径提前收尾而漏掉屏内的音。
    无匹配的事件按小节内位置(q)在锚点之间线性插值。
    """
    if not events:
        return []
    if not clusters:
        return [np.nan] * len(events)
    I, J = len(events), len(clusters)
    C = np.empty((I, J))
    for i, (_, gn) in enumerate(events):
        G = [n.midi for n in gn]
        for j, (_, an) in enumerate(clusters):
            C[i, j] = _cost(G, [n.midi for n in an])
    D = np.full((I, J), np.inf)
    if subsequence:
        inside = np.array([1.0 if core is None or core[0] <= t < core[1] else 0.0 for t, _ in clusters])
        if core is None:
            inside[:] = 0.0
        skip_before = np.concatenate([[0.0], np.cumsum(inside)[:-1]])  # j 之前被跳过的核心簇数
        skip_after = np.cumsum(inside[::-1])[::-1] - inside  # j 之后被跳过的核心簇数
        D[0] = C[0] + skip_before
    else:
        D[0] = np.cumsum(C[0])
    for i in range(1, I):
        D[i, 0] = D[i - 1, 0] + C[i, 0]
        row = D[i]
        prev = D[i - 1]
        for j in range(1, J):
            row[j] = C[i, j] + min(prev[j], prev[j - 1], row[j - 1])
    # 回溯
    j = int(np.argmin(D[-1] + skip_after)) if subsequence else J - 1
    i = I - 1
    path = [(i, j)]
    while i > 0 or (j > 0 and not subsequence):
        if i == 0:
            if subsequence:
                break
            j -= 1
        elif j == 0:
            i -= 1
        else:
            cands = [(D[i - 1, j - 1], i - 1, j - 1), (D[i - 1, j], i - 1, j), (D[i, j - 1], i, j - 1)]
            _, i, j = min(cands)
        path.append((i, j))
    path.reverse()
    best = {}
    for i, j in path:
        if C[i, j] < 1.0 - 1e-9 and (i not in best or C[i, j] < C[i, best[i]]):
            best[i] = j
    qs = np.array([q for q, _ in events])
    anchors_i = sorted(best)
    if not anchors_i:
        return [np.nan] * len(events)
    aq = qs[anchors_i]
    at = np.array([clusters[best[i]][0] for i in anchors_i])
    at = np.maximum.accumulate(at)
    if len(anchors_i) == 1:
        return [float(at[0])] * len(events)
    # 线性插值(两端外推用最近两锚点的速度)
    t = np.interp(qs, aq, at)
    lo = qs < aq[0]
    hi = qs > aq[-1]
    if lo.any():
        v = (at[1] - at[0]) / max(aq[1] - aq[0], 1e-6)
        t[lo] = at[0] + (qs[lo] - aq[0]) * v
    if hi.any():
        v = (at[-1] - at[-2]) / max(aq[-1] - aq[-2], 1e-6)
        t[hi] = at[-1] + (qs[hi] - aq[-1]) * v
    return list(t)


def estimate_times(gt_notes, amt, screens, mode="screen", win=1.0):
    """返回 {id(note): time} 与 q->time 的映射表(用于把时值换成秒)。"""
    times = {}
    qt = []
    if mode == "screen":
        groups = []
        for s in screens:
            gn = [n for n in gt_notes if s["first"] <= n.measure <= s["last"]]
            an = [n for n in amt if s["start"] - win <= n.onset < s["end"] + win]
            groups.append((gn, an, (s["start"], s["end"])))
    else:
        groups = [(gt_notes, amt, (-1e9, 1e9))]
    for gn, an, core in groups:
        ev = gt_events(gn)
        ts = dtw_times(ev, amt_clusters(an), core=core)
        for (q, ns), t in zip(ev, ts):
            for n in ns:
                times[id(n)] = t
            qt.append((q, t))
    qt.sort()
    return times, qt


ARP_EXTRA = 0.4  # 琶音音允许额外晚到的秒数(滚奏)


def match(gt_notes, times, amt, tol=0.2):
    """贪心最近匹配:同音高、|Δt|<=tol(带琶音记号的音允许再晚 ARP_EXTRA 秒)。
    返回 {id(gt_note): amt_note}。"""
    by_pitch = {}
    for a in amt:
        by_pitch.setdefault(a.midi, []).append(a)
    pairs = []
    for n in gt_notes:
        t = times.get(id(n))
        if t is None or np.isnan(t):
            continue
        late = ARP_EXTRA if n.arp else 0.0
        for a in by_pitch.get(n.midi, []):
            d = abs(a.onset - t)
            if -tol <= a.onset - t <= tol + late:
                pairs.append((d, id(n), id(a), n, a))
    pairs.sort(key=lambda x: x[0])
    used_g, used_a, m = set(), set(), {}
    for d, gi, ai, n, a in pairs:
        if gi in used_g or ai in used_a:
            continue
        used_g.add(gi)
        used_a.add(ai)
        m[gi] = a
    return m


def fine_scores(gt_notes, amt, m):
    tp = len(m)
    p, r, f = prf(tp, len(amt), len(gt_notes))
    ev = gt_events(gt_notes)
    full = sum(all(id(n) in m for n in ns) for _, ns in ev) / len(ev)
    return p, r, f, full
