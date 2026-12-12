# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy", "mido"]
# ///
"""按屏对齐评测 AMT vs ground truth(有 GT 的样本),并做错误分析与模拟检错实验。

uv run --script experiments/p0/amt/evaluate.py <sample>... [--sim-seeds 20]
结果打印到 stdout,同时写 data/amt/results.json。
"""
import argparse
import json
import random
from collections import Counter

import numpy as np

import amtlib as L

TOLS = [0.0, 0.3, 0.5, 1.0]
MATCH_TOL = 0.2
WIN = 1.0


def pseudo_amt(gt_notes, mstarts, screens):
    """健全性检查用:把 GT 按屏起止时间线性映射成"演奏",当作 AMT 输出。"""
    qa, ta = [], []
    for s in screens:
        qa.append(mstarts[s["first"] - 1])
        ta.append(s["start"])
    qa.append(mstarts[-1])
    ta.append(screens[-1]["end"])
    out = []
    for n in gt_notes:
        t = float(np.interp(n.onset_q, qa, ta))
        out.append(L.ANote(t, t + 0.3, n.midi, 64))
    out.sort(key=lambda n: (n.onset, n.midi))
    return out


def fine(gt_notes, amt, screens, mode, tol=MATCH_TOL, win=WIN):
    times, qt = L.estimate_times(gt_notes, amt, screens, mode=mode, win=win)
    m = L.match(gt_notes, times, amt, tol=tol)
    return L.fine_scores(gt_notes, amt, m), times, qt, m


def per_screen_fine(gt_notes, amt, screens, m):
    rows = []
    matched_a = {id(a) for a in m.values()}
    for s in screens:
        gn = [n for n in gt_notes if s["first"] <= n.measure <= s["last"]]
        an = [a for a in amt if s["start"] <= a.onset < s["end"]]
        tp_g = sum(id(n) in m for n in gn)
        tp_a = sum(id(a) in matched_a for a in an)
        rows.append((s["index"], len(gn), len(an), tp_g / max(len(gn), 1), tp_a / max(len(an), 1)))
    return rows


# ---------------- 错误分析 ----------------

def q2t_fn(qt):
    q = np.array([x for x, _ in qt])
    t = np.array([y for _, y in qt])
    ok = ~np.isnan(t)
    return lambda x: float(np.interp(x, q[ok], t[ok]))


