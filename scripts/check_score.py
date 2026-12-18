# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy>=2.5.5", "mido>=1.3.3"]
# ///
"""独立核对一份 MusicXML,输出待复核小节列表。

用法:
    uv run --script scripts/check_score.py <score.musicxml> --audio <音频或视频> -o review.md

四项检查:
1. 音频:Transkun 把录音转成音符,与谱面做一次全曲 DTW 对齐,再逐音比对,报差半音、差八度、可能漏音,
   以及听到率低的小节(整段读错谱号之类)。其余没听到的音只计数(低音区、内声部、踏板下转写本来就漏得多)。
   整体对不上时写"对齐不可靠",不列条目。比对前按演奏顺序展开反复记号和跳房子,条目仍报印刷小节号;
   D.C./D.S. 不展开,遇到时在结果里注明。
2. 小节号:是否连续。
3. 拍数:每小节每声部时值之和是否等于拍号。implicit 小节和没有拍号的小节只列出,不算错。
   临时记号:写了 <accidental> 的音,显示的升降(sharp/flat/natural/双升/双降)是否与 <alter> 一致。
4. MuseScore 导入:成功时在谱子旁边写同名 .mscz。

输出 review.md 和同名 .json。没跑成的检查写"未检查"和原因。转写结果缓存在输出目录的 transkun-*.mid。
时值写错但小节总拍数仍对的,四项都查不出来。
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path

import mido
import numpy as np

STEP = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
GRACE_Q = 1 / 16
DUR_TOL = Fraction(1, 24)  # 拍数检查的容差(四分音符),只为容忍连音取整

GAP = 0.6        # DTW 里跳过一个谱面起拍或录音起音簇的代价
TOL = 0.3        # 同音高匹配容差(秒)
NEAR = 0.3       # 找 ±1 / ±12 候选的时间容差(秒)
ARP_EXTRA = 0.4  # 琶音音允许额外晚到的秒数(滚奏)
MIN_VEL = 35     # 可能漏音的最低力度
LOW_HEARD = 0.7  # 小节听到率低于它就报出(至少 LOW_MIN 个音)
LOW_MIN = 4
UNRELIABLE = 0.6 # 全曲听到率低于它,认为对齐不可靠

MISSING = "可能漏音 "


class NotRun(Exception):
    """某项检查没法进行。"""


def pname(m):
    return f"{NAMES[m % 12]}{m // 12 - 1}"


# ---------------------------------------------------------------- 谱面:发声音符

@dataclass
class Note:
    measure: int  # 在文件里的顺序号,1 起
    onset_q: float
    dur_q: float
    midi: int
    grace: bool = False
    arp: bool = False  # 带琶音记号(起音晚于记谱位置)
    shift: float = 0.0  # 展开反复后,演奏位置减印刷位置(四分音符)


def parse_notes(root):
    """展开为实际发声的音符。<pitch> 就是实际音高;延音线并入前一音;装饰音放在主音之前;
    单音震音按线数展开为重复起音。返回 (notes, 每小节起点[四分音符])。"""
    parts = root.findall("part")
    notes = []
    measure_starts = []
    for part in parts:
        div = 1
        mstart = 0.0
        open_ties = {}  # midi -> Note
        for mi, m in enumerate(part.findall("measure"), start=1):
            if part is parts[0]:
                measure_starts.append(mstart)
            pos = 0.0
            last_onset = 0.0
            maxpos = 0.0
            pending_grace = []
            for el in m:
                if el.tag == "attributes":
                    d = el.findtext("divisions")
                    if d:
                        div = float(d)
                elif el.tag == "backup":
                    pos -= float(el.findtext("duration")) / div
                elif el.tag == "forward":
                    pos += float(el.findtext("duration")) / div
                    maxpos = max(maxpos, pos)
                elif el.tag == "note":
                    is_chord = el.find("chord") is not None
                    is_grace = el.find("grace") is not None
                    dur = float(el.findtext("duration") or 0) / div
                    onset = last_onset if is_chord else pos
                    p = el.find("pitch")
                    if p is not None:
                        midi = ((int(p.findtext("octave")) + 1) * 12 + STEP[p.findtext("step")]
                                + round(float(p.findtext("alter") or 0)))
                        ties = [t.get("type") for t in el.findall("tie")]
                        trem = el.find("notations/ornaments/tremolo")
                        arp = el.find("notations/arpeggiate") is not None
                        if is_grace:
                            n = Note(mi, mstart + onset, 0.0, midi, True)
                            pending_grace.append(n)
                            notes.append(n)
                        elif "stop" in ties and midi in open_ties and trem is None:
                            prev = open_ties.pop(midi)
                            prev.dur_q += dur
                            if "start" in ties:
                                open_ties[midi] = prev
                        else:
                            if trem is not None and trem.get("type", "single") == "single":
                                strokes = int(trem.text or 1)
                                step = 0.5 ** (strokes - 1) / 2  # 1 条线=八分,2=十六分,3=三十二分
                                k = max(1, round(dur / step))
                                start_i = 1 if ("stop" in ties and midi in open_ties) else 0
                                open_ties.pop(midi, None)
                                for i in range(start_i, k):
                                    notes.append(Note(mi, mstart + onset + i * step, step, midi))
                            else:
                                n = Note(mi, mstart + onset, dur, midi, arp=arp)
                                notes.append(n)
                                if "start" in ties:
                                    open_ties[midi] = n
                            if pending_grace:
                                for j, g in enumerate(pending_grace):
                                    g.onset_q = mstart + onset - GRACE_Q * (len(pending_grace) - j)
                                pending_grace = []
                    if not is_chord and not is_grace:
                        last_onset = pos
                        pos += dur
                        maxpos = max(maxpos, pos)
            mstart += maxpos
        if part is parts[0]:
            measure_starts.append(mstart)
    notes.sort(key=lambda n: (n.onset_q, n.midi))
    return notes, measure_starts


# ---------------------------------------------------------------- 谱面:小节号与拍数

@dataclass
class Measure:
    label: str
    implicit: bool
    nominal: Fraction | None = None                # 拍号对应的长度(四分音符)
    fill: dict = field(default_factory=dict)       # (part, voice) -> 时值之和


def num(text):
    return Fraction(text.strip())


def parse_measures(root):
    out = []
    for part in root.findall("part"):
        div, nominal = Fraction(1), None
        for i, m in enumerate(part.findall("measure")):
            if i >= len(out):
                out.append(Measure(m.get("number", ""), m.get("implicit") == "yes"))
            M = out[i]
            pending, voice = Fraction(0), None  # 没写 voice 的 forward 归给下一个音的声部
            for el in m:
                if el.tag == "attributes":
                    if el.find("divisions") is not None:
                        div = num(el.findtext("divisions"))
                    t = el.find("time")
                    if t is not None:
                        beats = [b.text for b in t.findall("beats")]
                        types = [b.text for b in t.findall("beat-type")]
                        nominal = sum((sum(num(x) for x in b.split("+")) * 4 / num(d)
                                       for b, d in zip(beats, types)), Fraction(0)) or None
                elif el.tag == "backup" and pending and voice:
                    M.fill[voice] = M.fill.get(voice, 0) + pending
                    pending = Fraction(0)
                elif el.tag == "forward":
                    d = num(el.findtext("duration")) / div
                    v = el.findtext("voice")
                    if v:
                        key = (part.get("id"), v.strip())
                        M.fill[key] = M.fill.get(key, 0) + d
                    else:
                        pending += d
                elif el.tag == "note" and all(el.find(x) is None for x in ("chord", "grace", "cue")):
                    voice = (part.get("id"), (el.findtext("voice") or "1").strip())
                    M.fill[voice] = M.fill.get(voice, 0) + pending + num(el.findtext("duration")) / div
                    pending = Fraction(0)
            if pending and voice:
                M.fill[voice] = M.fill.get(voice, 0) + pending
            M.nominal = M.nominal or nominal
    return out


def fmt_q(x):
    return f"{float(x):.4g}"


def check_numbers(measures, add):
    """小节号从 0 或 1 起连续。implicit 小节可以没有普通编号。"""
    prev = None
    for i, M in enumerate(measures):
        if not M.label.isdecimal():
            if not M.implicit:
                add(i, "小节号", f"小节号“{M.label}”不是数字")
            continue
        n = int(M.label)
        if prev is None:
            if n > 1:
                add(i, "小节号", f"第一个小节号是 {n},前面可能漏了小节")
        elif n != prev + 1:
            add(i, "小节号", f"小节号从 {prev} 跳到 {n}")
        prev = n


ACC_ALTER = {"sharp": 1, "flat": -1, "natural": 0, "double-sharp": 2, "sharp-sharp": 2, "flat-flat": -2}


def check_accidentals(root, add):
    """写了 <accidental> 的音,显示的临时记号要和 <alter>(发声音高)一致。其他 accidental 值不查。"""
    for part in root.findall("part"):
        div = Fraction(1)
        for i, m in enumerate(part.findall("measure")):
            pos, last = Fraction(0), Fraction(0)
            for el in m:
                if el.tag == "attributes" and el.find("divisions") is not None:
                    div = num(el.findtext("divisions"))
                elif el.tag in ("backup", "forward"):
                    d = num(el.findtext("duration")) / div
                    pos += d if el.tag == "forward" else -d
                elif el.tag == "note":
                    chord, grace = el.find("chord") is not None, el.find("grace") is not None
                    onset = last if chord else pos
                    acc, p = el.findtext("accidental"), el.find("pitch")
                    if p is not None and acc and acc.strip() in ACC_ALTER:
                        alter = Fraction(p.findtext("alter") or "0")
                        if alter != ACC_ALTER[acc.strip()]:
                            add(i, "临时记号", f"第 {fmt_q(onset + 1)} 拍 {p.findtext('step')}{p.findtext('octave')}:"
                                            f"临时记号 {acc.strip()},alter {fmt_q(alter)}")
                    if not chord and not grace:
                        last = pos
                        pos += num(el.findtext("duration") or "0") / div


def check_durations(measures, add):
    irregular = []
    for i, M in enumerate(measures):
        voices = "、".join(f"声部 {v} {fmt_q(x)}" for (_, v), x in M.fill.items()) or "空"
        if M.implicit or M.nominal is None:
            why = "implicit" if M.implicit else "没有拍号"
            irregular.append(f"第 {M.label} 小节({why}):{voices}")
            continue
        bad = [(v, x) for (_, v), x in M.fill.items() if abs(x - M.nominal) > DUR_TOL]
        if not M.fill:
            add(i, "拍数", "小节是空的")
        elif bad:
            add(i, "拍数", "、".join(f"声部 {v} 共 {fmt_q(x)}" for v, x in bad) + f",拍号应为 {fmt_q(M.nominal)}")
    return irregular


# ---------------------------------------------------------------- 反复记号

def ending_numbers(text):
    """"1, 2" / "1-3" -> {1, 2} / {1, 2, 3}"""
    out = set()
    for a, b in re.findall(r"(\d+)(?:\s*-\s*(\d+))?", text or ""):
        out.update(range(int(a), int(b or a) + 1))
    return out


def play_order(root):
    """按演奏顺序排列的小节下标(0 起),展开 repeat 和 volta。
    返回 (顺序, 说明)。说明为空表示没有反复,顺序就是印刷顺序。"""
    ms = root.find("part").findall("measure")
    fwd, bwd, ending, cur = set(), {}, {}, None
    for i, m in enumerate(ms):
        bars = m.findall("barline")
        for b in bars:
            r = b.find("repeat")
            if r is not None and r.get("direction") == "forward":
                fwd.add(i)
            elif r is not None and r.get("direction") == "backward":
                bwd[i] = int(r.get("times") or 2)
        ends = [e for b in bars for e in b.findall("ending")]
        for e in ends:
            if e.get("type") == "start":
                cur = ending_numbers(e.get("number"))
        if cur:
            ending[i] = cur
        if any(e.get("type") in ("stop", "discontinue") for e in ends):
            cur = None
    notes = []
    dcds = [s for s in root.iter("sound") if s.get("dacapo") == "yes" or s.get("dalsegno")]
    words = " ".join(w.text or "" for w in root.iter("words"))
    if dcds or re.search(r"D\.\s*[CS]\.|Da\s+Capo|Dal\s+Segno", words, re.I):
        notes.append("未展开 D.C./D.S.,音频比对可能不可靠")
    if not fwd and not bwd and not ending:
        return list(range(len(ms))), "".join(notes)
    order, i, start, passno, in_ending, jumped = [], 0, 0, 1, False, False
    while i < len(ms):
        if len(order) > 20 * len(ms):
            notes.append("反复记号展开不了(循环过多),按印刷顺序比对")
            return list(range(len(ms))), ";".join(notes)
        if i in fwd and not jumped:
            start, passno = i, 1
        jumped = False
        nums = ending.get(i)
        if nums and passno not in nums:
            i += 1
            continue
        if not nums and in_ending:  # 走出最后一个跳房子
            start, passno = i, 1
        in_ending = bool(nums)
        order.append(i)
        if i in bwd and passno < bwd[i]:
            passno, i, jumped, in_ending = passno + 1, start, True, False
            continue
        if i in bwd:
            start, passno = i + 1, 1
        i += 1
    notes.insert(0, f"按演奏顺序展开反复:{len(ms)} 个小节 → {len(order)} 个")
    return order, ";".join(notes)


def expand(notes, mstarts, order):
    """按演奏顺序复制音符。返回 (音符, 每个印刷小节第一次演奏的起点)。没有反复时原样返回。"""
    if order == list(range(len(mstarts) - 1)):
        return notes, mstarts
    by_m = {}
    for n in notes:
        by_m.setdefault(n.measure - 1, []).append(n)
    out, first, q = [], {}, 0.0
    for i in order:
        shift = q - mstarts[i]
        first.setdefault(i, q)
        out += [replace(n, onset_q=n.onset_q + shift, shift=shift) for n in by_m.get(i, [])]
        q += mstarts[i + 1] - mstarts[i]
    out.sort(key=lambda n: (n.onset_q, n.midi))
    return out, [first.get(i, mstarts[i]) for i in range(len(mstarts))]


# ---------------------------------------------------------------- 录音转写

@dataclass
class ANote:
    onset: float
    offset: float
    midi: int
    vel: int


def load_midi(path):
    t = 0.0
    on = {}
    notes = []
    for msg in mido.MidiFile(path):  # 合并所有 track,msg.time 已换算为秒
        t += msg.time
        if msg.type == "note_on" and msg.velocity > 0:
            on.setdefault(msg.note, []).append((t, msg.velocity))
        elif msg.type in ("note_off", "note_on"):
            if on.get(msg.note):
                st, v = on[msg.note].pop(0)
                notes.append(ANote(st, t, msg.note, v))
    notes.sort(key=lambda n: (n.onset, n.midi))
    return notes


def run(cmd, what):
    try:
        r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, errors="replace")
    except OSError as e:
        raise NotRun(f"{what}:{e}") from e
    if r.returncode:
        tail = (r.stderr.strip() or r.stdout.strip()).splitlines()[-1:]
        raise NotRun(f"{what}失败(退出码 {r.returncode}){':' + tail[0] if tail else ''}")


def transcribe(audio, outdir):
    if not audio.is_file():
        raise NotRun(f"找不到音频文件 {audio}")
    with open(audio, "rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()[:12]
    cache = outdir / f"transkun-{digest}.mid"
    if cache.exists():
        return load_midi(cache)
    ffmpeg, uv = shutil.which("ffmpeg"), os.environ.get("UV") or shutil.which("uv")
    if not ffmpeg or not uv:
        raise NotRun("找不到 " + ("ffmpeg" if not ffmpeg else "uv"))
    print("转写录音(第一次会下载 Transkun,较慢)……", file=sys.stderr, flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        wav, mid = Path(tmp) / "audio.wav", Path(tmp) / "audio.mid"
        run([ffmpeg, "-nostdin", "-i", audio, "-vn", "-ac", "2", "-ar", "44100", "-c:a", "pcm_s16le", wav], "抽取音频")
        # transkun 的 CLI 依赖 pkg_resources,setuptools 81 起移除了它
        # Transkun 2.0.1 仍调用 torch.jit.script，使用实测可运行的版本。
        run([uv, "tool", "run", "--python", "3.12", "--from", "transkun==2.0.1", "--with", "setuptools<81",
             "--with", "torch==2.15.0", "transkun", wav, mid], "Transkun 转写")
        if not mid.exists():
            raise NotRun("Transkun 没有输出结果")
        shutil.copyfile(mid, cache)
    return load_midi(cache)


# ---------------------------------------------------------------- 对齐与逐音判定

def score_events(notes):
    """按起拍位置分组 -> [(q, [notes])]"""
    ev = {}
    for n in notes:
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


def align(events, clusters):
    """全曲 DTW:谱面起拍事件与录音起音簇一对一对齐,两边都可以跳过(每个计 GAP)。
    对上的代价 = 1 - 音高集合的 Dice 系数。返回 [(事件下标, 簇下标)]。"""
    def pitch_matrix(groups):
        M = np.zeros((len(groups), 128), np.float32)
        for k, (_, ns) in enumerate(groups):
            M[k, [n.midi for n in ns]] = 1
        return M
    A, B = pitch_matrix(events), pitch_matrix(clusters)
    C = (1 - 2 * (A @ B.T) / (A.sum(1)[:, None] + B.sum(1)[None])).astype(np.float64)
    I, J = C.shape
    skip = GAP * np.arange(J + 1)
    D = np.empty((I + 1, J + 1))
    D[0] = skip
    for i in range(1, I + 1):
        row = D[i - 1] + GAP
        row[1:] = np.minimum(row[1:], D[i - 1, :-1] + C[i - 1])
        D[i] = np.minimum.accumulate(row - skip) + skip  # 同一行内连续跳过录音簇
    i, j, path = I, J, []
    while i > 0 and j > 0:
        a, b, c = D[i - 1, j - 1] + C[i - 1, j - 1], D[i - 1, j] + GAP, D[i, j - 1] + GAP
        if a <= min(b, c) + 1e-9:
            path.append((i - 1, j - 1))
            i, j = i - 1, j - 1
        elif b <= c:
            i -= 1
        else:
            j -= 1
    return path[::-1]


def q2t_fn(qt):
    """四分音符位置 -> 秒:对上的起拍之间线性插值,两端按最近两点的速度外推。"""
    q, t = np.array(qt).T
    return lambda x: float(np.interp(x, q, t, left=t[0] + (x - q[0]) * (t[1] - t[0]) / (q[1] - q[0]),
                                     right=t[-1] + (x - q[-1]) * (t[-1] - t[-2]) / (q[-1] - q[-2])))


def match(notes, times, amt):
    """贪心最近匹配:同音高、|Δt| <= TOL(带琶音记号的音允许再晚 ARP_EXTRA 秒)。返回 {id(note): 录音音符}。"""
    by_pitch = {}
    for a in amt:
        by_pitch.setdefault(a.midi, []).append(a)
    pairs = []
    for n in notes:
        t = times[id(n)]
        late = ARP_EXTRA if n.arp else 0.0
        for a in by_pitch.get(n.midi, []):
            if -TOL <= a.onset - t <= TOL + late:
                pairs.append((abs(a.onset - t), id(n), id(a), a))
    pairs.sort(key=lambda x: x[0])
    used_n, used_a, m = set(), set(), {}
    for _, ni, ai, a in pairs:
        if ni in used_n or ai in used_a:
            continue
        used_n.add(ni)
        used_a.add(ai)
        m[ni] = a
    return m


def label_unmatched(notes, times, un):
    """给没听到的音找附近没被匹配的 ±1 / ±12 半音(每个录音音符只用一次,半音优先、近者优先)。
    返回 {id(note): ("差半音"|"差八度", 录音音符)}。"""
    pairs = []
    for n in notes:
        t = times[id(n)]
        for a in un:
            dt = abs(a.onset - t)
            d = abs(a.midi - n.midi)
            if dt <= NEAR and d in (1, 12):
                pairs.append((0 if d == 1 else 1, dt, id(n), a))
    pairs.sort(key=lambda x: (x[0], x[1]))
    out, used = {}, set()
    for kind, _, nid, a in pairs:
        if nid in out or id(a) in used:
            continue
        out[nid] = ("差八度" if kind else "差半音", a)
        used.add(id(a))
    return out


def unexplained(un, notes, times, q2t, exclude):
    """录音里多出来、也不像转写自身多报的音(可能漏音)。
    排除:力度低;0.3s 内有同音高读数(时间偏差);同音高读数正在延续(重新触发);
    0.1s 内有读数在其下方 12/19/24 半音(泛音);exclude 里的(已用作 ±1/±12 建议的)。"""
    ex = {id(a) for a in exclude}
    spans = []
    for n in notes:
        t = times[id(n)]
        spans.append((n.midi, t, max(q2t(n.onset_q + max(n.dur_q, 0.25)), t + 0.1)))
    out = []
    for a in un:
        if id(a) in ex or a.vel < MIN_VEL:
            continue
        if any(m == a.midi and (abs(t0 - a.onset) <= 0.3 or t0 <= a.onset <= t1) for m, t0, t1 in spans):
            continue
        if any(abs(t0 - a.onset) <= 0.1 and a.midi - m in (12, 19, 24) for m, t0, _ in spans):
            continue
        out.append(a)
    return out


def check_audio(notes, mstarts, measures, amt, add, order, order_note=""):
    """按演奏顺序展开反复,全曲对齐后逐音比对。返回 (统计, 小节下标 -> 秒)。"""
    notes, pstarts = expand(notes, mstarts, order)
    events, clusters = score_events(notes), amt_clusters(amt)
    path = align(events, clusters) if events and clusters else []
    if len(path) < 2:
        raise NotRun("对齐不可靠:谱面和录音几乎没有能对上的音")
    q2t = q2t_fn([(events[i][0], clusters[j][0]) for i, j in path])
    times = {id(n): q2t(q) for q, ns in events for n in ns}
    m = match(notes, times, amt)
    heard = f"谱面 {len(notes)} 音听到 {len(m) / len(notes):.1%},录音 {len(amt)} 音被匹配 {len(m) / len(amt):.1%}"
    if len(m) < UNRELIABLE * len(notes):
        raise NotRun(f"对齐不可靠:{heard}" + (f";{order_note}" if order_note else ""))
    by_measure = {}
    for n in notes:
        by_measure.setdefault(n.measure - 1, []).append(id(n) in m)
    for i, hs in by_measure.items():
        if len(hs) >= LOW_MIN and sum(hs) < LOW_HEARD * len(hs):
            add(i, "音频", f"{len(hs)} 个音只听到 {sum(hs)} 个")
    used = {id(a) for a in m.values()}
    un = [a for a in amt if id(a) not in used]
    missed = [n for n in notes if id(n) not in m]
    lab = label_unmatched(missed, times, un)
    stats = Counter(差半音=0, 差八度=0, 可能漏音=0, 没听到=len(missed) - len(lab))
    for n in missed:
        if id(n) in lab:
            kind, a = lab[id(n)]
            stats[kind] += 1
            beat = n.onset_q - n.shift - mstarts[n.measure - 1] + 1
            add(n.measure - 1, "音频", f"第 {fmt_q(beat)} 拍 {pname(n.midi)} {kind}(录音 {pname(a.midi)})", time=a.onset)
    for a in unexplained(un, notes, times, q2t, [a for _, a in lab.values()]):
        near = min(notes, key=lambda n: abs(times[id(n)] - a.onset))
        stats["可能漏音"] += 1
        add(near.measure - 1, "音频", MISSING + pname(a.midi), time=a.onset)
    detail = heard + ";" + "、".join(f"{k} {v}" for k, v in stats.items())
    if order_note:
        detail += ";" + order_note
    return detail, {i: max(q2t(pstarts[i]), 0.0) for i in range(len(measures))}


# ---------------------------------------------------------------- MuseScore 导入

def find_mscore(given):
    given = given or os.environ.get("MSCORE")
    if given:
        path = shutil.which(given)
        if not path:
            raise NotRun(f"指定的 MuseScore 不可执行:{given}")
        return path
    for name in ("mscore", "mscore4", "musescore4", "musescore", "MuseScore4", "mscore4portable"):
        if path := shutil.which(name):
            return path
    cands = []
    if sys.platform == "darwin":
        cands = [base / "Applications/MuseScore 4.app/Contents/MacOS/mscore" for base in (Path("/"), Path.home())]
    elif sys.platform == "win32":
        cands = [Path(os.environ[k]) / "MuseScore 4/bin/MuseScore4.exe"
                 for k in ("ProgramFiles", "ProgramW6432") if k in os.environ]
    for c in cands:
        if c.is_file():
            return str(c)
    raise NotRun("找不到 MuseScore,可用 --mscore 或环境变量 MSCORE 指定")


def check_mscore(score, given, add):
    """导入 MusicXML 存成 mscz,再重新打开 mscz(MuseScore 只在打开 mscz 时检查"小节不完整")。"""
    exe = find_mscore(given)
    with tempfile.TemporaryDirectory() as tmp:
        mscz, mscx = Path(tmp) / "t.mscz", Path(tmp) / "t.mscx"
        for src, dst, what in ((score, mscz, "导入"), (mscz, mscx, "存成 .mscz 后重新打开")):
            try:
                r = subprocess.run([exe, str(src), "-o", str(dst)], capture_output=True, timeout=600)
            except (OSError, subprocess.TimeoutExpired) as e:
                raise NotRun(f"MuseScore 没跑完:{e}") from e
            if r.returncode or not dst.exists():
                add(None, "MuseScore", f"{what}失败(退出码 {r.returncode})")
                return None
        target = score.with_suffix(".mscz")
        if target.exists() and target.stat().st_mtime > score.stat().st_mtime:
            return f"可以导入;已有较新的 {target.name},没有覆盖"
        shutil.copyfile(mscz, target)
        return f"可以导入;已写 {target.name}"


# ---------------------------------------------------------------- 输出

def fmt_t(t):
    if t is None:
        return "—"
    t = max(t, 0)
    return f"{int(t // 60)}:{t % 60:04.1f}"


def main():
    ap = argparse.ArgumentParser(description="核对 MusicXML,输出待复核小节列表")
    ap.add_argument("score", type=Path, help="未压缩的 .musicxml / .xml")
    ap.add_argument("--audio", type=Path, help="录音,音频或视频文件都可以")
    ap.add_argument("-o", "--out", type=Path, required=True, help="review.md 的输出路径,同名 .json 一并写出")
    ap.add_argument("--mscore", help="MuseScore 可执行文件")
    a = ap.parse_args()
    try:
        root = ET.parse(a.score).getroot()
    except (OSError, ET.ParseError) as e:
        sys.exit(f"读不了 {a.score}:{e}")
    if root.tag != "score-partwise" or root.find("part/measure") is None:
        sys.exit(f"{a.score} 不是 score-partwise 格式的 MusicXML,或没有小节")
    if a.out.suffix == ".json":
        ap.error("-o 要给 .md 路径")
    a.out.parent.mkdir(parents=True, exist_ok=True)

    measures = parse_measures(root)
    notes, mstarts = parse_notes(root)
    items, checks = [], {}

    def add(index, check, text, time=None):
        items.append({"index": index, "check": check, "text": text, "time": time})

    def done(name, before, detail=""):
        n = len(items) - before
        checks[name] = {"status": f"{n} 处待复核" if n else "通过", "detail": detail}

    mtime = {}
    try:
        if not a.audio:
            raise NotRun("没给 --audio")
        order, order_note = play_order(root)
        detail, mtime = check_audio(notes, mstarts, measures, transcribe(a.audio, a.out.parent), add,
                                    order, order_note)
        done("音频", 0, detail)
    except NotRun as e:
        checks["音频"] = {"status": "未检查", "detail": str(e)}

    before = len(items)
    check_numbers(measures, add)
    done("小节号", before, f"共 {len(measures)} 个小节,编号 {measures[0].label}–{measures[-1].label}")

    before = len(items)
    irregular = check_durations(measures, add)
    done("拍数", before)

    before = len(items)
    check_accidentals(root, add)
    done("临时记号", before)

    try:
        before = len(items)
        done("MuseScore", before, check_mscore(a.score, a.mscore, add) or "")
        checks["MuseScore"]["status"] = "通过" if len(items) == before else "失败"
    except NotRun as e:
        checks["MuseScore"] = {"status": "未检查", "detail": str(e)}

    # 按小节合并
    groups = {}
    for it in items:
        groups.setdefault(it["index"], []).append(it)
    review = []
    for i in sorted(groups, key=lambda x: (x is not None, x or 0)):
        its = groups[i]
        times = [it["time"] for it in its if it["time"] is not None]
        review.append({"measure": None if i is None else measures[i].label,
                       "time": min(times) if times else mtime.get(i),
                       "reasons": [{k: it[k] for k in ("check", "text", "time")} for it in its]})

    md = [f"# 待复核:{a.score.name}", ""]
    md += [f"- {k}:{v['status']}" + (f"({v['detail']})" if v["detail"] else "") for k, v in
           ((k, checks[k]) for k in ("音频", "小节号", "拍数", "临时记号", "MuseScore"))]
    md += ["", "拍以四分音符计。音频比对有误报,以画面为准;时值写错但总拍数仍对的查不出来。", ""]
    if review:
        md += ["| 小节 | 时间 | 原因 |", "|---|---|---|"]
        for r in review:
            texts = [x["text"] for x in r["reasons"]]
            missing = [x.removeprefix(MISSING) for x in texts if x.startswith(MISSING)]
            texts = [x for x in texts if not x.startswith(MISSING)]
            if missing:
                texts.append(MISSING + "、".join(dict.fromkeys(missing)))
            md.append(f"| {r['measure'] or '整曲'} | {fmt_t(r['time'])} | {';'.join(texts)} |")
    else:
        md.append("没有需要复核的小节(只针对上面跑过的检查)。")
    if irregular:
        md += ["", "不规则小节(不算错,请对照画面):", ""] + [f"- {x}" for x in irregular]
    a.out.write_text("\n".join(md) + "\n", "utf-8")
    a.out.with_suffix(".json").write_text(json.dumps(
        {"score": a.score.name, "checks": checks, "review": review, "irregular": irregular},
        ensure_ascii=False, indent=1), "utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()
