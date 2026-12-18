# Animenz 钢琴演奏对照

来源见本地 `data/sources.toml`，参考谱副本位于 `data/references/animenz/`。复测时在 `data/workspace/<曲目 ID>/` 获取视频，提取独立 WAV，再对开头 30 秒运行 Transkun 2.0.1。音视频、MIDI 和抽帧按需生成。`data/benchmarks/performance/animenz/opening-check.json` 保存人工读出的起音组与检测结果。所有数据均由 Git 忽略。

| 本地参考名 | 官方视频 | 用途 |
|---|---|---|
| sparkle.pdf | [Sparkle](https://www.youtube.com/watch?v=cKgnDmpb4BU) | 三连音、长低音与上方旋律 |
| unravel.pdf | [Unravel](https://www.youtube.com/watch?v=sEQf5lcnj_o) | 弱起、8va、延音、快速织体 |
| lit.pdf | [5 Variations on “lit”](https://www.youtube.com/watch?v=luTz0XZdgrs) | 3/4、附点和变奏。视频包含局部谱例，默认只用 WAV。PDF 标明由 Zygarde 转写，需独立核实 |

## 起始片段校验

先核作者、标题、编配和开头，参考谱不能默认等同于实演。将 WAV 前 30 秒转为 44.1 kHz 双声道 PCM，按 [演奏转谱](../references/performance.md) 生成 MIDI。只取钢琴键域内的 note-on，距组首不超过 40 ms 的起音归为同组，组内按音高排序。对照人工读谱的起音序列，延音续音不计重击。

| 曲目 | 视频秒数区间（左闭右开） | 参考范围 | 本次组序列相符 |
|---|---|---|---|
| Sparkle | 1.58–3.51 | 第 1 小节 | 12/12 |
| Unravel | 3.22–5.28 | 弱起和第 1 完整小节 | 7/7 |
| lit | 3.38–6.00 | 第 1 小节 | 6/6 |

只确认这些窗口的起音先后与音高集合，未评估精确时刻、时值、分手或全曲一致性。窗口已对照参考谱选取，属于开发样例。40 ms 仅用于这三处，勿推广到高速琶音。

## 后续盲测

在未接触参考谱的独立上下文里，固定模型、推理设置和片段。生成阶段只给对应输入，禁止读取 data/references/、data/benchmarks/、其他组产物、现成谱或本文件的标注。先保存输出，再由评测方打开参考谱。

1. A 只听 WAV。B 加入同一段 Transkun 事件。C 在 B 基础上开放手部视频。D 对 C 的固定初稿应用记谱规则、渲染与修订。lit 未遮住谱例时只比较 A、B 和 B 的修订版。
2. 每首另选未见过的密集段、换手段和长音叠加段。先核版本与小节映射，实际增删单列。保留基线，记录小节和时间。
3. 分开计数音高与起音错误、节拍与量化错误、时值、声部、谱表和翻页问题。实际用手需视频佐证。报告可核小节总数、需要修改的小节数与人工校订时间。没有可靠答案的项目标未核。
4. 比较同片段的 A/B、B/C、C/D 差异。Transkun 参与生成时，不能把它与成品的吻合当成独立准确率。评估维度参考 [MV2H](https://github.com/apmcleod/MV2H)。
