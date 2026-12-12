"""把 ground truth MusicXML 展开为实际发声的音符列表。

- 音高:MusicXML 的 <pitch>(step+alter+octave)本身就是实际音高(已含调号/临时记号;
  octave-shift 只影响显示,<pitch> 存的是发声音高),所以直接换算 MIDI 号。
- 延音线:带 <tie type="stop"/> 的音是前一音的延续,不计新起音,只把时值并入前一音。
- 装饰音(grace):照常计为音符,起拍位置放在主音之前(每个 1/16 四分音符)。
- 琶音:照常计为同一起拍位置的和弦音,并标记 arp=True(匹配时允许起音更晚)。
- 单音震音(tremolo type="single",n 条线):按 1 条线=八分、2=十六分、3=三十二分的速度展开为重复起音。
- 休止符跳过;<backup>/<forward> 维护声部时间。

输出每个音:measure(1 起,按 MusicXML 中出现的顺序计数)、onset_q(整曲四分音符位置)、
dur_q、midi、grace。
"""
import xml.etree.ElementTree as ET
from dataclasses import dataclass

STEP = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
GRACE_Q = 1 / 16


@dataclass
class Note:
    measure: int
    onset_q: float
    dur_q: float
    midi: int
    grace: bool = False
    arp: bool = False  # 带琶音记号(演奏时会滚奏,起音晚于记谱位置)


def parse(path):
    root = ET.parse(path).getroot()
    parts = root.findall("part")
    notes = []
    measure_starts = []  # 每小节起点(四分音符)
    for part in parts:
        div = 1
        mstart = 0.0
        open_ties = {}  # midi -> Note(等待延音线 stop)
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
                        midi = (int(p.findtext("octave")) + 1) * 12 + STEP[p.findtext("step")] + round(float(p.findtext("alter") or 0))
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
                                step = 0.5 ** (strokes - 1) / 2  # 1 条线=八分,2=十六分,3=三十二分(四分音符单位)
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
                            # 给本声部此前挂起的装饰音定位到主音之前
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


if __name__ == "__main__":
    import sys
    from collections import Counter

    notes, ms = parse(sys.argv[1])
    cnt = Counter(n.measure for n in notes)
    names = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
    for i in range(len(ms) - 1):
        mn = [n for n in notes if n.measure == i + 1]
        top = sorted(mn, key=lambda n: (n.onset_q, -n.midi))[:3]
        print(f"m{i+1:>3} start={ms[i]:7.2f} len={ms[i+1]-ms[i]:4.2f} n={cnt[i+1]:3d} first:",
              " ".join(f"{names[n.midi%12]}{n.midi//12-1}" for n in top))
    print("total notes", len(notes), "grace", sum(n.grace for n in notes))
