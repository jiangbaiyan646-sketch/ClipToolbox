import json
import os
import shutil
import ssl
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
os.chdir(root)
local = [str(root / d) for d in ("runtime-qt", "buildtools-local", ".buildtools") if Path(d).is_dir()]
sys.path[:0] = local
os.environ["PYTHONPATH"] = os.pathsep.join(local)
from imageio_ffmpeg import get_ffmpeg_exe

binary = Path("build/tools/ffmpeg.exe")
binary.parent.mkdir(parents=True, exist_ok=True)
shutil.copyfile(get_ffmpeg_exe(), binary)
args = [sys.executable, "-m", "PyInstaller", "--windowed", "--onedir",
        "--noupx", "--noconfirm", "--log-level", "WARN", "--name", "ClipToolbox",
        "--icon", "assets/app.ico"]
trust_file = Path(ssl.__file__).with_name("codex-rejected-cas.pem")
if trust_file.is_file():
    args.extend(["--add-data", f"{trust_file};."])
args.extend(["--add-data","LICENSE;."])
for name in ("wechat","alipay"):
    code = Path(f"assets/support/{name}.png")
    if code.is_file():
        args.extend(["--add-data",f"{code};assets/support"])
for asset in ("app.ico", "app.png", "defaults.json", "roster.json", "lucide", "LGPL-3.0.txt"):
    args.extend(["--add-data", f"assets/{asset};assets" + ("/lucide" if asset=="lucide" else "")])
version = json.loads(Path("assets/defaults.json").read_text("utf8"))["version"]
dist = Path(f"build/staging-{version}")
output = Path(f"dist/preview-{version}" if "--preview" in sys.argv else "dist")
output.mkdir(parents=True,exist_ok=True)
if (dist/"ClipToolbox/Data").exists() or (dist/"ClipToolbox/Recordings").exists():
    raise RuntimeError("构建目录含用户数据，已停止构建")
args.extend(["--distpath", str(dist)])
for module in ("numpy", "tkinter", "matplotlib", "pandas", "IPython", "scipy"):
    args.extend(["--exclude-module", module])
subprocess.run(args + ["main.py"], check=True)
bundle = dist/"ClipToolbox"
(bundle/"bin").mkdir(exist_ok=True)
shutil.copyfile(binary,bundle/"bin/ffmpeg.exe")
subprocess.run([str(bundle/"ClipToolbox.exe"), "--check"], check=True, timeout=90,
               env=dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH="",
                        PATH=os.path.join(os.environ["SystemRoot"], "System32")))
shutil.make_archive(str(output/"ClipToolbox-Portable"),"zip",dist,"ClipToolbox")
compiler = shutil.which("ISCC") or root/"build/inno/ISCC.exe"
subprocess.run([str(compiler),"/Q",f"/DVersion={version}",f"/DOutput={dist.resolve()}",
                f"/O{output.resolve()}","installer.iss"],check=True)
