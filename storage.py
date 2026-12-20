"""Application-owned data is separate from user media and installation files."""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

data = None
pointer = None
portable = False
lock = threading.RLock()
MARK = ".cliptoolbox-v3"
OWNER = "ClipToolbox data v3"


def write(path,content):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp = path.with_suffix(path.suffix+".new")
    tmp.write_text(content,encoding="utf8")
    tmp.replace(path)


def owned(root):
    marker = root/MARK
    return marker.is_file() and marker.read_text("utf8")==OWNER


def initialize(app,legacy,is_portable,chosen=None,recordings=None,import_old=True):
    global data,pointer,portable
    portable = is_portable
    pointer = (app if portable else legacy)/"storage-v3.txt"
    if pointer.is_file() and not chosen:
        target = Path(pointer.read_text("utf8"))
        if not target.is_absolute() or not owned(target):
            raise ValueError("软件数据目录不可用，请检查磁盘或恢复原目录。")
    else:
        target = Path(chosen) if chosen else (app/"Data" if portable else legacy/"Data")
        if not target.is_absolute() or target==app or target==legacy:
            raise ValueError("请选择独立的软件数据文件夹。")
        target.mkdir(parents=True,exist_ok=True)
        if not owned(target):
            if any(target.iterdir()):
                raise ValueError("软件数据目录不为空，请选择新的空文件夹。")
            write(target/MARK,OWNER)
    config = target/"Config/settings.json"
    if not config.exists():
        old = legacy/"settings.json"
        cfg = {}
        if import_old and not portable and old.is_file():
            cfg = json.loads(old.read_text("utf8"))
            shutil.copy2(old,target/"settings-v2.bak")
        if recordings:
            cfg["folder"] = str(recordings)
        write(config,json.dumps(cfg,ensure_ascii=False,indent=2))
    if target!=(app/"Data") or not portable:
        write(pointer,str(target))
    data = target
    return config


def database(root):
    old = root/".recordings.sqlite3"
    if data is None:
        return old
    name = hashlib.sha256(str(root.resolve()).casefold().encode()).hexdigest()
    path = data/"Database"/(name+".sqlite3")
    with lock:
        path.parent.mkdir(exist_ok=True)
        if old.is_file() and not path.exists():
            tmp = path.with_suffix(".copy")
            with closing(sqlite3.connect(old.absolute().as_uri()+"?mode=ro",uri=True)) as src, closing(sqlite3.connect(tmp)) as dst:
                src.backup(dst)
            tmp.replace(path)
    return path


def cache(path,live):
    old = path.parent/(live+".parts")
    if data is None:
        return old
    dest = data/"Cache"/old.name
    if old.is_dir() and not dest.exists():
        for file in old.glob("*/*.ts"):
            if re.fullmatch("[a-f0-9]{64}",file.parent.name) and re.fullmatch("[0-9]+[.]ts",file.name):
                out = dest/file.parent.name/file.name
                out.parent.mkdir(parents=True,exist_ok=True)
                tmp = out.with_suffix(".tmp")
                shutil.copyfile(file,tmp)
                tmp.replace(out)
    return dest


def track(file):
    if data is None:
        return
    try:
        st = file.stat()
        if not st.st_size:
            return
        row = [str(file.resolve()),st.st_size,st.st_mtime_ns,st.st_ino]
        with lock, (data/"media.jsonl").open("a",encoding="utf8") as out:
            out.write(json.dumps(row,ensure_ascii=False)+"\n")
    except OSError:
        # A missing entry always means preserve the video during uninstall.
        pass


def media(root):
    catalog = root/"media.jsonl"
    if not catalog.exists():
        return
    for line in catalog.read_text("utf8").splitlines():
        try:
            name,size,stamp,inode = json.loads(line)
            path = Path(name)
            if (not path.is_absolute() or path.resolve()!=path or
                    path.parent.name not in ("完整录播","实时切片","直播回放") or
                    path.suffix not in (".mp4",".flv") or
                    not re.fullmatch(r"\d{4}-\d\d-\d\d",path.parent.parent.name)):
                continue
            st = path.stat()
            if (st.st_size,st.st_mtime_ns,st.st_ino)==(size,stamp,inode):
                yield path
        except (ValueError,TypeError,OSError):
            continue


def managed(root,cache_only=False):
    if not owned(root):
        raise ValueError("未识别的软件数据目录")
    patterns = ["Cache/*.parts/*/*.ts","Cache/*.parts/*/*.tmp","Cache/*.parts/*/local.m3u8"]
    if not cache_only:
        patterns += ["Config/settings.json","settings-v2.bak","Database/*.sqlite3",
                     "Logs/回放下载.log","media.jsonl","Updates/ClipToolbox-Setup.exe",
                     "Updates/ClipToolbox-Portable.zip","Updates/ClipToolbox-*.part"]
    for pattern in patterns:
        for file in root.glob(pattern):
            if pattern.startswith("Database") and not re.fullmatch("[a-f0-9]{64}",file.stem):
                continue
            if pattern.startswith("Cache") and not (re.fullmatch("[a-f0-9]{64}",file.parent.name)
                    and re.fullmatch(r"\d+\.parts",file.parent.parent.name)
                    and (file.name=="local.m3u8" or file.stem.isdecimal())):
                continue
            if file.is_file() and file.resolve()==file and file.is_relative_to(root):
                yield file


def cleanup(root,cache_only=False):
    parents = set()
    for file in managed(root,cache_only):
        file.unlink()
        parents.update(p for p in file.parents if p!=root and p.is_relative_to(root))
    if not cache_only:
        (root/MARK).unlink()
        parents.add(root)
    for directory in sorted(parents,key=lambda d:len(d.parts),reverse=True):
        try:
            directory.rmdir()
        except OSError:
            pass


def relocate(target):
    global data
    source = data
    target = target.resolve()
    if target==source:
        return
    if target.is_relative_to(source) or source.is_relative_to(target):
        raise ValueError("新旧数据目录不能相互包含。")
    target.mkdir(parents=True,exist_ok=True)
    if any(target.iterdir()):
        raise ValueError("请选择空文件夹。")
    with lock:
        for file in managed(source):
            out = target/file.relative_to(source)
            out.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(file,out)
        write(target/MARK,OWNER)
        write(pointer,str(target))
        data = target
        cleanup(source)
