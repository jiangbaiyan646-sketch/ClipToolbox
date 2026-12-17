# 切片工具箱 · ClipToolbox

支持抖音、微博和口袋48的直播录制与实时切片桌面工具。可同时录制多个直播间，分别等待开播和导出片段。

## v0.2.7 使用提示

- 抖音：添加直播分享链接后，程序会尝试识别并记住主播身份，后续检测主播的新场次。链接失效或无法确认身份时，请更新链接。
- 抖音和微博：连接成功并收到录制数据后才显示「录制中」。管理页会定期检测开播；快速录制适合临时任务。
- 口袋48：在成员名单按团体、队伍或姓名查找成员。关注后可在直播间管理设置自动录制；直播大厅临时录制不会自动关注。连麦断流时可尝试分文件续录，断流期间可能有缺失。
- 历史直播：按日期和类型查询公开回放，可在线播放或批量下载。百分比按时长估算，下载文件位于「成员名（口袋48）/开播日期/直播回放」。

## Windows x64

到 [Releases](https://github.com/jiangbaiyan646-sketch/ClipToolbox/releases/latest) 下载 **ClipToolbox.exe**，双击运行。无需安装 Python 或 FFmpeg。Source code 是源码，不是 Windows 程序。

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

输出为 dist/ClipToolbox.exe。构建脚本会启动离屏自检并检查内置 FFmpeg。自检不包含实际直播录制测试。

## 第三方组件

- [Python](https://www.python.org/downloads/source/) 与 [PyInstaller](https://pyinstaller.org/)。
- [PySide6 / Qt 6.8.3](https://download.qt.io/archive/qt/6.8/6.8.3/)（[LGPLv3](https://www.gnu.org/licenses/lgpl-3.0.html)）。可在源码环境中替换 Qt 库重新构建。
- Windows 版通过 [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg) 携带独立的 FFmpeg 7.1 essentials_build（[构建方](https://www.gyan.dev/ffmpeg/builds/)、[FFmpeg 源码](https://ffmpeg.org/releases/ffmpeg-7.1.tar.xz)、[GPLv3](https://www.gnu.org/licenses/gpl-3.0.html)）。可在设置中选用其他 FFmpeg。
- [Lucide 图标许可](assets/lucide/LICENSE)。
