# Replik

本地扒谱工具,做成一个 agent skill:把曲谱同步视频(画面里逐屏显示印刷谱面)转成 PDF 或可编辑的 MuseScore 谱。仅本人学习使用,不传播产出的谱面。

名字由来:Replik,复制品;借用 ヨルシカ 专辑《盗作》的概念。

## 两种产出

- **PDF**(演奏用,默认):脚本从视频里切出每一行谱,排成 A4。支持整屏切换和半屏交替两种版式。
- **MuseScore 谱**(编辑、和声分析用):由 GPT-6.3 Astra 看画面读谱、写 MusicXML,再由脚本独立核对,列出待复核的小节。只支持这一个模型,实测结果见 [docs/astra-results.md](docs/astra-results.md)。可选再写一份 RomanText 和声分析,由脚本对照谱面拼写。

什么算对、怎么查见 [references/verification.md](references/verification.md),记谱通则见 [references/notation.md](references/notation.md)。

只有演奏画面、没有谱面的视频不支持,实测只能出草稿。

## 安装

把仓库 clone 下来,放进或链接到 agent 的 skills 目录,目录名用 `replik`:

```sh
git clone https://github.com/chai-yinfeng/Replik.git
ln -s "$PWD/Replik" <agent 的 skills 目录>/replik
```

Codex App、CLI 等能跑 GPT-6.3 Astra 并支持 skill 的地方都可以用。然后把视频链接或文件交给 agent,说明要 PDF 还是 MuseScore 谱。流程见 [SKILL.md](SKILL.md)。

依赖:

- [uv](https://docs.astral.sh/uv/)、ffmpeg、yt-dlp
- MuseScore 4(可选):检查能否导入、生成 .mscz。不在常见位置时用 `--mscore` 或环境变量 `MSCORE` 指定

Python 依赖写在脚本里,由 uv 自动安装。核对录音时会另外下载 Transkun 和 PyTorch。

## 单独使用脚本

```sh
uv run --script scripts/extract_lines.py video.mp4 -o out                       # 切行,写到 out/lines/
uv run --script scripts/make_pdf.py out/lines -o out/score.pdf                  # 排成 PDF
uv run --script scripts/check_score.py score.musicxml --audio video.mp4 -o review.md   # 核对 MusicXML
uv run --script scripts/check_analysis.py score.musicxml analysis.rntxt -o analysis-review.md   # 对照和声分析
```

## 其他

- 路线、现状和未决问题见 [docs/roadmap.md](docs/roadmap.md)。
- 早期的 OMR + 音频融合路线已停止,代码、实测记录和调研文档在支线 [`archive/omr-fusion`](https://github.com/chai-yinfeng/Replik/tree/archive/omr-fusion)。

## 版权提示(知情用,不构成法律意见)

在售乐谱通常叠了多层权利(原作、编曲、部分法域的版式权)。从视频提取他人在售的编曲谱面属于复制;个人学习使用在多数法域风险较低但各地规定不同(如德国对乐谱私人复制有特别限制),一旦分发风险明显上升。下载视频本身还可能违反平台条款。脚本全部在本地处理;由模型读谱或检查页面时,会把画面(以及可能的音频)交给 OpenAI。工具不内建分享。
