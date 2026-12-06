# 调研:商业/闭源扒谱产品的技术路线与可借鉴点

> 调研日期 2026-12-05。由调研 agent 联网整理,未亲自试用任何产品。

说明：**[官方]** 指公司官网、博客、论文、专利或创始人公开发言；**[评测]** 指第三方媒体或用户反馈；**[推测]** 是我的推断，没有官方证实。我没有亲自试用任何产品，准确率结论都来自评测。

---

## 一、结论先行

1. **"从闭源产品反推技术路线"可以做，但只有少数几家公开信息够多：**
   - **Soundslice**（OMR）：公开的主要是产品设计和工程方法，没有公开模型结构。
   - **Klangio**（AMT 加谱面后处理）：有一串同行评审论文。
   - **AnthemScore**（AMT）：作者写过完整的 CNN 技术页。
   - **Songscription**（AMT）：核心架构来自创始人的 ISMIR 2024 论文，代码开源。
   - **Celemony/Melodyne**：有详细专利。
   - **Tonara**：有一份 OMR 后处理专利。
   
   其余产品基本是黑盒：PlayScore、ScanScore、SmartScore、PhotoScore、Newzik、Sheet Music Scanner、ScoreCloud、La Touche Musicale、Moises、RipX、Samplab、Ivory、Keysnap。
2. **场景一（视频里的谱面转可编辑谱）没找到成熟的商业产品。** 商业"视频转谱"产品（La Touche Musicale、Keysnap、Piano Papers、Klangio、Songscription、MuseScore Audio-to-Score）**都是吃视频的音轨做 AMT**，不读画面。只有开源小项目从 Synthesia 瀑布流画面用 OpenCV 读键位。读"score-follow 视频里一行行显示的谱面"，商业和开源都是空白。最接近的是学术数据集 YTSV（见第四节）。
3. **商业产品的共同点**：都没有"一个端到端大模型直接出完美谱"。可借鉴的是三件事：多个专用模型加规则拼装、不确定就问用户、限定适用范围。

---

## 二、产品对比表

### 2.1 OMR 类

| 产品 | 做什么 / 输入→输出 | 定价量级 | 技术公开程度 | 评测要点 |
|---|---|---|---|---|
| **Soundslice** | Web。PDF/照片（JPG/PNG/HEIC/TIFF/WEBP 等）→ 可交互谱，导出 MusicXML/MIDI。支持 tab、歌词（20+ 语言）、和弦图、打击乐 | Plus $5/月或 $50/年，100 页/月；免费 2 页 | **中**：博客 29 篇加创始人长文 | Scoring Notes 2024 测评中开箱精度最好（Eroica）。会漏 segno/D.S./coda；多谱表缺谱号或系统线时会乱；照片版总谱会出现八度错 |
| **Newzik LiveScore（引擎 Maestria，由 Magic LEMP 开发）** | iOS/Web。PDF/扫描 → 可播放谱，导出 MusicXML/MIDI | $49.99/年 或 $149.99 买断 | **低**：只说"deep learning、大语料"，有一次 WoRMS 2022 演讲 | 难谱（Nutcracker 总谱）最稳；慢，每页几分钟；有用户称 2025 年后变不稳 |
| **PlayScore 2（Organum Ltd + Dolphin Computing）** | iOS/Android/Windows。相机/PDF → 立即播放，导出 MusicXML/MIDI | Pro 约 $49.99/年 | **很低**：引擎叫 "Organum Recognition Technology"，与 PhotoScore 有技术渊源 | 最快、本地运行。纠错基本只能重拍；SoundOnSound 认为干净 PDF 精度很高 |
| **Sheet Music Scanner** | 手机 App，扫描后播放，导出 | iOS $22.99/年 | 无 | 快（约 10 秒），但不支持装饰音和力度 |
| **SmartScore 64 Pro NE（Musitek）** | 桌面。最老牌（1991 年的 MIDISCAN） | $399 | 无（NE 版号称重写引擎） | 有并排对比视图和"小节时值溢出"提示，编辑器强，但开箱错误多；Mac 上仅支持 Intel |
| **ScanScore 3（Halbestunde）** | 桌面加手机相机 | $79/年 | 无 | 三连音识别不出；钢琴大谱表会被拆成两个乐器 |
| **Scan2Notes（Klangio × Halbestunde）** | Web。照片/PDF → 可编辑谱 | 免费 12 小节，订阅 50 次/月 | 无 | 用户反映慢且贵 |
| **PhotoScore Ultimate（Neuratron）** | 桌面 | — | 无 | 最后版本 2020.1，基本停更 |
| **MuseScore 官方 PDF 导入** | musescore.com/import | 免费 | 后端是旧版、不可配置的 Audiveris | 论坛普遍反映不好用；开发团队表示不是优先事项 |
| **forScore** | 我没查到它有 OMR 功能 | — | — | **不确定** |

