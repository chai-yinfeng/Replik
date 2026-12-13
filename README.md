# Replik

本地扒谱工具。把曲谱同步视频里的谱面(以及音频)转成可编辑的乐谱。仅本人学习使用,不传播产出的谱面。

名字由来:Replik,复制品;借用 ヨルシカ 专辑《盗作》的概念。

## 两个场景

- **场景一:视频已有谱面(主体)。** 画面里就是印刷体谱面,目标是用 AI 读谱代替手抄,产出可编辑谱(MusicXML 等)。原谱可能用 Dorico/Sibelius/Finale 制作,MuseScore 表达不了的记谱要能降级处理。
- **场景二:只有音频(已推后)。** 听音频生成谱,难度从独奏钢琴 → 小编制(乐队、弦乐四重奏)→ 管弦乐(终极形态)。

## 当前状态

P0 可行性实测完成,路线按用途分两条:

- **PDF 线**(演奏用,默认产出):本地脚本,不依赖模型。已支持的版式可用,鲁棒性待补。
- **MuseScore 线**(和声分析用):由 GPT-6.3 Astra 看视频读谱、写 MusicXML,再用脚本独立核对。读谱已实测,效果明显好于之前的 OMR + 音频融合路线,后者已停止投入。这条线会把视频画面(以及可能的音频)交给 OpenAI。

下一步是补 PDF 脚本的鲁棒性,把核对步骤固化成脚本,并做成一个由 GPT-6.3 Astra 执行的 skill,在 Codex App、CLI 等能跑这个模型的地方都可以用。main 最终只留这个 skill、它要用的脚本和必要文档,旧路线的代码会移到支线(还没做)。见 [roadmap](docs/roadmap.md)。

## 文档索引

- [docs/roadmap.md](docs/roadmap.md):目的、调研结论摘要、范围、设计要点、场景一管线、阶段划分、技术栈、未决问题
- [docs/research/omr-video.md](docs/research/omr-video.md):场景一,开源 OMR、视频抽帧工具、VLM 读谱能力、格式
- [docs/research/amt-audio.md](docs/research/amt-audio.md):场景二,开源 audio→MIDI、音源分离、MIDI→谱面、端到端 audio→score
- [docs/research/commercial.md](docs/research/commercial.md):商业/闭源产品的公开技术线索、可借鉴清单、版权提示

## 版权提示(知情用,不构成法律意见)

在售乐谱通常叠了多层权利(原作、编曲、部分法域的版式权)。从视频提取他人在售的编曲谱面属于复制;个人学习使用在多数法域风险较低但各地规定不同(如德国对乐谱私人复制有特别限制),一旦分发风险明显上升。下载视频本身还可能违反平台条款。PDF 线全部在本地处理;MuseScore 线会把视频画面(以及可能的音频)交给 OpenAI。工具不内建分享。详见 [docs/research/commercial.md](docs/research/commercial.md) 第五节。
