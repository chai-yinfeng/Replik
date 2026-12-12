# P0 融合原型:homr + copisteria + Transkun → 带可疑标记的整曲乐谱

把两路 OMR(homr、copisteria)的逐屏输出和 Transkun 转录合成一份整曲 MusicXML / .mscz,
在谱面上标出自动修正过的、可疑的和置空待录入的地方,并给出校对清单。结果与结论见 [RESULTS.md](RESULTS.md)。
所有输入与产物都在被 git 忽略的 `data/` 下。

## 依赖与前置

- 已有 OMR 输出:`data/omr/{homr,copisteria}/video/<S>/NNN.musicxml`(见 `../omr/README.md`)。
- 已有转录:`data/amt/transkun/<S>.mid`(见 `../amt/README.md`)。
- `data/lines/<S>/segments.json`(每屏显示起止秒)与 `NNN.png`(行图)。
- 有 GT 的样本:`data/gt/<S>.musicxml`(由用户的 .mscz 用 MuseScore CLI 导出)。
- MuseScore 4(`/Applications/MuseScore 4.app`),用于 MusicXML → .mscz 与渲染检查。
- Python 依赖用 PEP 723 内联声明,`uv run --script` 自动安装(numpy、mido、reportlab、pillow)。
  代码复用 `../amt/amtlib.py`、`../amt/gt.py` 与 `../omr/evaluate.py`,未改动它们。

## 运行(在仓库根)

```sh
# 1. 融合,产物写到 data/fusion/<S>/(短曲约半分钟,长曲数分钟,大部分是 MuseScore 调用)
uv run --script experiments/p0/fusion/fuse.py <sample>...
#    --no-mscore 跳过 .mscz 与渲染;--no-pdf 跳过兜底 PDF

# 2. 评测(有 data/gt/<S>.musicxml 的对照 GT,其余只统计),写 data/fusion/eval.json
uv run --script experiments/p0/fusion/evaluate.py <sample>...

# 3. 用音频检查任意一份 MusicXML(例如在 MuseScore 里改完后导出的)
uv run --script experiments/p0/fusion/verify.py <score.musicxml> <sample>
#    --all 同时逐条列出"没听到"的音;--json out.json 输出明细
```

## 产物(`data/fusion/<S>/`)

| 文件 | 内容 |
|---|---|
| `score.musicxml` | 融合结果。每个视频行开头强制换行,小节号从 1 起(识别为弱起时弱起为第 0 小节),可疑处着色并加谱表文字 |
| `score.mscz` | MuseScore CLI 由 `score.musicxml` 转出 |
| `check-N.png` | 由 `score.mscz` 渲染的页面,用来确认标记在 MuseScore 里保留 |
| `checklist.md` | 按小节顺序的校对清单(小节号、行图、类型、原因、建议),开头是分类统计 |
| `fallback.pdf` | 兜底谱:按系统裁好的行图排成 A4(由 `../make_pdf.py` 生成,也可单独运行) |
| `fusion.json` | 逐小节置信度、标记、自动修正、八度段、屏与小节的对应(评测与 verify 用) |
| `score_noblank.musicxml` | 不做置空的对照版,只给评测用 |

颜色:**蓝** = 自动修正过(谱表文字写明原读数);**红** = 可疑未改;**紫** = 置空待手动录入(整小节休止 + "手动录入:原因")。

## 规则摘要(fuse.py,阈值都在 `CFG`)

1. **骨架 = homr。** 逐屏输出按顺序拼成整曲(某屏仍有多个 part 时只用第 1 个,打印警告并在清单首部写明该屏有内容丢失);屏首与上下文相同的调号、谱号去掉,拍号统一重新决定;
   屏末挂着延音线、下一屏拍 0 同音高的音接上延音线。`<pitch>` 统一改成 step/alter/octave 的顺序,
   不写 `<accidental>`。
