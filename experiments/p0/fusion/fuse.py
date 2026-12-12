# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "mido", "reportlab", "pillow"]
# ///
"""融合原型:homr(骨架)+ copisteria(分歧检查)+ Transkun(音高校验)-> 带可疑标记的整曲乐谱。

用法:
    uv run --script experiments/p0/fusion/fuse.py <sample>...       # 全部产物
    uv run --script experiments/p0/fusion/fuse.py <sample> --no-mscore    # 只写 MusicXML / 清单 / json

输入(都在 data/ 下):omr/{homr,copisteria}/video/<S>/NNN.musicxml、amt/transkun/<S>.mid、
lines/<S>/segments.json 与 NNN.png。
产物 data/fusion/<S>/:score.musicxml、score.mscz、score_noblank.musicxml(不置空的对照版,
评测用)、checklist.md、fallback.pdf、fusion.json(逐小节/逐音的判定与原因)、check-N.png(mscz 渲染)。

规则见 README.md;所有阈值在 CFG。
"""
import argparse
import copy
import json
import shutil
import subprocess
import sys
import tomllib
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

import numpy as np

import fuselib as F

E = F.E
TOL = E.TOL  # 1/24 四分音符

CFG = dict(
    # 八度线段落:同一谱表上至少 oct_min 个"音频高/低八度"的音,相邻两个之间最多隔 oct_gap 个其他音,
    # 段内"原音高听到了"的音不超过 oct_ok_frac
    oct_min=4, oct_gap=3, oct_ok_frac=0.25,
    # 整屏同向差半音:同一屏、同一音名+变音的音里,至少 screen_semi_min 个"音频差半音且同向",
    # 且占该音名在本屏读数的比例 >= screen_semi_frac
    screen_semi_min=3, screen_semi_frac=0.5,
    # 节奏:两引擎同音高但时值不同的音 >= rhythm_dur_min 个即标节奏可疑
    rhythm_dur_min=2,
    # 可能漏音提示:AMT 力度下限
    hint_min_vel=35,
    # 置空(宁空勿错):
    #   置信分 = 0.5*两引擎一致率 + 0.5*音频听到率 < blank_score
    #   或 音频音符数 >= blank_amt_min 且 >= blank_amt_ratio * 读数音符数
    #   或 读数主要是装饰音(>= blank_grace_min 个且多于普通音)
    #   或 时值偏差 > blank_fill_err(相对拍号)且置信分 < blank_fill_score
    blank_score=0.35, blank_amt_min=8, blank_amt_ratio=2.5, blank_grace_min=8,
    blank_fill_err=0.5, blank_fill_score=0.6,
    # 速度:每行至少 tempo_min_pts 个匹配拍位,且 tempo_inlier 比例的点离回归线 <= tempo_resid 秒才算可靠;
    #   相邻两行同向偏离当前速度 > tempo_change 才写新速度
    tempo_min_pts=8, tempo_inlier=0.6, tempo_resid=0.15, tempo_change=0.15,
    # 一行可靠的都没有时用全曲平均速度:匹配拍位至少 tempo_avg_min 个,四分音符速度在 tempo_avg_range 内才写
    tempo_avg_min=20, tempo_avg_range=(30, 240),
)

COLOR = {"fixed": "#0066CC", "suspect": "#E00000", "blank": "#B000B0"}
TIE_HINT = "可能缺延音线"  # 清单类别:误报多,不在谱面上标记
NOTE_ORDER = ["grace", "cue", "chord", "pitch", "unpitched", "rest", "duration", "tie", "instrument", "voice",
              "type", "dot", "accidental", "time-modification", "stem", "notehead", "notehead-text", "staff",
              "beam", "notations", "lyric", "play", "listen"]
ATTR_ORDER = ["footnote", "level", "divisions", "key", "time", "staves", "part-symbol", "instruments", "clef",
              "staff-details", "transpose", "for-part", "directive", "measure-style"]


# ================================================================ 数据结构

class SNote:
    """骨架里的一个音(含延音线续音)。onset_q 为屏内四分音符位置(给 amtlib 用)。"""

    def __init__(self, **kw):
        self.__dict__.update(kw)
        self.chain = [self]
        self.head = self
        self.xnext = None      # 跨屏延音线接续的下一屏音
        self.xcont = False     # 本音是上一屏延音线的接续
        self.cop = None        # "agree" / "disagree" / None(无对齐小节)
        self.cop_alts = []     # copisteria 在同一拍位读到的其他音高
        self.cop_dur_diff = False
        self.audio = None      # "heard" / "semi" / "oct" / "none" / None(不检查)
        self.fix = None        # (kind, orig_midi, new_midi, text)
        self.suspect = None    # 原因文字
        self.tie_hint = False  # 可能缺延音线(只进清单,不标谱面)
        self.orig_midi = self.midi

    @property
    def dur_q(self):
        return float(sum(n.dur for n in self.chain))


class Meas:
    def __init__(self, **kw):
        self.__dict__.update(kw)
        self.notes = []        # 全部音(含和弦音、续音、装饰音)
        self.heads = []        # 非装饰音的延音线首音
        self.flags = []        # [(类型, 原因, 建议)]
        self.blank = None
        self.cop_i = None
        self.struct = False
        self.conf = None
        self.pickup = None     # 弱起小节的实际长度(四分音符),只可能是首小节
        self.label = None      # 印在谱上的小节号(有弱起时弱起为 0,其后与视频一致)


# ================================================================ 读入与拼接

def note_midi(p):
    return 12 * (int(p.findtext("octave")) + 1) + F.STEP_PC[p.findtext("step").strip()] \
        + round(float(p.findtext("alter") or 0))


def walk_measure(m, divisions):
    """返回 (notes, fill{(staff,voice):Fraction}, 长度, 新 divisions)。notes 为 dict。"""
    pos = Fraction(0)
    last_onset = Fraction(0)
    maxpos = Fraction(0)
    notes, fill = [], {}
    for el in list(m):
        if el.tag == "attributes":
            d = el.findtext("divisions")
            if d:
                divisions = int(float(d))
        elif el.tag == "backup":
            pos -= Fraction(int(float(el.findtext("duration"))), divisions)
        elif el.tag == "forward":
            pos += Fraction(int(float(el.findtext("duration"))), divisions)
            maxpos = max(maxpos, pos)
        elif el.tag == "note":
            grace = el.find("grace") is not None
            chord = el.find("chord") is not None
            dur = Fraction(int(float(el.findtext("duration") or 0)), divisions) if not grace else Fraction(0)
            onset = last_onset if chord else pos
            staff = (el.findtext("staff") or "1").strip()
            voice = (el.findtext("voice") or "1").strip()
            if not chord and not grace:
                pos += dur
                maxpos = max(maxpos, pos)
                if not (el.find("rest") is not None and el.get("print-object") == "no"):
                    fill[(staff, voice)] = fill.get((staff, voice), 0) + dur
            last_onset = onset
            p = el.find("pitch")
            if p is None:
                continue
            ties = {t.get("type") for t in el.findall("tie")} | {t.get("type") for t in el.findall("notations/tied")}
            notes.append(dict(el=el, onset=onset, dur=dur, midi=note_midi(p), staff=staff, voice=voice,
                              grace=grace, chord=chord, tie_start="start" in ties, tie_stop="stop" in ties,
                              arp=el.find("notations/arpeggiate") is not None))
    return notes, fill, maxpos, divisions


def cop_screen(sample, name):
    """copisteria 一屏:小节(evaluate.parse_score 格式)、事件、印出的拍号 {小节下标: (beats, type)}、调号。"""
    path = F.DATA / "omr" / "copisteria" / "video" / sample / f"{name}.musicxml"
    if not path.exists():
        return None
    ms = E.parse_score(path)
    ev, _ = E.to_events(ms)
    root = ET.parse(path).getroot()
    printed, key = {}, None
    for i, m in enumerate(root.find("part").findall("measure")):
        for t in m.iter("time"):
            if t.get("print-object") != "no" and t.findtext("beats"):
                try:
                    printed[i] = (int(t.findtext("beats")), int(t.findtext("beat-type")))
                except ValueError:
                    pass
        if key is None and m.find("attributes/key/fifths") is not None:
            key = int(m.find("attributes/key/fifths").text)
    return dict(measures=ms, events=ev, printed=printed, key=key)


