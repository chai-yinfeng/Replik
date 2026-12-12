# P0 实验脚本

P0 可行性实测的数据准备。所有输入与产物都在被 ignore 的 `data/` 下,不入库;样本来源见本地 `data/samples.toml`。

## 数据准备(手动命令)

URL 和 ground truth 路径从 `data/samples.toml` 取。

```sh
# 1. 下载视频(最高 1080p,不带 cookies)
yt-dlp --no-playlist -f "bv*[height<=1080]+ba/b[height<=1080]" \
  --merge-output-format mp4 -o "data/videos/<K>.%(ext)s" "<url>"

# 2. 抽音轨:44.1 kHz、16-bit PCM、保留原始双声道
ffmpeg -i data/videos/<K>.mp4 -vn -ac 2 -ar 44100 -c:a pcm_s16le data/audio/<K>.wav

# 3. ground truth:先把 .mscz 复制到 data/gt/<K>.mscz(不动原文件),再导出
MSCORE="/Applications/MuseScore 4.app/Contents/MacOS/mscore"
"$MSCORE" -o data/gt/<K>.musicxml data/gt/<K>.mscz
"$MSCORE" -r 300 -o data/gt/<K>.png data/gt/<K>.mscz   # 按页输出 <K>-1.png、<K>-2.png …
```

## extract_lines.py

把"整行切换"式视频切成逐行谱面图。这是粗糙原型,用来替代 P0 里的手工抽帧。

```sh
uv run python experiments/p0/extract_lines.py A C
```

处理流程:

1. 以 4 fps 采样。
2. 相邻帧缩小后做二值差分,差分比例低于阈值的连续帧算作同一稳定段。
3. 每段最多取 9 帧,逐像素求 median。
4. 深色背景上的白色谱面框会自动裁剪,整屏白底则不裁剪。
5. 丢弃没有五线谱线的段,与上一段几乎相同的段并入上一段。

产物(`data/lines/<K>/`):

- `NNN.png`:逐行谱面图,保留全分辨率。
- `segments.json`:每段的起止时间(秒)、采样帧数、裁剪框、图像尺寸、检测到的谱线数,以及估计的五线谱线间距(`staff_space_px`)。
- `contact_sheet.jpg`:带序号的缩略总览图,用于人工目检。

阈值可以通过 `--fps`、`--diff`、`--dup`、`--min-len`、`--max-frames` 调整,详见 `--help`。
