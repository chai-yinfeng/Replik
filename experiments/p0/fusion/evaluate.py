# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "mido"]
# ///
"""融合原型评测:homr 单独 / copisteria 单独 / 融合后(含不置空对照)对照 ground truth;
标记召回与误报、剩余错误分类、自动修正对错、置空小节;无 GT 的样本只做标记统计。

    uv run --script experiments/p0/fusion/evaluate.py <sample>...    # 先跑 fuse.py;有 data/gt/<sample>.musicxml 的对照 GT,其余只做标记统计
结果打印到 stdout,并写 data/fusion/eval.json。
口径沿用 experiments/p0/omr/evaluate.py:按屏为评测单元,小节 + 起拍 + 音高(口径一),再加时值(口径二)。
"""
import argparse
import json
from collections import Counter

import fuselib as F

E = F.E
TOL = E.TOL
SEV = {"低": 0, "中": 1, "高": 2}


def eval_pairs(gt_ms, lo, hi, est_ms):
    """逐对齐小节的比较。返回 [dict]。"""
    g_ev, _ = E.to_events(gt_ms[lo - 1:hi])
    e_ev, _ = E.to_events(est_ms) if est_ms else ([], 0)
    path = E.align(g_ev, e_ev) if e_ev else [(i, None) for i in range(len(g_ev))]
    out = []
    for gi, ei in path:
        g = g_ev[gi] if gi is not None else []
        e = e_ev[ei] if ei is not None else []
        t1, miss1, extra1 = E.match(g, e, False)
        t2, miss2, extra2 = E.match(g, e, True)
        out.append(dict(gt=None if gi is None else lo + gi, ei=ei, g=g, e=e, tp1=t1, tp2=t2,
                        miss1=miss1, extra1=extra1, miss2=miss2, extra2=extra2,
                        bad1=bool(miss1 or extra1), bad2=bool(miss2 or extra2)))
    return out


def summarize(pairs):
    ng = sum(len(p["g"]) for p in pairs)
    ne = sum(len(p["e"]) for p in pairs)
    t1 = sum(p["tp1"] for p in pairs)
    t2 = sum(p["tp2"] for p in pairs)
    gm = [p for p in pairs if p["gt"] is not None]
    r = dict(gt_notes=ng, est_notes=ne, measures=len(gm),
             bad1=sum(p["bad1"] for p in gm), bad2=sum(p["bad2"] for p in gm))
    for k, tp in (("1", t1), ("2", t2)):
        P = tp / ne if ne else 0
        R = tp / ng if ng else 0
        r["p" + k], r["r" + k], r["f" + k] = P, R, (2 * P * R / (P + R) if P + R else 0)
    return r


def error_types(p):
    """剩余错误分类(一个小节可有多类)与修改成本。"""
    g, e = p["g"], p["e"]
    c = Counter()
    if p["gt"] is None or p["ei"] is None:
        c["结构"] += max(len(g), len(e), 1)
        return c, "高"
    free = set(p["extra1"])
    rest = []
    for gi in p["miss1"]:
        go, gm, gd, _ = g[gi]
        cands = [ei for ei in free if abs(e[ei][0] - go) <= TOL]
        if cands:
            ei = min(cands, key=lambda x: abs(e[x][1] - gm))
            d = abs(e[ei][1] - gm)
            c["八度" if d % 12 == 0 else "音高半音" if d == 1 else "音高其他"] += 1
            free.discard(ei)
        else:
            rest.append(gi)
    for gi in rest:
        cands = [ei for ei in free if e[ei][1] == g[gi][1]]
        if cands:
            c["节奏/连音"] += 1
            free.discard(min(cands, key=lambda x: abs(e[x][0] - g[gi][0])))
        else:
            c["漏音"] += 1
    for ei in free:
        eo, em, _, _ = e[ei]
        if any(gm == em and go < eo < go + gd for go, gm, gd, _ in g):
            c["延音线"] += 1
        else:
            c["多音"] += 1
    c["时值"] += len([i for i in p["miss2"] if i not in p["miss1"]])
    if c["节奏/连音"] >= 3:
        cost = "高"
    elif c["漏音"] or c["多音"] or c["延音线"] or c["时值"] or c["节奏/连音"]:
        cost = "中"
    else:
        cost = "低"
    return c, cost


def fmt(name, s):
    return (f"| {name} | {s['gt_notes']} | {s['est_notes']} | {s['p1']:.3f} | {s['r1']:.3f} | {s['f1']:.3f} | "
            f"{s['f2']:.3f} | {s['bad1']}/{s['measures']} ({s['bad1'] / s['measures']:.0%}) | "
            f"{s['bad2']}/{s['measures']} ({s['bad2'] / s['measures']:.0%}) |")