def build(sample):
    screens = F.load_screens(sample)
    root = ET.Element("score-partwise", version="4.0")
    title = sample
    st = F.DATA / "samples.toml"
    if st.exists():
        title = tomllib.loads(st.read_text()).get(sample, {}).get("title", sample)
    ET.SubElement(ET.SubElement(root, "work"), "work-title").text = title
    ident = ET.SubElement(root, "identification")
    ET.SubElement(ET.SubElement(ident, "encoding"), "software").text = "Replik fusion prototype (homr + copisteria + Transkun)"
    pl = ET.SubElement(root, "part-list")
    sp = ET.SubElement(pl, "score-part", id="P1")
    ET.SubElement(sp, "part-name").text = "Piano"
    part = ET.SubElement(root, "part", id="P1")

    meas = []
    for si, s in enumerate(screens):
        hx = ET.parse(F.DATA / "omr" / "homr" / "video" / sample / f"{s['name']}.musicxml").getroot()
        hparts = hx.findall("part")
        hms = hparts[0].findall("measure")
        s["homr_parts"] = len(hparts)
        if len(hparts) > 1:
            print(f"  警告:{s['name']} 屏 homr 输出了 {len(hparts)} 个 part,只用第 1 个,本屏有内容丢失", flush=True)
        homr_time = None
        for t in hx.iter("time"):
            homr_time = (int(t.findtext("beats")), int(t.findtext("beat-type")))
            break
        s["homr_time"] = homr_time
        s["cop"] = cop_screen(sample, s["name"])
        s["measures"] = []
        for k, m in enumerate(hms):
            m = copy.deepcopy(m)
            part.append(m)
            M = Meas(el=m, screen=si, k=k, num=len(meas) + 1)
            meas.append(M)
            s["measures"].append(M)
    return root, part, screens, meas


# ================================================================ 解析骨架

def parse_skeleton(screens, meas):
    divisions = 1
    for s in screens:
        q0 = Fraction(0)
        open_ties = {}
        for M in s["measures"]:
            M.div0 = divisions
            notes, fill, length, divisions = walk_measure(M.el, divisions)
            M.fill, M.length, M.divisions_end = fill, length, divisions
            M.q0 = q0
            for d in sorted(notes, key=lambda d: d["onset"]):
                n = SNote(meas=M, screen=s["index"], onset_q=float(q0 + d["onset"]), **d)
                M.notes.append(n)
                if n.grace:
                    continue
                if n.tie_stop and n.midi in open_ties:
                    h = open_ties[n.midi]
                    h.chain.append(n)
                    n.head = h
                    if not n.tie_start:
                        del open_ties[n.midi]
                    continue
                M.heads.append(n)
                if n.tie_start:
                    open_ties[n.midi] = n
            q0 += length
        s["open_ties"] = open_ties  # 屏末未闭合的延音线
    # 跨屏延音线:上一屏末尾挂着 tie start,下一屏第一小节拍 0 有同音高 -> 接上
    links = 0
    for a, b in zip(screens, screens[1:]):
        if not b["measures"]:
            continue
        first = b["measures"][0]
        for midi, h in a["open_ties"].items():
            for n in first.heads:
                if n.midi == midi and n.onset == 0 and not n.xcont:
                    n.xcont = True
                    h.xnext = n
                    add_tie(h.chain[-1].el, "start")
                    add_tie(n.el, "stop")
                    links += 1
                    break
    return links


def add_tie(el, typ):
    if any(t.get("type") == typ for t in el.findall("tie")):
        return
    t = ET.Element("tie", type=typ)
    el.append(t)
    nt = el.find("notations")
    if nt is None:
        nt = ET.SubElement(el, "notations")
    ET.SubElement(nt, "tied", type=typ)
    reorder(el, NOTE_ORDER)


def reorder(el, order):
    kids = list(el)
    rank = {t: i for i, t in enumerate(order)}
    kids.sort(key=lambda c: rank.get(c.tag, len(order)))
    for c in list(el):
        el.remove(c)
    el.extend(kids)


def head_events(M):
    """骨架小节 -> evaluate 的事件格式 [(onset, midi, dur, diat)](屏内延音线已合并)。"""
    return [(n.onset, n.midi, sum((c.dur for c in n.chain), Fraction(0)), 0) for n in M.heads]


# ================================================================ copisteria 对齐

def compare_cop(screens, meas):
    for s in screens:
        cop = s["cop"]
        hm = s["measures"]
        if cop is None:
            for M in hm:
                M.flags.append(("结构", "copisteria 无输出", "核对本行"))
            continue
        hev = [head_events(M) for M in hm]
        cev = cop["events"]
        path = E.align(hev, cev)
        mismatch = len(hev) != len(cev)
        s["cop_mismatch"] = mismatch
        for idx, (hi, ci) in enumerate(path):
            if hi is not None:
                hm[hi].cop_i = ci
            if mismatch:
                # 结构可疑:homr 小节没有对应,或紧邻一个多出来的 copisteria 小节
                if hi is not None and ci is None:
                    hm[hi].struct = True
                if hi is None:
                    for j in (idx - 1, idx + 1):
                        if 0 <= j < len(path) and path[j][0] is not None:
                            hm[path[j][0]].struct = True
        for M in hm:
            if M.struct:
                M.flags.append(("结构", f"两引擎小节划分不一致(homr {len(hev)} / copisteria {len(cev)} 小节)",
                                "核对小节线"))
            if M.cop_i is None:
                continue
            ce = cev[M.cop_i]
            used = set()
            # 同音高同拍位 -> 一致
            for n in M.heads:
                best = None
                for j, (co, cm, cd, _) in enumerate(ce):
                    if j in used or cm != n.midi or abs(co - n.onset) > TOL:
                        continue
                    if best is None or abs(co - n.onset) < best[0]:
                        best = (abs(co - n.onset), j)
                if best:
                    used.add(best[1])
                    n.cop = "agree"
                    hd = sum((c.dur for c in n.chain), Fraction(0))
                    n.cop_dur_diff = abs(ce[best[1]][2] - hd) > TOL
                else:
                    n.cop = "disagree"
            free = [j for j in range(len(ce)) if j not in used]
            M.cop_free = [ce[j] for j in free]
            onset_dis = 0
            for n in M.heads:
                if n.cop != "disagree":
                    continue
                n.cop_alts = sorted({ce[j][1] for j in free if abs(ce[j][0] - n.onset) <= TOL})
                if any(ce[j][1] == n.midi for j in free):
                    onset_dis += 1  # 同音高、拍位不同 -> 节奏分歧
            M.onset_dis = onset_dis
            M.dur_dis = sum(1 for n in M.heads if n.cop == "agree" and n.cop_dur_diff)
            M.agree = sum(n.cop == "agree" for n in M.heads)
        # 调号分歧(屏首)
        hk = None
        for M in hm:
            k = M.el.find("attributes/key/fifths")
            if k is not None:
                hk = int(k.text)
                break
        if cop["key"] is not None and hk is not None and cop["key"] != hk:
            hm[0].flags.append(("调号", f"两引擎调号不一致(homr {hk:+d} / copisteria {cop['key']:+d} 个升降号)",
                                "核对调号"))


# ================================================================ 拍号上下文

