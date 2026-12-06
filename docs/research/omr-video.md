# 调研:场景一 视频谱面 → 可编辑谱(开源 OMR)

> 调研日期 2026-12-05。由调研 agent 联网整理,关键结论尚未经本地实测复核。

> 标注约定：**[已查证]** = 本次联网核实过的；**[推测]** = 根据经验或间接证据推断，未直接查证。没有标注的段落是基于已查证事实的归纳。
> 日期以 2026-12-05 为准。多数 GitHub 页面抓取时看不到最后提交日期，下文“活跃度”只写查到的信号。

---

## 1. 开源 OMR 引擎现状

| 项目 | 仓库 / License | 活跃度信号 | 技术路线 | I/O | 支持范围与已知问题 | 本地运行 |
|---|---|---|---|---|---|---|
| **Audiveris** | github.com/Audiveris/audiveris，**AGPL-3.0**，约 3k stars | 活跃：5.9.0（2025-12-10）、5.10.x（2026-03）、5.11.0（2026-07-11）[已查证] | 传统分步 CV 管线，部分固定尺寸符号用神经网络分类器 | 图片/PDF → `.omr` 项目文件 + MusicXML 4.0 导出 | 印刷体；歌词/OCR（含 CJK、俄文）、调号变化、弓法、排练记号、更多谱号；release notes 未提 TAB、和弦名、鼓谱（只修了打击乐谱号）。官方说 100% 识别不现实。自带人工校正 GUI | Java，CPU |
| **homr** | github.com/liebharc/homr，**AGPL-3.0**，约 507 stars | 642 commits，有 PyPI 包、在线 demo homr.site [已查证] | 混合：oemer 的 UNet 分割 → 切出单行谱 → Polyphonic-TrOMR 派生的 transformer 逐行读 | 照片/PDF → MusicXML（带 imgpos 注释） | 节奏、休止、连音、变音、articulation、slur、力度、大谱表、多声部、混合乐器组；**不支持**八度线、八度谱号、beam、滑音；README 未提歌词 | CPU 可跑；可选 CUDA 12.1 / ROCm |
| **oemer** | github.com/BreezeWhite/oemer，**MIT** | 最后一个标号版本 v0.1.7（2023-10）；README 自己推荐改用 homr [已查证] | 传统管线：2 个 UNet + SVM + 规则 | 照片 → MusicXML | 支持钢琴两行谱；调号最多 6 个升降号；空心符头靠启发式判断 | ONNX，CPU 可跑；有 GPU 约 3–5 分钟/页 |
| **SMT / SMT++ / SMT NeXt** | github.com/antoniorv6/SMT，**MIT**（fp-smt 已停更，并入 SMT） | 2026 copyright，121 commits [已查证] | 端到端 seq2seq（ConvNeXt encoder + Transformer decoder），整页无需版面分析 | 图片 → **bekern**（Humdrum kern 变体） | 钢琴类谱（pianoform）和弦乐四重奏。SMT NeXt：GrandStaff SER 5.1，camera 版 6.2，Quartets 1.4。HF 权重：smt-grandstaff、smt-camera-grandstaff、smt-string-quartets | PyTorch + CUDA，可回落 CPU |
| **Polyphonic-TrOMR** | github.com/NetEase/Polyphonic-TrOMR，Apache-2.0（索引站信息，未亲见 LICENSE 文件） | 较老（论文 2023）；训练代码曾标“稍后开源” [已查证] | 端到端 transformer，单行谱 | 单行谱图 → 符号序列 | 主要价值在于作为 homr 的基础 | GPU |
| **Zeus / OLiMPiC** | github.com/ufal/olimpic-icdar24，代码 **MIT**，数据集与模型 **CC BY-SA** | README 说该仓库已过时，开发移到独立的 Zeus 和 LMX 仓库 [已查证] | 端到端 LSTM + attention | 系统图 → **LMX**（线性化 MusicXML），可转回 MusicXML | 钢琴类谱；仓库还附带 TEDn 评测实现 | GPU |
| **LEGATO（v1）** | github.com/guang-yng/legato（v1.0 分支），ICLR 2026 | — | 预训练视觉 encoder + ABC decoder，整页 | 图片 → **ABC** | 印刷体整页/多页 | GPU；HF 权重需同意条款 |
| **Legato 2**（2026 新） | 同一仓库，代码 MIT；HF `guang-yang/legato-2` 需同意条款；transcriber 权重是 **Llama 3.2 Community License**，YOLO 分段器是 **AGPL-3.0** | 2026-07 arXiv 2607.05769，NeurIPS 2026 [已查证] | YOLO 切系统 → 0.9B VLM（冻结的 Llama 3.2 Vision encoder）逐系统转写，以上方已生成的 ABC 为上下文 | 图片/PDF → ABC，含标题等文本 | OMR-NED：渲染 String Quartets 17.1，Lieder 27.7，PDMX-Synth 21.7，IMSLP Piano 36.6，各项均优于 Audiveris 和 LEGATO v1 | 需 CUDA GPU；Apple MPS 在锁定的 torch 2.6 下会崩，只能走 CPU |
| **copisteria**（2026 新） | github.com/kobimusic/copisteria，代码 **Apache-2.0**；权重在 HF，license 未写明 | v1.3.4，2026 [已查证] | 传统 + 学习混合：270 类符号检测器（28.7M 或 1.9M 参数）→ 几何版面 → 2M 参数上下文 evidence 模型 → 节奏解码 | 页面 → MusicXML + 逐符号决策 JSON + Verovio HTML 查看器 | 偏向真实扫描谱。作者自测错误率：Quartet 8.6%，Lieder 16.9%，Polish piano 31.5%，自称各集都优于 homr / Transcoda / Audiveris / Legato。已知弱点：未标记的三连音 | 模型小，CPU 应可行 [推测] |
| **Clarity-OMR** | github.com/clquwu/Clarity-OMR，代码 **GPL-3.0**；HF 模型卡 CC-BY-SA-4.0 | 学生项目，仅 6 commits [已查证] | YOLO 检测谱行 → DaViT-base + DoRA（0.2B）逐行识别，beam search | PDF → MusicXML | 只训练了单行识别，非标准排版效果差。用 mir_eval 在 10 首曲子上与 Audiveris 对比，数字只在图里，未取到 | 建议 CUDA；RTX 3080 约 10 秒/页 |
| **Transcoda**（2026 新） | arXiv 2605.10835；未找到代码链接 | — | 59M 参数端到端，规范化 kern + 语法约束解码，单 GPU 训练约 6 小时 | 图片 → **kern | 合成基准 OMR-NED 18.46（Legato 43.91）；波兰历史扫描谱 63.97（SMT++ 80.16） | — |
| 其他 | ScanScore（Rockman6，基于 Audiveris 的桌面应用，2026-03 有提交）；gwrxuk/omr-transformer（单行谱 → MusicXML）；Cecilia（arXiv 2611.27465，版面相关 OMR）。都只查到列表信息 | | | | | |