来源：
- https://www.scoringnotes.com/reviews/scanning-the-current-omr-landscape/
- https://soundslice.com/sheet-music-scanner
- https://newzik.com/en/ai
- https://www.soundonsound.com/reviews/playscore-2
- https://forums.steinberg.net/t/forget-scan2notes-the-answer-is-soundslice/1034353
- https://musescore.org/en/node/311161
- https://elonashatri.github.io/worms-2022.html

### 2.2 AMT 类

| 产品 | 做什么 / 输入→输出 | 定价量级 | 技术公开程度 | 评测要点 |
|---|---|---|---|---|
| **Klangio**（Piano2Notes / Guitar2Tabs / Sing2Notes / Melody Scanner / Scan2Notes / **Transcription Studio，2026-03 上线**） | 音频文件或 YouTube/IG/TikTok 链接 → 谱/Tab/MIDI/MusicXML。Studio 号称一次最多 8 件乐器、30 秒内出结果 | Pro 约 £6.67–16.99/月，50 次；免费 20 秒 | **高**：6 篇论文（见第三节） | MusicRadar 评测：音高和独奏钢琴好；摇摆节奏、rubato、变拍子不行；鼓很差；静音前奏会产生假休止；节拍会漂移 |
| **Songscription**（Stanford 系，2025-06 上线，融资 $5M） | 音频/YouTube → 谱、MIDI、piano roll、Guitar Pro | 免费 10 次×3 分钟；Pro $29.99/月 | **中高**：架构来自 Beyer & Dai 的 ISMIR 2024 论文（开源）；训练数据策略公开 | 音高强；**节奏是主要短板**：整体错位 1/8 拍、拍号乱跳到 11/8、丢整小节；多乐器基本失败 |
| **AnthemScore（Lunaverus）** | 桌面加 Web，音频 → 谱/MIDI/MusicXML，可在频谱图上编辑 | $29 / $39 / $99 一次性 | **高**：技术页 /cnn | 慢速独奏钢琴好，其他场景一般 |
| **MuseScore Audio-to-Score（2026-08，beta）** | Web，MP3（30MB 以内）或 YouTube/Audio.com 链接 → MSCZ | 免费 | 只说是自研深度学习模型 | 仅限独奏钢琴（简单流行、新古典）和原声吉他 |
| **La Touche Musicale PianoConvert（法国，2020 年成立）** | 钢琴音频或 YouTube → PDF/MIDI/MusicXML，有 Chrome 扩展 | 积分制加订阅 | 只说"钢琴专用模型"，号称"up to 98%"但没有测试条件 | 独立评测少 |
| **ScoreCloud（Doremir）** | 演奏/MIDI/MP3/YouTube → 谱；Songwriter 版出 lead sheet（旋律、歌词、和弦） | $5.99–20.99/月 | 低：EU 项目材料提到"认知建模、追求可读性" | 我没查到 2025–26 年的评测 |
| **Ivory（ivory-app.com，2026）** | 钢琴音频/视频 → MIDI/MusicXML/PDF，带 piano roll 和谱面编辑器 | €8.99/月 | 低：只说检测 onset/offset、分左右手、"smart quantization" | 没有独立评测 |
| **Keysnap（iOS）** | 分享 TikTok/IG/YouTube 钢琴视频 → 双手谱和瀑布流视频 | Pro $7.99/$39.99 | 无（隐私声明里有 "Audio Data"，**推测**处理的是音轨） | — |
| **Melodyne 5（Celemony）** | 音频内逐音编辑，可导出 MIDI | — | **高**：专利 US8022286 | 多音算法需要手动选择；有"Note Assignment Mode"人工校正检测结果 |
| **RipX DAW（Hit'n'Mix）** | 音频分离成可编辑的音符、和弦、无音高声音 | $99 / $198 | 低：只说分离用 ML | — |
| **Samplab** | 插件：分轨、转 MIDI、和弦识别 | — | 低：有 Python SDK 可加载外部模型 | — |
| **Moises** | 分轨、和弦、节拍、歌词 | 订阅 | 和弦只在 App 内显示，不导出谱 | 不是转谱工具 |
| **Transcribe!（Seventh String）** | 辅助人工扒谱：频谱叠在钢琴键盘上、音符/和弦猜测、1/20 到 2 倍变速、带标签的循环和 marker、可显示视频 | 30 天试用 | 不适用 | 适合用作"人机协同"界面的参照 |
| **AudioScore（Neuratron）** | Sibelius 附带的 Lite 版只能处理单音 | — | 停更（2020） | — |
| **国内：乐谱全能王（iOS）、气泡音扒谱 BubbleLoop（Web，支持五线谱/简谱/MusicXML）、Audio Jam** | 都是 AI 扒谱，宣传支持多声部 | — | 无 | **没有找到可信评测** |
| **NoteDigger、NoteDance** | — | — | — | **没有查到可靠信息** |