def decide_time(screens, meas):
    ctx = None
    for s in screens:
        cop = s["cop"]
        for M in s["measures"]:
            new = None
            printed = cop["printed"].get(M.cop_i) if cop and M.cop_i is not None else None
            hfill = max(M.fill.values(), default=Fraction(0))
            cfill = None
            if cop and M.cop_i is not None:
                cfill = max(cop["measures"][M.cop_i]["fill"].values(), default=Fraction(0))
            if printed:
                new = printed
            elif ctx is None:
                new = s["homr_time"] or (4, 4)
            elif hfill > 0 and cfill is not None and hfill == cfill and hfill != Fraction(4 * ctx[0], ctx[1]):
                if hfill.denominator == 1:
                    new = (int(hfill), 4)
                elif (2 * hfill).denominator == 1:
                    new = (int(2 * hfill), 8)
            if new:
                ctx = new
            M.time = ctx
            M.time_override = None
            # MuseScore 要求小节内容不超过拍号长度(否则存成 mscz 后再打开报"小节不完整"、拒绝加载)。
            # 读数比拍号长时,本小节临时改用与内容等长的拍号(已标节奏可疑),下一小节恢复。
            span = max(hfill, M.length)  # 声部时间线的最远位置(homr 的 backup 可能让音超出声部时值和)
            if span > Fraction(4 * ctx[0], ctx[1]):
                for bt in (4, 8, 16, 32):
                    if (span * bt / 4).denominator == 1:
                        M.time_override = (int(span * bt / 4), bt)
                        break
                else:
                    # 连音余数凑不成整拍号:向上取到十六分音符网格(内容略短于小节,MuseScore 会补休止)
                    import math
                    M.time_override = (math.ceil(span * 4), 16)
            eff = M.time_override if isinstance(M.time_override, tuple) else ctx
            M.nominal = Fraction(4 * eff[0], eff[1])
            M.nominal_ctx = Fraction(4 * ctx[0], ctx[1])
    prev = None
    for M in meas:
        eff = M.time_override if isinstance(M.time_override, tuple) else M.time
        M.time_change = eff if eff != prev else None
        prev = eff


def detect_pickup(screens, meas):
    """首小节是否弱起,是则返回其长度(四分音符),否则 None(维持原样)。三条全部满足才算:
    1. 骨架(homr)首小节最满声部的时值 L > 0,且比(已定的)拍号短;
    2. 第二小节是满的(最满声部 = 拍号长度),排除普遍读不满的情况;
    3. copisteria 首小节有音,且所有音都在 L 之内结束(它会用休止把弱起补满,休止不算)。
    音频不参与:弱起音常与下一小节首拍相连(延音线),录音起点也不一定包含它。
    """
    if len(meas) < 2:
        return None
    M, N = meas[0], meas[1]
    cop = screens[M.screen]["cop"]
    if not cop or M.cop_i is None or not M.heads:
        return None
    L = max(max(M.fill.values(), default=Fraction(0)), M.length)
    if not (0 < L < M.nominal_ctx - TOL):
        return None
    if abs(max(N.fill.values(), default=Fraction(0)) - N.nominal_ctx) > TOL:
        return None
    cn = [n for n in cop["measures"][M.cop_i]["notes"] if not n["grace"]]
    if not cn or any(n["onset"] + n["dur"] > L + TOL for n in cn):
        return None
    return L


# ================================================================ 速度

def screen_tempo(s):
    """一行(屏)的速度:骨架音与音频匹配上的音(谱面拍位 q、音频时间 t),Theil-Sen 斜率 = 秒/四分音符。
    同一拍位多个音取时间中位数;置空小节不用。可靠条件:>= tempo_min_pts 个拍位,
    且 >= tempo_inlier 比例的点离回归线不超过 tempo_resid 秒。返回 dict 或 None。"""
    pts = defaultdict(list)
    for M in s["measures"]:
        if M.blank:
            continue
        for n in M.heads:
            if not n.xcont and id(n) in s["matched"]:
                pts[n.onset_q].append(s["matched"][id(n)].onset)
    q = np.array(sorted(pts))
    if len(q) < CFG["tempo_min_pts"]:
        return None
    t = np.array([np.median(pts[x]) for x in q])
    i, j = np.triu_indices(len(q), 1)
    ok = q[j] - q[i] >= 0.5
    if not ok.any():
        return None
    b = float(np.median((t[j] - t[i])[ok] / (q[j] - q[i])[ok]))
    if b <= 0:
        return None
    a = float(np.median(t - b * q))
    inl = float(np.mean(np.abs(t - a - b * q) <= CFG["tempo_resid"]))
    return dict(qbpm=60 / b, n=len(q), inliers=round(inl, 2), ok=inl >= CFG["tempo_inlier"])


def estimate_tempo(screens):
    """逐行估速度。当前段的速度 = 段内可靠行的中位数;相邻两行(可靠的)都比它偏离 > tempo_change 且同向、
    两行彼此相差 < 10% 时,从前一行行首起新段。最后合并速度相差 <= tempo_change 的相邻段。
    返回 (lines, marks),marks = [(屏下标, 四分音符速度)],第一段即首个速度。"""
    lines = [screen_tempo(s) for s in screens]
    rel = [(i, r["qbpm"]) for i, r in enumerate(lines) if r and r["ok"]]
    if not rel:
        return lines, []
    segs = [[rel[0]]]
    for k in range(1, len(rel)):
        (i, v) = rel[k]
        cur = float(np.median([x for _, x in segs[-1]]))
        if k + 1 < len(rel):
            w = rel[k + 1][1]
            dv, dw = v / cur - 1, w / cur - 1
            if abs(dv) > CFG["tempo_change"] and abs(dw) > CFG["tempo_change"] and dv * dw > 0 \
                    and abs(v / w - 1) < 0.1:
                segs.append([rel[k]])
                continue
        segs[-1].append(rel[k])
    med = lambda seg: float(np.median([x for _, x in seg]))
    merged = True
    while merged and len(segs) > 1:
        merged = False
        for k in range(len(segs) - 1):
            if abs(med(segs[k + 1]) / med(segs[k]) - 1) <= CFG["tempo_change"]:
                segs[k:k + 2] = [segs[k] + segs[k + 1]]
                merged = True
                break
    marks = [(0 if k == 0 else seg[0][0], med(seg)) for k, seg in enumerate(segs)]
    return lines, marks


def average_tempo(meas, screens):
    """全曲平均速度(四分音符/分):首尾两个匹配音之间的拍数 ÷ 它们在音频里的时间差。
    拍数按拍号累计(弱起按实际长度),不受个别小节时值读错影响;置空小节的音不用。不可用时返回 None。"""
    pts = defaultdict(list)
    q0 = Fraction(0)
    for M in meas:
        if not M.blank:
            matched = screens[M.screen]["matched"]
            for n in M.heads:
                if not n.xcont and id(n) in matched:
                    pts[q0 + n.onset].append(matched[id(n)].onset)
        q0 += M.pickup or M.nominal_ctx
    if len(pts) < CFG["tempo_avg_min"]:
        return None
    a, b = min(pts), max(pts)
    dt = float(np.median(pts[b]) - np.median(pts[a]))
    if dt <= 0:
        return None
    qbpm = float(b - a) * 60 / dt
    lo, hi = CFG["tempo_avg_range"]
    return qbpm if lo <= qbpm <= hi else None


def tempo_direction(qbpm, time):
    """速度记号:复合拍(x/8,x 为 3 的倍数且 > 3)用附点四分,其余用四分;<sound tempo> 以四分音符计。"""
    dotted = time[1] == 8 and time[0] % 3 == 0 and time[0] > 3
    shown = round(qbpm / 1.5) if dotted else round(qbpm)
    d = ET.Element("direction", placement="above")
    mt = ET.SubElement(ET.SubElement(d, "direction-type"), "metronome")
    ET.SubElement(mt, "beat-unit").text = "quarter"
    if dotted:
        ET.SubElement(mt, "beat-unit-dot")
    ET.SubElement(mt, "per-minute").text = str(shown)
    ET.SubElement(d, "staff").text = "1"
    snd = shown * 1.5 if dotted else shown
    ET.SubElement(d, "sound", tempo=f"{snd:g}")
    return d, shown, dotted


# ================================================================ 音频

