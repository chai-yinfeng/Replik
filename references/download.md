# 链接下载排障

优先使用完整原片。保留 BV、分 P 或 YouTube 视频 ID，去掉无关跟踪参数。先查实际报错，不要依赖某个固定 CDN。

1. 区分本机 DNS、网络权限、缺少 ffmpeg 和平台响应。用 `yt-dlp --ignore-config --no-playlist -F "<URL>"` 看能否列出格式。格式列表不保证流可下载。
2. B 站能列格式但媒体流报 403 或 567，先试常规分段请求。BV1Rr421g7HR 曾用下列命令完整下载到 1080p，无需登录。

   ```sh
   yt-dlp --ignore-config --no-playlist --add-headers "Range:bytes=0-" -f "bv*+ba/b" --merge-output-format mp4 -o "video.%(ext)s" "<URL>"
   ```
3. 仍失败时刷新公开播放信息，分别检查选定视频和音轨的 DASH 条目。若有 `baseUrl` / `backupUrl`，在同一清晰度下依次尝试平台返回的合法地址。使用原页面 Referer、一致的 User-Agent 和正常的 Range 请求。例如 `curl -fL -e "$PAGE" -A "$UA" --range 0- -o stream "$URL"`。不要记录签名链接。206 可能只是部分内容，检查 Content-Range、实际字节数和时长。音画分流用 `ffmpeg -i video.stream -i audio.stream -map 0:v:0 -map 1:a:0 -c copy video.mp4` 合并。
4. 用 `ffprobe -v error -show_entries stream=codec_name,width,height,duration video.mp4` 核实轨道，必要时用 `ffmpeg -v error -xerror -i video.mp4 -f null -` 完整解码。核查实际画质、首尾与时长。音频任务只需可验证的音轨。
5. 遇到权限限制不要绕过。仅在明确授权后使用本地登录状态，不在对话索取 Cookie 内容。仍无法取得时可找投稿简介明确指向的原版，核实作者、版本、时长和时间偏移，或请用户提供文件。封面和进度条预览不能充当正式输入。

[yt-dlp 上游问题 #17847](https://github.com/yt-dlp/yt-dlp/issues/17847) 记录了不同节点的差异。节点、请求头和时间都可能影响结果。两首成功样本不足以说明单一原因。
