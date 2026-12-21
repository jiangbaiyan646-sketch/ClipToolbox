import os
import secrets
import shutil
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib import request
from urllib.parse import urljoin, urlsplit
from replay_download import replay_problem

import PySide6
from PySide6.QtCore import Qt, QUrl, QLibrary, Signal
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QDialog, QSlider


def load_backend():
    if sys.platform=="win32":
        root = Path(PySide6.__file__).parent
        with os.add_dll_directory(str(root)):
            lib = QLibrary(str(root/"plugins/multimedia/ffmpegmediaplugin.dll"))
            lib.setLoadHints(QLibrary.PreventUnloadHint)
            lib.load()


class Playlist:
    """Serve only this replay's HLS segments to Qt on a random loopback path."""
    def __init__(self,url):
        with request.urlopen(url,timeout=12) as response:
            source = response.read(4_000_000).decode("utf-8-sig")
            base = response.url
        if not source.startswith("#EXTM3U"):
            raise ValueError("无效的回放列表")
        prefix = "/"+secrets.token_hex(16)+"/"
        manifest = prefix+"index.m3u8"
        segments = {}
        lines = []
        for line in source.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                target = urljoin(base,line)
                if urlsplit(target).netloc!=urlsplit(base).netloc or urlsplit(target).scheme not in ("https","http"):
                    raise ValueError("不支持跨站分段")
                line = prefix+str(len(segments))+".ts"
                segments[line] = target
            elif "URI=" in line or line.startswith("#EXT-X-STREAM-INF"):
                raise ValueError("需要直接播放")
            lines.append(line)
        body = ("\n".join(lines)+"\n").encode()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass

            def do_GET(self):
                try:
                    if self.path==manifest:
                        self.send_response(200)
                        self.send_header("Content-Type","application/vnd.apple.mpegurl")
                        self.send_header("Content-Length",str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    elif self.path in segments:
                        with request.urlopen(segments[self.path],timeout=15) as src:
                            self.send_response(200)
                            self.send_header("Content-Type","video/mp2t")
                            self.end_headers()
                            shutil.copyfileobj(src,self.wfile)
                    else:
                        self.send_error(404)
                except OSError:
                    self.close_connection = True

        self.server = ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}{manifest}"
        threading.Thread(target=self.server.serve_forever,args=(.05,),daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def clock(ms):
    s = max(0,ms)//1000
    return f"{s//3600:02}:{s//60%60:02}:{s%60:02}"


class Player(QDialog):
    ready = Signal(int,str,object,str)

    def __init__(self,parent,box,line,label,button):
        super().__init__(parent)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint,True)
        self.resize(850,540)
        self.serial = 0
        self.playlist = None
        load_backend()
        self.media = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.media.setAudioOutput(self.audio)
        layout = box(self,margin=12)
        self.video = QVideoWidget()
        self.video.setStyleSheet("background:black")
        self.media.setVideoOutput(self.video)
        layout.addWidget(self.video,1)
        self.message = label("","muted")
        layout.addWidget(self.message)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.sliderReleased.connect(lambda:self.media.setPosition(self.slider.value()))
        layout.addWidget(self.slider)
        self.toggle = button("播放",self.pause)
        self.time = label("")
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setFixedWidth(110)
        self.volume.setRange(0,100)
        self.volume.valueChanged.connect(lambda n:self.audio.setVolume(n/100))
        self.volume.setValue(65)
        line(layout,self.toggle,self.time,None,label("音量"),self.volume)
        self.media.positionChanged.connect(self.position)
        self.media.durationChanged.connect(lambda d:self.slider.setRange(0,d))
        self.media.seekableChanged.connect(self.slider.setEnabled)
        self.media.playbackStateChanged.connect(lambda *_:self.toggle.setText("暂停" if self.media.isPlaying() else "播放"))
        self.media.errorOccurred.connect(lambda *_:self.message.setText("播放失败，请重试或下载后播放"))
        self.ready.connect(self.start)

    def pause(self):
        if self.media.isPlaying():
            self.media.pause()
        else:
            self.media.play()

    def position(self,pos):
        if not self.slider.isSliderDown():
            self.slider.setValue(pos)
        self.time.setText(clock(pos)+" / "+clock(self.media.duration()))
        if pos>0:
            self.message.setText("正在播放电台" if not self.media.hasVideo() else "")

    def reset(self):
        self.serial += 1
        self.media.stop()
        self.media.setSource(QUrl())
        if self.playlist:
            self.playlist.close()
            self.playlist = None

    def play(self,title,resolve):
        self.reset()
        self.setWindowTitle(title)
        self.show()
        self.raise_()
        self.position(0)
        self.message.setText("正在加载回放…")
        serial = self.serial
        def work():
            relay = None
            try:
                url = resolve()
                if urlsplit(url).path.lower().endswith(".m3u8"):
                    try:
                        relay = Playlist(url)
                        url = relay.url
                    except ValueError:
                        pass
                if serial!=self.serial:
                    if relay:
                        relay.close()
                    return
                self.ready.emit(serial,url,relay,"")
            except Exception as exc:
                self.ready.emit(serial,"",None,replay_problem(exc))
        threading.Thread(target=work,daemon=True).start()

    def start(self,serial,url,relay,error):
        if serial!=self.serial:
            if relay:
                relay.close()
            return
        self.playlist = relay
        if error or not self.media.isAvailable():
            self.message.setText(error or "播放器组件不可用")
            return
        self.media.setSource(QUrl(url))
        self.media.play()

    def hideEvent(self,event):
        self.reset()
        super().hideEvent(event)