def audio_pass(screens, amt, final=False):
    """按屏对齐骨架首音到 Transkun。final=False:原始读数,给出候选;final=True:改音后重新判定。"""
    for s in screens:
        heads = [n for M in s["measures"] for n in M.heads if not n.xcont]
        an, times, qt = F.align_screen(heads, amt, s["start"], s["end"])
        s["an"], s["times"], s["qt"] = an, times, qt
        s["q2t"] = F.q2t_fn(qt, s["start"], s["end"])
        m, cands, un = F.judge(heads, times, an)
        s["matched"], s["cands"], s["un"] = m, cands, un
        lab = F.label_unmatched([n for n in heads if id(n) not in m], cands)
        for n in heads:
            if id(n) in m:
                n.audio = "heard"
            elif id(n) in lab:
                n.audio, n.audio_amt = lab[id(n)][0], lab[id(n)][1]
            else:
                n.audio = "none"
            if not final:
                n.audio0 = n.audio
        # 小节时间范围
        for i, M in enumerate(s["measures"]):
            M.t0 = s["q2t"](float(M.q0))
            M.t1 = s["q2t"](float(s["measures"][i + 1].q0)) if i + 1 < len(s["measures"]) else s["end"]
            M.t0, M.t1 = max(M.t0, s["start"] - 0.5), min(max(M.t1, M.t0), s["end"] + 0.5)
            M.amt_n = sum(1 for a in amt if M.t0 <= a.onset < M.t1)


def set_midi(n, midi, kind, text):
    """改整条延音线(含跨屏接续)的音高。"""
    if n.fix is None:
        n.fix = (kind, n.midi, midi, text)
    else:
        n.fix = (kind, n.fix[1], midi, text)
    x = n
    while x is not None:
        for c in x.chain:
            c.midi = midi
            c.pitch_changed = True
        x = x.xnext


def decide_pitches(screens, meas):
    allheads = [n for M in meas for n in M.heads if not n.xcont]
    used_amt = set()
    # 1) 两引擎分歧,音频支持 copisteria 的读法 -> 改用之
    for s in screens:
        for M in s["measures"]:
            for n in M.heads:
                if n.xcont or n.audio == "heard" or not n.cop_alts:
                    continue
                for dt, a in s["cands"].get(id(n), []):
                    if a.midi in n.cop_alts and id(a) not in used_amt:
                        used_amt.add(id(a))
                        set_midi(n, a.midi, "cop_audio",
                                 f"音频与 copisteria:{F.pname(a.midi)}(homr 读 {F.pname(n.midi)})")
                        break
    # 2) 整屏同向差半音 -> 屏级修正(同一音名+变音的读数,音频没听到原音高的全改)
    for s in screens:
        groups = defaultdict(list)
        for M in s["measures"]:
            for n in M.heads:
                if n.xcont or n.fix:
                    continue
                st, al = spelled(n)
                groups[(st, al)].append(n)
        for (st, al), ns in groups.items():
            dirs = Counter(np.sign(n.audio_amt.midi - n.midi) for n in ns
                           if n.audio == "semi" and id(n.audio_amt) not in used_amt)
            if not dirs:
                continue
            d, cnt = dirs.most_common(1)[0]
            if cnt < CFG["screen_semi_min"] or cnt / len(ns) < CFG["screen_semi_frac"]:
                continue
            heard = sum(n.audio == "heard" for n in ns)
            if heard >= cnt:
                continue
            s["screen_fix"] = (st, al, int(d), cnt, len(ns))
            for n in ns:
                if n.audio == "heard":
                    continue
                if n.audio == "semi":
                    used_amt.add(id(n.audio_amt))
                old = n.midi
                set_midi(n, old + int(d), "screen",
                         f"整屏修正:{F.pname(old + int(d))}(原读 {F.pname(old)})")
            maybe_fix_key(s, st, al, int(d))
    # 3) 逐音差半音
    for n in allheads:
        if n.fix or n.audio != "semi" or id(n.audio_amt) in used_amt:
            continue
        used_amt.add(id(n.audio_amt))
        both = "两引擎都读 " if n.cop == "agree" else ""
        set_midi(n, n.audio_amt.midi, "semitone", f"音频:{F.pname(n.audio_amt.midi)}({both}原读 {F.pname(n.midi)})")
    # 4) 八度线段落(按谱表,跨屏连续)
    segs = octave_segments(meas)
    for seg in segs:
        d = seg["dir"]
        for n in seg["notes"]:
            if n.fix:
                continue
            old = n.midi
            set_midi(n, old + 12 * d, "octave", f"8{'va' if d > 0 else 'vb'} 段:{F.pname(old + 12 * d)}(原读 {F.pname(old)})")
            if n.audio0 == "heard":
                n.suspect = f"在八度线段内,但音频原音高 {F.pname(old)} 也有"
    return segs


def spelled(n):
    p = n.el.find("pitch")
    return p.findtext("step").strip(), round(float(p.findtext("alter") or 0))


def maybe_fix_key(s, step, alter, d):
    """屏级半音修正对应调号多/少一个升降号时,同时改本屏的调号。"""
    M = s["measures"][0]
    f = M.key
    for nf in (f - 1, f + 1):
        if not -7 <= nf <= 7:
            continue
        old_a, new_a = F.key_alters(f), F.key_alters(nf)
        diff = [x for x in "CDEFGAB" if old_a[x] != new_a[x]]
        if diff == [step] and old_a[step] == alter and new_a[step] == alter + d:
            a = M.el.find("attributes")
            if a is None or not before_notes(M.el, a):
                a = ET.Element("attributes")
                M.el.insert(0, a)
            k = a.find("key")
            if k is None:
                k = ET.SubElement(a, "key")
                ET.SubElement(k, "fifths")
                reorder(a, ATTR_ORDER)
            k.find("fifths").text = str(nf)
            for M2 in s["measures"]:
                if M2.key == f:
                    M2.key = nf
            s["screen_fix_key"] = (f, nf)
            return


def octave_segments(meas):
    by_staff = defaultdict(list)
    for M in meas:
        for n in sorted(M.heads, key=lambda n: (n.onset, n.midi)):
            if n.xcont:
                continue
            by_staff[n.staff].append(n)
    segs = []
    for staff, ns in by_staff.items():
        def lab(n):
            if n.audio0 == "oct" and not n.fix:
                return int(np.sign(n.audio_amt.midi - n.midi))
            return "ok" if n.audio0 == "heard" else None
        labels = [lab(n) for n in ns]
        for d in (1, -1):
            idx = [i for i, x in enumerate(labels) if x == d]
            runs, cur = [], []
            for i in idx:
                if cur:
                    gap = labels[cur[-1] + 1:i]
                    if len(gap) > CFG["oct_gap"] or sum(x == "ok" for x in gap) > 1 or (-d in gap):
                        runs.append(cur)
                        cur = []
                cur.append(i)
            if cur:
                runs.append(cur)
            for r in runs:
                if len(r) < CFG["oct_min"]:
                    continue
                span = ns[r[0]:r[-1] + 1]
                if sum(labels[i] == "ok" for i in range(r[0], r[-1] + 1)) > CFG["oct_ok_frac"] * len(span):
                    continue
                # 和弦:同一起拍的同谱表音一起移
                first, last = span[0], span[-1]
                full = [n for n in ns if (n.meas.num, n.onset) >= (first.meas.num, first.onset)
                        and (n.meas.num, n.onset) <= (last.meas.num, last.onset)]
                segs.append(dict(staff=staff, dir=d, notes=full, n_evidence=len(r)))
    return segs