def analyze_errors(gt_notes, amt, times, qt, m, tol=MATCH_TOL):
    q2t = q2t_fn(qt)
    matched_a = {id(a) for a in m.values()}
    un_a = [a for a in amt if id(a) not in matched_a]
    ev = L.gt_events(gt_notes)
    ev_of = {}
    for _, ns in ev:
        for n in ns:
            ev_of[id(n)] = ns
    # 漏音分类
    miss = Counter()
    miss_attr = Counter()
    tot_attr = Counter()
    examples = {}
    for n in gt_notes:
        ns = ev_of[id(n)]
        ps = sorted(x.midi for x in ns)
        attrs = []
        attrs.append("low(<C3)" if n.midi < 48 else ("high(>=C5)" if n.midi >= 72 else "mid"))
        if len(ns) >= 3 and ps[0] < n.midi < ps[-1]:
            attrs.append("inner")
        if n.grace:
            attrs.append("grace")
        for a in attrs:
            tot_attr[a] += 1
        tot_attr["all"] += 1
        if id(n) in m:
            continue
        for a in attrs:
            miss_attr[a] += 1
        miss_attr["all"] += 1
        t = times[id(n)]
        near = [a for a in un_a if abs(a.onset - t) <= tol]
        if any(abs(a.midi - n.midi) in (12, 24) for a in near):
            kind = "octave_err"
        elif any(abs(a.midi - n.midi) in (1, 2) for a in near):
            kind = "semitone/tone_err"
        elif any(a.midi == n.midi and abs(a.onset - t) <= 0.6 for a in amt):
            kind = "timing(>0.2s)"
        else:
            kind = "missing"
        miss[kind] += 1
        examples.setdefault(kind, []).append(f"m{n.measure} {L.pname(n.midi)}")
    # 多音分类
    extra = Counter()
    ex_examples = {}
    gt_span = []
    for n in gt_notes:
        t0 = times[id(n)]
        t1 = q2t(n.onset_q + max(n.dur_q, 0.25))
        gt_span.append((n, t0, max(t1, t0 + 0.1)))
    m_by_pitch = {}
    for a in m.values():
        m_by_pitch.setdefault(a.midi, []).append(a.onset)
    for a in un_a:
        sounding = [n for n, t0, t1 in gt_span if t0 - tol <= a.onset <= t1]
        attacked = [n for n, t0, t1 in gt_span if abs(t0 - a.onset) <= 0.3]
        if any(abs(x - a.onset) <= 0.15 for x in m_by_pitch.get(a.midi, [])):
            kind = "duplicate(<0.15s)"
        elif any(n.midi == a.midi for n in sounding):
            kind = "retrigger_of_sustained"
        elif any(a.midi - n.midi in (12, 19, 24, -12) for n in attacked + sounding):
            kind = "octave/harmonic"
        elif any(abs(a.midi - n.midi) in (1, 2) for n in attacked):
            kind = "semitone/tone"
        elif a.vel < 30:
            kind = "weak_other(vel<30)"
        else:
            kind = "other"
        extra[kind] += 1
        near_gt = min(gt_span, key=lambda x: abs(x[1] - a.onset))[0]
        ex_examples.setdefault(kind, []).append(f"~m{near_gt.measure} {L.pname(a.midi)} v{a.vel}")
    vel_tp = [a.vel for a in m.values()]
    vel_fp = [a.vel for a in un_a]
    return dict(
        miss=dict(miss), extra=dict(extra),
        miss_rate_by_attr={k: (miss_attr[k], tot_attr[k], round(miss_attr[k] / tot_attr[k], 3)) for k in tot_attr},
        miss_examples={k: v[:8] for k, v in examples.items()},
        extra_examples={k: v[:8] for k, v in ex_examples.items()},
        vel_median_tp=float(np.median(vel_tp)) if vel_tp else None,
        vel_median_fp=float(np.median(vel_fp)) if vel_fp else None,
    )


# ---------------- 模拟检错 ----------------