来源：
- https://www.musicradar.com/music-tech/klang-io-promises-to-turn-audio-into-notated-transcriptions-lead-sheets-and-guitar-tabs-but-does-it-actually-work-klang-io-transcription-studio-review
- https://www.musicradar.com/music-tech/humans-will-be-doing-all-the-serious-music-transcription-for-the-foreseeable-future-songscription-review
- https://techcrunch.com/2025/06/30/songscription-launches-an-ai-powered-shazam-for-sheet-music
- https://www.lunaverus.com/
- https://www.mu.se/posts/musescore-audio-score-features
- https://hn.svelte.dev/item/44367640
- https://scorecloud.com/
- https://cordis.europa.eu/project/id/666438
- https://bedroomproducersblog.com/2026/03/25/ivory-piano-app/
- https://apps.apple.com/app/id6818543221
- https://www.seventhstring.com/xscribe/overview.html
- https://sspai.com/post/103825
- https://apps.apple.com/cn/app/id1588219090

### 2.3 视频类

| 对象 | 实际做法 |
|---|---|
| La Touche Musicale Chrome 扩展、Keysnap、Piano Papers、Klangio、Songscription、MuseScore | **都只处理视频的音轨（AMT）**，不读画面 |
| Synthesia 瀑布流 → MIDI | 只有开源小项目：SynToMid（OpenCV 读键位着色）、synthesia-video-converter（未完成）、youtube2midi |
| Score-follow 视频（逐行显示谱面）→ 谱 | **没找到任何商业产品** |

来源：
- https://chromewebstore.google.com/detail/la-touche-musicale-%E2%80%93-yout/ndcbndpecibhkikhlojakdbadebgkldg
- https://github.com/emilamaj/SynToMid
- https://www.producthunt.com/products/piano-papers

---

## 三、技术线索详写

### 3.1 Soundslice（OMR 产品设计最值得学）

