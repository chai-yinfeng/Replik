"""Compare two printed piano scores. Run with uv run python scripts/evaluate.py --help."""
import argparse
import hashlib
import json
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path


@dataclass(frozen=True)
class Event:
    beat: Fraction
    midi: int | None
    duration: Fraction
    spelling: str
    staff: str
    voice: str
    ties: tuple
    grace: int
    notation: tuple

    def key(self):
        return self.beat, self.midi, self.grace

    def __str__(self):
        pitch = self.spelling or "休止"
        tie = " 延音 " + "/".join(self.ties) if self.ties else ""
        return f"拍 {self.beat + 1} {pitch} 时值 {self.duration} 谱表 {self.staff} 声部 {self.voice}{tie}"


@dataclass
class Bar:
    label: str
    events: list
    marks: list


def signature(el):
    """Ignore layout coordinates and generated IDs while keeping notation semantics."""
    attrs = tuple(sorted((k, v) for k, v in el.items() if k in {
        "type", "direction", "times", "number", "line", "size", "location", "sign",
        "placement", "symbol", "slash", "print-object", "tempo", "dynamics", "damper-pedal",
    }))
    return el.tag, (el.text or "").strip(), attrs, tuple(signature(c) for c in el if c.tag != "offset")


def pitch(note):
    p = note.find("pitch")
    if p is None:
        if note.find("rest") is None:
            raise ValueError("只支持有音高的钢琴音符与休止符")
        return None, ""
    step = p.findtext("step")
    octave = int(p.findtext("octave"))
    alter = Fraction(p.findtext("alter", "0"))
    if alter.denominator != 1:
        raise ValueError("暂不支持微分音")
    n = int(alter)
    name = step + "#" * n + "b" * -n + str(octave)
    return 12 * (octave + 1) + (0, 2, 4, 5, 7, 9, 11)["CDEFGAB".index(step)] + n, name


def read_score(path):
    root = ET.parse(path).getroot()
    if root.tag != "score-partwise" or len(root.findall("part")) != 1:
        raise ValueError(f"{path}: 需要单个钢琴 part 的未压缩 score-partwise MusicXML")
    bars = []
    div = None
    for measure in root.findall("part/measure"):
        label = measure.get("number")
        if not label:
            raise ValueError("缺少小节号")
        bar = Bar(label, [], [])
        if measure.get("implicit") == "yes":
            bar.marks.append(("implicit",))
        pos = Fraction(0)
        last = None
        graces = Counter()
        for el in measure:
            if el.tag == "attributes":
                if el.find("divisions") is not None:
                    div = Fraction(el.findtext("divisions"))
                    if div <= 0:
                        raise ValueError("divisions 必须为正")
                for item in el:
                    if item.tag in {"time", "key", "clef", "transpose"}:
                        bar.marks.append((item.tag, pos, signature(item)))
            elif el.tag in {"direction", "harmony", "barline"}:
                offset = Fraction(el.findtext("offset", "0")) / (div or 1)
                bar.marks.append((el.tag, pos + offset, signature(el)))
            elif el.tag in {"backup", "forward", "note"}:
                if div is None:
                    raise ValueError(f"小节 {label} 缺少 divisions")
                grace = el.find("grace") is not None
                dur = Fraction(0) if grace else Fraction(el.findtext("duration", "0")) / div
                if not grace and dur <= 0:
                    raise ValueError(f"小节 {label} 非法时值")
                if el.tag != "note":
                    pos += dur if el.tag == "forward" else -dur
                    if pos < 0:
                        raise ValueError(f"小节 {label} backup 越界")
                    last = None
                    continue
                voice = el.findtext("voice", "1").strip()
                staff = el.findtext("staff", "1").strip()
                if el.find("chord") is None:
                    if grace:
                        graces[pos, voice] += 1
                    last = (pos, graces[pos, voice] if grace else 0)
                    pos += dur
                elif last is None:
                    raise ValueError(f"小节 {label} 孤立的 chord")
                midi, spelling = pitch(el)
                ties = tuple(sorted(t.get("type", "") for t in el.findall("tie")))
                style = tuple(signature(c) for c in el if c.tag in {
                    "type", "dot", "accidental", "time-modification", "notations",
                    "beam", "stem", "grace", "cue", "rest",
                })
                bar.events.append(Event(last[0], midi, dur, spelling, staff, voice, ties,
                                        last[1], (el.get("print-object", "yes"), style)))
        bars.append(bar)
    if not any(e.midi is not None for b in bars for e in b.events):
        raise ValueError(f"{path}: 没有可评测的音符")
    return bars


def voice_groups(events, *, detailed=False):
    """Compare partitions, independent of voice names. Keep cross-staff voices intact."""
    groups = defaultdict(Counter)
    for e in events:
        groups[e.voice][replace(e, voice="") if detailed else e.key()] += 1
    return Counter(frozenset(g.items()) for g in groups.values())


def counter(events, field):
    return Counter((e.key(), getattr(e, field)) for e in events)


def metrics(hit, ref, pred):
    return dict(matched=hit, reference=ref, predicted=pred, precision=hit/pred if pred else 0,
                recall=hit/ref if ref else 0, f1=2*hit/(ref+pred) if ref+pred else 0)


def indexed(bars):
    seen = Counter()
    out = {}
    for b in bars:
        seen[b.label] += 1
        out[b.label, seen[b.label]] = b
    return out