**MuseScore 官方的 OMR 努力** [已查证，但信息偏旧]：
- MuseScore 里的 “Import PDF” 会跳转到 musescore.com/import，在服务器端跑 Audiveris。
- 2024 年论坛普遍反映它用的是很旧、不可配置的 Audiveris 版本，有人说开发方不重视。
- 没查到 2025–2026 的官方更新。社区建议本地跑 Audiveris，再用它的编辑器校正。
- 来源：https://musescore.org/en/node/363395 ，https://musescore.org/en/node/359667

**冲突信息**：copisteria README 说“Legato 2 未发布，所以用的是论文数字”，但 legato 仓库和 HF 页面显示 Legato 2 权重已经（需同意条款）上线。推测是 copisteria 写 README 时权重还没放出。

来源：
- https://github.com/Audiveris/audiveris/releases ，https://github.com/Audiveris/audiveris
- https://github.com/liebharc/homr ，https://github.com/BreezeWhite/oemer
- https://github.com/antoniorv6/SMT ，https://github.com/antoniorv6/fp-smt
- https://awesome.ecosyste.ms/projects/github.com%2Fnetease%2Fpolyphonic-tromr ，https://github.com/ufal/olimpic-icdar24
- https://github.com/guang-yng/legato ，https://huggingface.co/guang-yang/legato-2 ，https://arxiv.org/abs/2607.05769
- https://github.com/kobimusic/copisteria ，https://github.com/clquwu/Clarity-OMR ，https://huggingface.co/clquwu/Clarity-OMR
- https://arxiv.org/abs/2605.10835 ，https://github.com/Rockman6/ScanScore

