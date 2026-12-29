# Kilidown 本地 Web 控制台

控制台服务于单次解析、手动批量归档与结果复核。仅有视频解析、任务列表、媒体库、预设与设置四个一级视图。暂缓订阅、后台定时监控与自动更新。

## 品牌与布局

[品牌规范 v3](../assets/brand/README.md) 与 [导航示意](../assets/brand/preview.png) 是视觉基准。按顺序加载 `/assets/brand/brand.css` 与控制台样式。跟随系统时直接继承品牌变量，手选浅色或深色时用根节点的 `data-theme` 覆盖同名变量。仅把主题偏好写入浏览器本地存储。系统偏好变化时自动更新跟随模式。

| 品牌变量 | 浅色 | 深色 | 应用 |
| --- | --- | --- | --- |
| `--kilidown-surface` | `#FFFFFF` | `#11182F` | 导航、面板、弹窗 |
| `--kilidown-text` | `#182443` | `#FFFFFF` | 标题与正文 |
| `--kilidown-primary` | `#3954D8` | `#91B5FF` | 选中项、下划线、焦点、主按钮底色 |
| `--kilidown-on-primary` | `#FFFFFF` | `#11182F` | 主按钮文字与图标 |
| `--kilidown-gradient-start` → `--kilidown-gradient-end` | `#3288F4` → `#5043DC` | `#80CCFF` → `#9288FF` | K 与箭头、进度条 |
| `--kilidown-star` | `#FF8399` | `#FF8399` | 只保留在品牌四角星 |

横标使用 `kilidown.svg` 或 `kilidown-dark.svg`，约 36 px 高，保持 441∶100 和四周至少四分之一标高的留白。窄屏用 `icon.svg`，浏览器标签用 `favicon.ico`，需要位图时用 `icon.png`。不改字形、位置与色彩，不加电视框、天线、B 站官标或摄制组旧标。中文字体与等宽字体均用系统字体栈，功能图标使用内联线框 SVG。

桌面顶部从左到右依次为品牌、四项导航、账号状态、主题和「+ 新建任务」。当前页同时加粗、着主色并显示底部短线，保留可访问的当前页标记。正文居中，桌面以约 2∶1 分配内容与下载参数，窄屏导航另起一行，双列面板归并为单列，长路径换行。采用 4 / 8 px 间距节奏、浅边框、紧凑圆角与留白区分层级。键盘焦点有可见轮廓，状态配文字，尊重减少动态效果的系统设置。弹窗使用原生 dialog，Esc 关闭并归还焦点，耗时操作禁用重复点击。

## 视图与流程

### 视频解析

- 顶部页签切换「链接解析」与「Manifest 批量导入」。输入框接收 BV、AV、视频链接、合集、UP 主主页与收藏夹。初始空态提示支持的来源，附示例入口。解析中保留原输入，失败显示可修正的问题。编辑来源后使旧解析失效，防止提交上一条内容。
- 视频卡按 16∶9 展示封面，附标题、UP 主、时长、标识与可用清晰度。缺封面用本地图形占位。4K 对应画质代码 120，优先突出当前账号实际可用的档位。清晰度由所选预设决定。多 P 可逐个选择或输入 `1,3-5`、`all`。范围去重，拒绝倒序、超限与已知越界。已带 `?p=` 的单集不叠加范围。集合按来源展开，无法预取的集合使用静态校验，明确标出延迟解析，禁止伪造封面和条数。
- 下载面板列出 `archive_4k`、`archive_1080p`、`audio_podcast`、`ai_transcript` 和自定义预设。切换时重置为该预设快照。弹幕支持 none/xml/ass/both，封面支持 jpg/webp/none，可选字幕、元数据与 NFO，转录强制字幕。音频模式提供 M4A（AAC 复制）、MP3 与 FLAC（转码），注明有损源转成 FLAC 无法恢复丢失细节。引擎显示 yutto / yt-dlp，内部沿用 `yt_dlp`。结构化筛选支持起始发布日期、关键词和 1–1000 条上限。
- 「试跑校验」展示目标预设、选择和服务端返回的计划，不创建任务。「立即下载」成功后转向任务列表，失败保留表单。未解析、分 P 无效或提交中不能重复创建。运行中途断线时保留真实模式，提示检查任务后再重试。
- Manifest 页签支持拖放、选文件和粘贴 JSON、受限 YAML、JSONL。按扩展名推断格式，允许手动调整。文本上限 2 MiB，最多 500 个输入。校验通过后展示输入数、展开类型、上限与明细。编辑内容或格式立即使校验失效，提交只允许使用已校验的同一份文本。静态校验无法保证远端可用性。

### 任务列表

全部、进行中、已完成、已暂停、失败五组筛选，全部保留已取消项。进行中含 queued/running/retry_wait，失败含 failed/partial_failed。列表用标题或任务 ID 标识，展示进度、速度、预计剩余时间、资产和错误原因。未知百分比使用不确定进度与文字，未知速度和时间用短横线。展开按游标读取子项，列出分 P、阶段、状态、资产或错误。暂停与恢复按状态互斥，取消需确认，服务端回执决定最终状态。