def add_cop_chord_tones(screens):
    """copisteria 读到、homr 没读到、音频在该处听到的音:homr 在同拍位同谱表有等时值的音时,作为和弦音补上。"""
    added = []
    for s in screens:
        cop = s["cop"]
        if cop is None:
            continue
        used = {id(a) for a in s["matched"].values()}
        for M in s["measures"]:
            if M.cop_i is None:
                continue
            cm = cop["measures"][M.cop_i]
            for co, cmid, cd, _ in getattr(M, "cop_free", []):
                if any(n.midi == cmid and abs(n.onset - co) <= TOL for n in M.heads):
                    continue
                t = s["q2t"](float(M.q0 + co))
                amt = [a for a in s["un"] if a.midi == cmid and abs(a.onset - t) <= F.AUDIO["tol"] and id(a) not in used]
                if not amt:
                    continue
                cstaff = next((x["staff"] for x in cm["notes"] if x["midi"] == cmid and abs(x["onset"] - co) <= TOL), None)
                host = [n for n in M.heads if abs(n.onset - co) <= TOL and n.staff == cstaff
                        and abs(Fraction(n.dur_q).limit_denominator(96) - cd) <= TOL]
                if not host:
                    M.flags.append(("可能漏音", f"copisteria 读到、音频听到 {F.pname(cmid)}", f"补 {F.pname(cmid)}"))
                    used.add(id(amt[0]))
                    continue
                h = host[0]
                el = copy.deepcopy(h.el)
                for tag in ("tie", "notations", "beam", "lyric", "stem"):
                    for c in el.findall(tag):
                        el.remove(c)
                if el.find("chord") is None:
                    el.insert(0, ET.Element("chord"))
                fifths = M.key
                write_pitch(el, cmid, fifths)
                parent = M.el
                idx = list(parent).index(h.el)
                parent.insert(idx + 1, el)
                el.set("color", COLOR["fixed"])
                used.add(id(amt[0]))
                n = SNote(meas=M, screen=s["index"], onset_q=h.onset_q, el=el, onset=h.onset, dur=h.dur, midi=cmid,
                          staff=h.staff, voice=h.voice, grace=False, chord=True, tie_start=False, tie_stop=False,
                          arp=False)
                n.fix = ("cop_add", None, cmid, f"补 {F.pname(cmid)}(copisteria 读到、音频听到)")
                n.audio = "heard"
                M.notes.append(n)
                M.heads.append(n)
                added.append(n)
    return added


# ================================================================ 写回 MusicXML

def write_pitch(el, midi, fifths):
    step, alter, octave = F.spell(midi, fifths)
    p = el.find("pitch")
    for c in list(p):
        p.remove(c)
    ET.SubElement(p, "step").text = step
    if alter:
        ET.SubElement(p, "alter").text = str(alter)
    ET.SubElement(p, "octave").text = str(octave)


def normalize_pitch(el):
    """homr 把 <alter> 写在 <octave> 后面(不合 schema 顺序),统一成 step/alter/octave。"""
    p = el.find("pitch")
    if p is None:
        return
    step, alter, octave = p.findtext("step"), p.findtext("alter"), p.findtext("octave")
    for c in list(p):
        p.remove(c)
    ET.SubElement(p, "step").text = step.strip()
    if alter and round(float(alter)) != 0:
        ET.SubElement(p, "alter").text = str(round(float(alter)))
    ET.SubElement(p, "octave").text = octave.strip()


def key_context(screens):
    """逐小节记录生效的调号(给拼写用),并去掉屏首与上下文重复的调号、谱号、拍号。"""
    key = None
    clefs = {}
    first = True
    for s in screens:
        for k, M in enumerate(s["measures"]):
            m = M.el
            M.clefs0 = dict(clefs)
            for t in list(m.iter("time")):
                for a in m.findall("attributes"):
                    if t in list(a):
                        a.remove(t)
            for a in m.findall("attributes"):
                kk = a.find("key")
                if kk is not None:
                    f = int(kk.findtext("fifths"))
                    if k == 0 and f == key:
                        a.remove(kk)
                    key = f
                for c in a.findall("clef"):
                    num = c.get("number", "1")
                    sig = (c.findtext("sign"), c.findtext("line"))
                    if k == 0 and clefs.get(num) == sig and before_notes(m, a):
                        a.remove(c)
                    clefs[num] = sig
                if not first:
                    for tag in ("staves", "part-symbol"):
                        for c in a.findall(tag):
                            a.remove(c)
            first = False
            M.key = key if key is not None else 0


def before_notes(m, el):
    for c in m:
        if c is el:
            return True
        if c.tag == "note":
            return False
    return False


def insert_time(M):
    if not M.time_change:
        return
    m = M.el
    a = m.find("attributes")
    if a is None or not before_notes(m, a):  # 小节中途的 attributes(如换谱号)不能放拍号
        a = ET.Element("attributes")
        idx = 1 if len(m) and m[0].tag == "print" else 0
        m.insert(idx, a)
    t = ET.SubElement(a, "time")
    ET.SubElement(t, "beats").text = str(M.time_change[0])
    ET.SubElement(t, "beat-type").text = str(M.time_change[1])
    reorder(a, ATTR_ORDER)


def direction(text, color, staff="1", placement="above"):
    d = ET.Element("direction", placement=placement)
    dt = ET.SubElement(d, "direction-type")
    w = ET.SubElement(dt, "words", color=color)
    w.text = text
    ET.SubElement(d, "staff").text = staff
    return d


def insert_after_prelude(m, el):
    """放在小节开头(print / attributes 之后)。"""
    i = 0
    while i < len(m) and m[i].tag in ("print", "attributes"):
        i += 1
    m.insert(i, el)


def octave_shift_marks(segs):
    for seg in segs:
        d = seg["dir"]
        first = min(seg["notes"], key=lambda n: (n.meas.num, n.onset))
        last = max(seg["notes"], key=lambda n: (n.meas.num, n.onset + n.dur))
        start = ET.Element("direction", placement="above" if d > 0 else "below")
        ET.SubElement(ET.SubElement(start, "direction-type"), "octave-shift",
                      type="down" if d > 0 else "up", size="8", number="1")
        ET.SubElement(start, "staff").text = seg["staff"]
        m = first.meas.el
        m.insert(list(m).index(first.el), start)
        # 段尾:最后一个音(及其和弦音)之后
        lm = last.meas.el
        kids = list(lm)
        i = kids.index(last.el) + 1
        while i < len(kids) and kids[i].tag == "note" and kids[i].find("chord") is not None:
            i += 1
        stop = ET.Element("direction")
        ET.SubElement(ET.SubElement(stop, "direction-type"), "octave-shift", type="stop", size="8", number="1")
        ET.SubElement(stop, "staff").text = seg["staff"]
        lm.insert(i, stop)


def blank_measure(M):
    m = M.el
    div = M.divisions_end
    keep_tail = [c for c in m if c.tag == "barline"]
    for c in list(m):
        if c.tag in ("note", "backup", "forward", "harmony", "figured-bass", "barline"):
            m.remove(c)
        elif c.tag == "direction" and c.find("direction-type/octave-shift") is None \
                and c.find("direction-type/metronome") is None:
            m.remove(c)
    dur = str(int(M.nominal_ctx * div))
    if M.time_override:
        # 置空小节恢复上下文拍号
        for a in m.findall("attributes"):
            for t in a.findall("time"):
                a.remove(t)
        if True:  # 不知道前一小节的拍号是否相同,直接重申一次上下文拍号
            a = m.find("attributes")
            if a is None:
                a = ET.Element("attributes")
                insert_after_prelude(m, a)
            t = ET.SubElement(a, "time")
            ET.SubElement(t, "beats").text = str(M.time[0])
            ET.SubElement(t, "beat-type").text = str(M.time[1])
            reorder(a, ATTR_ORDER)
    staves = sorted({n.staff for n in M.notes} | {"1", "2"})
    for i, st in enumerate(staves):
        if i:
            b = ET.SubElement(m, "backup")
            ET.SubElement(b, "duration").text = dur
        n = ET.SubElement(m, "note", color=COLOR["blank"])
        ET.SubElement(n, "rest", measure="yes")
        ET.SubElement(n, "duration").text = dur
        ET.SubElement(n, "voice").text = "1" if st == "1" else "5"
        ET.SubElement(n, "staff").text = st
    m.extend(keep_tail)
    insert_after_prelude(m, direction(f"手动录入:{M.blank}", COLOR["blank"]))


