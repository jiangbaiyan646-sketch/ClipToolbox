"""Read public release metadata; accept only matching, digest-verified assets."""
import hashlib
import json
import re
from urllib import request
from urllib.parse import urlsplit

PROJECT = "jiangbaiyan646-sketch/ClipToolbox"
API = f"https://api.github.com/repos/{PROJECT}/releases/latest"
RELEASES = f"https://github.com/{PROJECT}/releases"


def version(tag):
    if not re.fullmatch(r"v?\d+\.\d+\.\d+",tag):
        raise ValueError("版本号格式不支持")
    return tuple(map(int,tag.lstrip("v").split(".")))


def latest():
    req = request.Request(API,headers={"Accept":"application/vnd.github+json",
                                      "User-Agent":"ClipToolbox"})
    with request.urlopen(req,timeout=12) as src:
        release = json.load(src)
    if release.get("draft") or release.get("prerelease"):
        raise ValueError("不是正式版本")
    version(release["tag_name"])
    return release


def asset(release,portable):
    name = "ClipToolbox-Portable.zip" if portable else "ClipToolbox-Setup.exe"
    tag = release["tag_name"]
    version(tag)
    for item in release.get("assets",[]):
        if (item["name"]==name and item["browser_download_url"]==f"{RELEASES}/download/{tag}/{name}"
                and re.fullmatch("sha256:[0-9a-f]{64}",item.get("digest") or "")
                and 0<item["size"]<=1024**3):
            return item


def download(item,folder,progress,cancel):
    folder.mkdir(parents=True,exist_ok=True)
    dest = folder/item["name"]
    tmp = dest.with_suffix(".part")
    digest = hashlib.sha256()
    try:
        with request.urlopen(item["browser_download_url"],timeout=25) as src, tmp.open("wb") as out:
            if urlsplit(src.url).scheme!="https":
                raise ValueError("下载连接无效")
            while not cancel.is_set():
                block = src.read(256*1024)
                if not block:
                    break
                out.write(block)
                digest.update(block)
                if out.tell()>item["size"]:
                    raise ValueError("下载大小不匹配")
                progress(out.tell()*100//item["size"])
        if cancel.is_set():
            return None
        if tmp.stat().st_size!=item["size"] or "sha256:"+digest.hexdigest()!=item["digest"]:
            raise ValueError("更新包校验失败")
        tmp.replace(dest)
        return dest
    finally:
        tmp.unlink(missing_ok=True)
