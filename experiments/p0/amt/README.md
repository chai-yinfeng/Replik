# P0 音轨小实验:钢琴 AMT 能否按行对上谱面音高

对比 Transkun V2 与 ByteDance piano_transcription_inference,把视频音轨转成 MIDI,
再按"每屏谱面的显示时间窗"与 ground truth 比较音高。结论与数字见 `RESULTS.md`。

所有输入与产物都在被 git 忽略的 `data/` 下。

## 安装(各自独立的 venv,不动仓库根的 pyproject.toml / uv.lock)

```sh
# Transkun V2(PyPI transkun 2.0.1,权重 2.0.pt 约 56MB 随包附带)
uv venv -p 3.12 data/envs/transkun
VIRTUAL_ENV=data/envs/transkun uv pip install transkun "setuptools<81"
# transkun 的 CLI 还在 import pkg_resources,setuptools>=81 已移除它,所以要钉版本

# ByteDance piano_transcription_inference(PyPI 0.0.6)
uv venv -p 3.12 data/envs/piano_transcription_inference
VIRTUAL_ENV=data/envs/piano_transcription_inference uv pip install piano_transcription_inference torch audioread
# 包没有声明 torch 依赖,需手动装。权重(约 172MB)从官方 Zenodo 记录 4034264 下载到 venv 旁:
mkdir -p data/envs/piano_transcription_inference/weights
curl -L -o "data/envs/piano_transcription_inference/weights/note_F1=0.9677_pedal_F1=0.9186.pth" \
  "https://zenodo.org/record/4034264/files/CRNN_note_F1%3D0.9677_pedal_F1%3D0.9186.pth?download=1"
```

兼容性补丁(都在 `run_bytedance.py` 里,不改动安装的包):

- torch>=2.6 的 `torch.load` 默认 `weights_only=True`,旧 checkpoint 读不了,运行时改为 `False`。
- 包自带的 `load_audio` 用到 librosa<1.0 的内部 API(`librosa.core.audio`),改用 `librosa.load` 读成 16kHz 单声道。

## 运行(在仓库根)

```sh
# 1. 转录(CPU),MIDI 写到 data/amt/<engine>/<K>.mid,stdout 打印 "TIME ..." 耗时
sh experiments/p0/amt/run_transkun.sh <sample>...
data/envs/piano_transcription_inference/bin/python -I experiments/p0/amt/run_bytedance.py <sample>...

# 2. 音轨性质粗查(静音、电平、立体声相关、尾部包络)
uv run --script experiments/p0/amt/audio_probe.py <sample>...

# 3. 有 GT 的样本评测(口径一/二、移调、整曲对照、错误分析、模拟检错),写 data/amt/results.json
uv run --script experiments/p0/amt/evaluate.py <sample>... --sim-seeds 20

# 4. 无 ground truth 的样本:每行音符数分布、两模型一致度、指定行(如华彩段)的音域走向
uv run --script experiments/p0/amt/c_analysis.py <sample> --lines <行号>...
```

## 输入

- `data/audio/<K>.wav`、`data/lines/<K>/segments.json`(每屏起止时间)、`data/gt/<K>.musicxml`。
- `data/amt/measures_<K>.json`:每屏对应的 GT 小节范围(看谱面图人工读出;视频小节号从 0 起时
  GT = 视频标号 + 1;一屏多行时记录各行的起始小节号)。

## 文件

- `gt.py`:MusicXML → 实际发声音符(MusicXML 的 `<pitch>` 已是发声音高;合并延音线;装饰音、琶音照常计入;单音震音展开为重复起音)。
- `amtlib.py`:读 MIDI、按屏多重集比较(口径一)、GT 起拍事件 ↔ AMT 起音簇的 DTW 对齐与贪心音符匹配(口径二)。
- `evaluate.py`:有 GT 样本的全部评测与模拟实验。
- `c_analysis.py`:无 GT 样本的统计。
- `audio_probe.py`:音轨性质粗查。
- `run_transkun.sh`、`run_bytedance.py`:转录。

## 产物

- `data/amt/transkun/<K>.mid`、`data/amt/bytedance/<K>.mid`,各自目录下 `log.txt` 有耗时。
- `data/amt/measures_<K>.json`、`data/amt/results.json`。
