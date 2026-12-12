# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""P0 OMR 评测:把引擎输出与 ground truth 在"音乐内容"层面比较。

用法:
    uv run --script experiments/p0/omr/evaluate.py --sample <s>...                 # 所有引擎 × 条件
    uv run --script experiments/p0/omr/evaluate.py --sample <s>... --selfcheck     # ground truth 与自身比较,应为 100%
    uv run --script experiments/p0/omr/evaluate.py --sample <s> --c-report         # 无 GT 的样本:输出行数、小节时值、耗时
GT 疑似抄错小节(--exclude-suspects)读本地 data/gt/suspects.json,按样本 id 为键。

口径:
- 两边都展开为音符事件 (小节, 小节内起拍[四分音符], MIDI 音高, 时值[四分音符])。
  MusicXML 的 <pitch>(step/alter/octave)本身已是调号 + 小节内临时记号 + 八度线作用后的实际音高
  (MusicXML 规范:octave-shift 下 <pitch> 记实际音高),所以不再比较临时记号拼写和调号写法;
  比较的是 MIDI 音高。谱号变化同理已体现在 <pitch> 里。
- 延音线(<tie>)合并为一个事件,只在同一评测单元(一屏/一页)内合并;装饰音不计入;休止符不计入。
- 不区分左右手、声部、符杠、连线。
- 单元与小节对齐:每个引擎输出文件(一屏或一页)对应 GT 的一段连续小节(由
  data/lines/<S>/measures.json 或 GT 的分页给出)。小节数相等时一一对应;不等时用
  Needleman-Wunsch(小节相似度 = 音高多重集 Dice 系数,空位代价 0)做行内对齐并计数。
- 匹配:同一对齐小节内,同 MIDI 音高、起拍差 <= TOL 的音符贪心配对(口径一);
  口径二再要求时值差 <= TOL。