def simulate(gt_notes, amt, screens, seed, p_shift=0.05, p_del=0.03, tol=MATCH_TOL):
    rng = random.Random(seed)
    idx = list(range(len(gt_notes)))
    rng.shuffle(idx)
    n_shift = round(p_shift * len(idx))
    n_del = round(p_del * len(idx))
    shift_i = set(idx[:n_shift])
    del_i = set(idx[n_shift:n_shift + n_del])
    omr = []
    truth = {}  # id(omr_note) -> 正确音高(被移位的)
    for i, n in enumerate(gt_notes):
        if i in del_i:
            continue
        c = L.gtmod.Note(n.measure, n.onset_q, n.dur_q, n.midi, n.grace, n.arp)
        if i in shift_i:
            c.midi = n.midi + rng.choice((-1, 1))
            truth[id(c)] = n.midi
        omr.append(c)
    times, qt = L.estimate_times(omr, amt, screens, mode="screen", win=WIN)
    m = L.match(omr, times, amt, tol=tol)
    matched_a = {id(a) for a in m.values()}
    un_a = [a for a in amt if id(a) not in matched_a]
    flagged = [c for c in omr if id(c) not in m]
    # 检测器 1:OMR 音在 AMT 中找不到 -> 可疑
    tp1 = sum(id(c) in truth for c in flagged)
    # 检测器 2(严格):找不到,且附近有未匹配的 AMT 音正好差 ±1 半音 -> 可疑并给出建议音高
    strict, correct_sugg = [], 0
    for c in flagged:
        t = times[id(c)]
        cand = [a for a in un_a if abs(a.onset - t) <= tol and abs(a.midi - c.midi) == 1]
        if cand:
            strict.append(c)
            if id(c) in truth and any(a.midi == truth[id(c)] for a in cand):
                correct_sugg += 1
    tp2 = sum(id(c) in truth for c in strict)
    # 删除检测:被删的音 -> 其(按邻近音估计的)时间附近有未匹配的同音高 AMT 音
    q2t = q2t_fn(qt)
    det_del = 0
    for i in del_i:
        n = gt_notes[i]
        t = q2t(n.onset_q)
        if any(a.midi == n.midi and abs(a.onset - t) <= tol for a in un_a):
            det_del += 1
    return dict(
        n_shift=n_shift, n_del=n_del, n_omr=len(omr),
        flag=len(flagged), flag_tp=tp1,
        strict=len(strict), strict_tp=tp2, correct_sugg=correct_sugg,
        del_detected=det_del, unmatched_amt=len(un_a),
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("samples", nargs="+", help="有 GT 的样本 id(data/samples.toml 的表名)")
    ap.add_argument("--sim-seeds", type=int, default=20)
    args = ap.parse_args()
    res = {}
    for k in args.samples:
        gt_notes, mstarts, screens = L.load_sample(k)
        print(f"\n===== {k}: GT {len(gt_notes)} 音, {len(screens)} 屏 =====")
        # 健全性:GT 自比
        pa = pseudo_amt(gt_notes, mstarts, screens)
        (p, r, f), _ = L.coarse(gt_notes, pa, screens, tol=0.0)
        (fp, fr, ff, full), *_ = fine(gt_notes, pa, screens, "screen")
        (wp, wr, wf, wfull), *_ = fine(gt_notes, pa, screens, "whole")
        print(f"[sanity GT vs GT] coarse F1={f:.3f}  fine(screen) F1={ff:.3f} full={full:.3f}  fine(whole) F1={wf:.3f}")
        res[k] = {"sanity": dict(coarse_f1=f, fine_screen_f1=ff, fine_whole_f1=wf)}
        for eng in L.ENGINES:
            path = L.DATA / f"amt/{eng}/{k}.mid"
            if not path.exists():
                print(f"[{eng}] 缺 {path}")
                continue
            amt = L.load_midi(path)
            r = res[k][eng] = {"n_amt": len(amt)}
            print(f"\n--- {eng}: AMT {len(amt)} 音 ---")
            # 口径一 × 容差
            r["coarse"] = {}
            for tol in TOLS:
                (p, rc, f), per = L.coarse(gt_notes, amt, screens, tol=tol)
                r["coarse"][tol] = (p, rc, f)
                print(f"coarse tol=±{tol:.1f}s  P={p:.3f} R={rc:.3f} F1={f:.3f}")
            # 时间窗整体平移(正 = 窗口往后挪,即音频滞后于画面)
            r["coarse_shift"] = {}
            line = []
            for sh in np.arange(-1.0, 1.01, 0.25):
                (p, rc, f), _ = L.coarse(gt_notes, amt, screens, tol=0.0, shift=float(sh))
                r["coarse_shift"][round(float(sh), 2)] = f
                line.append(f"{sh:+.2f}:{f:.3f}")
            print("coarse tol=0 窗口平移 F1:", " ".join(line))
            # 移调
            r["transpose"] = {}
            line = []
            for tr in range(-2, 3):
                (p, rc, f), _ = L.coarse(gt_notes, amt, screens, tol=0.5, transpose=tr)
                r["transpose"][tr] = f
                line.append(f"{tr:+d}:{f:.3f}")
            print("移调(coarse tol=0.5) F1:", " ".join(line))
            # 口径二
            r["fine"] = {}
            for mode in ["screen", "whole"]:
                for tol in [0.1, MATCH_TOL, 0.4]:
                    (p, rc, f, full), times, qt, m = fine(gt_notes, amt, screens, mode, tol=tol)
                    r["fine"][f"{mode}@{tol}"] = (p, rc, f, full)
                    print(f"fine {mode:6s} match±{tol:.1f}s  P={p:.3f} R={rc:.3f} F1={f:.3f}  起拍位置全中={full:.3f}")
            # 屏窗口容差对口径二的影响
            for win in [0.3, 0.5]:
                (p, rc, f, full), *_ = fine(gt_notes, amt, screens, "screen", win=win)
                r["fine"][f"screen_win{win}"] = (p, rc, f, full)
                print(f"fine screen(win±{win}) match±{MATCH_TOL}s  P={p:.3f} R={rc:.3f} F1={f:.3f} full={full:.3f}")
            # 琶音放宽的影响
            arp_extra, L.ARP_EXTRA = L.ARP_EXTRA, 0.0
            (p, rc, f, full), *_ = fine(gt_notes, amt, screens, "screen")
            L.ARP_EXTRA = arp_extra
            r["fine"]["screen_no_arp_slack"] = (p, rc, f, full)
            print(f"fine screen 不放宽琶音 match±{MATCH_TOL}s  P={p:.3f} R={rc:.3f} F1={f:.3f} full={full:.3f}")
            (p, rc, f, full), times, qt, m = fine(gt_notes, amt, screens, "screen")
            rows = per_screen_fine(gt_notes, amt, screens, m)
            r["per_screen"] = rows
            print("逐屏 (idx, nGT, nAMT, R, P):", " ".join(f"[{i}:{g},{a},{rr:.2f},{pp:.2f}]" for i, g, a, rr, pp in rows))
            err = analyze_errors(gt_notes, amt, times, qt, m)
            r["errors"] = err
            print("漏音分类:", err["miss"])
            print("多音分类:", err["extra"])
            print("漏音率按属性 (漏, 总, 率):", err["miss_rate_by_attr"])
            print("漏音例:", err["miss_examples"])
            print("多音例:", err["extra_examples"])
            print(f"velocity 中位数 TP={err['vel_median_tp']} FP={err['vel_median_fp']}")
            # 模拟
            sims = [simulate(gt_notes, amt, screens, seed) for seed in range(args.sim_seeds)]
            agg = {key: sum(s[key] for s in sims) for key in sims[0]}
            sim = dict(
                agg=agg,
                det1_recall=agg["flag_tp"] / agg["n_shift"],
                det1_precision=agg["flag_tp"] / agg["flag"],
                det1_false_flag_rate=(agg["flag"] - agg["flag_tp"]) / (agg["n_omr"] - agg["n_shift"]),
                det2_recall=agg["strict_tp"] / agg["n_shift"],
                det2_precision=agg["strict_tp"] / max(agg["strict"], 1),
                det2_correct_suggestion=agg["correct_sugg"] / agg["n_shift"],
                del_recall=agg["del_detected"] / agg["n_del"],
                del_precision=agg["del_detected"] / agg["unmatched_amt"],
            )
            r["sim"] = sim
            print(f"模拟({args.sim_seeds} 次): 移半音 {agg['n_shift']} 个, 删 {agg['n_del']} 个")
            print(f"  检测器1(找不到即可疑): 召回={sim['det1_recall']:.3f} 精度={sim['det1_precision']:.3f} 正确音被误报率={sim['det1_false_flag_rate']:.3f}")
            print(f"  检测器2(找不到且有±1半音 AMT 音): 召回={sim['det2_recall']:.3f} 精度={sim['det2_precision']:.3f} 建议音高正确={sim['det2_correct_suggestion']:.3f}")
            print(f"  删除检测: 召回={sim['del_recall']:.3f} 精度(未匹配 AMT 音中对应被删音的比例)={sim['del_precision']:.3f}")
    (L.DATA / "amt/results.json").write_text(json.dumps(res, indent=1, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