def flag_info(fj):
    """fused 小节号 -> 标记类别集合。"""
    out = {}
    for m in fj["measures"]:
        cats = set()
        if m["blank"]:
            cats.add("置空")
        for typ, _, _ in m["flags"]:
            cats.add(typ)
        if m["suspects"]:
            cats.add("可疑音")
        out[m["num"]] = cats
    for f in fj["fixes"]:
        out[f["measure"]].add("自动修正")
    for seg in fj["segments"]:
        for n in range(seg["first"], seg["last"] + 1):
            out[n].add("自动修正")
    for s in fj["screens"]:
        if s["screen_fix"]:
            for n in range(s["first"], s["last"] + 1):
                out[n].add("自动修正")
    return out


def run_sample(S):
    gt_ms = E.parse_score(F.DATA / "gt" / f"{S}.musicxml")
    win = E.screen_windows(S)
    fj = json.loads((F.OUT / S / "fusion.json").read_text())
    fused = E.parse_score(F.OUT / S / "score.musicxml")
    noblank = E.parse_score(F.OUT / S / "score_noblank.musicxml")
    systems = {}
    for eng in ("homr", "copisteria"):
        pairs = []
        for name, (lo, hi) in win.items():
            p = F.DATA / "omr" / eng / "video" / S / f"{name}.musicxml"
            pairs += eval_pairs(gt_ms, lo, hi, E.parse_score(p) if p.exists() else [])
        systems[eng] = pairs
    fpairs, nbpairs = [], []
    for sc in fj["screens"]:
        lo, hi = win[sc["name"]]
        for ms, acc in ((fused, fpairs), (noblank, nbpairs)):
            ps = eval_pairs(gt_ms, lo, hi, ms[sc["first"] - 1:sc["last"]])
            for p in ps:
                p["fnum"] = None if p["ei"] is None else sc["first"] + p["ei"]
                p["png"] = f"{S}/{sc['name']}.png"
            acc += ps
    systems["fused"] = fpairs
    systems["fused_noblank"] = nbpairs
    res = {k: summarize(v) for k, v in systems.items()}

    flags = flag_info(fj)
    gm = [p for p in fpairs if p["gt"] is not None]
    blank_nums = {m["num"] for m in fj["measures"] if m["blank"]}
    cov = {}
    for key in ("bad1", "bad2"):
        err = [p for p in gm if p[key]]
        ok = [p for p in gm if not p[key]]
        fl = lambda p, excl=(): bool(p["fnum"] and (flags[p["fnum"]] - set(excl)))  # noqa: E731
        cov[key] = dict(
            err=len(err), err_flagged=sum(fl(p) for p in err),
            err_flagged_strict=sum(fl(p, ["自动修正"]) for p in err),
            flagged=sum(fl(p) for p in gm), flagged_ok=sum(fl(p) for p in ok),
            flagged_strict=sum(fl(p, ["自动修正"]) for p in gm), flagged_strict_ok=sum(fl(p, ["自动修正"]) for p in ok))
    # 剩余错误分类(口径二:含时值)
    types, costs, unflagged, per_measure = Counter(), Counter(), [], []
    for p in gm:
        if not p["bad2"]:
            continue
        c, cost = error_types(p)
        if p["fnum"] in blank_nums:
            cost = "高"
            c = Counter({"置空(待录入)": 1})
        types.update({k: v for k, v in c.items() if v})
        costs[cost] += 1
        g, e = p["g"], p["e"]
        item = dict(measure=p["gt"], png=p["png"], cost=cost, types={k: v for k, v in c.items() if v},
                    flags=sorted(flags.get(p["fnum"], [])),
                    missed=[f"{F.pname(g[i][1])}@{float(g[i][0]):g}" for i in p["miss1"]],
                    extra=[f"{F.pname(e[i][1])}@{float(e[i][0]):g}" for i in p["extra1"]],
                    dur=[f"{F.pname(g[i][1])}@{float(g[i][0]):g}" for i in p["miss2"] if i not in p["miss1"]])
        per_measure.append(item)
        if not flags.get(p["fnum"]):
            unflagged.append(item)
    # 自动修正对错
    by_fnum = {p["fnum"]: p for p in gm if p["fnum"]}
    fixres = Counter()
    fixlist = []
    for f in fj["fixes"]:
        p = by_fnum.get(f["measure"])
        if p is None:
            continue
        P = {gm_ for go, gm_, _, _ in p["g"] if abs(go - F.E.Fraction(f["onset"]).limit_denominator(96)) <= TOL}
        if f["new"] in P:
            r = "改对"
        elif f["orig"] is not None and f["orig"] in P:
            r = "把对的改错"
        else:
            r = "改了仍错"
        fixres[(f["kind"], r)] += 1
        fixlist.append(dict(measure=p["gt"], kind=f["kind"], text=f["text"], result=r))
    # 可疑音逐音精度:被标可疑的音在 GT 里确实不存在(同小节、同拍位、同音高)的比例,按原因分
    sus = Counter()
    for m in fj["measures"]:
        p = by_fnum.get(m["num"])
        if p is None or m["blank"]:
            continue
        for x in m["suspects"]:
            o = F.E.Fraction(x["onset"]).limit_denominator(96)
            ok = any(gm_ == x["midi"] and abs(go - o) <= TOL for go, gm_, _, _ in p["g"])
            why = x["why"].split("(")[0].split(",")[0]
            sus[(why, "读数其实对" if ok else "确实错")] += 1
    # 置空小节在不置空版里的错误程度
    nb_by = {p["fnum"]: p for p in nbpairs if p["fnum"]}
    blanks = []
    for n in sorted(blank_nums):
        p = nb_by.get(n)
        if p is None:
            continue
        blanks.append(dict(measure=p["gt"], gt_notes=len(p["g"]), est_notes=len(p["e"]), tp1=p["tp1"],
                           missed=len(p["miss1"]), extra=len(p["extra1"]), bad1=p["bad1"],
                           reason=next(m["blank"] for m in fj["measures"] if m["num"] == n)))
    # 误报:被标记但没错的小节(口径一)按类别
    fp_cats = Counter()
    fp_list = []
    mi = {m["num"]: m for m in fj["measures"]}
    for p in gm:
        if not p["bad1"] and p["fnum"] and flags[p["fnum"]]:
            fp_cats.update(flags[p["fnum"]])
            m = mi[p["fnum"]]
            fp_list.append(dict(measure=p["gt"], bad2=p["bad2"], cats=sorted(flags[p["fnum"]]),
                                flags=[f"{t}:{w}" for t, w, _ in m["flags"]],
                                suspects=[f"{F.pname(x['midi'])}@{x['onset']:g}:{x['why']}" for x in m["suspects"]]))
    return dict(results=res, coverage=cov, types=dict(types), costs=dict(costs), unflagged=unflagged,
                fixes=dict((f"{k}/{r}", v) for (k, r), v in fixres.items()), fixlist=fixlist, blanks=blanks,
                suspect_precision={f"{a}/{b}": v for (a, b), v in sorted(sus.items())}, fp_categories=dict(fp_cats), fp_measures=fp_list, error_measures=per_measure)