---

## 2. 通用 VLM 做 OMR 的能力

**直接做转写：很差** [已查证]
- Legato 2 论文 Table 1 中，**Gemini 3.1 Pro** 的 OMR-NED 在 6 个数据集上为 **89–94**（越低越好），Legato 2 为 17–37。也就是说前沿 VLM 直接输出谱子几乎不可用。论文原话：现有前沿 VLM “fail at sheet music recognition”。仓库 README 里的另一组数字是 85–95，同一量级。
- 同一论文用 **Qwen** 作为 backbone 做了微调消融，OMR-NED 为 20–45。说明 VLM 架构本身可以学会读谱，只是通用模型没被训练过这件事。
- 来源：https://arxiv.org/html/2607.05769 ，https://github.com/guang-yng/legato

**相关 benchmark** [已查证]
- **SSMR-bench**（arXiv 2509.04059）：最强的 Gemini 2.5 Pro 看图答题准确率 55.44%，同样内容给文本时为 96.19%。瓶颈在“看图”这一步。https://arxiv.org/pdf/2509.04059
- **MusiXQA**（2506.23009）：GPT-4o 等读谱表现差。https://arxiv.org/html/2506.23009v1
- **MSU-Bench**（2511.20697，ACL 2026）：15 个以上模型都显示文本与视觉模态之间有明显差距。https://www.arxiv.org/pdf/2511.20697
- **OmniScore-Bench**（2611.17870，2026-11）：评了 12 个 VLM。摘要没写模型名和分数，**Claude 的具体数字不确定**。https://arxiv.org/abs/2611.17870
- **ONOTE**（2604.20719）：指出用 LLM-as-a-judge 评测读谱不可靠。https://arxiv.org/html/2604.20719

**“专用 OMR 先转写，LLM 再理解”有效** [已查证]
- Legato 2 Table 3：把 OMR 输出作为上下文后，Gemini 3.1 Pro 在 SSMR-Bench 上从 71.4 升到 92.7，GPT-5 从 51.8 升到 71.7。
- MuseAgent（2601.11968）同样采用“LLM + 外部 OMR 工具”的架构。https://arxiv.org/html/2601.11968

**结论**
- VLM **不适合当主识别器**。
- VLM **适合当第二道**：
  - 对照原图检查 OMR 产物里的局部问题，如小节时值不满、调号/拍号、歌词、文字记号、和弦名、反复记号；
  - 做版面/区域定位：找谱面区域、读小节号。
- 但 VLM 逐音高校对是否可靠**不确定**。按上面的数据推测，它在音高上的视觉精度不足，更适合抓结构性和文本性错误。[推测]

---

## 3. 视频 → 谱面图像

**没有查到成熟的通用五线谱 score-follow 视频转 PDF 工具。** 现有的都是小脚本或 TAB 专用。[已查证]

| 工具 | 做法 | 去重 / 拼接 | 局限 |
|---|---|---|---|
| **Enchufa2 gist**（`transcription_from_video.py`，2023-12） | 用户点一个空白像素，flood-fill 自动裁出谱面区域（或手动框选）；Otsu 二值化；每 N 秒抽一帧 | 只在图像中间 1/3 上算 **MSE**，与上一保留帧比；MSE 落在 (5e3, 1e5) 区间才保留：低于下限算重复，高于上限算转场或噪声。结果纵向堆叠成 A4 PDF | 阈值靠人调；不处理光标和高亮 |
| **lemony312/tab**（MIT） | yt-dlp 下载最低画质 → OpenCV 场景变化检测（阈值 0.3，最小间隔 2 秒）→ 二值化 + 边缘检测，只比较谱面区域，从而忽略背景、移动高亮和颜色变化 → 检测 6 条平行线判断是 TAB → 去重 → PDF | 去重算法未公开 | 只做吉他 TAB |
| **marcelpanse/youtube-guitar-tab-parser**（Show HN） | 抽帧 → 用 **Claude vision 定位 TAB 区域** → 全部帧按该区域裁剪 → **按每行印的小节号去重** → 纵向拼接成 PDF | 小节号对齐 | 只支持固定位置的 TAB，不支持滚动 TAB；作者说需要调 bbox |
| FrameScribe | 定间隔抽帧 → PDF | 无去重 | 通用工具，不懂乐谱 |
| **pdf2mscz**（PyPI 0.1.0，2026-09） | **不是视频工具**，但有借鉴价值：oemer 或 VLM（OpenAI / Anthropic / Gemini / Ollama）→ XML sanitizer → MuseScore CLI 转 .mscz | — | 很新；未找到仓库 |