- 出错小节:GT 小节内任一 GT 音符未匹配,或对齐到它的引擎小节里有未匹配音符。
"""

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "data"
OMR = DATA / "omr"
TOL = Fraction(1, 24)  # 四分音符单位;三十二分 = 1/8,三连音十六分 = 1/6
STEP = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]


def pname(m):
    return f"{NAMES[m % 12]}{m // 12 - 1}"


# ---------------------------------------------------------------- MusicXML 解析

def parse_score(path):
    """返回小节列表(多 part 按小节序号合并)。每小节:
    {"notes": [...], "nominal": Fraction 或 None, "fill": {voice: Fraction}, "number": str}
    note: {"onset","midi","dur","grace","staff","voice","tie_start","tie_stop"}"""
    root = ET.parse(path).getroot()
    parts = root.findall("part")
    merged = []
    for part in parts:
        divisions = 1
        nominal = None
        for mi, meas in enumerate(part.findall("measure")):
            if mi >= len(merged):
                merged.append({"notes": [], "nominal": None, "fill": {}, "number": meas.get("number")})
            M = merged[mi]
            pos = Fraction(0)
            last_onset = Fraction(0)
            for el in meas:
                if el.tag == "attributes":
                    d = el.find("divisions")
                    if d is not None:
                        divisions = int(float(d.text))
                    t = el.find("time")
                    if t is not None and t.find("beats") is not None:
                        try:
                            beats = sum(int(b) for b in t.find("beats").text.split("+"))
                            nominal = Fraction(beats * 4, int(t.find("beat-type").text))
                        except ValueError:
                            pass
                elif el.tag == "backup":
                    pos -= Fraction(int(float(el.find("duration").text)), divisions)
                elif el.tag == "forward":
                    pos += Fraction(int(float(el.find("duration").text)), divisions)
                elif el.tag == "note":
                    if el.find("cue") is not None:
                        continue
                    grace = el.find("grace") is not None
                    chord = el.find("chord") is not None
                    dur_el = el.find("duration")
                    dur = Fraction(int(float(dur_el.text)), divisions) if dur_el is not None else Fraction(0)
                    if grace:
                        dur = Fraction(0)
                    onset = last_onset if chord else pos
                    voice = (el.findtext("voice") or "1").strip()
                    staff = (el.findtext("staff") or "1").strip()
                    if not chord and not grace:
                        pos += dur
                        hidden_rest = el.find("rest") is not None and el.get("print-object") == "no"
                        if not hidden_rest:
                            M["fill"][(part.get("id"), voice)] = M["fill"].get((part.get("id"), voice), 0) + dur
                    last_onset = onset
                    p = el.find("pitch")
                    if p is None:
                        continue
                    midi = 12 * (int(p.findtext("octave")) + 1) + STEP[p.findtext("step").strip()] \
                        + round(float(p.findtext("alter") or 0))
                    ties = {t.get("type") for t in el.findall("tie")}
                    ties |= {t.get("type") for t in el.findall("notations/tied")}
                    diat = 7 * int(p.findtext("octave")) + "CDEFGAB".index(p.findtext("step").strip())
                    M["notes"].append({"onset": onset, "midi": midi, "diat": diat, "dur": dur, "grace": grace,
                                       "staff": staff, "voice": voice,
                                       "tie_start": "start" in ties, "tie_stop": "stop" in ties})
            if M["nominal"] is None:
                M["nominal"] = nominal
    return merged


def to_events(measures):
    """延音线合并 + 去装饰音。返回每小节的事件列表 [(onset, midi, dur, diat)],以及装饰音计数。
    diat(音名的音级序号)只用于错误归类,不参与匹配。
    只在传入的小节范围内合并(一屏/一页为一个评测单元)。"""
    out = [[] for _ in measures]
    open_ties = {}  # midi -> [measure_idx, event_idx]
    graces = 0
    for mi, M in enumerate(measures):
        for n in sorted(M["notes"], key=lambda n: n["onset"]):
            if n["grace"]:
                graces += 1
                continue
            if n["tie_stop"] and n["midi"] in open_ties:
                ti, ei = open_ties[n["midi"]]
                on, mid, d, di = out[ti][ei]
                out[ti][ei] = (on, mid, d + n["dur"], di)
                if not n["tie_start"]:
                    del open_ties[n["midi"]]
                continue
            out[mi].append((n["onset"], n["midi"], n["dur"], n["diat"]))
            if n["tie_start"]:
                open_ties[n["midi"]] = [mi, len(out[mi]) - 1]
    return out, graces


# ---------------------------------------------------------------- 匹配与对齐

def match(gt, est, use_dur):
    """贪心配对,返回 (匹配数, 未匹配 GT 下标, 未匹配引擎下标)。"""
    used = set()
    missed = []
    for gi, (go, gm, gd, _) in enumerate(gt):
        best = None
        for ei, (eo, em, ed, _) in enumerate(est):
            if ei in used or em != gm or abs(eo - go) > TOL:
                continue
            if use_dur and abs(ed - gd) > TOL:
                continue
            d = abs(eo - go)
            if best is None or d < best[0]:
                best = (d, ei)
        if best is None:
            missed.append(gi)
        else:
            used.add(best[1])
    extra = [ei for ei in range(len(est)) if ei not in used]
    return len(gt) - len(missed), missed, extra


ERR_TYPES = ["accidental", "octave", "pitch_step", "onset", "missing", "extra", "duration"]


def classify(g, e, miss1, extra1, miss2):
    """把口径一下未匹配的音符粗分类(同一小节内配对):
    accidental  同起拍、同音名音级、不同 MIDI(临时记号/调号读错)
    octave      同起拍、MIDI 差 12 的倍数(多为八度线)
    pitch_step  同起拍、其他音高差(符头上下线位置/谱号读错)
    onset       同 MIDI、起拍不同(节奏、连音、前面时值读错导致的位移)
    missing / extra  剩下的漏音 / 多音
    duration    口径一匹配上但时值不对(口径二才算错)"""
    c = dict.fromkeys(ERR_TYPES, 0)
    free = set(extra1)
    rest = []
    for gi in miss1:
        go, gm, gd, gdi = g[gi]
        hit = None
        for kind, ok in (("accidental", lambda x: x[3] == gdi),
                         ("octave", lambda x: (x[1] - gm) % 12 == 0),
                         ("pitch_step", lambda x: True)):
            cands = [ei for ei in free if abs(e[ei][0] - go) <= TOL and ok(e[ei])]
            if cands:
                hit = (kind, min(cands, key=lambda ei: abs(e[ei][1] - gm)))
                break
        if hit:
            c[hit[0]] += 1
            free.discard(hit[1])
        else:
            rest.append(gi)
    for gi in rest:
        cands = [ei for ei in free if e[ei][1] == g[gi][1]]
        if cands:
            c["onset"] += 1
            free.discard(min(cands, key=lambda ei: abs(e[ei][0] - g[gi][0])))
        else:
            c["missing"] += 1
    c["extra"] = len(free)
    c["duration"] = len([i for i in miss2 if i not in miss1])
    return c


def dice(a, b):
    if not a and not b:
        return 1.0
    ca, cb = {}, {}
    for x in a:
        ca[x[1]] = ca.get(x[1], 0) + 1
    for x in b:
        cb[x[1]] = cb.get(x[1], 0) + 1
    common = sum(min(v, cb.get(k, 0)) for k, v in ca.items())
    return 2 * common / (len(a) + len(b))


def align(gt_ms, est_ms):
    """返回 [(gi 或 None, ei 或 None)]。等长直接一一对应。"""
    n, k = len(gt_ms), len(est_ms)
    if n == k:
        return [(i, i) for i in range(n)]
    S = [[0.0] * (k + 1) for _ in range(n + 1)]
    B = [[None] * (k + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        B[i][0] = "u"
    for j in range(1, k + 1):
        B[0][j] = "l"
    for i in range(1, n + 1):
        for j in range(1, k + 1):
            cands = [(S[i - 1][j - 1] + dice(gt_ms[i - 1], est_ms[j - 1]) + 1e-6, "d"),
                     (S[i - 1][j], "u"), (S[i][j - 1], "l")]
            S[i][j], B[i][j] = max(cands)
    i, j, path = n, k, []
    while i > 0 or j > 0:
        b = B[i][j]
        if b == "d":
            path.append((i - 1, j - 1)); i -= 1; j -= 1
        elif b == "u":
            path.append((i - 1, None)); i -= 1
        else:
            path.append((None, j - 1)); j -= 1
    return path[::-1]


# ---------------------------------------------------------------- 评测单元

def gt_page_windows(sample):
    """GT 每页的小节范围(1-based, 含端点),按 <print new-page>。"""
    root = ET.parse(DATA / "gt" / f"{sample}.musicxml").getroot()
    ms = root.find("part").findall("measure")
    starts = [1] + [i + 1 for i, m in enumerate(ms) if m.find("print[@new-page='yes']") is not None]
    starts = sorted(set(starts))
    ends = [s - 1 for s in starts[1:]] + [len(ms)]
    return {f"{sample}-{p + 1}": (s, e) for p, (s, e) in enumerate(zip(starts, ends))}


def screen_windows(sample):
    mj = json.loads((DATA / "lines" / sample / "measures.json").read_text())
    names = sorted(mj["systems"])
    firsts = [mj["systems"][nm][0] for nm in names]
    ends = [f - 1 for f in firsts[1:]] + [mj["total_measures"]]
    return {nm: (f, e) for nm, f, e in zip(names, firsts, ends)}


def windows(cond, sample):
    return gt_page_windows(sample) if cond == "gt_render" else screen_windows(sample)


def eval_unit(gt_measures, lo, hi, est_path, detail, exclude=frozenset()):
    """返回一个单元的计数字典。exclude:不计分的 GT 小节号(GT 疑似抄错),
    这些小节及对齐到它们的引擎小节的音符都不进入计数。"""
    gt_ev, _ = to_events(gt_measures[lo - 1:hi])
    n = hi - lo + 1
    r = {"gt_notes": sum(map(len, gt_ev)), "est_notes": 0, "tp1": 0, "tp2": 0,
         "measures": n, "bad1": n, "bad2": n, "failed": 0, "est_measures": 0, "misaligned": 0,
         "gt_unmatched_measures": 0, "est_extra_measures": 0, "err": dict.fromkeys(ERR_TYPES, 0)}
    est_ms = None
    if isinstance(est_path, list):  # 自检:直接传入小节列表
        est_ms = est_path
    elif est_path is not None and Path(est_path).exists():
        try:
            est_ms = parse_score(est_path)
        except Exception as e:  # noqa: BLE001
            detail.append({"error": f"parse failed: {e}"})
    if est_ms is None or sum(len(m["notes"]) for m in est_ms) == 0:
        r["failed"] = 1
        for i, g in enumerate(gt_ev):
            if lo + i in exclude:
                r["gt_notes"] -= len(g); r["measures"] -= 1; r["bad1"] -= 1; r["bad2"] -= 1
        return r
    est_ev, _ = to_events(est_ms)
    r["est_notes"] = sum(map(len, est_ev))
    r["est_measures"] = len(est_ev)
    r["misaligned"] = int(len(est_ev) != n)
    bad1 = bad2 = 0
    for gi, ei in align(gt_ev, est_ev):
        g = gt_ev[gi] if gi is not None else []
        e = est_ev[ei] if ei is not None else []
        if gi is not None and lo + gi in exclude:
            r["gt_notes"] -= len(g)
            r["est_notes"] -= len(e)
            r["measures"] -= 1
            r["excluded"] = r.get("excluded", 0) + 1
            continue
        t1, miss1, extra1 = match(g, e, False)
        t2, miss2, extra2 = match(g, e, True)
        r["tp1"] += t1
        r["tp2"] += t2
        for k, v in classify(g, e, miss1, extra1, miss2).items():
            r["err"][k] += v
        if gi is None:
            r["est_extra_measures"] += 1
            continue
        if ei is None:
            r["gt_unmatched_measures"] += 1
        b1 = bool(miss1 or extra1)
        b2 = bool(miss2 or extra2)
        bad1 += b1
        bad2 += b2
        if b2:
            detail.append({
                "measure": lo + gi, "est_measure": None if ei is None else ei + 1,
                "missed": [f"{pname(g[i][1])}@{float(g[i][0]):g}/{float(g[i][2]):g}" for i in miss1],
                "extra": [f"{pname(e[i][1])}@{float(e[i][0]):g}/{float(e[i][2]):g}" for i in extra1],
                "dur_only": [f"{pname(g[i][1])}@{float(g[i][0]):g} gt={float(g[i][2]):g}"
                             for i in miss2 if i not in miss1],
            })
    r["bad1"], r["bad2"] = bad1, bad2
    return r


def load_suspects(sample):
    p = DATA / "gt" / "suspects.json"
    if not p.exists():
        return frozenset()
    return frozenset(x["measure"] for x in json.loads(p.read_text()).get(sample, []))


def fmt_err_table(rows):
    lines = ["| 引擎 | 条件 | 样本 | GT 音符 | " + " | ".join(ERR_TYPES) + " |",
             "|" + "---|" * (4 + len(ERR_TYPES))]
    for s in rows:
        lines.append(f"| {s['engine']} | {s['cond']} | {s['sample']} | {s['gt_notes']} | "
                     + " | ".join(str(s["err"][k]) for k in ERR_TYPES) + " |")
    return "\n".join(lines)


def prf(tp, ngt, nest):
    p = tp / nest if nest else 0.0
    rc = tp / ngt if ngt else 0.0
    f = 2 * p * rc / (p + rc) if p + rc else 0.0
    return p, rc, f


def summarize(units):
    keys = ["gt_notes", "est_notes", "tp1", "tp2", "measures", "bad1", "bad2", "failed",
            "misaligned", "gt_unmatched_measures", "est_extra_measures"]
    s = {k: sum(u[k] for u in units) for k in keys}
    s["units"] = len(units)
    s["err"] = {k: sum(u["err"][k] for u in units) for k in ERR_TYPES}
    s["p1"], s["r1"], s["f1"] = prf(s["tp1"], s["gt_notes"], s["est_notes"])
    s["p2"], s["r2"], s["f2"] = prf(s["tp2"], s["gt_notes"], s["est_notes"])
    return s


def timing_stats(engine, cond, sample):
    tp = OMR / engine / cond / sample / "timing.json"
    if not tp.exists():
        return None
    t = json.loads(tp.read_text())
    secs = sorted(v["seconds"] for v in t.values())
    return {"n": len(secs), "mean": sum(secs) / len(secs), "median": secs[len(secs) // 2], "max": secs[-1]}


def run_eval(engines, conds, samples, selfcheck=False, exclude_suspects=False):
    rows, details = [], {}
    for engine in engines:
        for cond in conds:
            for sample in samples:
                gt_measures = parse_score(DATA / "gt" / f"{sample}.musicxml")
                excl = load_suspects(sample) if exclude_suspects else frozenset()
                units = []
                det = {}
                for name, (lo, hi) in windows(cond, sample).items():
                    d = []
                    if selfcheck == "identity":
                        est = gt_measures[lo - 1:hi]
                    elif selfcheck == "drop":  # 删掉单元中间一个小节,检验行内对齐
                        est = gt_measures[lo - 1:hi]
                        est = est[:len(est) // 2] + est[len(est) // 2 + 1:] if len(est) > 1 else est
                    else:
                        est = OMR / engine / cond / sample / f"{name}.musicxml"
                    r = eval_unit(gt_measures, lo, hi, est, d, excl)
                    r["name"] = name
                    units.append(r)
                    det[name] = {"window": [lo, hi], "counts": {k: v for k, v in r.items() if k != "name"},
                                 "bad_measures": d}
                s = summarize(units)
                s.update({"engine": f"self-{selfcheck}" if selfcheck else engine, "cond": cond, "sample": sample,
                          "timing": None if selfcheck else timing_stats(engine, cond, sample)})
                rows.append(s)
                details[f"{s['engine']}/{cond}/{sample}"] = det
    return rows, details


def fmt_table(rows):
    hdr = ("| 引擎 | 条件 | 样本 | 单元 | 失败单元 | 小节数不符单元 | GT 音符 | 输出音符 | "
           "P1 | R1 | F1(口径一) | P2 | R2 | F1(口径二) | 出错小节(口径一) | 出错小节(口径二) | 秒/单元 均值(中位) |")
    lines = [hdr, "|" + "---|" * (hdr.count("|") - 1)]
    for s in rows:
        t = s.get("timing")
        ts = f"{t['mean']:.1f} ({t['median']:.1f})" if t else "-"
        lines.append(
            f"| {s['engine']} | {s['cond']} | {s['sample']} | {s['units']} | {s['failed']} | {s['misaligned']} | "
            f"{s['gt_notes']} | {s['est_notes']} | {s['p1']:.3f} | {s['r1']:.3f} | {s['f1']:.3f} | "
            f"{s['p2']:.3f} | {s['r2']:.3f} | {s['f2']:.3f} | "
            f"{s['bad1']}/{s['measures']} ({s['bad1'] / s['measures']:.0%}) | "
            f"{s['bad2']}/{s['measures']} ({s['bad2'] / s['measures']:.0%}) | {ts} |")
    return "\n".join(lines)


# ---------------------------------------------------------------- 无 GT 的样本

def c_report(engines, conds, sample):
    rows = []
    for engine in engines:
        for cond in conds:
            d = OMR / engine / cond / sample
            if not d.exists():
                continue
            pngs = sorted(d.glob("[0-9][0-9][0-9].png"))
            ok = failed = 0
            nm = under = over = no_meter = 0
            notes = graces = 0
            per_line = {}
            for png in pngs:
                xml = png.with_suffix(".musicxml")
                try:
                    ms = parse_score(xml) if xml.exists() else None
                except Exception:  # noqa: BLE001
                    ms = None
                if not ms or sum(len(m["notes"]) for m in ms) == 0:
                    failed += 1
                    per_line[png.stem] = None
                    continue
                ok += 1
                nominal = None
                lu = lo_ = 0
                for m in ms:
                    nominal = m["nominal"] or nominal
                    notes += sum(1 for n in m["notes"] if not n["grace"])
                    graces += sum(1 for n in m["notes"] if n["grace"])
                    nm += 1
                    if nominal is None:
                        no_meter += 1
                        continue
                    fills = list(m["fill"].values()) or [Fraction(0)]
                    if any(f > nominal + TOL for f in fills):
                        over += 1; lo_ += 1
                    elif max(fills) < nominal - TOL:
                        under += 1; lu += 1
                per_line[png.stem] = {"measures": len(ms), "under": lu, "over": lo_}
            rows.append({"engine": engine, "cond": cond, "lines": len(pngs), "ok": ok, "failed": failed,
                         "measures": nm, "under": under, "over": over, "no_meter": no_meter, "notes": notes, "graces": graces,
                         "timing": timing_stats(engine, cond, sample), "per_line": per_line})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", nargs="+", default=["homr", "copisteria"])
    ap.add_argument("--cond", nargs="+", default=["gt_render", "video", "video_2x"])
    ap.add_argument("--sample", nargs="+", required=True, help="样本 id(data/samples.toml 的表名)")
    ap.add_argument("--selfcheck", action="store_true")
    ap.add_argument("--c-report", action="store_true")
    ap.add_argument("--exclude-suspects", action="store_true",
                    help="不计 data/gt/suspects.json 里的 GT 疑似抄错小节(次要口径)")
    ap.add_argument("--out", default=str(OMR / "eval"))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    if a.c_report:
        if len(a.sample) != 1:
            ap.error("--c-report 只接受一个 --sample")
        rows = c_report(a.engine, [c for c in a.cond if c != "gt_render"], a.sample[0])
        (out / "c_report.json").write_text(json.dumps(rows, indent=1, default=str))
        print("| 引擎 | 条件 | 行数 | 有输出 | 失败 | 小节数 | 音符 | 装饰音 | 不满 | 溢出 | 无拍号 | 秒/行 均值(中位) |")
        print("|---|---|---|---|---|---|---|---|---|---|---|---|")
        for r in rows:
            t = r["timing"]
            ts = f"{t['mean']:.1f} ({t['median']:.1f})" if t else "-"
            m = max(r["measures"], 1)
            print(f"| {r['engine']} | {r['cond']} | {r['lines']} | {r['ok']} | {r['failed']} | {r['measures']} | {r['notes']} | {r['graces']} | "
                  f"{r['under']} ({r['under'] / m:.0%}) | {r['over']} ({r['over'] / m:.0%}) | {r['no_meter']} | {ts} |")
        return

    if a.selfcheck:
        conds = ["gt_render", "video"]
        rows, _ = run_eval(["self"], conds, a.sample, selfcheck="identity")
        drop, det = run_eval(["self"], conds, a.sample, selfcheck="drop")
        print(fmt_table(rows + drop))
        ok = all(abs(s["f1"] - 1) < 1e-9 and abs(s["f2"] - 1) < 1e-9 and s["bad2"] == 0 for s in rows)
        # drop:每个单元(多于 1 小节的)删掉中间一个小节,应只有被删小节对不上,其余小节仍正确对齐
        print("SELF-CHECK identity", "PASS" if ok else "FAIL")
        print("SELF-CHECK drop-one-measure:",
              [(s["cond"], s["sample"], s["gt_unmatched_measures"], s["bad1"], s["units"]) for s in drop])
        sys.exit(0 if ok else 1)

    rows, details = run_eval(a.engine, a.cond, a.sample, exclude_suspects=a.exclude_suspects)
    if a.exclude_suspects:
        out = out / "excl_suspects"
        out.mkdir(exist_ok=True)
    (out / "results.json").write_text(json.dumps(rows, indent=1, default=str))
    (out / "details.json").write_text(json.dumps(details, indent=1, ensure_ascii=False, default=str))
    print(fmt_table(rows))
    print()
    print(fmt_err_table(rows))


if __name__ == "__main__":
    main()
