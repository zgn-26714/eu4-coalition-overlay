# EU4 包围网观察（开发版 v1）

面向 Windows 10/11 x64 的《欧陆风云 4》桌面悬浮窗。它不是 DeepSeek Harness 插件，也不需要打开浏览器或任何插件界面：启动后在后台常驻，进入游戏按 **F8** 呼出一张置顶的包围网观察卡。

> 当前版本：**1.0.0-dev（开发版 v1）**。功能和数值口径可能继续调整，欢迎反馈问题。

![说明页 · 核心参数说明](eu4overlay/assets/guide_page_light_614_r2.png)

## 功能

卡片共四页，统一采用雪瓷蓝浅色界面：

- **兵力分布**：可旋转、可俯仰的 3D 琉璃星环，显示潜在包围网国家的兵力占比、真实国旗与交战/入网状态；超过 10 国时自动合并“其他 N 国”，可展开查看全部成员。
- **愤怒值**：熔心水晶柱图、AI 愤怒值明细；支持裁军/增兵/外交安抚/自定义兵力试算。所有试算都只在本地显示，不会修改存档或游戏数据。
- **世界排行**：全球或玩家视野内的兵力排行 Top 10，带真实国旗与势力条。
- **说明**：核心参数说明、当前数值口径与按钮解释。

## 下载

请前往本仓库的 [Releases](https://github.com/zgn-26714/eu4-coalition-overlay/releases) 页面下载最新开发版。每个版本提供两个压缩包：

| 发行包 | 大小 | 适合谁 |
|---|---:|---|
| **完整运行时版**（`-full-win-x64.zip`） | 约 92 MiB | 推荐。已内置 Python、Node.js、Pillow、NumPy 和存档解码器，**解压即用，无需联网、无需安装**。 |
| **轻量版**（`-light-win-x64.zip`） | 约 9 MiB | 网络可用、想节省下载体积。首次启动会自动下载约 95 MB 运行环境（安装完成后约占 230 MB 磁盘），之后可离线使用。 |

`SHA256SUMS.txt` 与压缩包一同发布，可用于校验下载完整性。

## 启动方法

1. **先完整解压**压缩包到任意普通文件夹（例如 `D:\EU4Coalition` 或桌面）。不要在压缩包预览窗口里直接运行。
2. 打开解压后的文件夹，双击 **`start-overlay.cmd`**。
   - 可能会短暂闪过黑色命令窗口，属于正常现象。
   - 程序随后在后台隐藏运行，不弹出主窗口是正常的。
   - 请保持整个文件夹完整，不要把 `start-overlay.cmd` 单独拖到别处运行，也不要删除同目录的 `runtime`、`eu4overlay`、`eu4coalition` 等文件夹。
3. 启动 EU4 并进入存档后，按 **F8** 显示或隐藏卡片。

> 如果 Windows SmartScreen 或安全软件提示，请先确认压缩包来源可信，再选择“仍要运行 / 允许访问”。本工具未进行商业代码签名。

### 轻量版首次启动

- 首次运行需要保持联网，会出现“首次运行准备”窗口，依次显示当前下载内容、文件大小和百分比。
- 首次安装通常需要 1–3 分钟，取决于网络速度；完成后会写入 `runtime` 目录并自动启动悬浮窗。
- 再次运行不需要联网，也不需要重复下载。
- 若中途失败或被取消，再次双击 `start-overlay.cmd` 即可重试，已通过校验的下载文件会复用。
- 下载优先使用 GitHub（python-build-standalone）、nodejs.org 与 PyPI；失败时会切换 npmmirror 和清华 PyPI 镜像。
- 下载日志位于 `%LOCALAPPDATA%\EU4CoalitionOverlay\logs\bootstrap.log`。

## 快捷键与操作

| 操作 | 按键 / 入口 |
|---|---|
| 显示 / 隐藏卡片 | **F8** |
| 退出程序 | **Ctrl+Alt+Q** |
| 强制停止后台进程 | 双击 `stop-overlay.cmd` |
| 移动卡片 | 按住页眉拖动 |
| 切页 / 滑块 / 外交安抚 / 其他交互 | 鼠标点击、拖动或滚轮，按卡片内提示操作 |
| 故障诊断 | 卡片右上角“故障诊断”按钮，生成脱敏诊断包并打开所在文件夹 |

日志默认位于 `%LOCALAPPDATA%\EU4CoalitionOverlay\logs\`；也可双击 `collect-diagnostics.cmd` 收集诊断信息。

## 常见问题

**按 F8 没反应？** 确认已经进入游戏画面而非仍在启动器；再双击一次 `start-overlay.cmd`，然后查看日志目录中的 `overlay.log`。首次读取存档可能需要几秒。

**界面一直显示“正在读取”或占位？** 确认 EU4 已进入存档且未被暂停在标题界面；工具会自动寻找游戏路径和存档路径，通常不需要手动配置。

**轻量版下载失败或卡住？** 保持网络畅通后重新双击 `start-overlay.cmd`；检查 `bootstrap.log`。部分代理、公司网络或安全软件可能拦截 GitHub/nodejs.org/PyPI，此时可改用完整运行时版。

**可以只把启动脚本复制到别处吗？** 不可以，启动脚本依赖同目录的 `runtime`、`eu4overlay` 与 `eu4coalition`。请保留解压后的完整目录结构。

**试算会改游戏吗？** 不会。裁军、增兵、外交安抚和滑块结果都只是本地推演显示。

## 从源码运行与打包

仓库已包含开发/打包所需的运行环境：

```powershell
# 直接从仓库运行悬浮窗
.\start-overlay.cmd

# 重新生成两份发行 ZIP（输出到 release\）
powershell -NoProfile -ExecutionPolicy Bypass -File .\packaging\package-release.ps1
```

打包脚本从 `eu4overlay/__init__.py` 读取版本号，白名单式收集运行必需文件，生成 `release\` 下的完整版/轻量版 ZIP、`SHA256SUMS.txt`，并为每个包写入 `使用说明.txt` 与 `BUILD-INFO.txt`。轻量版的首次运行引导位于 `packaging/bootstrap.ps1`。

## 目录结构

```text
eu4overlay/        Python/Tk 悬浮窗、四页图表渲染、数据模型、日志与诊断
eu4coalition/      本地 Node 后端、存档解码器 rakaly.exe、只读运行时桥
runtime/           随仓库提供的 Python 3.12 与 Node.js 运行环境
packaging/         发行包打包脚本与轻量版首次运行引导
tools/             开发辅助工具（含说明页快照生成器）
start-overlay.cmd  启动悬浮窗（首次运行轻量版时自动准备环境）
stop-overlay.cmd   强制停止后台进程
collect-diagnostics.cmd  收集本地诊断信息
```

## 许可证

本项目原创代码与文档采用 [MIT License](LICENSE) 发布，Copyright (c) 2026 huangnan。

你可以自由使用、复制、修改、合并、发布、分发、再许可及/或销售本软件副本，但需在软件的所有副本或重要部分中保留版权声明和许可声明。软件按“现状”提供，不附带任何明示或暗示担保。

第三方运行组件与游戏衍生素材继续遵循各自原有许可：`eu4coalition/bin/LICENSE.rakaly.txt`（rakaly），以及 `runtime`、`eu4coalition/lib/runtime/psutil` 中附带的许可文件；MIT 许可不改变这些第三方内容原有的许可与权利归属。

本项目是社区工具，与 Paradox Interactive 无关；“欧陆风云 4 / Europa Universalis IV” 为其各自权利人的商标。
