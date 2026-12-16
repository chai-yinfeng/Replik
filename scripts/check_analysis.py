# /// script
# requires-python = ">=3.12"
# dependencies = ["music21>=9.1"]
# ///
"""拿和声分析(RomanText)对照 MusicXML 谱面,列出两者不一致的地方。

用法:
    uv run --script scripts/check_analysis.py <score.musicxml> <analysis.rntxt> -o analysis-review.md

对每个和弦记号,取谱面上在它的时间段里发声的音,按拼写比对:
- 拼写与分析不一致:谱面音和某个和弦音同音高类、拼写不同(如和弦要 F#,谱面写 Gb)。
- 分析与谱面不符:和弦记号落在强拍上,但它的根音或三音在这段时间里谱面上完全没有。

列出的是线索,不是判定:和声分析没有唯一正确答案,经过音、变化音、省略三音的写法都会被报出来。
RomanText 解析失败、小节号或拍号与谱面对不上时直接报错(退出码 1)。
RomanText 里没写的小节按惯例沿用上一个和弦。谱面音高按 <step>/<alter>/<octave> 取,不看 <accidental>。
"""
import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import music21 as m21

STRONG = 0.5  # 拍位重音权重 >= 它算强拍(4/4 的 1、3 拍,3/4 的 1 拍,6/8 的 1、4 八分)


def spell(name):
    return name.replace("-", "b")


def fmt_beat(b):
    return f"{float(b):.4g}"


def score_measures(score):
    """印刷小节号 -> [(拍号, 小节对象)],所有声部合在一起。小节号相同的只取第一个。"""
    out = {}
    for part in score.parts:
        ts = None
        for meas in part.getElementsByClass(m21.stream.Measure):
            ts = meas.timeSignature or ts
            out.setdefault(meas.number, {}).setdefault(part.id, (ts, meas))
    return {k: list(v.values()) for k, v in out.items()}


def sounding(meas_list, start, end):
    """在小节内 [start, end)(四分音符,从小节线算起)发声的音 -> [(音高, 拍)]。"""
    out = []
    for _, meas in meas_list:
        pad = meas.paddingLeft or 0
        for n in meas.recurse().notes:
            on = float(n.getOffsetInHierarchy(meas)) + pad
            dur = float(n.quarterLength)
            hit = start <= on < end if dur == 0 else on < end and on + dur > start
            if hit:
                out += [(p, n.beat) for p in n.pitches]
    return out


def main():
    ap = argparse.ArgumentParser(description="拿 RomanText 和声分析对照 MusicXML,列出不一致的地方")
    ap.add_argument("score", type=Path, help="MusicXML")
    ap.add_argument("analysis", type=Path, help="RomanText(.rntxt)")
    ap.add_argument("-o", "--out", type=Path, required=True, help="输出的 Markdown 路径")
    a = ap.parse_args()

    try:
        # 音高按 <step>/<alter>/<octave> 取(MusicXML 规范),去掉 <accidental>,免得 music21 按显示的临时记号改音高
        root = ET.parse(a.score).getroot()
        for note in root.iter("note"):
            for acc in note.findall("accidental"):
                note.remove(acc)
        score = m21.converter.parse(ET.tostring(root, encoding="unicode"), format="musicxml")
    except Exception as e:
        sys.exit(f"读不了谱面 {a.score}:{e}")
    try:
        ana = m21.converter.parse(a.analysis, format="romanText")
    except Exception as e:
        sys.exit(f"RomanText 解析失败 {a.analysis}:{e}")

    smeas = score_measures(score)
    errors, items, covered = [], [], []
    rn_count, last = 0, None
    for meas in ana.parts[0].getElementsByClass(m21.stream.Measure):
        rns = list(meas.getElementsByClass(m21.roman.RomanNumeral))
        if not rns:
            continue
        num = meas.number
        if last is not None and num <= last:
            errors.append(f"分析里第 {num} 小节出现在第 {last} 小节之后(重复或倒序)")
            continue
        last = num
        if num not in smeas:
            errors.append(f"分析里有第 {num} 小节,谱面没有这个小节号")
            continue
        covered.append(num)
        ts, _ = smeas[num][0]
        bar = float(ts.barDuration.quarterLength) if ts else None
        if bar is not None and abs(float(meas.barDuration.quarterLength) - bar) > 1e-6:
            errors.append(f"第 {num} 小节:分析的拍号({meas.barDuration.quarterLength:g} 个四分音符)"
                          f"与谱面({ts.ratioString})不一致")
            continue
        for rn in rns:
            rn_count += 1
            start = float(rn.offset)
            end = start + float(rn.quarterLength)
            where = (num, fmt_beat(rn.beat), rn.figure)
            if not rn.pitches:
                errors.append(f"第 {num} 小节第 {fmt_beat(rn.beat)} 拍:认不出和弦记号{f"“{rn.figure}”" if rn.figure else ""}")
                continue
            if bar is not None and start >= bar - 1e-6:
                errors.append(f"第 {num} 小节第 {fmt_beat(rn.beat)} 拍 {rn.figure}:拍位超出小节")
                continue
            notes = sounding(smeas[num], start, min(end, bar or end))
            chord = {p.pitchClass: p.name for p in rn.pitches}
            seen = set()
            for p, beat in notes:
                want = chord.get(p.pitchClass)
                if want and want != p.name and (want, p.name) not in seen:
                    seen.add((want, p.name))
                    items.append((*where, "拼写与分析不一致",
                                  f"和弦要 {spell(want)},谱面第 {fmt_beat(beat)} 拍写 {spell(p.name)}"))
            weight = ts.getAccentWeight(start, permitMeterModulus=True) if ts else 0
            if weight >= STRONG and rn.third is not None:
                pcs = {p.pitchClass for p, _ in notes}
                lost = [f"{what} {spell(p.name)}" for what, p in (("根音", rn.root()), ("三音", rn.third))
                        if p.pitchClass not in pcs]
                if lost:
                    items.append((*where, "分析与谱面不符", "强拍上谱面找不到" + "、".join(lost)))
    if rn_count == 0 and not errors:
        errors.append("分析里没有任何和弦记号")

    rng = f"第 {min(covered)}–{max(covered)} 小节" if covered else "无"
    md = [f"# 和声分析核对:{a.score.name} / {a.analysis.name}", "",
          "下面是线索,不是判定:和声分析没有唯一正确答案。先对照画面查谱面拼写,再查分析。", "",
          f"- 分析覆盖:{rng},{rn_count} 个和弦记号(没写的小节沿用上一个和弦)",
          f"- 拼写与分析不一致:{sum(i[3] == '拼写与分析不一致' for i in items)} 处",
          f"- 分析与谱面不符:{sum(i[3] == '分析与谱面不符' for i in items)} 处", ""]
    if errors:
        md += ["## 错误", ""] + [f"- {e}" for e in errors] + [""]
    if items:
        md += ["| 小节 | 拍 | 和弦 | 类别 | 说明 |", "|---|---|---|---|---|"]
        md += [f"| {n} | {b} | {f} | {k} | {t} |" for n, b, f, k, t in items]
    else:
        md.append("没有发现不一致。")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text("\n".join(md) + "\n", "utf-8")
    print("\n".join(md))
    if errors:
        print("\n".join(errors), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
