# 调研:场景二 音频 → 曲谱(开源 AMT)

> 调研日期 2026-12-05。由调研 agent 联网整理,关键结论尚未经本地实测复核。

仓库的 license、最近 commit 和 release 用 `gh api` 实时查到,论文数字取自原文。**[已查证]** 表示本次在原文或仓库里亲眼看到;**[记忆/推测]** 表示没有复核,或者是我的推断。

**最重要的发现:** Kyutai 和 Mirelo 在 2026 年发布了 MuScriptor。它把"多乐器转录 → beat_this 节拍 → 量化 → MuseScore 4 排版 → MusicXML/PDF"串成了完整的开源产品,代码 MIT,权重 CC BY-NC 4.0。它基本就是用户设想的链路,而且已经跑通。下文多处以它为参照。

---

## 1. audio → MIDI:开源模型现状

### 1.1 对比表

| 项目 | 仓库 / license | 活跃度 | 乐器范围 | 区分声部 | 公开指标 | 本地运行 |
|---|---|---|---|---|---|---|
| **MuScriptor**(Kyutai+Mirelo, 2026) | [muscriptor/muscriptor](https://github.com/muscriptor/muscriptor):代码 MIT,**权重 CC BY-NC 4.0**(需在 HF 登录并接受协议) | 很活跃,最后 commit 2026-11-29,约 2.1k star | 36 个乐器子类(MT3_FULL_PLUS 分类),含钢琴、吉他、贝斯、鼓、人声、铜管等 | 是,并且可以指定只转哪些乐器 | 内部测试集 Multi F1 47.8,YourMT3+ 为 21.9。PHENICX-Anechoic(管弦乐)Multi F1 25.7,YourMT3+ 为 12.2。Bach10 Multi F1 34.7 | 只有 decoder 的 Transformer,三档:small 103M / medium 307M / large 1.4B。small 可以纯 CPU 跑,Apple Silicon 走 MPS,`uvx muscriptor serve` 起本地 Web UI |
| **YourMT3+**(QMUL, MLSP 2024) | [mimbres/YourMT3](https://github.com/mimbres/YourMT3):代码 GPL-3.0;权重 license **不确定** | 最后 commit 2024-11-29,基本停更 | 多乐器、人声、鼓 | 是(multi-channel decoder) | Slakh Multi F1 74.84(MT3 为 62),URMP Multi F1 67.22,MusicNet-EM 弦乐 onset 91.3、管乐 83.5,MAESTRO onset 96.98,GuitarSet 91.65 | 需要 GPU |
| **MT3**(Google Magenta) | [magenta/mt3](https://github.com/magenta/mt3):Apache-2.0 | 只有 Google 内部的自动化提交,没有实质更新 | 多乐器 | 是 | Slakh Multi F1 约 62,URMP Multi F1 约 59 | T5X/JAX 生态,部署麻烦 |
| **MR-MT3** | [gudgud96/MR-MT3](https://github.com/gudgud96/MR-MT3):MIT | 2024-07 起停更 | 同 MT3 | 是,主要改进是减少"乐器串台"(leakage) | 摘要里没有给数字 | 同 MT3 |
| **Transkun V2**(Yan & Duan, ISMIR 2024) | [Yujia-Yan/Transkun](https://github.com/Yujia-Yan/Transkun):MIT;`pip install transkun` | 2024-11 起无提交,但实现稳定 | 只做钢琴,含踏板 | — | MAESTRO v3:onset F1 **98.32**,onset+offset **93.48**,+velocity 92.94 | 12.9M 参数,CPU 也能跑。随包附带的权重是"不按踏板延长音符"的版本 |
| **hFT-Transformer**(Sony, ISMIR 2023) | [sony/hFT-Transformer](https://github.com/sony/hFT-Transformer):代码 MIT,**权重 CC BY-NC-SA 4.0**(因为用 MAESTRO 训练) | 2026-10 补了 license 说明 | 只做钢琴 | — | MAESTRO v3:onset 97.44,onset+offset 90.53 | 5.5M 参数 |
| **ByteDance piano_transcription**(Kong et al.) | 训练仓库 [bytedance/piano_transcription](https://github.com/bytedance/piano_transcription) 已 archived、没有 license;推理包 [qiuqiangkong/piano_transcription_inference](https://github.com/qiuqiangkong/piano_transcription_inference) 是 MIT | 推理包 2026-11 仍有提交 | 钢琴,含踏板 | — | MAESTRO onset F1 约 96.7(**[记忆]**) | 20M 参数,CPU 可跑 |
| **Aria-AMT**(EleutherAI) | [EleutherAI/aria-amt](https://github.com/EleutherAI/aria-amt):Apache-2.0 | 2025-12 | 钢琴,重点是对不同音色和录音质量的鲁棒性 | — | 见第 3 节的 Dual Evaluation:配 MuseScore 时"回放相似度"排第一 | 需要 GPU(seq2seq) |
| **basic-pitch**(Spotify) | [spotify/basic-pitch](https://github.com/spotify/basic-pitch):Apache-2.0 | 最后 release 是 v0.4.0(2024-08) | 不区分乐器,适合单一有音高的声源,带 pitch bend | 否 | frame F1:MAESTRO 0.577,GuitarSet 0.827,Slakh-stem 0.502(数字取自 Harmonica 论文) | 16.8K 参数,极轻 |
| **NeuralNote** | [DamRsn/NeuralNote](https://github.com/DamRsn/NeuralNote):Apache-2.0 | 很活跃,v2.2.1 发布于 2026-11-29,新增 Linux 构建 | 封装 basic-pitch 的 VST3/AU 插件和独立 App | 否 | 同 basic-pitch | 本地 CPU |
| **Omnizart** | [omnizart](https://github.com/Music-and-Culture-Technology-Lab/omnizart):MIT | v0.6.3(2026-05) | 钢琴、多乐器、人声、鼓、和弦、节拍 | 部分区分 | MusicNet note F1 约 66.6(2021 年的数字) | 较老,TF 生态 |
| **Timbre-Trap**(Sony, ICASSP 2024) | [sony/timbre-trap](https://github.com/sony/timbre-trap):MIT | 2024-05 起停更 | 不区分乐器,低资源设定(只用 URMP 的 35 首训练) | 否 | 与同类不区分乐器的方法相当 | 研究原型,不推荐做产品 |
| **Harmonica**(BandLab, 2026) | 论文 [2609.04640](https://arxiv.org/html/2609.04640),**没有找到代码仓库和 license** | — | 不区分乐器 | 否 | X-large 的 frame F1:MAESTRO 0.922,GuitarSet 0.898,URMP-stem 0.934,Slakh-stem 0.877。全面超过 basic-pitch | 26K 到 15M 参数,在 iPhone 上可实时 |
| **timbreAMT**(2025/2026) | [madderscientist/timbreAMT](https://github.com/madderscientist/timbreAMT):Apache-2.0 | 2026-04 | 小编制,用音色聚类来分声部 | 是(无监督聚类) | 按音色分开的 F:BACH10 四声部混合 72.7,URMP 三声部混合 60.0 | 很轻,可在浏览器里跑 |

各行来源:MuScriptor 的[论文](https://arxiv.org/html/2607.08168v1)和 README;[YourMT3+ 论文](https://arxiv.org/html/2407.04822v3);[Transkun V2 论文](https://arxiv.org/pdf/2404.09466),表 2;[Harmonica](https://arxiv.org/html/2609.04640);[timbreAMT 论文](https://arxiv.org/html/2509.12712v4);[MR-MT3](https://arxiv.org/abs/2403.10024);[Timbre-Trap](https://arxiv.org/abs/2309.15717);[Aria-AMT 相关论文](https://arxiv.org/pdf/2402.01424)。

### 1.2 要点

- **[已查证]** 钢琴转录已经接近饱和。MAESTRO 上 onset F1 约 98,onset+offset 约 93(Transkun V2)。但 MAPS 这种分布外数据会明显下降,Transkun 论文自己也说 MAPS 的标注有系统偏差。
- **[已查证]** 多乐器转录:直到 2026 年中,YourMT3+ 还是开源 SOTA;之后被 MuScriptor 大幅超越。两者的数字不完全可比,MuScriptor 的主要对比是它自己的内部测试集,没有报 Slakh、URMP 和 MusicNet。
- **[已查证]** 2025 AMT Challenge(NeurIPS 2025 的竞赛,测试集是新写的 76 首短曲、8 种乐器、每首最多 3 件,音频是合成的):8 支队伍里只有 2 支超过 MT3 baseline。结论是复音和音色变化仍是主要难点。[2603.27528](https://arxiv.org/pdf/2603.27528)
- **[已查证]** 基于音频大模型或 tokenizer 的路线:MuScriptor 的做法是"大规模合成数据(145 万个 MIDI 用 250+ 套 soundfont 渲染)+ 1.1 万小时真实对齐数据 + GRPO 式强化学习后训练"。从消融看,加入真实数据带来的提升最大:Multi F1 从 16.2 升到 41.6。SheetSage-A2S 用 MuQ 预训练特征。没有找到直接拿通用音频 LLM(如 Gemini、Qwen-Audio)做 note-level 转录且有竞争力的开源工作。**[推测]** 目前这条路不可行。
- **License 风险 [已查证]**:MAESTRO 是 CC BY-NC-SA,所以多数钢琴模型的权重实际上是非商用(hFT 明说了)。MuScriptor 权重是 CC BY-NC。madmom 的模型文件也是 CC BY-NC-SA。用户个人自用不受影响,但以后要开源分发或商用时会被卡住。

---

## 2. 音源分离作为前置步骤

| 项目 | 状态 |
|---|---|
| **Demucs / HTDemucs v4** | Meta 的原仓库已 archived。作者在 [adefossez/demucs](https://github.com/adefossez/demucs) 维护(MIT),README 明说"不再积极开发"。分 4 轨(vocals/drums/bass/other),另有 6 轨版加了 piano 和 guitar。MUSDB HQ 上 SDR 9.0 |
| **BS-RoFormer / Mel-RoFormer** | 当前流行音乐分离的主力。[lucidrains/BS-RoFormer](https://github.com/lucidrains/BS-RoFormer) 是 MIT。原论文用 MUSDB18HQ 加 500 首额外歌曲训练,平均 SDR 11.99([2310.01809](https://arxiv.org/html/2310.01809v1)) |
| **Music-Source-Separation-Training(ZFTurbo)** | [仓库](https://github.com/ZFTurbo/Music-Source-Separation-Training),MIT,2026-12-02 仍在更新,是社区训练和推理的事实标准。它的预训练模型列表基本只有 vocals/drums/bass/other、piano、guitar 这类流行音乐轨道 |
| **MVSEP** | 网站服务。有 Bowed Strings、Wind、Brass、Woodwind 等管弦相关模型:Wind SDR 从 7.22 升到 9.82,Bowed Strings SDR 从 3.84 升到 5.41([mvsep algorithms](https://mvsep.com/en/algorithms?page=2),[news](https://mvsep.com/news/64),都是自报数字)。这些管弦模型的权重是否公开**不确定**,大概率只能在网站上用 |
| **Spleeter** | MIT,最后 release 是 v2.3.0(2021),已过时 |
| **Open-Unmix** | MIT,2024 年起停更,已过时 |

**"先分离再逐轨转录" 与 "直接多乐器转录" 的对比:**
- **[已查证]** 没有找到用 Demucs 或 RoFormer 加转录器、和 MT3 系直接对比的系统性公开实验。多篇论文引用 Tamer et al. 2023 的结论:级联会累积误差,效果不理想(转引自 [2509.12712](https://arxiv.org/html/2509.12712v4))。Jointist 和 Cerberus 走的是分离与转录联合训练的路线。
- **[已查证]** 一个相关数据点:YourMT3+ 在人声转录上,先做人声分离的 onset F1 是 71.60,不分离是 70.59,提升很小。
- **[推测]** 对流行乐队(人声、鼓、贝斯、钢琴、吉他),分离对于"挑出单轨、用专用转录器"仍然有用,比如分出钢琴轨后交给 Transkun。但 MuScriptor 这类直接多乐器转录已经能区分乐器,分离的收益会被压缩。

**古典管弦乐的可行性:**
- **[已查证]** 有 SynthSOD(47 小时合成的管弦乐多轨数据)和 The Spheres(真实的管弦乐多轨录音)。X-UMX baseline 在 URMP 上的 SDR 普遍很低([2409.10995](https://arxiv.org/abs/2409.10995),[2511.21247](https://arxiv.org/pdf/2511.21247))。
- **[已查证]** 用乐谱辅助分离(score-informed)时,从合成数据迁移到真实录音的泛化很差;只用乐谱生成 mask 的变体泛化更好([2503.07352](https://arxiv.org/abs/2503.07352))。但在扒谱场景里,没谱正是问题所在。
- **[推测]** 同族乐器(小提琴 I/II、中提琴)目前不能可靠分离。最多分到"弦乐 / 木管 / 铜管"这种组级别,而且 SDR 只有 5 到 10 dB。

---

## 3. MIDI → 可读谱面

### 3.1 工具对比

| 项目 | 开源 / license | 能做什么 | 效果 |
|---|---|---|---|
| **MuseScore 4 自带 MIDI 导入** | GPL | 量化、声部分配、拼写都靠启发式规则 | ASAP 上 MUSTER 平均错误率 **23.35%**,对比中最差(DuET 论文表 2);不过"回放相似度"导向时表现最好 |
| **music21** | [BSD-3](https://github.com/cuthbertLab/music21),活跃 | 工具库:量化、调性分析、导出 MusicXML | Dual Evaluation 里作为三个 MIDI→谱面方案之一参评 |
| **partitura** | [Apache-2.0](https://github.com/CPJKU/partitura),活跃 | 带 `pitch_spelling`、`key_identification`、`voice_separation`、`meter`、`note_array_to_score` 模块 | 是规则和经典算法的工具箱,适合当后处理组件。缺少端到端的效果数字 |
| **PM2S**(Liu, Kong, Morfi, Benetos, ISMIR 2022) | [cheriell/PM2S](https://github.com/cheriell/PM2S),MIT,2024 年起停更 | 用神经网络做节拍/小节追踪,再做量化、拍号、调号、左右手分配 | ASAP 上 MUSTER 平均 **28.04%** |
| **HMM(Shibata et al.)** | — | 统计方法 | ASAP 上 MUSTER 平均 13.95% |
| **MIDI2ScoreTransformer**(Beyer & Dai, ISMIR 2024) | [仓库](https://github.com/TimFelixBeyer/MIDI2ScoreTransformer)**没有 LICENSE 文件**(法律上默认保留所有权利),权重在 Releases 里,依赖作者 fork 的 music21 和 MuseScore | 端到端输出 MusicXML token,包括颤音记号、符干方向等细节 | ASAP 上 MUSTER 平均 **11.30%**。只在 ASAP 古典钢琴上训练 |
| **DuET**(Zeng & Wang, NUS, 2026-10) | [wei-zeng98/DuET](https://github.com/wei-zeng98/DuET),MIT,有代码、权重和 demo | note 级 PM2S 和 frame 级节拍/强拍追踪联合建模。完整链路是 Transkun v2 → DuET → MuseScore 4,音高拼写和 beaming 交给 MuseScore | ASAP 上 MUSTER 11.22%,比 Beyer 略好。在流行钢琴数据 Gangqinpu 上从 6.56% 降到 **3.64%**。漏音和多音率仍偏高 |
| **Transformer 节奏量化**([2604.22290](https://arxiv.org/html/2604.22290)) | — | 在已知节拍的前提下量化 | 只读到摘要级别 |
| **performance MIDI 节拍追踪**([2507.00466](https://arxiv.org/html/2507.00466v1)) | — | 节拍和强拍追踪 | — |
| **实时 PM2S**([2611.38049](https://arxiv.org/html/2611.38049)) | — | 在线(实时)版本 | — |

来源:[DuET 论文](https://arxiv.org/pdf/2610.21467)表 2(ASAP 基线数字转引自 Beyer & Dai);[Beyer & Dai](https://arxiv.org/abs/2410.00210)。

**音频侧的节拍追踪:**
- [beat_this](https://github.com/CPJKU/beat_this)(ISMIR 2024):代码和权重都是 **MIT**,不需要 DBN 后处理,MuScriptor 也在用。首选。
- madmom:代码 BSD,**模型 CC BY-NC-SA**。
- BeatNet:CC-BY-4.0。

### 3.2 端到端 audio → score(钢琴为主)

- **Rubato**(Tamer、Ebert、Yang、Smith;NeurIPS 2026;[2605.24291](https://arxiv.org/html/2605.24291)):Conformer 加 Transformer,输出自定义文本格式 InterMo,带时间戳。在 Dual Evaluation 里 OMR-NED 为 **72.30**,最好的级联方案 Transkun + MIDI2ScoreTransformer 是 86.61。作者称即使给级联方案喂真值 MIDI,Rubato 仍然更好。**代码和权重"将在发表时发布",本次在 GitHub 没有搜到。** 论文本身是 CC BY-NC-ND。
- **Piano-A2S**(Zeng et al., IJCAI 2024):输出 \*\*kern,分层解码小节级和音符级信息,第一个在真实录音上评测的端到端方案。
- **Learned musical-time coordinate**(Wang & Huang, NTU, [2610.29928](https://arxiv.org/pdf/2610.29928)):解决"整首曲子切分和拼接"的问题,输出 \*\*kern token。没有看到代码。
- **SheetSage2Kern**([2608.06165](https://arxiv.org/abs/2608.06165)):在弦乐四重奏数据 Quartets 上符号错误率 SER **4.98%**(此前 SOTA 15.3%),流行乐上 20.92%。代码、数据和模型都在 [Multimodal-Music-Research-Lab/SheetSage2Kern_model](https://github.com/Multimodal-Music-Research-Lab/SheetSage2Kern_model)。**[推测]** Quartets 数据大概率是合成音频,真实录音上的效果要打折。
- **跨模态统一翻译**(Jung, Donahue, Jeong 等,[2505.12863](https://arxiv.org/abs/2505.12863)):一个模型统一乐谱图像、符号谱、MIDI 和音频之间的互转。没有确认代码是否公开。

### 3.3 Dual Evaluation 的关键结论

来源:[2608.04511](https://arxiv.org/html/2608.04511v2)。作者用 8 个 audio→MIDI 模型(MT3、basic-pitch、ByteDance、Transkun、Aria 等)乘 3 个 MIDI→谱面方案(music21、MuseScore、M2ST)组成 24 条流水线。

- **[已查证]** "谱面像不像原谱"和"回放像不像原演奏"这两个目标会选出不同的系统,而**选哪个 MIDI→谱面方案决定了偏向哪一边**:M2ST 偏谱面准确,MuseScore 偏回放保真。
- **[已查证]** 只评测了西方古典钢琴。

---

## 4. LLM 在这条链路里的角色

- **[已查证]** 没有找到用通用 LLM 做 "performance MIDI → 规范谱面"(量化、声部整理)的成熟研究或项目。现有工作都是专用的 seq2seq 小模型(M2ST、DuET、Rubato)。
- **[已查证] 通用 LLM 读写符号谱的能力:**
  - ABC-Eval([2509.23350](https://arxiv.org/pdf/2509.23350))和 LilyBench([2606.08722](https://arxiv.org/pdf/2606.08722))都显示:LLM 零样本就能写出能编译的 LilyPond/ABC,但**结构理解类任务仍然困难**。
  - HMU-Bench 发现用 LLM 打分会漏掉八度错误。
  - **[推测]** 让 LLM 直接整理几百上千个音符事件不可靠,适合当"规则和参数的编排者",而不是"逐音符的改写者"。
- **符号音乐专用模型:**
  - **NotaGen**:MIT,[ElectricAlexis/NotaGen](https://github.com/ElectricAlexis/NotaGen),2025-04 起停更。做古典乐谱生成(ABC),**不是整理或改编工具**,作者也承认管弦乐生成偏弱。
  - **ChatMusician**、**MuseCoco**:MuseCoco 属于 microsoft/muzic,已 archived。偏生成,不适合拿来"在给定音符上做规范化"。
  - **CLaMP 3**:跨模态检索和打分模型,Dual Evaluation 把它当作评测指标之一。
- **[已查证] 钢琴缩编(reduction)专项:**
  - BERT 半监督缩编([2512.21324](https://www.themoonlight.io/en/review/towards-practical-automatic-piano-reduction-using-bert-with-semi-supervised-learning),2025-12):在专业钢琴家评分中优于规则基线。没看到代码。
  - "Unifying Symbolic Music Arrangement"([2408.15176](https://arxiv.org/html/2408.15176)):一个模型同时做乐队编配、钢琴缩编和鼓编配。
  - 难度可控的视奏谱生成:[2509.16913](https://arxiv.org/pdf/2509.16913)。
  - **[推测]** 钢琴缩编和"可演奏化"在学术上有原型,但还没有开源可用的成熟工具,是明显的空白。

---

## 5. 管弦乐与多乐器:能力边界

- **[已查证]** 最接近"真实管弦乐"的公开数字来自 MuScriptor:PHENICX-Anechoic(无混响的管弦乐录音)Multi F1 **25.7**;Dagstuhl ChoirSet(合唱)Multi F1 只有 11.5。frame F1 还行(74.6 / 80.7),也就是说**音高大致能听出来,但"哪件乐器、什么时候开始和结束"错得很多**。
- **[已查证]** YourMT3+ 的局限:在 RWC-Pop 上,除钢琴、贝斯、人声、鼓以外的乐器 F1 低于 10%;有八度错误;用移调增强训练的模型在分布外音频上会整体偏移半音。
- **[已查证]** 小编制:URMP(室内乐)Multi F1 约 67(YourMT3+);Bach10 四声部用音色聚类可到约 73(timbreAMT)。
- **能力分级 [推测,基于以上数字]:**
  - **人工小修即可用**:独奏钢琴(节拍清晰、风格不太自由的曲子)、单旋律乐器、节奏规整的流行乐队的主要声部(贝斯、鼓、钢琴、主旋律)。
  - **能拿到可用的草稿,但需要大量修改**:弦乐四重奏、木管五重奏这类 2 到 5 声部室内乐,以及 rubato 很重的浪漫派钢琴。
  - **基本不可用**:完整管弦乐要求"按乐器分谱、声部正确"。现实的目标应降为"把总谱缩成钢琴谱或和声骨架",也就是不区分乐器、只要音高和节奏,再人工编配。

---

## 6. 评测与数据集

| 数据集 | 内容 | 用途 |
|---|---|---|
| MAESTRO v3 | 约 200 小时钢琴音频与 MIDI 精确对齐,CC BY-NC-SA | 钢琴 audio→MIDI 的主基准 |
| MAPS | 合成和 Disklavier 钢琴 | 分布外测试;标注有系统偏差(Transkun V2 论文) |
| Slakh2100 | 合成的多轨流行乐 | 多乐器转录 |
| MusicNet(含 EM 修正版) | 古典室内乐,11 类乐器 | 弦乐和管乐转录。原版标注质量差,建议用 EM 版 |
| URMP | 2 到 5 声部室内乐,分轨录制 | 小编制与分离 |
| GuitarSet | 吉他 | 吉他转录 |
| ASAP / (n)ASAP | 古典钢琴:performance MIDI + MusicXML + 节拍标注 | PM2S 的主基准,**几乎是唯一的公开配对数据**(ISMIR 评审意见) |
| ACPAS | 古典钢琴:音频、performance MIDI 与谱面对齐 | A2S 和 PM2S。具体规模**[记忆]**没有复核 |
| 新出现的 | SynthSOD、The Spheres(管弦分离);Gangqinpu(流行钢琴的音频、MIDI、谱面,**尚未公开**);SheetSage-A2S(61 小时流行乐 A2S,已公开);PHENICX-Anechoic、Bach10、Dagstuhl ChoirSet | 各自对应上文 |

**谱面级指标:**
- **MUSTER**:基于编辑距离,分项给出音高、漏音、多音、onset、offset 错误率,PM2S 系列都用它。
- **ScoreSimilarity**:分项给出漏音、多音、时值、谱表分配错误。
- **MV2H** **[记忆]**。
- **OMR-NED**:OMR 领域借来的归一化编辑距离。
- **SER**:\*\*kern token 的符号错误率。
- **CLEWS**:回放相似度。Dual Evaluation 发现它与人耳评分相关性最好,而且计算最便宜。

---

## 7. 借鉴点与空白

**完整开源链路:**
1. **MuScriptor 是目前做得最好、最完整的。** 流程是:多乐器转录 → beat_this 测节拍、拍号和小节线(不稳定的速度会写入 tempo map)→ 可选量化(`--quantize --grid`、`--fill-gaps`、`--beat-scale` 修正半速或倍速)→ MuseScore 4 排版,输出 `score.musicxml`、总谱 PDF、分谱 PDF,弦乐器还有 TAB。有 Web UI,可以手动校正 BPM、拍号和第一个强拍。README 也承认:**rubato(自由速度)录音"明显更差"**。
2. **DuET** 是钢琴专用的完整 A2S demo:Transkun v2 → DuET → MuseScore 4。
3. 其他 GitHub 项目(polyscribe、ScoreGen、mp3-to-sheet 等)基本都是个人作品,在 Omnizart 或 basic-pitch 之上套一层壳,不值得参考。
4. 商用产品(AnthemScore、Klangio 等)见 commercial.md。

**整条链路仍缺的环节 [推测,基于上面的证据]:**
- **乐器感知的 PM2S**:现有 PM2S 和端到端 A2S 几乎都只做钢琴。多乐器的量化、声部和分谱整理没有学习型方案;MuScriptor 也只是"规则量化 + MuseScore"。
- **rubato 和古典表情处理**:节拍追踪在自由速度下仍是主要瓶颈。
- **人在回路的校正 UI**:改节拍网格后能整首重新量化、一键修正八度或半音整体偏移。MuScriptor 只开了几个参数。
- **缩编与可演奏化**:从总谱到钢琴缩编、按难度简化,没有可用的开源工具。
- **训练数据**:配对的"演奏 ↔ 谱面"数据集中在古典钢琴(ASAP),流行乐和其他乐器几乎没有。
- **评测**:单一指标会误导,至少要同时看谱面相似度和回放相似度两个维度。

---

## 结论与建议

| 档位 | 当前最可行的开源组合 | 预期质量 | 最大风险 |
|---|---|---|---|
| **独奏钢琴** | 音频 → **Transkun V2**(MIT,CPU 可跑)→ **DuET**(MIT)或 **MIDI2ScoreTransformer**(没有 license,个人用可以)→ MuseScore 4 导出 MusicXML。备选:直接用 MuScriptor `--format sheets`。关注 Rubato 是否开源 | 音符层面接近完美(onset F1 约 98)。谱面层面 MUSTER 错误率约 11%(古典)到 4%(流行),属于"小修可用"。**[推测]** 流行、新世纪这类节拍规整的曲子效果最好 | rubato 和自由速度会让节拍网格崩掉;踏板与音符时值的约定不同(Transkun 自带权重不按踏板延长);左右手和声部分配仍要人工 |
| **单旋律乐器**(人声、小提琴、长笛、吉他单音) | basic-pitch / NeuralNote 或 Harmonica(不区分乐器,没找到代码),也可以用 MuScriptor → beat_this 测节拍 → 量化 → MuseScore。人声先用 BS/Mel-RoFormer 分离(MSST 仓库) | 音高可靠;时值和装饰音(滑音、颤音、pitch bend)需要整理。**[推测]** 节奏规整时"小修可用" | 揉弦和滑音会被拆成多个音符,或者产生半音误判;单旋律的谱面规范化反而缺专用模型,只能靠规则量化 |
| **小编制**(乐队、弦乐四重奏) | **MuScriptor medium/large**(区分乐器)。流行乐队可以先用 RoFormer/HTDemucs 6 轨分出钢琴和吉他,再交给专用模型。弦乐四重奏可以试 SheetSage2Kern(\*\*kern 输出,转 MusicXML) | 流行乐队的主声部(鼓、贝斯、钢琴、主唱)是可用草稿;室内乐 Multi F1 约 35 到 67,**需要大量修改**,乐器分配和声部归属是主要错误 | 同族乐器串台(小提琴 I/II、中提琴);不同数据集上指标波动很大;MuScriptor 权重是 CC BY-NC |
| **管弦乐** | MuScriptor 拿到"不区分乐器的音高与节奏骨架",或者用 Harmonica/basic-pitch 风格的不区分乐器转录,再**人工做钢琴缩编**。MVSEP 的组级分离(弦乐、木管、铜管)只能辅助听辨,不建议串进自动链路 | 按乐器分谱的结果**基本不可用**(PHENICX Multi F1 约 26);作为"钢琴缩编草稿"的参考**[推测]** 勉强有价值 | 同族乐器无法分离;混响和真实录音与合成训练数据之间的差距;没有可用的自动缩编工具 |

**对用户路线的判断:**
- 用户设想的"频谱 → MIDI → 量化整理 → MusicXML"仍是主流,而且 **MuScriptor 已经把这条路走通了**。
- 学术前沿正在转向**端到端 audio→score**(Rubato、Piano-A2S、SheetSage2Kern)。在钢琴上,端到端的谱面准确度已经明显超过级联方案,但代码还不完全开放。
- "MIDI → 可读谱面"确实是最脏的一步。现有学习型方案**只覆盖钢琴**,多乐器场景只能靠规则加 MuseScore。如果要做差异化,这里和"人在回路的校正、缩编"是最大的空白。
- **建议下一步**:先在本地实测 MuScriptor(`uvx muscriptor transcribe --format sheets`),以及 Transkun + DuET 两条链路,用用户自己的目标曲目看真实质量,再决定是"在 MuScriptor 之上做整理和交互层"还是自研。
