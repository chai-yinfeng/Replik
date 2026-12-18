"""Replay frozen piano transcriptions against opening labels and PDF diagnostics."""
import argparse
import hashlib
import json
from collections import defaultdict
from itertools import groupby
from pathlib import Path
from xml.etree import ElementTree as ET

import mido

if __package__:
    from .evaluate import read_score, evaluate, compare
else:
    from evaluate import read_score, evaluate, compare


def chord_groups(events, tolerance=0.040):
    groups = []
    for t, pitch in events:
        if not groups or t - start > tolerance:
            groups.append([])
            start = t
        groups[-1].append(pitch)
    return [sorted(g) for g in groups]


def attacks(path):
    t = 0
    for msg in mido.MidiFile(path):
        t += msg.time
        if msg.type == "note_on" and msg.velocity and 21 <= msg.note <= 108:
            yield t, msg.note


def score_groups(bars):
    for bar in bars:
        notes = sorted((e.beat, e.grace == 0, e.grace, e.midi) for e in bar.events
                       if e.midi is not None and "stop" not in e.ties)
        for _, group in groupby(notes, key=lambda x: x[:3]):
            yield [x[-1] for x in group]


def similarity(a, b, matched=None):
    """Bit-parallel LCS on pitch classes. No octave, duration or beat information."""
    def sequence(groups):
        return [x for g in groups for x in sorted(p % 12 for p in g)]
    x, y = sequence(a), sequence(b)
    masks = defaultdict(int)
    for i, item in enumerate(y):
        masks[item] |= 1 << i
    row = 0
    history = []
    for item in x:
        union = row | masks[item]
        row = union & ~(union - ((row << 1) | 1))
        if matched is not None:
            history.append(row)
    if matched is not None:
        # Recover one optimal subsequence. Repeated passages may have multiple solutions.
        j = len(y)
        for i in reversed(range(len(x))):
            if not j:
                break
            mask = (1 << j) - 1
            prev = history[i - 1] if i else 0
            if (prev & mask).bit_count() == (history[i] & mask).bit_count():
                continue
            j = (history[i] & mask).bit_length() - 1
            matched.add(i)
    return 2 * row.bit_count() / (len(x) + len(y)) if x or y else 0


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def run(folder, case):
    pdf = load(folder / "pdf.json")
    reference = [g for b in pdf["bars"] for g in b["groups"]]
    start, end = case["window_s"]
    events = list(attacks(folder / "events.mid"))
    opening = chord_groups((t, p) for t, p in events if start <= t < end)
    expected = [sorted(g) for g in case["reference_groups"]]
    score = folder / "import.musicxml"
    bars = read_score(score)
    printed = list(score_groups(bars))
    if not (reference and events and printed and expected):
        raise ValueError(f"{folder}: 空输入")
    attrs = ET.parse(score).find("part/measure/attributes")
    meter = attrs.findtext("time/beats", "?") + "/" + attrs.findtext("time/beat-type", "?")
    key = attrs.findtext("key/fifths", "?")
    flags = []
    if meter != case["meter"]:
        flags.append("拍号")
    if key != str(case["fifths"]):
        flags.append("调号")
    if printed[:len(expected)] != expected:
        flags.append("开头起音组")
    excerpt = None
    if "opening_bars" in case:
        source = folder / "excerpt/reference.musicxml"
        ref = read_score(source)
        if len(ref) != case["opening_bars"]:
            raise ValueError(f"{source} 小节数不同")
        excerpt = compare(ref, bars[:len(ref)])
        excerpt["reference"] = hashlib.sha256(source.read_bytes()).hexdigest()
        if excerpt["core_bars"] != len(ref):
            flags.append("开头音符或分组")
    gold = folder / "reference.musicxml"
    comparison = evaluate(gold, score) if gold.exists() else None
    if comparison and not comparison["zero_differences"]:
        flags.append("全谱差异")
    matched = set()
    diagnostic = similarity(reference, printed, matched)
    systems = {}
    pos = 0
    for bar in pdf["bars"]:
        loc = (bar["page"], bar["system"])
        count = sum(map(len, bar["groups"]))
        item = systems.setdefault(loc, dict(page=loc[0], system=loc[1], total=0, unmatched=0))
        item["total"] += count
        item["unmatched"] += sum(i not in matched for i in range(pos, pos + count))
        pos += count
    suspect = max(systems.values(), key=lambda item: item["unmatched"])
    return dict(title=pdf["file"][:-4].strip(), opening_exact=opening == expected,
                opening=opening, meter=meter, fifths=key, flags=flags,
                score_opening=printed[:len(expected)], pages=pdf["pages"],
                pdf_bars=len(pdf["bars"]), bars=len(bars), midi_notes=len(events),
                score_notes=sum(map(len, printed)), midi_similarity=similarity(reference, chord_groups(events)),
                score_similarity=diagnostic, comparison=comparison, excerpt=excerpt,
                systems=list(systems.values()), suspect_page=suspect["page"],
                hashes={f: hashlib.sha256((folder / f).read_bytes()).hexdigest()
                        for f in ("events.mid", "import.musicxml", "pdf.json", "input.json")})