**播放光标和高亮的处理**：现有工具做法是二值化（彩色高亮在 Otsu 后大多消失）+ 只比较谱面区域。[已查证 lemony312 的描述] 进一步做法是用色彩通道掩掉彩色光标，或对同一行多帧取逐像素 max/median 合成，去掉移动光标和手部遮挡。[推测，未找到现成实现]

**Synthesia（键盘瀑布流）类视频是另一条路线**，现有工具都是 OpenCV 检测琴键亮起：[已查证]
- emilamaj/SynToMid，devbridie/synthesiavideo2midi，svsdval/video2midi，41pha1/MIDI-Converter，minyor/syn2midi（MIT），PyPI `youtube2midi`
- edvein-rin/synthesia-video-converter（可输出 MIDI / PDF / MusicXML，2023-06 起未更新）

来源：
- https://gist.github.com/Enchufa2/9dce124762ba66d303ea490053a4b247 ，https://github.com/lemony312/tab
- https://hn.svelte.dev/item/48898154 ，https://github.com/Microck/FrameScribe ，https://pypi.org/project/pdf2mscz/
- https://github.com/emilamaj/SynToMid ，https://github.com/svsdval/video2midi ，https://edvein-rin.github.io/synthesia-video-converter

---

## 4. 评测指标与数据集

**指标**
- **SER**（Symbol Error Rate）：序列级编辑距离，SMT 系列常用。[已查证]
- **OMR-NED**：Sheet Music Benchmark（Martinez-Sevilla 等，ISMIR 2025）提出，基于改造过的 MusicDiff（musicdiff）。公式为 (I+D)/(N₁+N₂)，替换计为一次删除加一次插入，可按符头、beam、音高、变音等类别拆分。Legato 2、copisteria 等 2026 年工作都在用它。[已查证] https://arxiv.org/abs/2506.10488 ，https://grfia.dlsi.ua.es/smb/
- **TEDn**：在 MusicXML 树上算的树编辑距离，据称与人工修改成本相关性更好。实现在 ufal/olimpic-icdar24 的 `app.evaluation`。[已查证]
- **mir_eval** 音符级 P/R/F1：Clarity-OMR 用的，比较粗。[已查证]
- 新论文 “A Dual Evaluation for Music Transcription”（arXiv 2608.04511）详见 amt-audio.md 第 3.3 节。

**数据集**
- **GrandStaff** / Camera-GrandStaff：合成钢琴谱，bekern 标注。
- **PrIMuS** / Camera-PrIMuS：单声部 incipit。
- **OLiMPiC**：OpenScore Lieder，合成训练集 + IMSLP 扫描版的 dev/test，LMX 标注。
- **PDMX** / PDMX-Synth：大规模 MuseScore 来源，Legato 和 copisteria 用它训练。
- **SMB**：685 页，kern 标注。
- **OpenScore String Quartets** / Lieder。
- **DeepScores**、**MUSCIMA++**：符号检测与手写方向，本次未单独复核。
- 2026 新数据集：**MusiCorpus**（1,309 页手写历史谱，arXiv 2605.18436）、弦乐四重奏 OMR benchmark（arXiv 2608.10978）。[已查证存在]

**自评建议** [推测]：从自己手抄过的 MuseScore 谱里挑几首做 ground truth，用 musicdiff / OMR-NED 对比，并用 mir_eval 看音符级 F1。这比公开数据集更贴近视频压缩后的真实输入。

---

## 5. 输出与记谱格式

**中间表示对比** [已查证部分 + 归纳]

