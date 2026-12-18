# Replik

Replik 是一个从视频或录音制作钢琴谱的 agent skill，供个人学习使用。输入链接或本地文件，说明需要演奏 PDF、可编辑谱，还是核对已有转写。

## 选择输入和产出

| 输入 | 处理与产出 |
|---|---|
| 逐屏展示完整曲谱的视频 | 默认直接切行排成 A4 PDF，保留原谱的记法。支持整屏切换与上下两行交替更新 |
| 需要可编辑谱的同步视频 | 模型逐屏读谱写 MusicXML，用音轨交叉检查，再导入 MuseScore、渲染复核 |
| 只有钢琴演奏或录音 | 实验性初稿。听辨起音与节拍，可结合手部画面和 Transkun，再联合推断时值和声部 |
| 已有 MusicXML | 按原图或录音复核，报告存疑小节与时间 |

按实际需要使用能读图、听音或分析视频的模型。现有 [Astra 历史实测](docs/astra-results.md) 只覆盖当时的模型与样本。音频匹配率不能衡量谱子是否容易演奏。

流程见 [SKILL.md](SKILL.md)。下载问题见 [排障记录](references/download.md)，记谱见 [通则](references/notation.md) 和 [演奏转谱](references/performance.md)，验收见 [核对标准](references/verification.md)。

## 安装

把仓库 clone 下来,放进或链接到 agent 的 skills 目录,目录名用 `replik`:

```sh
git clone https://github.com/chai-yinfeng/Replik.git
ln -s "$PWD/Replik" <agent 的 skills 目录>/replik
```

在支持 skill 的客户端中调用 replik，例如“把这条链接里的钢琴谱拼成 PDF”或“只听这段音频，写出前八小节并标出不确定的地方”。

依赖:

- [uv](https://docs.astral.sh/uv/)、ffmpeg、yt-dlp
- Poppler（可选，用 pdftoppm 检视页面）
- MuseScore 4(可选):检查能否导入、生成 .mscz。不在常见位置时用 `--mscore` 或环境变量 `MSCORE` 指定

独立脚本保留自己的依赖声明。测试和回归共用仓库的 Python 3.13 环境，Transkun 和 PyTorch 单独安装。

## 单独使用脚本

```sh
uv run --script scripts/extract_lines.py video.mp4 -o out                       # 切行,写到 out/lines/
uv run --script scripts/make_pdf.py out/lines -o out/score.pdf                  # 排成 PDF
uv run --script scripts/check_score.py score.musicxml --audio video.mp4 -o review.md   # 核对 MusicXML
uv run --script scripts/check_analysis.py score.musicxml analysis.rntxt -o analysis-review.md   # 对照和声分析
```

## 测试与本地目录

在仓库根目录运行。uv 按 uv.lock 创建或复用 .venv，单元测试无需私人曲谱。

```sh
uv run --locked python -m unittest
```

[评测工具与 11 首全曲基线](docs/regression.md) 包含 MusicXML 逐小节对照、私有样本复跑和免改判定。

`data/` 只用于本地工作，首次使用按需创建。曲目 ID 对应来源清单的 TOML 表名。

| 路径 | 用途 |
|---|---|
| `data/sources.toml` | 每首曲目的标题、原视频 url、可选 alt_urls 和相对 data/ 的 reference 路径 |
| `data/references/chen-etudes/`、`data/references/animenz/`、`data/references/kapustin/`、`data/references/other/` | 参考谱副本，仅用于核对与评测 |
| `data/workspace/<曲目 ID>/` | 该曲的下载、切行、转写、渲染和最终交付文件 |
| `data/benchmarks/visual/`、`data/benchmarks/performance/` | 识谱与演奏转谱的基线、标注和评测记录 |

找谱时先看本地 `data/README.md`（若有）。曲目目录只展示当前选定版的 PDF、MuseScore 和 MusicXML。尚未核完的演奏转写要注明待校订。保留来源、参考谱、人工校订和评测记录。旧候选谱及可再生缓存按用户的清理授权处理。根目录的 `references/` 是 skill 的说明文档。

## 实测与维护

- 已验证范围见 [路线与实测](docs/roadmap.md)，对照方法见 [Animenz 样本](docs/animenz.md)。
- 早期的 OMR + 音频融合路线已停止,代码、实测记录和调研文档在支线 [`archive/omr-fusion`](https://github.com/chai-yinfeng/Replik/tree/archive/omr-fusion)。

## 数据与使用范围

本地验证材料放在 Git 忽略的 `data/`。只处理有权使用的内容，遵守来源平台的使用条件，不对外分发私人谱面。脚本在本机处理文件，使用在线模型时，选取的画面或音频可能发送给模型服务。不要提交媒体、凭据、签名链接或含个人路径的日志。
