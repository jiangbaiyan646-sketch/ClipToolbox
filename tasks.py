import re
import threading
import time
from urllib.parse import urlsplit

from core import Recorder, DouyinResolver, WeiboResolver, Offline
import pocket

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
        self.platform = "口袋48" if re.fullmatch(r"pocket48:\d+",url) else link(url)[1]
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
        self.live_id = None
        self.last_progress = 0
        self.last_written = 0
        self.suppressed = None
        self.quick = not url

    @property
    def recording(self):
        return self.state=="录制中" and self.rec.is_recording and self.rec.written>0

    @property
    def title(self):
        return f"{clean(self.name)}（{self.platform}）"

    @property
    def busy(self):
        return self.state not in ("待机","失败","已停止","已结束")

    def post(self, kind, data):
        if kind != "ffmpeg":
            self.events.put((self, kind, data))

    def probe(self, live_id=None):
        self.version += 1
        token = self.version
        attempt = self.retries
        self.state = "检测中"
        self.error = ""
        if self.platform == "口袋48":
            self.live_id = live_id
            if not live_id:
                self.state = "等待开播"
                return

        def run():
            resolver = None
            try:
                if live_id:
                    self.post("probe",(token,[pocket.source(live_id,attempt)],""))
                    return
                resolver = WeiboResolver() if self.platform=="微博" else DouyinResolver(self.opts.get("anchor"))
                streams = resolver.resolve(self.url)[1]
                self.post("probe",(token,streams,""))
            except Exception as exc:
                message = str(exc) if isinstance(exc,Offline) or live_id else "检测失败："+str(exc)
                self.post("probe",(token,[],message))
            finally:
                identity = getattr(resolver,"identity",None)
                if identity and identity!=self.opts.get("anchor"):
                    self.post("anchor",(token,identity))
        threading.Thread(target=run,daemon=True).start()

    def wait(self, reason):
        self.error = reason
        self.state = "连接失败" if reason.startswith("检测失败：") else "等待开播"
        self.next_check = time.monotonic()+30

    def begin(self, folder, streams):
        preferred = self.opts.get("quality", HIGHEST)
        stream = next((s for s in streams if s.quality==preferred),streams[0])
        if preferred not in (HIGHEST, stream.quality):
            self.post("status",f"{preferred} 不可用，已选 {stream.quality}")
        try:
            platform = {"微博":"weibo", "口袋48":"pocket"}.get(self.platform,"douyin")
            self.rec.start(stream,folder/self.title,platform)
        except Exception as exc:
            self.state = "失败"
            self.error = str(exc)
            self.post("error",self.error)
            return
        self.state = "录制中" if self.platform=="口袋48" else "连接中"
        self.last_progress = time.monotonic()
        self.last_written = 0
        if self.platform=="口袋48" and self.retries:
            self.post("status","正在分文件续录，断流期间可能有缺失")
        self.last_stream = stream.url.split("?")[0]
        self.session = self.rec.output_file
        self.error = ""

    def stop(self):
        if self.platform=="口袋48":
            self.suppressed = self.live_id if self.opts.get("auto") and self.state=="录制中" else None
        self.version += 1
        self.blocked = True
        if self.rec.is_recording:
            self.state = "保存中"
            threading.Thread(target=self.rec.stop,daemon=False).start()
        else:
            self.state = "已停止"

    def retry_pocket(self, reason):
        self.error = reason
        delays = (1, 2, 4, 6, 10, 15)
        if self.opts.get("retry",True) and self.retries<len(delays) and self.live_id:
            delay = delays[self.retries]
            self.retries += 1
            self.state = "重连中"
            self.next_check = time.monotonic()+delay
            self.post("status",f"{reason}，{delay} 秒后重新获取直播源（{self.retries}/{len(delays)}）")
        elif self.opts.get("auto"):
            self.wait(reason)
            self.retries = 0
        else:
            self.state = "已结束"
            self.post("status",reason+"，录制已结束")

    def advance(self):
        if self.platform=="口袋48" and self.state=="等待开播":
            return
        if self.state in ("等待开播","重连中","连接失败") and time.monotonic()>=self.next_check:
            self.probe(self.live_id)
        if self.platform=="口袋48" and self.state=="录制中":
            if self.rec.written != self.last_written:
                self.last_written = self.rec.written
                self.last_progress = time.monotonic()
                if self.rec.written>30:
                    self.retries = 0
            if not self.rec.is_recording:
                self.retry_pocket("直播流中断")
            elif self.opts.get("retry",True) and time.monotonic()-self.last_progress>20:
                self.state = "切换中"
                threading.Thread(target=self.rec.stop,daemon=False).start()
            return
        if self.state=="切换中" and not self.rec.is_recording:
            self.retry_pocket("20 秒未收到新内容")
            return
        if self.state in ("连接中","录制中") and self.rec.is_recording:
            if self.rec.written>self.last_written:
                self.last_written = self.rec.written
                self.last_progress = time.monotonic()
                if self.rec.written>30:
                    self.retries = 0
                if self.state=="连接中":
                    self.state = "录制中"
                    self.post("status","开始录制："+self.session.name)
            elif time.monotonic()-self.last_progress>=20:
                self.state = "重新检测中"
                self.post("status","20 秒没有收到新内容，正在断开连接")
                threading.Thread(target=self.rec.stop,daemon=False).start()
            return
        if self.state in ("连接中","重新检测中") and not self.rec.is_recording:
            if self.quick:
                self.state = "失败"
                self.post("status","连接中断，请重新解析直播源")
            elif not self.last_written:
                self.wait("检测失败：未收到直播数据")
                self.post("status","未收到直播数据，30 秒后重新检测")
            else:
                self.probe()
            return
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
        if self.platform=="口袋48" and self.suppressed and self.state=="已停止":
            self.state = "等待开播"
            self.live_id = None
