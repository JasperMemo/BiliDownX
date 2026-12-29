# 旧版输出格式盘点与原流封装回归

Item #32 Version 6。旧版证据来自对 D:\Bilidown_src 的只读源码检查。Kilidown 下载基线为 63184b1。下表区分下载入口和可由调用方显式使用的本地后处理接口。

## 默认值与能力对照

| 来源 | 视频与默认选择 | 音轨 | 字幕、弹幕与缺口 |
| --- | --- | --- | --- |
| Bilidown v1.2.7、Reborn 两份 Electron 包 | 初始化 videoQn=16、videoEncoding=avc1，界面也有 HEVC、AV1。带声或无声输出 MP4，混流指定音视频 copy 和 mp4 | audioQn=64，按 HI-RES 选择 FLAC 或 AAC 扩展名，有 MP3 转换和按任务清理 AAC 的分支 | zimu、xml、ass 初始关闭。SRT 按语言分文件，另有 XML、ASS 弹幕。检查到的混流命令仅输入音视频 |
| bilidown-web | 请求 qn=80、type=mp4、platform=html5，前端保存 .mp4 | 此路径直接保存返回媒体 | 此路径未见独立音轨选择或字幕封装 |
| iuroc-bilidown | 解析弹窗初始 merge、优先 12 HEVC，可选 7 AVC、13 AV1。合并和仅视频使用 .mp4 | 初始优先 Hi-Res，合并时两轨 copy，仅音频文件名 .m4a | 合并路径未见字幕映射，另有描述、作者元数据写入 |
| Kilidown 下载入口 | 默认 archive_1080p，80 / MP4。archive_4k 为 120 / MKV。默认 yutto 的视频优先级为 HEVC、AVC、AV1 | yutto 请求 30280。audio_podcast 输出 M4A，现有 AAC 可显式转 MP3 或 FLAC，保留有损来源标识 | 默认 SRT 外挂，中文优先选一轨。弹幕默认关闭，可选 XML、ASS 或两者。与旧版多语言 SRT 有差距 |
| Kilidown 本地后处理 | playback 默认 MP4，preserve 默认 MKV，均可指定 MOV。下载预设、CLI、Web 尚未接入 MOV 和新模式 | 单视频、一个或多个音轨，按原顺序映射。输入为已下载的本地音视频文件，独立 DASH 文件由下载引擎合并 | 含内嵌字幕、附件或其他额外流的输入会拒绝处理，外挂文件独立保存。旧版上述路径未找到 MOV、MKV 输出选项 |

旧版定位点（相对于旧源码根目录）

- bilidown-v1.2.7-asar/assets/js/app.8ec346bd.js 与 bilidown-reborn-asar/assets/js/app.1f770f5f.js。搜索 videoQn、audioFormatName、-acodec copy、srtZimuDownloadTaskHandler 和 删除aac。
- bilidown-web/server/src/main/java/com/zhouql/controller/BiliController.java 第 44 行及 front/src/App.vue 第 136 行。
- iuroc-bilidown/client/src/work/view/parseModal.ts 第 56–62 行及 server/task/task.go 的 FilePath、合并命令和 addMetadata。

当前定位点为 src/kilidown 下的 schemas/__init__.py、adapters/downloaders/__init__.py 和 adapters/postprocess/{__init__,formats}.py。

## 规划与发布

1. 用 inspect_media 获取媒体头信息。plan_mux 的 alternatives 由调用方限定为同内容、同平台档位。通用播放优先选分辨率、平均帧率、像素格式、色彩标记和音轨数匹配的 H.264 + AAC。无匹配时沿用所选文件。保留素材只接受所选文件的原流直封。
2. 三种容器直封使用 -c copy。当前显式转换规则覆盖 MOV 的 FLAC、Opus、Vorbis 和 MP4 的 WMAV2、ADPCM IMA WAV。仅对应音轨转 AAC，视频和其余音轨复制。MOV 的 VP8、VP9、AV1、FFV1 及 MP4 的 VP8、FFV1 规划转 H.264，requires_confirmation 为真，构造和执行均要求 confirmed=True。保留素材遇到这些组合时提示选择兼容容器。其他组合尝试复制，失败即停。
3. mux_media 通过 R0 binary 解析工具，使用参数列表和本地文件协议。输出写入目标同目录的随机暂存文件。发布前核对编码、尺寸、帧率、像素格式、原色、传递函数、矩阵、色彩范围和时长（容差 100 ms）。接口不提供缩放或 HDR 转换，标记不符时阻止发布。Windows 重命名遇到已有目标会失败，清理只针对暂存文件。

## 本地回归与剪辑兼容性

Windows，FFmpeg / ffprobe 9.1。tests/test_format_regression.py 在 .kilidown-tmp 下合成 1 秒、160×96、25 fps 的 H.264 10 位样本，带 BT.2020、PQ、有限范围标记和 48 kHz 音轨。使用 ffprobe 读取流信息与压缩包，逐包比对复制轨 SHA-256，检查标题、语言、容器品牌、起止时间与总时长。起点容差 50 ms，终点容差 60 ms，总时长差至多 50 ms。

| 容器 | H.264 + AAC | H.264 + AAC + FLAC | 剪辑软件导入、拖动、音轨识别与 HDR 显色 |
| --- | --- | --- | --- |
| MP4 | 直封通过 | 全轨复制通过 | 待验证 |
| MOV | 直封通过 | 仅第二音轨转 AAC 通过 | 待验证 |
| MKV | 直封通过 | 全轨复制通过 | 待验证 |

另测 FFV1 转 MP4 缺确认时阻断、已有目标保护、损坏源导致封装失败、色彩标记不匹配时清理暂存件。编码器不可用会报告 FFmpeg 错误并使测试失败。其他编码组合和动态 HDR 元数据尚待验证。剪辑软件状态由 MuxPlan.editing_compatibility 提供，本次没有真实剪辑软件环境。