def clean_ties(part):
    """去掉没有配对的延音线(改音高、置空后可能留下的半截)。"""
    open_ = {}
    for m in part.findall("measure"):
        for el in m.findall("note"):
            p = el.find("pitch")
            if p is None:
                continue
            midi = note_midi(p)
            types = [t.get("type") for t in el.findall("tie")]
            if "stop" in types:
                if midi in open_:
                    del open_[midi]
                else:
                    drop_tie(el, "stop")
            if "start" in types:
                open_[midi] = el
    for midi, el in open_.items():
        drop_tie(el, "start")


def drop_tie(el, typ):
    for t in el.findall("tie"):
        if t.get("type") == typ:
            el.remove(t)
    nt = el.find("notations")
    if nt is not None:
        for t in nt.findall("tied"):
            if t.get("type") == typ:
                nt.remove(t)


def serialize(root, path):
    tree = ET.ElementTree(copy.deepcopy(root))
    ET.indent(tree, space=" ")
    body = ET.tostring(tree.getroot(), encoding="unicode")
    path.write_text('<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" '
                    '"http://www.musicxml.org/dtds/partwise.dtd">\n' + body + "\n")


# ================================================================ 小节置信度与标记

def measure_verdicts(screens, meas, sample):
    first_num = meas[0].num if meas else 1
    global_used = {id(a) for s in screens for a in s["matched"].values()}
    for s in screens:
        un_ids = {id(a) for a in s["un"]}
        for M in s["measures"]:
            hs = [n for n in M.heads if not n.xcont]
            nh = len(hs)
            graces = sum(n.grace for n in M.notes)
            agree = sum(n.cop == "agree" for n in hs)
            heard = sum(n.audio == "heard" for n in hs)
            agree_f = agree / nh if nh else 0.0
            heard_f = heard / nh if nh else 0.0
            # copisteria 在此处小节划分与 homr 不一致时,两引擎一致率不能说明 homr 读错,只用音频
            score = heard_f if M.struct else 0.5 * agree_f + 0.5 * heard_f
            # 时值:任一声部溢出,或最满的声部不满(首小节不满视为弱起,不计)
            fills = [v for v in M.fill.values() if v > 0]
            nom = M.nominal_ctx
            over = any(v > nom + TOL for v in fills)
            under = (max(fills, default=Fraction(0)) < nom - TOL) and M.num != first_num
            fill_err = 0.0
            if fills:
                fill_err = float(max(abs(v - nom) for v in fills) / nom) if over else \
                    float((nom - max(fills)) / nom) if under else 0.0
            M.conf = dict(n_heads=nh, graces=graces, agree=agree, heard=heard, score=round(score, 3),
                          amt_n=M.amt_n, fill_err=round(fill_err, 3), over=over, under=under)
            # 置空
            reason = None
            if graces >= CFG["blank_grace_min"] and graces > nh:
                reason = f"读成 {graces} 个装饰音,音频 {M.amt_n} 音"
            elif M.amt_n >= CFG["blank_amt_min"] and M.amt_n >= CFG["blank_amt_ratio"] * max(nh, 1):
                reason = f"音频 {M.amt_n} 音,读数仅 {nh} 音"
            elif nh and score < CFG["blank_score"]:
                reason = f"两引擎一致 {agree}/{nh}、音频听到 {heard}/{nh}"
            elif fill_err > CFG["blank_fill_err"] and score < CFG["blank_fill_score"] and not M.struct:
                reason = f"时值偏差 {fill_err:.0%} 且一致/听到率低"
            if reason is None and M.time_override == "bad":
                reason = "读数时值无法组成小节"
            if M.pickup:  # 弱起已由两引擎一致确认;开头的音频对齐不可靠,不按音频置空
                reason = None
            M.blank = reason
            # 节奏
            r = []
            if over:
                r.append("声部时值溢出" + (f"(本小节临时改为 {M.time_override[0]}/{M.time_override[1]} 拍以便导入)"
                                         if isinstance(M.time_override, tuple) else ""))
            if under:
                r.append("时值不满")
            if getattr(M, "onset_dis", 0):
                r.append(f"{M.onset_dis} 个音两引擎拍位不同")
            if getattr(M, "dur_dis", 0) >= CFG["rhythm_dur_min"]:
                r.append(f"{M.dur_dis} 个音两引擎时值不同")
            if r:
                M.flags.append(("节奏", "、".join(r), "核对节奏/连音/延音线"))
            # 可疑音
            for n in hs:
                if not n.suspect and not n.fix and n.audio != "heard" and missing_tie(n, s):
                    n.tie_hint = True  # 只进清单;另有可疑原因的照常往下判
                if not n.suspect and not n.fix and n.cop == "agree" and n.audio == "oct":
                    n.suspect = "两引擎一致,但音频只在差八度处有音"
                    n.suggest = f"音频有 {F.pname(n.audio_amt.midi)}"
                    continue
                if n.fix and not n.suspect:
                    continue
                if n.suspect:
                    continue
                if n.audio == "heard":
                    continue
                if n.cop == "agree":
                    continue  # 两引擎一致、音频没听到:保留,低置信,不标
                why = "两引擎不一致" if n.cop == "disagree" else "无第二引擎对照"
                sugg = ""
                if n.cop_alts:
                    sugg = "copisteria 读 " + "/".join(F.pname(x) for x in n.cop_alts)
                if n.audio == "oct":
                    sugg = f"音频有 {F.pname(n.audio_amt.midi)}(八度)"
                elif n.audio == "semi":
                    sugg = f"音频有 {F.pname(n.audio_amt.midi)}"
                n.suspect = f"{why}且音频未听到"
                n.suggest = sugg
        # 可能漏音提示
        heads = [n for M in s["measures"] for n in M.heads if not n.xcont]
        exclude = [n.audio_amt for n in heads if n.audio in ("semi", "oct") and hasattr(n, "audio_amt")]
        cands = F.unexplained_amt(s["un"], heads, s["times"], s["q2t"], CFG["hint_min_vel"], exclude)
        for a in cands:
            if id(a) in global_used:  # 换屏前后:被相邻屏匹配掉的音
                continue
            if not (s["start"] <= a.onset < s["end"]):
                continue
            M = next((M for M in s["measures"] if M.t0 <= a.onset < M.t1), None)
            if M is None:
                M = s["measures"][-1] if a.onset >= s["measures"][-1].t0 else s["measures"][0]
            M.hints = getattr(M, "hints", []) + [a.midi]
    for M in meas:
        hints = getattr(M, "hints", [])
        if hints:
            ps = " ".join(F.pname(x) for x in sorted(set(hints)))
            M.flags.append(("可能漏音", f"音频有未对上的音 {ps}", f"可能漏 {ps}"))


def missing_tie(n, s):
    """n 之前同谱表同音高的音正好在 n 的起拍结束、且没有接延音线。"""
    q = n.meas.q0 + n.onset
    for M in s["measures"]:
        if M.q0 > q:
            break
        for p in M.notes:
            if p is n or p.grace or p.staff != n.staff or p.midi != n.midi or p.tie_start:
                continue
            if M.q0 + p.onset + p.dur == q:
                return True
    return False


