# P0 OMR 实测(homr / copisteria)

在 `data/lines/` 的逐屏谱面图和 `data/gt/` 的干净渲染上跑 homr 与 copisteria,并在"音乐内容"层面与 ground truth 比较。结果与结论见 [RESULTS.md](RESULTS.md)。所有输入、引擎、权重和产物都在被 ignore 的 `data/` 下。

## 安装

两个引擎各装在独立 venv 里,不碰仓库根的 `pyproject.toml` / `uv.lock`。

```sh
cd data/envs

# homr(PyPI 包,CPU/onnxruntime;权重首次运行时从 github.com/liebharc/homr releases 下载,约 129 MB)
uv venv --python 3.12 homr
VIRTUAL_ENV=$PWD/homr uv pip install 'homr[cpu]'
homr/bin/homr --init

# copisteria(源码 clone 到 data/vendor,editable 安装;权重从 Hugging Face kobimusic/copista-28m 下载,约 123 MB)
git clone --depth 1 https://github.com/kobimusic/copisteria.git ../vendor/copisteria
uv venv --python 3.12 copisteria
VIRTUAL_ENV=$PWD/copisteria uv pip install -e ../vendor/copisteria huggingface_hub
cd ../vendor/copisteria && ../../envs/copisteria/bin/hf download kobimusic/copista-28m --include "*.pt" --local-dir models
```

`data/vendor/homr` 里另有 homr 源码 clone,只用于读代码,实际运行的是 PyPI 包。

## 运行

先在 `data/lines/<S>/measures.json` 记录每屏每个系统的起始小节号(GT 编号,人工核对)。

```sh
# 1. 跑引擎:三种输入条件 gt_render / video / video_2x
uv run --script experiments/p0/omr/run_omr.py --engine homr --sample <sample>...
uv run --script experiments/p0/omr/run_omr.py --engine copisteria --sample <sample>...

# 2. 评测脚本自检(GT 对自身应为 100%;删一个小节检验行内对齐)
uv run --script experiments/p0/omr/evaluate.py --sample <sample>... --selfcheck

# 3. 有 GT 样本的量化结果
uv run --script experiments/p0/omr/evaluate.py --sample <sample>...

# 4. 无 GT 的样本:输出行数、小节时值不满/溢出、耗时
uv run --script experiments/p0/omr/evaluate.py --sample <sample> --c-report

# 5. 次要口径:不计本地 data/gt/suspects.json(按样本 id 为键)里的 GT 疑似抄错小节(不改 GT 本身)
uv run --script experiments/p0/omr/evaluate.py --sample <sample>... --exclude-suspects
```

`video` 条件下两个引擎都有输出后(先跑哪个都行),`run_omr.py` 会检查每屏的 homr 结果:输出了多个 part,
或小节数与 copisteria 不同,且该屏检测到 ≥ 2 个系统(`make_pdf.py` 的系统检测)时,按系统裁开逐个重跑 homr,再按上下顺序接成一个 part。
只有每个系统都恰好 1 个 part、且合并后的小节数比整屏结果更接近 copisteria(整屏是多 part 的只要求不差)才采用,否则保留整屏结果;
触发了重跑的屏都会打印小节数和是否采用。整屏原始输出、裁图、各系统输出和记录(`log.json`,处理过的屏不重复跑)在
`data/omr/homr/video/<S>/systems/`。

`run_omr.py` 跳过已有输出的图,`--force` 重跑,`--only 001 <sample>-1` 只跑指定图。

## 输入条件

- `gt_render`:`data/gt/<S>-N.png`(MuseScore 300 dpi 整页渲染),RGBA 压到白底 RGB,整页输入。
- `video`:`data/lines/<S>/NNN.png` 原图,不裁剪、不拆系统(一屏多个系统也直接整屏输入;homr 结果可疑时才逐系统重跑,见上)。
- `video_2x`:同上,Lanczos 放大 2 倍。

## 产物

- `data/omr/<engine>/<cond>/<sample>/`:`NNN.png`(实际输入)、`NNN.musicxml`、`NNN.log`、`timing.json`(每张图一个进程的墙钟耗时,含模型加载);copisteria 另有 `NNN.reading.json`、`NNN.html`(查看器)和检测缓存。
- `data/omr/eval/results.json`、`details.json`(每个出错小节的漏识/多识音符)、`c_report.json`;`--exclude-suspects` 的结果在 `data/omr/eval/excl_suspects/`。
- 本地 `data/gt/suspects.json`(原 `gt_suspects.json`,已移出仓库):GT 与视频谱面不一致的小节(来自 AMT 实测并部分目检),按样本 id 为键,只用于次要口径。

## 评测口径(evaluate.py)

- 两边展开为音符事件 `(小节, 小节内起拍[四分音符], MIDI 音高, 时值)`。MusicXML 的 `<pitch>` 已是调号、小节内临时记号、谱号、八度线作用后的实际音高,所以直接比 MIDI 音高,不比拼写和调号。
- 延音线在同一评测单元(一屏/一页)内合并;装饰音、休止符不计;不区分左右手和声部。
- 小节对齐:每个输出文件对应 GT 一段连续小节;小节数相同则一一对应,否则用 Needleman-Wunsch(音高多重集 Dice 相似度)对齐,并统计"小节数不符单元"。
- 匹配:同一对齐小节内同音高、起拍差 ≤ 1/24 拍(口径一);口径二再要求时值差 ≤ 1/24 拍。
- 出错小节:GT 小节有任一音符未匹配,或对齐到它的输出小节有多余音符。
- 无 GT 样本的时值检查:每小节每个声部的时值和(不计 `print-object="no"` 的补位休止符)与引擎写出的拍号比较。