**[官方] 模型与工程**
- 创始人 Adrian Holovaty 的长文 https://holovaty.com/writing/machine-learning-thoughts/ ：
  - 用**现成的预训练视觉模型加开源工具在自有数据上微调**，没有自研网络结构。
  - 最有创造性的工作是**问题拆解**：检测哪一层的对象（staff line、stem、notehead、barline 这类底层原语，还是高层概念）；pitch、accidental、rhythm 分别怎样建成 ML 任务；还原语义"最少需要哪些信息"。
  - 每个预测都带置信度，低置信度直接转成给用户的提问。
  - 自研了标注和数据管理系统，原因是"试了几十个商业标注工具都不合适"。
  - 原话认为领域知识比深度 ML 功底更重要。
  - 训练出错时，通常的修法是加更多、更多样的数据。
- **多个专用模型拼装**：
  - 歌词：专门检测音节的模型，再对单个字母做 OCR，保留连字符和延长线。https://www.soundslice.com/blog/233/lyrics-support-in-pdf-scanner
  - 和声：有一个专门判断"两个音是否同时发声"的模型，替代了原来手写的规则，效果明显更好。https://simonwillison.net/2024/Jun/20/music-scanning-by-soundslice
  - 和弦图：检测各组件再组合。https://www.soundslice.com/blog/301/chord-diagram-detection-in-music-scans/
- **训练数据**：官网称"多年人工标注了数千份真实乐谱"，并把用户在校对问题里的回答作为训练数据回流。https://soundslice.com/sheet-music-scanner 、https://www.soundslice.com/blog/226/pdf-and-photo-scanning-beta
- **合成数据**：没有公开提到。
- **功能迭代顺序**（反映优先级）：歌词 → 可忽略区域 → 问题分组 → 演奏法 → 钢琴大幅改进 → 自动旋转 → 颤音 → 渐强渐弱记号 → 速度记号 → 震音 → 倾斜校正 → 和弦图 → 乐器链接与命名（2026-08、09）。
  - 列表页：https://www.soundslice.com/blog/music-scanning/

**[官方] 校对交互**
- 上传后进入"review questions"：对低置信项逐个提问，并预填系统的猜测，例如"符干朝上还是朝下""这个 tie 连到哪个音"。
- **同值问题合并**：例如三个 "G♯m" 合成一题，用户只需取消错误的那几个。目前只用于文本类问题。https://www.soundslice.com/blog/237/smart-grouping-of-music-scanning-questions/
- **可忽略区域**：自动标出比正常谱表明显小的谱表（如调弦图），在原图上高亮，问用户"要不要包含"。https://www.soundslice.com/blog/234/auto-detection-of-ignorable-music-in-pdf-scans/
- **乐器链接**：对无法确定属于前面哪个乐器的谱表，展示相关片段，每行谱表配一个下拉框并预填最佳猜测，可选"新乐器"。题图可以缩放。https://www.soundslice.com/blog/311/sheet-music-scan-improvements/
- **对照编辑**：编辑器下半屏显示原图，可开关。
- **按页选择导入**：PDF 可以只选部分页。

### 3.2 Klangio（AMT 公开最多的商业公司，CEO Sebastian Murgul，与 KIT 的 Michael Heizmann 合作）

研究页：https://klang.io/research/

| 论文 | 内容 | 来源 |
|---|---|---|
| **Beat/Downbeat Tracking in Performance MIDI, End-to-End Transformer**（SMC 2025） | encoder-decoder，把 performance MIDI 映射到节拍标注；数据集 A-MAPS、ASAP、GuitarSet、Leduc；用了动态增强和 tokenization 优化 | https://arxiv.org/abs/2507.00466 |
| **Fine-Tuning MIDI-to-Audio Alignment**（2025） | CRNN，输入未对齐的 piano roll 加 CQT，输出对齐后的 piano roll；用"模拟人类时值误差"的增强 MIDI 造训练数据；比 DTW 高最多 20%，与 DTW 组合更好 | https://arxiv.org/abs/2506.22237 |
| **Fretting-Transformer**（ICMC 2025） | 基于 T5 把 MIDI 转成 Tab，以调弦和变调夹为条件；自称优于 A* 和 Guitar Pro | https://arxiv.org/abs/2506.14223 |
| Dual Task Monophonic Singing Transcription（JAES） | 单声部歌声转谱，双任务网络 | 同上研究页 |
| Estimation of Music Recording Quality to Predict AMT Performance（ICSM 2022） | 根据录音质量预估转谱效果 | 同上研究页 |
| 吉他扫弦方向识别（ISMIR 2022 LBD） | 多模态方法 | 同上研究页 |