def compare(reference, candidate):
    ref, pred = indexed(reference), indexed(candidate)
    common = ref.keys() & pred.keys()
    ref_order = [k for k in ref if k in common]
    pred_order = [k for k in pred if k in common]
    moved = {a for a, b in zip(ref_order, pred_order) if a != b}
    total_ref = total_pred = hits = with_duration = exact = 0
    core_matches = 0
    counts = Counter()
    differences = []
    for k in [*ref, *(k for k in pred if k not in ref)]:
        a = ref.get(k, Bar(k[0], [], []))
        b = pred.get(k, Bar(k[0], [], []))
        x = [e for e in a.events if e.midi is not None]
        y = [e for e in b.events if e.midi is not None]
        left, right = Counter(e.key() for e in x), Counter(e.key() for e in y)
        total_ref += len(x)
        total_pred += len(y)
        hits += (left & right).total()
        with_duration += (counter(x, "duration") & counter(y, "duration")).total()
        issues = []
        if k not in common:
            issues.append("缺小节" if k in ref else "多小节")
        if k in moved:
            issues.append("小节顺序")
        if left != right:
            issues.append("音高或起拍")
        # Only attribute secondary differences to notes present on both sides.
        shared = {key for key in left if left[key] == right[key]}
        xx = [e for e in x if e.key() in shared]
        yy = [e for e in y if e.key() in shared]
        for field, label in [("duration", "时值"), ("staff", "谱表"), ("spelling", "拼写"),
                             ("ties", "延音线"), ("notation", "记号")]:
            if counter(xx, field) != counter(yy, field):
                issues.append(label)
        if voice_groups(xx) != voice_groups(yy):
            issues.append("声部")
        for mark in sorted({v[0] for v in a.marks + b.marks}):
            if Counter(m for m in a.marks if m[0] == mark) != Counter(m for m in b.marks if m[0] == mark):
                issues.append(mark)

        def details(events):
            return Counter((e.key(), e.duration, e.spelling, e.staff, e.ties, e.notation) for e in events)
        if details(e for e in a.events if e.midi is None) != details(e for e in b.events if e.midi is None):
            issues.append("休止")
        def basic(events):
            return voice_groups([replace(e, notation=()) for e in events], detailed=True)
        if k in common and k not in moved and basic(a.events) == basic(b.events):
            core_matches += 1
        if not issues and voice_groups(a.events, detailed=True) != voice_groups(b.events, detailed=True):
            issues.append("声部内事件组合")
        if not issues:
            exact += 1
            continue
        counts.update(issues)
        def describe(bar, other):
            marks = list((Counter(bar.marks) - Counter(other.marks)).elements())
            items = [str(e) for e in bar.events]
            if "记号" in issues or "休止" in issues:
                for event, count in (counter(bar.events, "notation") - counter(other.events, "notation")).items():
                    items.append(f"记号 {event} ×{count}")
            return items + [str(m) for m in marks]
        differences.append(dict(measure=k[0], occurrence=k[1], issues=issues,
                                reference=describe(a, b),
                                candidate=describe(b, a)))
    return dict(reference_bars=len(ref), candidate_bars=len(pred), matching_bars=exact, core_bars=core_matches,
                pitch_onset=metrics(hits, total_ref, total_pred),
                pitch_onset_duration=metrics(with_duration, total_ref, total_pred),
                zero_differences=not differences, issues_by_bar=dict(counts), differences=differences)


def evaluate(reference, candidate, candidate_offset=0):
    bars = read_score(candidate)
    if candidate_offset:
        bars = [replace(b, label=str(int(b.label) + candidate_offset)) for b in bars]
    result = compare(read_score(reference), bars)
    result["candidate_offset"] = candidate_offset
    for name, path in (("reference", reference), ("candidate", candidate)):
        result[name] = dict(file=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    return result


def report(r):
    lines = ["# 钢琴谱对照", "", "按印刷小节号、四分音符拍位和书面符头统计。差异需复核，不能据此认定演奏无需修改。", "",
             f"- 候选小节号偏移 {r['candidate_offset']:+d}，音符、休止与分组一致 {r['core_bars']} 小节",
             f"- 参考 {r['reference_bars']} 小节，候选 {r['candidate_bars']} 小节，受检项目一致 {r['matching_bars']} 小节",
             f"- 音高与起拍 F1 {r['pitch_onset']['f1']:.2%}，含时值 F1 {r['pitch_onset_duration']['f1']:.2%}",
             f"- 待复核 {len(r['differences'])} 小节"]
    for d in r["differences"]:
        lines.extend(["", f"## 第 {d['measure']} 小节（第 {d['occurrence']} 次）", "",
                      "、".join(d["issues"]), "", "参考  " + "；".join(d["reference"]),
                      "", "候选  " + "；".join(d["candidate"])])
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("reference", type=Path)
    ap.add_argument("candidate", type=Path)
    ap.add_argument("-o", "--out", type=Path, required=True, help="输出 .md 和同名 .json")
    ap.add_argument("--candidate-offset", type=int, default=0, help="对候选谱整份加上指定小节号偏移，用于已核准的弱起编号差异")
    ap.add_argument("--strict", action="store_true", help="发现差异时退出码为 1")
    args = ap.parse_args()
    if args.out.suffix != ".md":
        ap.error("输出请使用 .md")
    try:
        r = evaluate(args.reference, args.candidate, args.candidate_offset)
    except (OSError, ValueError, ET.ParseError, ZeroDivisionError) as err:
        ap.error(str(err))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(report(r), encoding="utf-8")
    args.out.with_suffix(".json").write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
    print(report(r).split("\n## ")[0])
    if args.strict and not r["zero_differences"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