def report(results, cases):
    rows = ["# 全曲回归", "", "开头按绝对音高和起音组核对。全曲两列为 PDF 音级序列相似度，仅用于排查。小节数左侧为 PDF 估计。", "",
            "|曲目|开头 MIDI|原拍号→导入|小节数|MIDI→谱起音数|全曲 MIDI|全曲导入|建议先查页¹|导入待核|",
            "|---|---|---|---|---|---|---|---|---|"]
    for name, r in results.items():
        rows.append(f"|{r['title']}|{'一致' if r['opening_exact'] else '有差异'}|"
                    f"{cases[name]['meter']}→{r['meter']}|{r['pdf_bars']}→{r['bars']}|"
                    f"{r['midi_notes']}→{r['score_notes']}|{r['midi_similarity']:.1%}|"
                    f"{r['score_similarity']:.1%}|{r['suspect_page']}|{'、'.join(r['flags']) or '未发现差异'}|")
    rows.extend(["", "¹ 按未配对符头最多的谱行所在 PDF 页定位，可能源于识图、版本或对齐问题。", "", f"开头 MIDI 完全一致 {sum(r['opening_exact'] for r in results.values())}/{len(results)} 首。"
                 f"有全曲独立 MusicXML 对照 {sum(r['comparison'] is not None for r in results.values())} 首。"
                 "未发现差异也不能证明免改。"])
    return "\n".join(rows) + "\n"


def regressions(previous, cases, results):
    if previous["cases"] != cases or previous["results"].keys() != results.keys():
        raise ValueError("测试曲目或开头标注已更改，请建立新基线")
    failures = []
    for name, new in results.items():
        old = previous["results"][name]
        if any(old["hashes"][k] != new["hashes"][k] for k in ("pdf.json", "input.json")):
            raise ValueError(f"{name} 输入或 PDF 标注已变更")
        if old["opening_exact"] and not new["opening_exact"]:
            failures.append(f"{name} 开头 MIDI")
        failures.extend(f"{name} {f}" for f in sorted(set(new["flags"]) - set(old["flags"])))
        for field in ("comparison", "excerpt"):
            a, b = old[field], new[field]
            if not a:
                continue
            if not b or a["reference"] != b["reference"]:
                raise ValueError(f"{name} {field} 参考谱已变更")
            if (b["pitch_onset_duration"]["f1"] < a["pitch_onset_duration"]["f1"]
                    or b["core_bars"] < a["core_bars"]
                    or len(b["differences"]) > len(a["differences"])):
                failures.append(f"{name} {field} 对照")
    return failures


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("directory", type=Path)
    ap.add_argument("--strict", action="store_true", help="缺全曲对照或受检项有差异时失败")
    ap.add_argument("--baseline", type=Path, help="与上一次保存的 JSON 比较，退步时失败")
    args = ap.parse_args()
    root = args.directory
    cases = load(root / "suite.json")
    if args.baseline and args.baseline.resolve() == (root / "report.json").resolve():
        ap.error("请先将基线另存为独立文件")
    if not cases:
        ap.error("空测试集")
    results = {n: run(root / n, case) for n, case in cases.items()}
    failures = regressions(load(args.baseline), cases, results) if args.baseline else []
    md = report(results, cases)
    if failures:
        md += "\n退步项目有 " + "、".join(failures) + "\n"
    (root / "report.md").write_text(md, encoding="utf-8")
    (root / "report.json").write_text(json.dumps(dict(cases=cases, results=results),
                                                ensure_ascii=False, indent=2), encoding="utf-8")
    print(md)
    if failures or args.strict and any(r["flags"] or not r["opening_exact"] or not r["comparison"]
                           for r in results.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