def mark_score(screens, meas, segs):
    """着色 + 谱内文字。返回清单行。"""
    rows = []
    seg_start = {}
    for seg in segs:
        first = min(seg["notes"], key=lambda n: (n.meas.num, n.onset))
        seg_start.setdefault(first.meas.num, []).append(seg)
    for s in screens:
        for M in s["measures"]:
            png = s["png"]
            fixed_txt, sus_txt = [], []
            if M.blank:
                rows.append((M.num, png, "置空", M.blank, "手动录入(见行图)"))
                continue
            for n in M.notes:
                h = n.head
                if h.fix and h.fix[0] != "cop_add":
                    for c in h.chain:
                        c.el.set("color", COLOR["fixed"])
                if h.suspect:
                    for c in h.chain:
                        c.el.set("color", COLOR["suspect"])
            for n in M.heads:
                if n.fix and (n.fix[0] != "octave"):
                    k, o, nw, _ = n.fix
                    short = {"cop_audio": "音频", "semitone": "音频", "screen": "整屏", "cop_add": "补"}.get(k, "")
                    fixed_txt.append(f"{short}:{F.pname(nw)}" + (f"(原读 {F.pname(o)})" if o is not None else ""))
                    rows.append((M.num, png, "自动修正", n.fix[3], "确认"))
                if n.suspect:
                    t = f"存疑 {F.pname(n.midi)}" + (f"({n.suggest})" if getattr(n, "suggest", "") else "")
                    sus_txt.append(t)
                    rows.append((M.num, png, "可疑音", f"{F.pname(n.midi)}:{n.suspect}", getattr(n, "suggest", "") or "核对"))
                if n.tie_hint:
                    rows.append((M.num, png, TIE_HINT, f"{F.pname(n.midi)}:前一音同音高、正好在此结束,音频未重新触发",
                                 "看行图是否有延音线"))
            for seg in seg_start.get(M.num, []):
                last = max(seg["notes"], key=lambda n: (n.meas.num, n.onset))
                t = f"8{'va' if seg['dir'] > 0 else 'vb'} 段(至第 {last.meas.label} 小节)"
                fixed_txt.append(t)
                rows.append((M.num, png, "自动修正", f"{t},{len(seg['notes'])} 个音整体移八度", "确认八度线范围"))
            sf = s.get("screen_fix")
            if sf and M.k == 0:
                st, al, d, cnt, tot = sf
                acc = {-1: "b", 0: "", 1: "#"}
                t = f"整屏 {st}{acc.get(al, '')}→{st}{acc.get(al + d, '')}"
                if s.get("screen_fix_key"):
                    t += f",调号 {s['screen_fix_key'][0]:+d}→{s['screen_fix_key'][1]:+d}"
                fixed_txt.insert(0, t)
                rows.append((M.num, png, "自动修正", f"{t}(本屏 {cnt}/{tot} 个音音频同向差半音)", "确认调号/临时记号"))
            for typ, why, sugg in M.flags:
                short = {"节奏": "节奏可疑", "结构": "小节划分可疑", "调号": "调号存疑"}.get(typ, sugg)
                sus_txt.append(short)
                rows.append((M.num, png, typ, why, sugg))
            if sus_txt:
                insert_after_prelude(M.el, direction(compact(sus_txt), COLOR["suspect"]))
            if fixed_txt:
                insert_after_prelude(M.el, direction(compact(fixed_txt), COLOR["fixed"]))
    return rows


def compact(items, k=2):
    items = list(dict.fromkeys(items))
    s = ";".join(items[:k])
    return s + (f";等 {len(items)} 处" if len(items) > k else "")


# ================================================================ 产物

def write_checklist(path, sample, rows, meas, screens, tempo=()):
    label = {M.num: M.label for M in meas}
    rows = [(label[r[0]],) + tuple(r[1:]) for r in rows]
    cnt = Counter(r[2] for r in rows)
    mcnt = defaultdict(set)
    for r in rows:
        mcnt[r[2]].add(r[0])
    flagged = {r[0] for r in rows if r[2] != TIE_HINT}
    lines = [f"# 校对清单:{sample}", "",
             f"共 {len(meas)} 小节、{len(screens)} 屏;有标记的小节 {len(flagged)} 个。",
             "颜色:蓝 = 自动修正过;红 = 可疑未改;紫 = 置空待手动录入。"]
    if cnt.get(TIE_HINT):
        lines.append(f"“{TIE_HINT}”只列在本清单,谱面上不标,也不计入有标记的小节。")
    for k, tm in enumerate(tempo):
        unit = "♩." if tm["unit"] == "dotted-quarter" else "♩"
        where = "" if k == 0 else f"(第 {tm['measure']} 小节起)"
        lines.append(f"速度 {unit}={tm['per_minute']} 由音频估算{where}{'(全曲平均,粗估)' if tm.get('average') else ''}。")
    if meas and meas[0].pickup:
        lines.append(f"首小节自动识别为弱起({float(meas[0].pickup):g} 拍),记为第 0 小节,其后小节号与视频一致。")
    for s in screens:
        if s["homr_parts"] > 1:
            ms = [M.label for M in s["measures"]]
            where = f"(第 {ms[0]}–{ms[-1]} 小节)" if ms else ""
            lines.append(f"**内容丢失:{s['png']}{where}** homr 输出了 {s['homr_parts']} 个 part,只用了第 1 个,"
                         "请对照行图补录缺的谱表和小节。")
    lines += ["", "| 类型 | 条目 | 涉及小节 |", "|---|---|---|"]
    for t in ["置空", "自动修正", "可疑音", "节奏", "结构", "可能漏音", "调号", TIE_HINT]:
        if cnt.get(t):
            lines.append(f"| {t} | {cnt[t]} | {len(mcnt[t])} |")
    lines += ["", "| 小节 | 行图 | 类型 | 原因 | 建议 |", "|---|---|---|---|---|"]
    order = {"置空": 0, "结构": 1, "节奏": 2, "可疑音": 3, "可能漏音": 4, "调号": 5, "自动修正": 6, TIE_HINT: 7}
    for r in sorted(rows, key=lambda r: (r[0], order.get(r[2], 9))):
        lines.append("| " + " | ".join(str(x).replace("|", "/") for x in r) + " |")
    path.write_text("\n".join(lines) + "\n")


def write_pdf(path, sample, screens):
    # 兜底 PDF 只依赖行图,实现在 experiments/p0/make_pdf.py(也可单独运行)
    sys.path.insert(0, str(F.P0))
    import make_pdf

    make_pdf.make_pdf(sample, path)


def mini_score(Ms, path):
    """几个连续小节 + 生效的调号/拍号/谱号,单独成谱,用来测试 MuseScore 能否导入。"""
    r = ET.Element("score-partwise", version="4.0")
    sp = ET.SubElement(ET.SubElement(r, "part-list"), "score-part", id="P1")
    ET.SubElement(sp, "part-name").text = "Piano"
    part = ET.SubElement(r, "part", id="P1")
    for i, M in enumerate(Ms):
        m = copy.deepcopy(M.el)
        if i == 0:
            a = ET.Element("attributes")
            ET.SubElement(a, "divisions").text = str(M.div0)
            ET.SubElement(ET.SubElement(a, "key"), "fifths").text = str(M.key)
            t = ET.SubElement(a, "time")
            ET.SubElement(t, "beats").text = str(M.time[0])
            ET.SubElement(t, "beat-type").text = str(M.time[1])
            ET.SubElement(a, "staves").text = "2"
            for num, (sign, line) in sorted(M.clefs0.items()):
                c = ET.SubElement(a, "clef", number=num)
                ET.SubElement(c, "sign").text = sign
                ET.SubElement(c, "line").text = line
            m.insert(0, a)
        part.append(m)
    serialize(r, path)


def mscore_ok(xml, tmp):
    """导入 MusicXML 存成 mscz,再重新打开 mscz(MuseScore 只在打开 mscz 时做"小节不完整"检查)。"""
    for src, dst in ((xml, tmp / "t.mscz"), (tmp / "t.mscz", tmp / "t.mscx")):
        r = subprocess.run([F.MSCORE, str(src), "-o", str(dst)], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=600)
        if r.returncode != 0:
            return False
    return True