**[推测] 管线**：音频 AMT → performance MIDI → transformer 节拍/小节线估计 → 量化 → 乐器专用后端（如 MIDI→Tab）。其中 MIDI-audio 对齐论文**大概率用于清洗真实训练数据**，官方没有明说。

**[官方/评测] 产品设计**：
- 转谱前让用户选模式（Multi/Single/Classic/Rock/Arrangement），并可输入乐器、调、拍号、速度、量化粒度。评测确认提供这些先验能改善结果。
- 输出可在谱面和 piano roll 之间切换，内置编辑器较简陋。

### 3.3 AnthemScore（完整公开的经典 CNN 方案）

来源：https://www.lunaverus.com/cnn
- **输入**：CQT，每个半音 4 个 bin；用"dynamic Q"，即在谐波密集区域局部提高 Q；幅度做近似对数的压缩。
- **onset 检测**：非神经网络，取跨频率平均幅度变化的局部极大。**宁可多报，不能漏报**。
- **CNN**：以每个 onset 为中心切一个时频窗；交替使用 M×1 和 1×N 的细长卷积；ResNet 式跳连；88 个 sigmoid 输出（不用 softmax），即多标签。
- **训练数据**：**3000 个 MIDI 渲染成 WAV，生成约 250 万样本**（纯合成），在 GTX 980 Ti 上训练几天。
- **后处理**：早期版本用峰值追踪过滤低置信音符，3.0 起去掉，只用 CNN。不预测 offset，假设一个音持续到下一个音开始。
- **结果**：端到端钢琴 F 值约 0.8（作者自报）。
- 它代表了 AMT 的"上一代"做法，对理解基线有用。

### 3.4 Songscription

**[官方]**
- 架构来自联合创始人 Tim Beyer 与 Angela Dai（TUM）的 ISMIR 2024 论文 "End-to-end Piano Performance-MIDI to Score Conversion with Transformers"。
  - 模型用 RoFormer，输入 performance MIDI token，**直接输出 MusicXML token**，隐式完成节拍估计和量化。
  - 能预测谱表分配、符干方向、颤音记号。
  - 在 ASAP 上训练。
  - 代码开源：TimFelixBeyer/MIDI2ScoreTransformer。
  - 论文：https://arxiv.org/abs/2410.00210
- **训练数据**："大部分是合成的"：把乐谱转成音频，再加背景噪声和混响模拟真实录音。另外用公有领域乐谱，以及向音乐人购买的演奏和对应乐谱。https://techcrunch.com/2025/06/30/songscription-launches-an-ai-powered-shazam-for-sheet-music
- **管线**：官方博客描述为频谱 → 音符模型 → 对齐节拍 → 出谱。https://www.songscription.ai/blog/how-ai-music-transcription-works

**[推测]** 是两段式：音频 → performance MIDI（类 Onsets&Frames 或 hFT 的模型）→ MIDI2Score transformer。

**[评测]** 节奏错位和拍号乱跳正好暴露了 performance→score 这一段是最弱环节。

### 3.5 Celemony Melodyne：专利 US8022286（DNA）

