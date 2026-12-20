# 切片工具箱 · ClipToolbox

支持抖音、微博和口袋48的直播录制与实时切片桌面工具。可同时录制多个直播间，分别等待开播和导出片段。

## 使用手册

[图文教程](https://zhuyixin-memory-web-d8bld7d9a80a-1379696668.tcloudbaseapp.com/cliptoolbox/guide/) · [常见问题](https://zhuyixin-memory-web-d8bld7d9a80a-1379696668.tcloudbaseapp.com/cliptoolbox/guide/#faq)

在「帮助与反馈」可打开在线教程，也可选择本地 HTML。首次安装时程序和软件数据共用一个位置，数据在 Data 子目录，录制文件另选目录。旧收藏与备注可在「设置 → 存储管理」导入。

赞赏页的本地图片位于 `assets/support/`，不随源码和文档网站发布。自行打包前请确认微信和支付宝图片的归属，未提供图片时不会显示收款码。

## 文件命名

- 完整录播按北京时间命名，例如 `2026-12-20 23-10-00.flv`。无法获取开播时间时使用首次录制时间，续录文件追加 `_02` 等序号。
- 实时切片按开播日期、当天场次、切片序号命名，例如 `2026-12-20_02_003.mp4`。场次按各主播目录内首次录制的顺序计算，跨午夜不重置。切片导出失败可能会跳号。
- 口袋48回放使用开播时间和清理过的标题，缺失标题时使用「直播回放」。旧文件不改名。
- 主播文件夹内的 `.recordings.sqlite3` 保存场次和回放文件名的对应关系，迁移时请连同视频一起复制。平台未返回场次编号及开播时间时，重启后无法确认是否为同一场。

## 使用提示

- 抖音：添加直播分享链接后，程序会尝试识别并记住主播身份，后续检测主播的新场次。链接失效或无法确认身份时，请更新链接。
- 抖音和微博：连接成功并收到录制数据后才显示「录制中」。管理页会定期检测开播；快速录制适合临时任务。
- 口袋48：在成员名单按团体、队伍或姓名查找成员。关注后可在直播间管理设置自动录制；直播大厅临时录制不会自动关注。连麦断流时可尝试分文件续录，断流期间可能有缺失。
- 历史直播：按日期和类型查询公开回放，可在线播放或批量下载。百分比按时长估算，下载文件位于「成员名（口袋48）/开播日期/直播回放」。

## Windows x64

v0.3.0 起提供 **ClipToolbox-Setup.exe** 安装版和 **ClipToolbox-Portable.zip** 便携版。便携版请完整解压后运行目录内的 ClipToolbox.exe。两者都内置 FFmpeg。正式版本见 [Releases](https://github.com/jiangbaiyan646-sketch/ClipToolbox/releases/latest)。

1. 在「设置」确认保存目录，确保剩余空间充足。
2. 在「直播间管理」添加链接和名称，点击开始录制。临时录一次可用「快速录制」。
3. 双击直播间进入详情，选择最近一段时间，或点击「一键切出当前段」。双击切片可写备注。
4. 停止时不会自动导出最后一段，需要时请先切片。完整录播和已导出的切片会保留。

配置与录制文件保存在本机。新用户没有预置直播间；同一 Windows 账户再次打开会读取原有设置。分享时只发送发布文件，不要附带自己的配置和视频。

平台接口、链接有效期和直播状态会影响解析结果。最高画质指当前能解析到的最高档，不保证与手机端一致。请仅录制有权保存的内容。

## macOS、Linux 或从源码运行

建议使用 Python 3.12 和虚拟环境。请先安装 FFmpeg，并确保终端能执行 ffmpeg，或在设置中选择其所在目录。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py
```

## Windows 自行构建

在干净的源码目录使用 64 位 Python 3.12：

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt pyinstaller==6.16.0 imageio-ffmpeg==0.6.0
.venv\Scripts\python.exe build_windows.py
```

构建安装版需要 Inno Setup 6.7 和 ChineseSimplified.isl。将 ISCC 加入 PATH 或放在 build/inno。输出位于 dist。发布到 GitHub Releases 时，请用 v主版本.次版本.修订号 的正式版标签，并保留两个附件的原名，以便应用匹配版本和校验 GitHub 的 SHA-256。构建脚本会启动离屏自检并检查内置 FFmpeg。自检不包含实际直播录制测试。

## 开源许可

Copyright © 2026 [Nikolayevich Vladimir](https://github.com/jiangbaiyan646-sketch)

切片工具箱的原创代码采用 [GNU GPL 第 3 版](LICENSE)（SPDX: GPL-3.0-only），不提供任何担保。第三方组件、图标等保留各自的许可。分发二进制版本时请同时提供对应版本的完整源码及构建说明。

版本号统一在 `assets/defaults.json` 的 `version` 字段维护，窗口标题、关于页和预览版输出目录会同步更新。

## 第三方组件

- [Python](https://www.python.org/downloads/source/) 与 [PyInstaller](https://pyinstaller.org/)。
- [PySide6 / Qt 6.8.3](https://download.qt.io/archive/qt/6.8/6.8.3/)（[LGPLv3](https://www.gnu.org/licenses/lgpl-3.0.html)）。可在源码环境中替换 Qt 库重新构建。
- Windows 版通过 [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg) 携带独立的 FFmpeg。v0.2.13 本地测试版使用 FFmpeg 9.0.2 essentials_build（[构建方](https://www.gyan.dev/ffmpeg/builds/)、[上游源码](https://ffmpeg.org/releases/)、[GPLv3 或更新版本](LICENSE)）。自行构建时版本可能不同，请用 `build/tools/ffmpeg.exe -version` 和 `-L` 核对版本与许可。可在设置中选用其他 FFmpeg。
- [Lucide 图标许可](assets/lucide/LICENSE)。

## 口袋48 功能灵感来源

切片工具箱的口袋48 功能受到以下开源项目的启发，感谢两位作者的分享：

- [duan602728596 / 48tools](https://github.com/duan602728596/48tools)
- [yk1z / yaya_msg](https://github.com/yk1z/yaya_msg)