def repair_import(root, screens, out):
    """MuseScore 4 对 homr 的某些小节(连音/声部时间线混乱)导入直接失败(退出码 40)。
    逐屏、逐小节测试;失败的小节先去掉 <tuplet> 标记再试,仍失败就置空并注明原因。返回被处理的小节。"""
    tmp = out / "_mscore_tmp"
    tmp.mkdir(exist_ok=True)
    fixed = []
    try:
        if mscore_ok(out / "score.musicxml", tmp):
            return fixed
        # 二分找出导入失败的屏
        bad, todo = [], [[s for s in screens if s["measures"]]]
        while todo:
            grp = todo.pop()
            mini_score([M for s in grp for M in s["measures"]], tmp / "grp.musicxml")
            if mscore_ok(tmp / "grp.musicxml", tmp):
                continue
            if len(grp) == 1:
                bad.append(grp[0])
            else:
                todo += [grp[:len(grp) // 2], grp[len(grp) // 2:]]
        for s in sorted(bad, key=lambda s: s["index"]):
            for M in s["measures"]:
                mini_score([M], tmp / "m.musicxml")
                if mscore_ok(tmp / "m.musicxml", tmp):
                    continue
                saved = copy.deepcopy(M.el)
                for el in M.el.iter("notations"):
                    for t in el.findall("tuplet"):
                        el.remove(t)
                mini_score([M], tmp / "m.musicxml")
                if mscore_ok(tmp / "m.musicxml", tmp):
                    fixed.append((M, "去掉连音起止标记后可导入"))
                    continue
                M.el[:] = list(saved)
                if not M.blank:
                    M.blank = "读数无法导入 MuseScore"
                    blank_measure(M)
                fixed.append((M, "无法导入,已置空"))
    finally:
        shutil.rmtree(tmp)
    return fixed


def run_mscore(xml, mscz, png_prefix):
    for src, dst in ((xml, mscz), (mscz, png_prefix)):
        r = subprocess.run([F.MSCORE, str(src), "-o", str(dst)], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=600)
        if r.returncode != 0:
            print(f"  mscore {src.name} -> {dst.name} 失败,退出码 {r.returncode}")
            return False
    return True


def fuse(sample, do_mscore=True, do_pdf=True):
    print(f"{sample}: 开始", flush=True)
    out = F.OUT / sample
    out.mkdir(parents=True, exist_ok=True)
    root, part, screens, meas = build(sample)
    links = parse_skeleton(screens, meas)
    for M in meas:
        for n in M.notes:
            normalize_pitch(n.el)
            for a in n.el.findall("accidental"):
                n.el.remove(a)
    compare_cop(screens, meas)
    decide_time(screens, meas)
    meas[0].pickup = detect_pickup(screens, meas)
    for M in meas:
        M.label = M.num - 1 if meas[0].pickup else M.num
    key_context(screens)
    amt = F.load_amt(sample)
    audio_pass(screens, amt)
    segs = decide_pitches(screens, meas)
    key_context(screens)
    for M in meas:  # 写回改过的音高(按当时调号拼写)
        for n in M.notes:
            if getattr(n, "pitch_changed", False):
                write_pitch(n.el, n.midi, M.key)
    audio_pass(screens, amt, final=True)
    added = add_cop_chord_tones(screens)
    measure_verdicts(screens, meas, sample)
    # 屏首换行、小节号、拍号
    for s in screens:
        for M in s["measures"]:
            m = M.el
            m.set("number", str(M.label))
            if M.pickup:
                m.set("implicit", "yes")
            for a in m.findall("attributes"):
                if len(a) == 0:
                    m.remove(a)
            if M.k == 0 and M.num > 1:
                for p in m.findall("print"):
                    m.remove(p)
                m.insert(0, ET.Element("print", {"new-system": "yes"}))
            insert_time(M)
    octave_shift_marks(segs)
    tempo_lines, tempo_marks = estimate_tempo(screens)
    average = None if tempo_marks else average_tempo(meas, screens)
    if average:
        tempo_marks = [(0, average)]
    tempo_info = []
    for si, qbpm in tempo_marks:
        M = screens[si]["measures"][0]
        d, shown, dotted = tempo_direction(qbpm, M.time)
        insert_after_prelude(M.el, d)
        tempo_info.append(dict(measure=M.label, screen=screens[si]["name"], per_minute=shown,
                               unit="dotted-quarter" if dotted else "quarter", quarter_bpm=round(qbpm, 1),
                               **({"average": True} if average else {})))
    rows = mark_score(screens, meas, segs)
    for M in meas:
        for n in M.notes:
            reorder(n.el, NOTE_ORDER)
        for a in M.el.findall("attributes"):
            reorder(a, ATTR_ORDER)
    clean_ties(part)
    serialize(root, out / "score_noblank.musicxml")
    for M in meas:
        if M.blank:
            blank_measure(M)
    clean_ties(part)
    serialize(root, out / "score.musicxml")
    repaired = []
    if do_mscore:
        repaired = repair_import(root, screens, out)
        for M, what in repaired:
            print(f"  第 {M.label} 小节:{what}", flush=True)
            if M.blank == "读数无法导入 MuseScore":
                rows = [r for r in rows if r[0] != M.num]
                rows.append((M.num, screens[M.screen]["png"], "置空", M.blank, "手动录入(见行图)"))
        if repaired:
            clean_ties(part)
            serialize(root, out / "score.musicxml")
    write_checklist(out / "checklist.md", sample, rows, meas, screens, tempo_info)

    # fusion.json:评测与 verify 用
    # num = 在谱中的序号(1 起,评测与 verify 按它切片);label = 印出的小节号(有弱起时弱起为 0)
    info = dict(sample=sample, cfg=CFG, cross_screen_ties=links, screens=[], measures=[], fixes=[], segments=[],
                pickup=float(meas[0].pickup) if meas and meas[0].pickup else None,
                tempo=dict(marks=tempo_info,
                           lines=[dict(screen=s["name"], **({k: (round(v, 1) if k == "qbpm" else v)
                                                              for k, v in r.items()} if r else {}))
                                  for s, r in zip(screens, tempo_lines)]))
    for s in screens:
        info["screens"].append(dict(name=s["name"], png=s["png"], start=s["start"], end=s["end"],
                                    first=s["measures"][0].num if s["measures"] else None,
                                    last=s["measures"][-1].num if s["measures"] else None,
                                    cop_mismatch=s.get("cop_mismatch"), screen_fix=s.get("screen_fix"),
                                    screen_fix_key=s.get("screen_fix_key")))
    for M in meas:
        info["measures"].append(dict(num=M.num, label=M.label, screen=screens[M.screen]["name"], time=M.time,
                                     key=M.key,
                                     conf=M.conf, blank=M.blank, flags=M.flags,
                                     suspects=[dict(onset=float(n.onset), midi=n.midi, why=n.suspect)
                                               for n in M.heads if n.suspect],
                                     tie_hints=[dict(onset=float(n.onset), midi=n.midi)
                                                for n in M.heads if n.tie_hint]))
        for n in M.heads:
            if n.fix:
                info["fixes"].append(dict(measure=M.num, onset=float(n.onset), staff=n.staff, kind=n.fix[0],
                                          orig=n.fix[1], new=n.fix[2], text=n.fix[3]))
    for seg in segs:
        ns = seg["notes"]
        info["segments"].append(dict(staff=seg["staff"], dir=seg["dir"], n=len(ns), evidence=seg["n_evidence"],
                                     first=min(n.meas.num for n in ns), last=max(n.meas.num for n in ns)))
    info["added_chord_tones"] = len(added)
    info["import_repairs"] = [(M.num, what) for M, what in repaired]
    (out / "fusion.json").write_text(json.dumps(info, indent=1, ensure_ascii=False, default=str))
    if do_pdf:
        write_pdf(out / "fallback.pdf", sample, screens)
    if do_mscore:
        for p in out.glob("check-*.png"):
            p.unlink()
        run_mscore(out / "score.musicxml", out / "score.mscz", out / "check.png")
    nb = sum(1 for M in meas if M.blank)
    print(f"{sample}: {len(meas)} 小节,修正 {len(info['fixes'])} 音(含补和弦音 {len(added)}),"
          f"八度段 {len(segs)},置空 {nb},清单 {len(rows)} 条,跨屏延音线 {links}")
    return info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("samples", nargs="+", help="样本 id(data/samples.toml 的表名)")
    ap.add_argument("--no-mscore", action="store_true")
    ap.add_argument("--no-pdf", action="store_true")
    a = ap.parse_args()
    for s in a.samples:
        fuse(s, not a.no_mscore, not a.no_pdf)


if __name__ == "__main__":
    main()