- 来源：https://patents.google.com/patent/US8022286 （优先权日 2008-03，预计到期 2029-06）
- **非深度学习**的多音分解：
  1. STFT 加瞬时频率，算出每个 bin 的 "tonality"（相邻 bin 瞬时频率是否一致）。
  2. 在 5 cent 分辨率的能量地形上，把整数倍谐波能量加权叠加，得到"relevance landscape"。
  3. **迭代**：找最高峰，沿时间双向追踪 → 形成 note object → 从地形中**只减去约 50% 的能量**（基频和谐波位置）→ 重新计算 → 剩余能量约 10% 时停止。
  4. 用瞬态事件来切分或关联音符。
  5. 用"乐句连贯性"做合理性剪枝：孤立音降权、上下行线条加权。
  6. 可用已知 MIDI 作引导。
- **产品侧**：
  - 检测算法分 Melodic / Polyphonic Sustain / Polyphonic Decay / Percussive / Universal，**多音算法需要用户手动选**。
  - **"Note Assignment Mode"** 专门用来纠正检测结果（拆分、合并、激活或屏蔽音符），与"编辑声音"分开。
  - https://helpcenter.celemony.com/M5/doc/melodyneStudio5/en/M5tour_AudioAlgorithms

### 3.6 Tonara 专利 WO2015101908（OMR 语义后处理）

- 来源：https://patents.google.com/patent/WO2015101908A1/en ，已失效
- 符号识别交给任意第三方 OMR，自己只做语义修复：
  - **HMM 加 forward-backward 修正调号识别错误**：转移矩阵偏向"保持同一调"，发射概率基于升降号计数。
  - **音符起始时间按小节内横向位置比例计算**，不依赖其他音符的时值，因此对时值识别错误更鲁棒。
  - 检测弱起小节和低质量小节。
  - 识别 volta 来决定演奏顺序。

### 3.7 其他零碎线索

- **Newzik/Magic LEMP**：WoRMS 2022 演讲提到试过 sequential、mask、object detection 三类架构，并强调"乐谱生成（合成）是 OMR 的资产"。https://elonashatri.github.io/worms-2022.html
- **PlayScore**：引擎是 ReadScoreLib，可授权；与 Neuratron PhotoScore 有技术渊源。没有任何架构信息。
- **MuseScore Audio-to-Score**：自研深度学习，限定独奏钢琴和原声吉他。https://www.mu.se/posts/musescore-audio-score-features
- **YTSV 数据集**（学术，与场景一最相关）：Jung … Chris Donahue、Dasaem Jeong 收集了 1300+ 小时 YouTube 乐谱视频，把谱面图和音频配对。用单个 encoder-decoder transformer 把谱面图、音频、MIDI、MusicXML 统一 token 化做多任务；OMR 的 SER 从 24.58% 降到 13.67%。https://arxiv.org/abs/2505.12863 （另外两个 agent 可能也会覆盖）

---

## 四、专题 A："借鉴闭源方案"在方法上是否可行

**可行，但能借鉴的主要是"问题拆解和产品设计"，不是模型权重。** 按信息量排序：

| 等级 | 公司 | 最有价值的材料 | 要点 |
|---|---|---|---|
| 高 | Klangio | https://klang.io/research/ ，以及三篇 arXiv：2507.00466、2506.22237、2506.14223 | 节拍追踪、对齐、Tab 都是独立模块；"录音质量预估"可以前置 |
| 高 | Songscription | https://arxiv.org/abs/2410.00210 加开源代码；TechCrunch 报道的数据策略 | 两段式管线；合成数据加噪声和混响 |
| 高 | AnthemScore | https://www.lunaverus.com/cnn | 从 MIDI 渲染合成训练对的完整基线 |
| 高 | Celemony | US8022286 | 迭代式"找峰 → 部分减能量 → 重算"；人工校正检测与编辑分离 |
| 中高 | Soundslice | https://holovaty.com/writing/machine-learning-thoughts/ ；blog 226、233、234、237、311；https://simonwillison.net/2024/Jun/20/music-scanning-by-soundslice | 多专用模型；置信度驱动的提问式校对；自研标注工具；真实数据加人工标注 |
| 中 | Tonara | WO2015101908A1 | OMR 后的概率语义修复 |
| 低 | Newzik/Magic LEMP | WoRMS 2022 摘要、Scoring Notes 播客 | — |
| 基本黑盒 | PlayScore、ScanScore、SmartScore、PhotoScore、Sheet Music Scanner、ScoreCloud、La Touche Musicale、Moises、RipX、Samplab、Ivory、Keysnap、国内各产品 | — | 只能从评测里学"失败模式"和交互设计 |