2. **拍号:** copisteria 印出的拍号(非推断)优先;否则两引擎在该小节的内容长度一致且与当前拍号不同时改拍号;
   否则沿用。读数比拍号长的小节临时改成与内容等长的拍号(MuseScore 打开 mscz 时会拒绝"小节不完整"的文件),
   并标节奏可疑。
   **弱起:** 首小节同时满足 (a) homr 最满声部比拍号短、(b) 第二小节是满的、(c) copisteria 首小节的音都在该长度内结束
   (它补的休止不算)时,记为弱起:写成 `<measure number="0" implicit="yes">`,其后小节号与视频一致,不按音频置空
   (开头的音频对齐不可靠)。判不出时维持原样。`fusion.json` 的 `num` 仍是顺序号(评测按它切片),`label` 是印出的号。
   **速度:** 每行取骨架音与音频匹配上的(拍位, 时间),Theil-Sen 斜率得该行速度(置空小节不用,内点不足的行不算);
   首个速度取可靠行的中位数,写成第一小节的黑色 `<metronome>` + `<sound tempo>`(x/8 复合拍用附点四分);只有相邻两行同向
   偏离 > 15% 才在行首另起速度。逐行估计记在 `fusion.json` 的 `tempo`,清单首部注明"由音频估算"。
   一行可靠的都没有时(如自由速度的曲子),用全曲平均速度 = 首尾匹配音之间的拍数 ÷ 音频时间差,只在曲首写一个,
   清单注明"全曲平均,粗估";匹配拍位 < 20 个或结果不在 30–240 就不写。
3. **copisteria 对齐:** 每屏按小节做 Needleman-Wunsch(沿用 `omr/evaluate.py`),小节内按"同音高、起拍差 ≤ 1/24 拍"
   判一致。小节数不一致时以 homr 为准,未对上的小节及多出小节的邻居标"结构可疑"。
4. **Transkun 对齐:** 每屏把骨架起拍序列 DTW 到该屏显示时段 ±1s 的 Transkun 起音簇(`amtlib.dtw_times`),
   再按"同音高、±0.2s"匹配。没匹配上的音,在 ±0.2s 内找未被匹配的 ±1、±12 半音的音。
5. **裁决(按顺序):**
   - 两引擎分歧,音频在该处有 copisteria 的读法 → 改用之(蓝)。
   - 同一屏、同一音名+变音的读数里,≥ 3 个且 ≥ 50% 音频同向差半音 → 整屏这一音名全改,若正好差一个升降号则同时改本屏调号(蓝)。
   - 单个音在音频里没有、但有未被匹配的 ±1 半音 → 改成音频音高(蓝,文字写明原读数)。
   - 同一谱表上连续 ≥ 4 个音音频差同向八度(中间最多隔 3 个其他音)→ 整段移八度并加 8va/8vb(蓝)。
   - copisteria 读到、homr 没读到、音频该处听到 → homr 同拍位同谱表有等时值的音时作为和弦音补上(蓝),否则只提示。
   - 两引擎一致、音频没听到 → 保留,低置信,不标(AMT 对低音、内声部漏得多)。
   - 两引擎分歧(或只有 homr)且音频没听到 → 保留 homr,标可疑(红);音频只在差八度处有音的也标红。
   - 音频没听到、且前一个同谱表同音高的音正好在此结束 → "可能缺延音线":误报多,只在清单里单独归一类,谱面上不标红、不写注释
     (`fusion.json` 记在各小节的 `tie_hints`,不在 `suspects` 里);同一个音另有上面的可疑原因时,按那个原因照常标红。
   - 音频里多出、两引擎都没读到的音(力度 ≥ 35,排除时间偏差、持续音重触发、泛音、被相邻屏匹配掉的)→ 只提示"可能漏音"。
   - 节奏不看音频:声部时值溢出/不满(首小节不满视为弱起)、两引擎同音高但拍位不同、≥ 2 个音时值不同 → 标节奏可疑。
6. **置空(宁空勿错):** 满足任一条就整小节休止并标"手动录入":
   读成 ≥ 8 个装饰音且多于普通音;音频音数 ≥ 8 且 ≥ 2.5 倍读数音数;置信分(0.5×两引擎一致率 + 0.5×音频听到率)< 0.35;
   时值偏差 > 50% 且置信分 < 0.6。copisteria 在该处小节划分不一致时,一致率不参与(置信分只看音频,也不用时值条件)。
   另外,MuseScore 无法导入的小节先去掉 `<tuplet>` 标记重试,仍失败则置空。
7. **记谱:** 左右手、声部、时值沿用 homr;改过音高的音按当时调号拼写(调内音按调号,调外音升号调用升、降号调用降,
   C 大调用 C# Eb F# Ab Bb)。不做调号建议、和弦名、连线/力度/踏板的融合。
