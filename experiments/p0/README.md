# P0 实验脚本

P0 可行性实测的数据准备。所有输入与产物都在被 ignore 的 `data/` 下,不入库;样本来源见本地 `data/samples.toml`。各 RESULTS.md 与路线图里的样本代号(A、B …)与本地样本 id 的对应,见 `data/samples.toml` 各表的 `legacy_id`。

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
uv run python experiments/p0/extract_lines.py <sample>...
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

### 半屏交替版式

有的视频屏上同时有两个系统,光标从一个系统走到另一个时,刚播完的那个被换成再下一个系统(每次只换半屏)。
`--layout` 默认 `auto`:屏上有 2 个以上系统、且大多数换内容时刻只有一个系统区域在变时,按半屏交替处理,
否则走上面的整屏流程(整屏流程的输出不受影响)。也可用 `--layout full|alternate` 指定。

1. 抽 30 帧用五线谱检测定系统位置;键盘、页眉这类"很厚的深色带"或"在各帧之间恒定且非底色的行"视为非谱面带,系统区域不越过它们。
2. 按 `--fps` 采样,每个系统区域分别做二值差分(彩色像素即光标/高亮不计入,只看谱线水平范围内),据此切出每个系统的显示时段;
   区域里有彩色像素的采样算"演奏中",其余算"等待中"。深色底的画面(谱面结束后的瀑布流等)不参与。
3. 谱线范围内用等待帧 median(没有光标),范围外用演奏帧 median(等待时两侧有 Next 标签);没有等待帧时只用演奏帧 median。
   与相邻系统之间在该时段画面里墨迹最少的一行切开。
4. 每个系统只输出一次,按开始演奏的时间编号;`start_s`/`end_s` 是光标在该系统上的时段。
   `segments.json` 另有 `layout`、`band`、`play_frames`、`wait_frames`、`colored_px`(残留彩色像素数)。
   没有光标经过或没有五线谱的时段(标题页等)丢弃。

## make_pdf.py

兜底 PDF:只依赖 `data/lines/<K>/`,不需要 OMR 和融合。`fusion/fuse.py` 生成 `fallback.pdf` 时也调用它。

```sh
uv run --script experiments/p0/make_pdf.py <sample>...     # 输出 data/fusion/<K>/fallback.pdf
uv run --script experiments/p0/make_pdf.py <sample> -o out.pdf --debug   # --debug 在每个系统下印行图文件名与秒数
```

- 每张行图按五线谱检测出系统,沿墨迹向外扩展把和弦名、小节号、8va、踏板、指法等并入最近的系统,一张图有多个系统时拆开;
  四周留 1 个 staff space 白边。离系统较远的墨迹(水印等)丢弃。
- 首屏系统上方不相连的文字块作为标题,放在第一页顶部居中。
- 检测与裁切前先把视频画框置白:贯穿全宽的实心深色横带(足够厚或贴着图边)连同附近白底上的浅色水印、贯穿全高的深色竖线(阈值见 `CFG["frame_*"]`、`CFG["halo_*"]`)。
- 转灰度,背景拉到纯白;谱线偏灰的行图再用单调 gamma 曲线把谱线灰度压到 `CFG["line_target"]`(纯白不变、保留抗锯齿,深色谱线的行图不变);不二值化、不锐化、不重采样,像素无损嵌入。
- A4,页边距 12 mm;`--orientation` 默认 auto:竖版下谱表高度中位数低于 `CFG["landscape_below_mm"]`(5.5 mm)时整份改横版;全曲一个缩放比例(谱表大小一致),各系统谱线左端对齐,整体刚好占满版心宽,右边缘允许不齐;按墨迹边界算间距(5–12 mm,每页放满后余量均分,最后一页不拉伸),页脚页码。
- 不修改 `data/lines` 里的行图。
