import re
import threading
import time
from urllib.parse import urlsplit

from core import Recorder, DouyinResolver, WeiboResolver

HIGHEST = "最高画质"


def link(raw):
    m = re.search(r"https?://[A-Za-z0-9./%_?=:+&~-]+", raw.replace(r"\://", "://"))
    url = m.group().rstrip(".") if m else ""
    host = urlsplit(url).hostname or ""
    if host in ("weibo.com", "www.weibo.com"):
        return url.replace("/wblive/m/", "/wblive/p/"), "微博"
    if host == "douyin.com" or host.endswith(".douyin.com"):
        return url, "抖音"
    return url, ""


def clean(name):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")[:60].rstrip(" .")


class Job:
    def __init__(self, url, options, events, ffmpeg):
        self.url = url
        self.opts = options
        self.name = options["name"]
        self.platform = link(url)[1]
        self.events = events
        self.rec = Recorder(self.post, ffmpeg)
        self.state = "待机"
        self.next_check = 0
        self.version = 0
        self.error = ""
        self.retries = 0
        self.session = None
        self.last_stream = None
        self.blocked = False

    @property
    def title(self):
        return f"{clean(self.name)}（{self.platform}）"

    @property
    def busy(self):
        return self.state not in ("待机","失败","已停止","已结束")

    def post(self, kind, data):
        if kind != "ffmpeg":
            self.events.put((self, kind, data))

    def probe(self):
        self.version += 1
        token = self.version
        self.state = "检测中"
        self.error = ""

        def run():
            try:
                resolver = WeiboResolver() if self.platform=="微博" else DouyinResolver()
                streams = resolver.resolve(self.url)[1]
                self.post("probe",(token,streams,""))
            except Exception as exc:
                self.post("probe",(token,[],str(exc)))
        threading.Thread(target=run,daemon=True).start()

    def wait(self, reason):
        self.error = reason
        self.state = "等待开播"
        self.next_check = time.monotonic()+30

    def begin(self, folder, streams):
        preferred = self.opts.get("quality", HIGHEST)
        stream = next((s for s in streams if s.quality==preferred),streams[0])
        if preferred not in (HIGHEST, stream.quality):
            self.post("status",f"{preferred} 不可用，已选 {stream.quality}")
        try:
            self.rec.start(stream,folder/self.title,"weibo" if self.platform=="微博" else "douyin")
        except Exception as exc:
            self.state = "失败"
            self.error = str(exc)
            self.post("error",self.error)
            return
        self.state = "录制中"
        self.last_stream = stream.url.split("?")[0]
        self.session = self.rec.output_file
        self.error = ""

    def stop(self):
        self.version += 1
        self.blocked = True
        if self.rec.is_recording:
            self.state = "保存中"
            threading.Thread(target=self.rec.stop,daemon=False).start()
        else:
            self.state = "已停止"

    def advance(self):
        if self.state in ("等待开播","重连中") and time.monotonic()>=self.next_check:
            self.probe()
        if self.state=="录制中":
            if self.rec.written>30:
                self.retries = 0
            if not self.rec.is_recording:
                if self.opts.get("retry",True) and self.retries<3:
                    self.retries += 1
                    self.state = "重连中"
                    self.next_check = time.monotonic()+5
                elif self.opts.get("auto"):
                    self.wait("直播中断，稍后重新检测")
                else:
                    self.state = "已结束"
        elif self.state=="保存中" and not self.rec.is_recording:
            self.state = "已停止"