**方法上的注意**：
- 厂商的准确率数字（如"98%"）都没有测试条件，不能当真。
- Scoring Notes 的测评 https://www.scoringnotes.com/reviews/scanning-the-current-omr-landscape/ 是目前唯一较系统的横评，测试方法也被 Musitek 质疑：经过 Sibelius 的 MusicXML 导入后再评判，未必反映真实识别精度。

---

## 五、专题 B：法律与边界（仅供知情，不构成法律意见，各法域差异很大）

**版权层次**：一份在售乐谱通常叠了多层权利。
- 原作的音乐作品和歌词。
- 编曲者的改编，作为演绎作品单独受保护，即使原曲已进入公有领域。
- 部分法域还有**出版版式权**（typographical arrangement），例如英国保护 25 年。
- 来源：https://assets.publishing.service.gov.uk/media/5a801e5140f0b623026919f9/Copyright_Notice_Printed_Music.pdf

所以"从视频截取他人在售的编曲谱面再转成 MusicXML"，本质上是复制他人的编曲和版式；即使原曲是巴赫，也不能当成没有版权问题。

**个人使用与分发**：
- **中国**：《著作权法》第 24 条"为个人学习、研究或欣赏使用已发表作品"属于合理使用，但要求不影响作品正常使用、不不合理损害权利人利益。https://www.huichenglawyer.com/pufaku/80584.html
- **美国**：只能依靠 fair use 的个案判断，没有明确的"私人复制"豁免。
- **德国**：比较特殊。§53 Abs.4 UrhG 规定**乐谱复制即便私用也需要许可，手抄除外**；有解读认为用软件自动生成乐谱也算复制，不能套用手抄例外。https://www.gesetze-im-internet.de/urhg/__53.html 、https://www.musik.uni-mainz.de/files/2018/07/Merkblatt_Notenkopieren.pdf

各地共同的边界是：**一旦分发**（上传 MuseScore、分享 PDF/MusicXML、公开演出用谱）风险会明显上升。另外，下载 YouTube 视频本身可能违反平台 ToS，这与版权是两个独立问题。Songscription CEO 也承认上传内容的授权确认"一勾即过"，业务处在灰色地带（TechCrunch 同文）。

**工具设计上的建议**：默认只在本地处理、不内建分享功能，输出文件里保留来源信息。

---

## 六、可借鉴清单

### 管线设计
1. **不追求一个模型通吃，而是多个专用模型加规则组装**：歌词音节检测加字母 OCR、"同时发声判定"模型替代手写规则、和弦图组件检测。—— Soundslice
2. **AMT 两段式**：音频 → performance MIDI → 独立的 transformer 完成节拍、量化和谱面细节（谱表分配、符干、装饰音）。—— Songscription（Beyer & Dai）、Klangio（beat tracking 论文）
3. **乐器专用后端**：MIDI→Tab 用独立的 seq2seq，并以调弦和变调夹为条件。—— Klangio Fretting-Transformer
4. **迭代式多音分解**：找最强音 → 只减去部分能量 → 重算，加乐句连贯性剪枝。可作为神经网络之外的后处理或校验。—— Melodyne 专利
5. **OMR 后的概率语义修复**：用 HMM 平滑调号；按小节内横向位置估计起始时间，降低对时值识别的依赖。—— Tonara 专利
6. **预处理先做稳**：自动旋转、倾斜校正、多图批量、按页选择。—— Soundslice
7. **[场景一推测]** 视频谱面可以借 YTSV 思路：抽帧 → 去重和行拼接 → OMR，再用同一视频的音轨做 AMT 交叉校验。目前没有商业先例。