活跃任务订阅 SSE，收到 progress 合并进度，done 后重取最终状态。连接异常或不支持 SSE 时回退到轮询，离开视图时关闭连接和定时器。列表无数据时区分没有任务与筛选无结果。遇到 412、-352、对应错误码或有效的 cooldown_until，在导航下持续显示风控冷却信息与剩余时间，暂停远端操作，保留本地查询与纠错能力。到期不自动重放写请求。

### 媒体库

按标题或 UP 主搜索，分页浏览归档。每条展示画质、编解码、资产种类和本机路径；路径以纯文本呈现。增量巡检跳过未变化项，深度巡检额外检查媒体流。巡检结果按健康、缺失、损坏汇总，并保留异常路径和原因。未巡检与健康分开展示。空库可返回解析，搜索落空可清除关键词。巡检失败不覆盖既有账本状态。

### 预设与设置

内置预设只读，可基于其新建；自定义项允许原名更新。名称遵循 `^[a-z][a-z0-9_-]{0,47}$`。允许选择已登记的 root_id，无自由输入路径和文件打开接口。模板按相对目录分段，最多 6 层、180 字符，禁止空段、父目录、盘符、设备名与不支持的变量。实时示例展示 `{uploader}/{year}/{pubdate}_{title}` 等安全变量替换效果，实际截断与唯一后缀由服务端决定。

工作区面板只读展示 home、roots、隔离状态、SQLite 与引擎版本。未提供的值标记为未知。账号面板显示脱敏身份和登录状态，注销先确认。账号信息不写入本地存储。

### 两个常用弹窗

1. 「新建任务」在任意主视图打开，可选择链接解析或批量导入。链接确认后进入解析工作区。批量模式复用同一套拖放、校验和提交流程，关闭不提交。
2. 「B 站扫码登录」使用服务端返回的 SVG 作为图片源，禁止将返回内容直接插入 DOM。仅在弹窗可见时串行轮询，区分等待扫码、已扫码待确认、成功、过期、错误与刷新。成功后重取账号信息，关闭或刷新时丢弃旧会话，账号令牌与二维码不写日志。

## 本地 REST / SSE 契约

由 Starlette 在同一回环源提供 `/` → `web/index.html`、`/static/*` → `web/*`、`/assets/brand/*` → `assets/brand/*`。浏览器使用相对站点根路径，JSON 成功信封为 `{ok:true,data:…}`，失败为 `{ok:false,error:{code,message,…}}`。先 GET bootstrap，将 csrf_token 留在内存。全部 POST / PUT 发送 `X-Kilidown-Token` 和 JSON。拒绝未初始化的真实写入，失效时提示重新连接。SSE 使用同源 EventSource，无令牌查询参数。所有来自接口或用户的可见文本均转义。

| 方法与路由 | 输入 | 页面消费的结果 |
| --- | --- | --- |
| GET /api/bootstrap | 无 | csrf_token、version、home、default_root、features |
| GET /api/health | 无 | status、sqlite_version、worker_state、ffmpeg_available |
| GET /api/auth/status | 无 | logged_in、user、expires_hint、冷却信息 |
| POST /api/auth/qr/start | 空对象 | qrcode_key、svg，忽略外跳 URL |
| POST /api/auth/qr/poll | qrcode_key | status、message |
| POST /api/auth/logout | 空对象 | 重新获取身份 |
| POST /api/inspect | input | title、cover、uploader、bvid、available_qualities、分 P（若提供） |
| GET /api/jobs | status、limit、offset | jobs、total、next_cursor |
| GET /api/jobs/{id} | detail=items 或 assets、limit、cursor | items、counts、progress_percent、assets、next_cursor |
| POST /api/jobs | inputs、preset、engine、expand、parts、assets、audio_format、audio_policy、since_pubdate、keyword_filter、max_items、dry_run，按适用性省略 | 试跑摘要或 job_id 与状态 |
| POST /api/jobs/{id}/pause、resume、cancel | 空对象 | status、desired_state |
| GET /api/jobs/{id}/events | SSE | progress、done 事件 |
| POST /api/batch/validate | format、content | accepted_inputs、source_kinds、max_items 和可用明细 |
| POST /api/batch/submit | 同校验正文 | job_id 与状态 |
| GET /api/presets | 无 | presets、default_preset_id |
| POST /api/presets、PUT /api/presets/{name} | 名称、base、engine、root_id、naming_template、assets、format | 保存后刷新预设列表 |
| GET /api/library | query、limit、offset | entries、assets、probe、abs_path、next_cursor |
| POST /api/library/verify | incremental、deep | 巡检统计与逐项诊断 |
| GET /api/settings | 无 | home、roots、隔离状态、引擎与 SQLite 版本 |

## 离线验收

从仓库根目录运行 `python -B web/demo.py`，打开终端显示的回环地址。演示静态服务仅开放页面与允许的前端资产。真实服务也可在地址后加 `?demo=1` 强制离线。首次启动时服务不可达或静态站点缺少 bootstrap 才自动使用模拟接口。认证错误、业务错误与已连接后的写入失败不降级。醒目的「演示模式」标记及重新连接入口始终可见。

演示使用内存任务、预设、账号与媒体，提供本地插图和可操作样例。扫码流程仅模拟状态，Manifest 对常见结构做基础检查，完整语法、安全校验、实际解析、下载与文件巡检由真实后端执行。刷新即清空模拟改动。无需构建、安装前端依赖、下载字体或访问 CDN。