def c_report(S):
    fj = json.loads((F.OUT / S / "fusion.json").read_text())
    flags = flag_info(fj)
    cat = Counter(c for v in flags.values() for c in v)
    return dict(measures=len(fj["measures"]), flagged=sum(1 for v in flags.values() if v), per_category=dict(cat),
                blanks=[(m["num"], m["screen"], m["blank"]) for m in fj["measures"] if m["blank"]],
                fixes=Counter(f["kind"] for f in fj["fixes"]), segments=fj["segments"],
                screen_fixes=[(s["name"], s["screen_fix"], s["screen_fix_key"]) for s in fj["screens"] if s["screen_fix"]])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("samples", nargs="+", help="样本 id(data/samples.toml 的表名)")
    a = ap.parse_args()
    out = {}
    for S in [s for s in a.samples if (F.DATA / "gt" / f"{s}.musicxml").exists()]:
        r = run_sample(S)
        out[S] = r
        print(f"\n===== {S} =====")
        print("| 系统 | GT 音符 | 输出音符 | P1 | R1 | F1 口径一 | F1 口径二 | 出错小节 口径一 | 出错小节 口径二 |")
        print("|---|---|---|---|---|---|---|---|---|")
        for k in ("homr", "copisteria", "fused_noblank", "fused"):
            print(fmt(k, r["results"][k]))
        for key, c in r["coverage"].items():
            print(f"[{key}] 出错小节 {c['err']},被标记 {c['err_flagged']}(不计仅自动修正:{c['err_flagged_strict']});"
                  f"被标记小节 {c['flagged']},其中没错 {c['flagged_ok']};"
                  f"不计仅自动修正:标记 {c['flagged_strict']},没错 {c['flagged_strict_ok']}")
        print("剩余错误类型(口径二,音符数):", r["types"])
        print("修改成本(小节数):", r["costs"])
        print("自动修正:", r["fixes"])
        for f in r["fixlist"]:
            if f["result"] != "改对":
                print("   ", f)
        print("可疑音逐音:", r["suspect_precision"])
        print("置空:", r["blanks"])
        print("误报小节的标记类别:", r["fp_categories"])
        print("被标记但没错的小节(口径一):")
        for u in r["fp_measures"]:
            print("   ", u)
        print("未被标记的出错小节:")
        for u in r["unflagged"]:
            print("   ", u)
        print("全部出错小节:")
        for u in r["error_measures"]:
            print("   ", u)
    for S in [s for s in a.samples if not (F.DATA / "gt" / f"{s}.musicxml").exists()]:
        out[S] = c_report(S)
        print(f"\n===== {S} =====")
        print(json.dumps(out[S], ensure_ascii=False, default=str, indent=1))
    (F.OUT / "eval.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
