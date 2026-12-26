# Wisland · Windows 液态灵动岛

贴在屏幕边缘的液态毛玻璃胶囊，悬停弹性展开。Windows 10 / 11，Python + PySide6。

<p align="center"><img src="docs/home.png" width="720"></p>

## Windows 安装与卸载

Windows 10 / 11 x64 用户可在 [GitHub Releases](https://github.com/AsamiAkito/wisland/releases/latest) 下载 `wisland-版本号-windows-x64-setup.exe`。安装包自带 Python 和运行依赖。安装完成后从开始菜单启动 Wisland，实时字幕的语音模型在首次使用时下载。

卸载时先从托盘右键菜单退出 Wisland，再打开 Windows「设置 → 应用 → 已安装的应用」（Windows 10 为「应用和功能」），找到 Wisland，选择「卸载」。安装目录内的 `config.json`、`data` 和 `models` 会保留，方便重装后继续使用。默认目录是 `%LOCALAPPDATA%\Programs\Wisland`。

### 从源码运行

1. 安装 **Python 3.10 或更新版本**：<https://www.python.org/downloads/windows/>
   （安装时勾选 **Add python.exe to PATH**）
2. 下载本项目：右侧 **Releases** 里下载 `wisland-x.y.z.zip` 并解压
   （或 `git clone https://github.com/AsamiAkito/wisland.git`）。
   路径里最好不要有特殊字符。
3. 双击 **`setup.bat`**：自动创建 `.venv`、补齐 pip、安装依赖（PyPI 连不上时自动改用清华镜像），需要几分钟。
4. 双击 **`wisland.vbs`** 启动。还没运行过 `setup.bat` 时，它会提示并帮你运行。

开机自启：右键灵动岛 → 开机自启。

卸载源码版时，先取消「开机自启」并从托盘退出。如果要保留设置、单词本或模型，先备份 `config.json`、`data` 和 `models`，然后删除解压出的项目文件夹。

## 功能

- **液态外形**：与屏幕边缘以表面张力相连；按住拖动会拉丝、断开，松手吸附到最近的边缘
- **收起态**：时间天气 / 小形象 / 正在播放，滚轮切换；开始播放音乐时自动显示**滚动歌词**（加宽显示完整一句，右侧可直接播放 / 暂停）；实时字幕时上日语、下中文两行显示；新消息、音量、股票提醒以动画浮现
- **极简细边**：右键灵动岛或托盘图标，勾选「收起时显示极简细边」。收起后在吸附边只留 4 个逻辑像素；使用「悬停展开」时，移到细边展开，移开自动收回。
- **小形象**：发光双眼，跟随鼠标，靠近时随机变换表情；按压会被挤歪
- **音乐**：支持网易云音乐、QQ 音乐、Spotify 和浏览器。优先显示网易云带时间轴的歌词及翻译，未匹配到时从 LRCLIB 查找同步歌词。
- **主页**：播放控制、展开方式、可穿透、静音、实时字幕、应用启动器
- **消息**：QQ / 微信 / 邮件 提醒（读取 Windows 通知与任务栏闪烁，不读消息内容）
- **股票**：A 股 / 港股 / 美股行情与分时（腾讯财经公开接口），点 + 搜索添加，右键删除
- **天气**：多城市，逐小时与 5 天预报（默认 Open-Meteo，无需 Key）
- **控制**：总控制栏。声音卡片（音量 + 一键切换播放设备 + 声音设置）、亮度卡片、快捷磁贴（WLAN、蓝牙、输入法中 / 英切换与其他输入法、性能模式、电量）；性能模式菜单在荣耀电脑管家机型上会多出一组「荣耀性能模式：智能模式 / 高能模式」（走电脑管家自带的 PerfModeSdk，通过计划任务 `WislandHonorPerfHelper` 启动的管理员助手调用，见 `wisland/services/honor_perf.py`），同时保留 Windows 电源模式「最佳能效 / 平衡 / 最佳性能」；检测到 Clash Verge 时追加系统代理、TUN 磁贴和节点卡片（面板高度自动伸缩）。WLAN / 蓝牙不读取 Wi-Fi 名称，因此不会触发 Windows 的位置访问
- **剪贴板**：最近 10 条文字 / 图片，点击复制
- **录屏**：全屏 / 区域框选 / 指定窗口录制，系统声音与麦克风混音，随时暂停继续，可选 24 / 30 / 60 fps 与轻量 / 高清 / 原画三档画质；录制时收起态显示录屏胶囊（计时 + 暂停 / 停止），点开可管理最近录制文件
- **翻译**：日译中；实时字幕（系统声音 → 日语识别 → 翻译），滚轮上翻查看历史，点词查词，加入单词本并同步到 Anki
- **用量**：查看 DeepSeek API 账户余额、Wisland 文本翻译和实时字幕累计收到的输入与输出 token。计数从启用此版本起累积，只计入官方接口返回用量的请求。Codex 显示最近本机会话的 token，以及当前登录账户的剩余额度、重置时间和接口提供的点数。
- **主题**：深色 / 浅色 / 胭脂撞色 / 晴空渐变

操作：悬停展开（停在上次看的页面），鼠标离开收起；**双击**灵动岛切换「长关」（不再自动展开）；右键打开菜单（主题、展开方式、可穿透、编辑配置等）。

- **跨屏拖动**：从收起的胶囊或展开后的导航栏空白处按住拖动，在目标显示器上松手。灵动岛记住显示器、吸附边和位置。
- **显示页面**：右键灵动岛或托盘图标，打开「显示页面」勾选要保留的标签。取消股票页也会停止行情刷新和涨跌提醒。
- **唤醒窗口**：右键托盘图标，选择「唤醒灵动岛」或在「唤醒应用窗口」里选择任务栏窗口。已缩到托盘的应用可在 `apps.restore_hotkey` 配置进程名和该应用的显示窗口热键。

### 录屏

在「录屏」页里选好模式（全屏 / 区域 / 窗口）和选项，点「开始录制」或按 `Ctrl+Alt+R`。默认 3 秒倒计时；录制中再按 `Ctrl+Alt+R` 停止并保存，`Ctrl+Alt+Space` 暂停 / 继续（暂停的时间不会录进去，文件时间轴保持连续）。收起态会变成录屏胶囊：左侧是录制计时（暂停时显示「已暂停」），右侧可直接点暂停 / 继续与停止，鼠标停在控制键上不会误触展开；点胶囊其他位置或悬停则展开到录屏页。

- **区域**：点「选择区域」后在遮罩上拖动框选（松开即选定，右键或 Esc 取消），选过的区域会被记住。
- **窗口**：点「选择窗口」从列表里挑一个窗口；窗口被遮挡时也能录到，窗口关闭时自动停止并保存；最小化的窗口请先还原。
- **声音**：系统声音通过 WASAPI loopback 录成独立音轨，可同时叠加麦克风（`recorder.microphone`），保存时混成一条 AAC 音轨。
- **文件**：保存在 `recorder.output_dir`（默认 `data/recordings`），文件名 `录屏_YYYYMMDD_HHMMSS.mp4`；录屏页下方列出最近 3 个文件，可播放、打开所在文件夹或删除。
- **依赖**：采集用 Windows Graphics Capture（`windows-capture`，Win10 1903+ / Win11），编码和合成用 `ffmpeg`（已在 PATH，或 `~/.local/ffmpeg/bin`，或写 `recorder.ffmpeg_path`）。
- **配置**：`recorder` 一节可改默认 `mode` / `quality`（light / standard / high）/ `fps` / `cursor` / `system_audio` / `microphone` / `mic_device` / `mic_gain` / `countdown` / `screen_index`；热键在 `hotkeys.record`、`hotkeys.record_pause`。桌面分辨率大于 1080p 时「高清」会把宽度限制在 1920，「原画」按显示器原始分辨率录制。

## 可选设置

配置文件是 `config.json`（首次启动自动生成；右键灵动岛 → 编辑配置，改完后右键 → 重新加载配置）。

| 功能 | 需要什么 |
| --- | --- |
| 翻译、实时字幕的中文翻译 | DeepSeek API Key → `translate.api_key` |
| Codex 额度 | 登录本机 Codex 桌面应用或 CLI，选择要查询的工作区账户，打开「用量」或点刷新 |
| 实时字幕的日语识别 | 无需设置：第一次点「开始聆听」会自动下载识别模型（约 630 MB，可断点续传，连不上 Hugging Face 时自动改用 hf-mirror 镜像） |
| 点词查词的词典 | 在安装目录运行 `.\runtime\python.exe scripts\download_models.py --dict`；源码版使用 `.\.venv\Scripts\python.exe scripts\download_models.py --dict` |
| 天气用 OpenWeather | `weather.api_key`（留空则使用 Open-Meteo） |
| 自选股 | 股票页点 **+** 搜索添加，或编辑 `stocks.watchlist` |
| 邮件未读提醒（不开 Thunderbird） | `mail.imap` 里填 IMAP 授权码 |
| 同步到 Anki | 安装 Anki 插件 AnkiConnect |

## 常见问题

- **双击 vbs 报错 80070002 / 没反应 / No module named 'PySide6'**：依赖没装进 `.venv`，运行 `setup.bat`（不要用全局的 `pip install`）；还不行就删掉 `.venv` 文件夹再运行一次。日志在 `data\wisland.log`。
- **实时字幕没反应**：第一次使用要先下载模型，按钮旁会显示下载进度；下载失败时检查网络 / 代理后再点一次，会接着下载。没有填 DeepSeek Key 时只显示日语、不翻译。
- **setup.bat 提示找不到 Python**：装 Python 时没勾选 Add to PATH；重新运行安装程序选 Modify 勾上即可。
- **没显示正在播放 / 没有歌词**：网易云无需设置（读取它的本地日志）；QQ 音乐需在 设置 → 常规设置 中勾选「显示系统媒体传输控制(SMTC)」。没有接入系统媒体控件的播放器，播放按钮会改发键盘媒体键。同步歌词取决于网易云和 LRCLIB 是否收录了匹配版本。
- **不想自动切到音乐 / 不要歌词**：`config.json → media.auto_show` / `media.lyrics` 改为 false。
- **蓝牙磁贴是灰色**：电脑没有蓝牙适配器或驱动不支持系统开关，点击会打开系统蓝牙设置。
- **热键无效**：可能被其他软件占用，在 `config.json → hotkeys` 里改。
- **录屏提示找不到 ffmpeg / 开始失败**：安装 ffmpeg 并加入 PATH，或在 `config.json → recorder.ffmpeg_path` 写 `ffmpeg.exe` 的完整路径；录制失败的原因会显示在录屏页状态栏和收起态的提示里。
- **录屏没有画面 / 全黑**：确认系统是 Windows 10 1903 及以上；显卡驱动过旧时 Windows Graphics Capture 可能不可用，更新驱动后重试。录屏页里选「窗口」可以只录某个程序窗口，不受遮挡影响。

## 效果图

<p align="center">
<img src="docs/compact_clock.png" height="56">&nbsp;
<img src="docs/compact_music.png" height="56">&nbsp;
<img src="docs/compact_pet.png" height="56">
</p>

<p align="center"><img src="docs/expressions.png" width="860"></p>

<p align="center"><img src="docs/subtitles.png" width="600"></p>

<p align="center">
<img src="docs/theme_light.png" width="280">
<img src="docs/theme_rouge.png" width="280">
<img src="docs/theme_sky.png" width="280">
</p>

---

实时字幕与单词本流水线移植自 [YishengTranslator-White](https://github.com/kayson-39/YishengTranslator-White)（MIT）。MIT License.
