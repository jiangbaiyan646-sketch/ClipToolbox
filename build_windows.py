import os
import shutil
import ssl
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
os.chdir(root)
local = [str(root / d) for d in ("runtime-qt", ".buildtools") if Path(d).is_dir()]
sys.path[:0] = local
os.environ["PYTHONPATH"] = os.pathsep.join(local)
from imageio_ffmpeg import get_ffmpeg_exe

binary = Path("build/tools/ffmpeg.exe")
binary.parent.mkdir(parents=True, exist_ok=True)
shutil.copyfile(get_ffmpeg_exe(), binary)
args = [sys.executable, "-m", "PyInstaller", "--windowed", "--onefile",
        "--noupx", "--noconfirm", "--log-level", "WARN", "--name", "ClipToolbox",
        "--icon", "assets/app.ico", "--add-binary", f"{binary};."]
trust_file = Path(ssl.__file__).with_name("codex-rejected-cas.pem")
if trust_file.is_file():
    args.extend(["--add-data", f"{trust_file};."])
for asset in ("app.ico", "app.png", "defaults.json", "roster.json", "lucide"):
    args.extend(["--add-data", f"assets/{asset};assets" + ("/lucide" if asset=="lucide" else "")])
dist = Path("dist/preview" if "--preview" in sys.argv else "dist")
args.extend(["--distpath", str(dist)])
for module in ("numpy", "tkinter", "matplotlib", "pandas", "IPython", "scipy"):
    args.extend(["--exclude-module", module])
subprocess.run(args + ["main.py"], check=True)
subprocess.run([str(dist/"ClipToolbox.exe"), "--check"], check=True, timeout=90,
               env=dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH="",
                        PATH=os.path.join(os.environ["SystemRoot"], "System32")))