### 训练数据策略
1. **MusicXML/MIDI 渲染成音频，加噪声、混响、录音条件增强**，作为主力训练数据。—— Songscription、AnthemScore（3000 个 MIDI 生成 250 万样本）
2. **增强 MIDI 模拟人类时值误差**，用来训练对齐或量化模型；**[推测]** 也可用来清洗真实"音频-乐谱"对。—— Klangio
3. **真实数据加自研标注工具**，人工标注数千份真实乐谱；把用户校对回答回流为标签。—— Soundslice
4. **"乐谱生成是 OMR 的资产"**，即合成渲染谱面图，同时要处理合成到真实的域差距。—— Magic LEMP/Newzik（WoRMS 2022）
5. 公有领域乐谱加付费授权的演奏数据。—— Songscription

### 校对交互
1. **置信度驱动的提问**：只问低置信项，预填猜测，用户确认或改正。—— Soundslice
2. **同值问题合并成一题，多选剔除错项**。—— Soundslice
3. **在原图上高亮可疑区域，问"要不要包含"**。—— Soundslice
4. **结构性问题单独成步**，例如谱表到乐器的链接和乐器命名，用逐行下拉加预填。—— Soundslice
5. **原图或原音频与结果并排、可开关**；SmartScore 有 side-by-side 视图和小节时值溢出提示。—— Soundslice、SmartScore
6. **扫描后立即回放作为粗校验**，加循环和点击定位。—— PlayScore 2
7. **"检测校正"与"内容编辑"分成两个模式**。—— Melodyne Note Assignment Mode
8. **频谱叠在钢琴键盘上加音符猜测**，变速不变调，带标签的循环和 marker，同时显示视频。—— Transcribe!、AnthemScore
9. **谱面和 piano roll 可切换**，照顾不识谱的用户。—— Songscription、Klangio、Ivory

### 输出与降级
1. **转谱前让用户提供先验**（乐器、调、拍号、速度、量化粒度、模式），能明显改善结果。—— Klangio Transcription Studio
2. **先评估输入质量，预测效果并提示用户**。—— Klangio（ICSM 2022 论文）
3. **明确限定支持范围**，例如只做独奏钢琴和原声吉他、多音算法需要手动开启；不支持的内容（如老式 ASCII tab）明说不处理。—— MuseScore Audio-to-Score、Melodyne、Soundslice
4. **对识别不了的符号宁可丢弃，也不输出错误语义**，例如 Sheet Music Scanner 直接声明不支持装饰音和力度。**[推测]** 更好的做法是降级为文本或标注保留，并在报告里列出来。
5. **输出 MusicXML 前做小节时值一致性检查**：三连音被识别成普通八分音符导致小节溢出，是 Soundslice、SmartScore、ScanScore 的共同失败模式。—— Scoring Notes 横评
6. **AMT 节奏是最弱环节**：要处理前奏静音、节拍漂移、rubato、摇摆和变拍子。建议允许用户手动 tap 下拍或设置弱起。—— AnthemScore 支持 tap downbeat；Klangio 的弱起只能整拍调整，被评测批评

---

## 七、不确定或没查到的
- forScore 是否有 OMR（倾向于没有）。
- NoteDigger、NoteDance 的现状。
- 国内产品的实际效果。
- EP3090385 的申请人：查到对应的 WO2015101908 申请人是 Tonara，不是 Organum。
- PlayScore、Newzik 的模型结构。
- ScoreCloud 2025–26 年的进展。
- MuseScore 的 PDF 导入在 2025 年后是否换了引擎：没有查到更新，所以只能说"截至查到的资料仍是 Audiveris"。