| 格式 | 优点 | 缺点 |
|---|---|---|
| **MusicXML** | 交换标准，MuseScore 官方推荐的外部格式；表达力强（力度、articulation、歌词、和弦名、TAB 都能写） | 冗长、序列化方式多，不适合直接让模型生成（MSU-Bench 也指出这一点） |
| **LMX**（线性化 MusicXML） | 为 seq2seq 设计，可与 MusicXML 双向无损转换（ufal） | 生态小 |
| **kern / bekern | 紧凑、按列对齐多声部，SMT 和 Transcoda 采用；Verovio 和 humlib 可读写，也能导出 MusicXML | 版面和装饰类信息弱 |
| **ABC** | 最紧凑，LLM 熟悉；Legato 用它 | 复杂多声部与谱表布局表达弱；转 MusicXML 依赖转换器 |
| **MEI** | 学术最完整，是 Verovio 的原生格式 | 模型训练语料少；MuseScore 不能直接导入 MEI [推测，需核实当前版本] |
| **LilyPond** | 排版质量高 | 是编程语言而不是数据格式，解析困难，不适合作为中间表示 [推测] |

**Verovio** 可读入 MEI、Humdrum、MusicXML、ABC、PAE 等，并转换为 MEI，适合当格式“枢纽”和渲染校对图。[已查证] https://book.verovio.org/toolkit-reference/input-formats.html

**程序化生成 .mscz**
- **MuseScore CLI** [已查证]：`mscore in.musicxml -o out.mscz`，或用 `-j job.json` 批量转换。论坛报告过个别 CLI 选项有 bug，需要实测。https://handbook.musescore.org/appendix/command-line-usage
- **.mscx 直接写**：官方说是内部格式，随版本变化，无规范，不建议外部生成。[已查证] https://MuseScore.org/en/node/41106
- **ms3**（DCMLab）：能解析 MS3 和 MS4 的 mscx/mscz，能把标签、元数据回写进 MuseScore 文件，并可调用本地 MuseScore 批量转换。不是通用的谱面生成器。[已查证] https://ms3.readthedocs.io
- **music21**：只写 MusicXML，没查到 mscx 写出支持。[已查证：未找到证据]
- MuseScore 4 插件 API（QML）可以操作已打开的谱面，可用于导入后的自动修正（如加反复、调整布局）。[推测，未复核当前 API 能力]

**推荐路径**：OMR / VLM 输出 → 统一转 MusicXML → 用 MuseScore CLI 转 .mscz。

**MuseScore 相对 Dorico / Sibelius / Finale 的表达短板**
- 已查证：
  - **feathered beams**：4.0 时“未重新实现”，之后是否恢复**不确定**；
  - 跨谱表、跨页 beam 曾长期有问题，4.4 改进了跨谱表 beam 的位置选项；
  - cutaway staves 只查到零星修复。
- 已查证的近期进展：4.6 完整 SMuFL 支持、和弦符号重做（支持 polychord）；4.7 增加箭头线、和弦括号、吉他 dive、导出视频；4.7 是 4.x 最后一个系列，5.0 在规划中。https://www.scoringnotes.com/news/musescore-studio-4-6/ ，https://www.scoringnotes.com/news/musescore-studio-4-7/
- 推测（未查证）：
  - Dorico 的 condensing（声部自动合并）、无小节线 / 自由节拍记谱、复杂的连音嵌套与非常规拍号显示、精细的 playing techniques、cue 的自动生成、版面上的手工微调（偏移、自定义符号）等，导入 MuseScore 时会丢失或需要降级。
  - 对“降级”最实际的处理：未知符号转成 staff text，不能表达的版式放弃，保证音高、节奏、小节结构正确优先。

---

## 6. 借鉴点与空白

**值得借鉴的设计**
1. **先切行再识别**（homr、Clarity-OMR、Legato 2 都是“检测谱行或系统 → 逐行识别”）。score-follow 视频本来就一次显示一行，天然适配这种管线。[已查证 + 归纳]
2. **Legato 2 把上一系统的输出作为上下文**，可以延续调号、拍号、声部配置。视频逐行输入时也应把前文（调号、拍号、乐器）带进来。[已查证]
3. **按小节号去重和对齐**（YouTube tab parser），比 MSE 或哈希更稳，因为滚动谱会出现部分重叠的帧。[已查证]
4. **只比较谱面区域、二值化后做差分**（lemony312），可以忽略光标、高亮和手部画面。[已查证]
5. copisteria 输出**逐符号证据 JSON + Verovio 查看器**，便于人工或 VLM 校对。[已查证]
6. **语法约束解码**（Transcoda）保证输出可解析。[已查证]

**空白：“视频谱面 → 可编辑谱”的端到端开源方案没有找到。** [已查证：多轮搜索未命中] 缺的几块：
- (a) 通用五线谱视频的谱面区域检测与稳定裁剪（现有工具只做 TAB，或要人手点选）；
- (b) 处理滚动和翻页的去重与拼接（部分重叠的行、小节号对齐）；
- (c) 视频压缩伪影、低分辨率下的 OMR 鲁棒性：现有模型多在扫描或渲染图上评测，没有针对视频帧的数据或评测；
- (d) 多引擎结果融合与 VLM 校对；
- (e) 跨行合并成一份完整乐谱（统一声部、调号、拍号、反复结构）后再导出 .mscz。

---

## 结论与建议

**针对“印刷体、清晰但经视频压缩、一次只显示一行”的输入，推荐路线如下。** [推测，基于以上事实]

1. **抽帧**
   - 用 ffmpeg 抽最高可得分辨率（不要用最低画质，OMR 对分辨率敏感）。
   - 第一帧由用户框选或自动检测谱面区域（可用水平平行线检测，或让 VLM 一次性给出 bbox），之后固定裁剪。
2. **去重 + 去光标**
   - 在谱面区域内做二值化差分或 SSIM，切出“同一行”的帧段。
   - 每段多帧取 median 或 max 合成，去掉光标、高亮和手部遮挡，同时降低压缩噪声。
   - 必要时 2×–4× 超分（Audiveris 本来就需要上采样，copisteria 评测里也是对 Audiveris 输入做了 upscale）。
3. **行间拼接**
   - 用小节号（OCR 或 VLM）或小节内容去重；翻页式与滚动式分别处理。
4. **多引擎识别**
   - 主力候选：**homr**（AGPL，CPU 可跑，MusicXML 输出，逐行管线）、**Legato 2**（精度目前最强，但要 CUDA，权重受 Llama 3.2 license 约束，Mac 只能走 CPU）、**copisteria**（小模型，Apache 代码，自测数字很强）、**SMT**（MIT，钢琴谱）、**Audiveris**（作为保底，且能处理歌词和文本）。
   - 先在自己的 5–10 行样本上用 OMR-NED 实测再选型。copisteria、Legato 2 的数字都是作者自报，且测试数据不是视频帧。
5. **融合 + VLM 校对**
   - 统一转 MusicXML，用 music21 检查每小节时值是否满拍。
   - 多引擎在小节级投票。
   - 分歧小节和不满拍小节截图交给 VLM 或人工复核。VLM 负责结构、文本、和弦名、反复记号，不负责逐音高判定。
6. **导出**：MusicXML → `mscore -o .mscz`。不能表达的记号降级为文本，并在报告里列出。

**最大风险点**
- **视频压缩与分辨率**：所有 OMR 模型都没在视频帧上评测过，小符号（附点、变音、连音数字、细 beam）最容易丢。这是整个方案成败的关键，**必须先做实测**。[推测]
- **License**：Audiveris 和 homr 是 AGPL，Legato 2 有 Llama 3.2 license 加 AGPL 的 YOLO。个人自用没问题，将来开源分发要注意。
- **钢琴大谱表 / 多谱表总谱**：识别精度明显下降（各 benchmark 的钢琴、四重奏 OMR-NED 仍在 17–37）。单旋律或简单钢琴谱的效果会远好于总谱。
- **跨行一致性**：逐行识别容易丢失调号、拍号和声部状态，需要显式维护上下文。
- **2026 年的新项目**（copisteria、Legato 2、Clarity-OMR、Transcoda）都很新，成熟度和维护持续性**不确定**。
- **版权与平台条款**：下载 YouTube / B站 视频及转写他人作品存在条款与版权问题，个人自用风险较低，但不确定。
