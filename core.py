import html
import storage
import json
import os

import re

import subprocess
import threading
import time

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from urllib import request
from urllib.parse import quote, urlsplit
from naming import recording_path, start_time



USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)


@dataclass
class StreamCandidate:
    url: str
    media_type: str
    quality: str
    label: str
    broadcast_id: str = ""
    started: datetime | None = None


class Offline(RuntimeError):
    pass


class DouyinResolver:
    def __init__(self, identity=None):
        self.identity = identity

    @staticmethod
    def _page(share_url):
        req = request.Request(
            share_url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Referer": "https://www.douyin.com/",
            },
        )
        with request.urlopen(req, timeout=20) as resp:
            final_url = resp.geturl()
            raw = resp.read()
            charset = resp.headers.get_content_charset() or "utf-8"
            text = raw.decode(charset, errors="ignore")

        return final_url,text

    @staticmethod
    def _room(text, key):
        # Douyin embeds the room JSON inside a second, escaped JSON string.
        decoder = json.JSONDecoder()
        for match in re.finditer(r"self\.__\w+\.push\(",text):
            try:
                chunk = decoder.raw_decode(text,match.end())[0][1]
            except (ValueError,TypeError,KeyError,IndexError):
                continue
            if not isinstance(chunk,str):
                continue
            for field in re.finditer(r'"'+key+r'"\s*:\s*',chunk):
                try:
                    obj = decoder.raw_decode(chunk,field.end())[0]
                except ValueError:
                    continue
                if isinstance(obj,dict) and obj and (obj.get("room") if key=="roomInfo" else obj.get("owner")):
                    return obj
        raise RuntimeError("无法确认抖音直播间状态，请检查链接或稍后重试")

    def resolve(self, share_url: str) -> tuple[str, list[StreamCandidate]]:
        if not self.identity:
            final_url,text = self._page(share_url)
            if urlsplit(final_url).hostname!="live.douyin.com":
                room = self._room(text,"room")
                rid = str(room["owner"].get("webRid",""))
                uid = str(room["owner"].get("idStr") or room.get("ownerUserId",""))
                if rid.isdecimal() and uid.isdecimal():
                    self.identity = [rid,uid]
                else:
                    return self._streams(final_url,room)
        if self.identity:
            rid,uid = self.identity
            if not re.fullmatch("[0-9]+",rid):
                raise RuntimeError("直播间编号无效")
            final_url,text = self._page("https://live.douyin.com/"+rid)
        info = self._room(text,"roomInfo")
        current = [str(info.get("web_rid","")),str((info.get("anchor") or {}).get("id_str",""))]
        if self.identity and current!=self.identity:
            raise RuntimeError("无法核对主播身份，已暂停录制，请检查链接")
        if all(v.isdecimal() for v in current):
            self.identity = current
        return self._streams(final_url,info["room"],info.get("web_stream_url"))

    def _streams(self,final_url,room,web_stream=None):
        if str(room.get("status"))=="4":
            raise Offline("抖音直播间未开播")
        if str(room.get("status"))!="2":
            raise RuntimeError("无法确认抖音开播状态")
        sources = [web_stream,room.get("stream_url"),room.get("streamUrl")]
        candidates = self._extract_streams(json.dumps(sources,ensure_ascii=False).replace('\\"','"'))
        if not candidates:
            raise RuntimeError("没有在页面里找到可录制的 flv/m3u8 地址，可能直播已结束或页面风控变了。")
        for stream in candidates:
            stream.broadcast_id = str(room.get("id_str") or room.get("idStr") or room.get("id") or room.get("room_id") or "")
            stream.started = start_time(room)
        return final_url, candidates

    def _extract_streams(self, page_text: str) -> list[StreamCandidate]:
        cleaned = html.unescape(page_text)
        cleaned = cleaned.replace("\\u0026", "&").replace("\\/", "/")

        pattern = re.compile(r"https?://[^\"'<>\s]+?(?:\.flv|\.m3u8)[^\"'<>\s]*", re.I)
        seen: set[str] = set()
        results: list[StreamCandidate] = []

        for match in pattern.finditer(cleaned):
            url = match.group(0).rstrip("\\,;)")
            url = url.replace("\\u0026", "&").replace("&amp;", "&")
            if url in seen:
                continue
            seen.add(url)

            lowered = url.lower()
            media_type = "flv" if ".flv" in lowered else "m3u8"
            quality = self._guess_quality(lowered)
            label = f"{media_type.upper()} - {quality}"
            if "only_audio=1" in lowered:
                label += "（仅音频）"
            results.append(StreamCandidate(url=url, media_type=media_type, quality=quality, label=label))

        usable = [item for item in results if "only_audio=1" not in item.url.lower()]
        return sorted(usable or results, key=self._sort_key)

    @staticmethod
    def _guess_quality(url: str) -> str:
        if "_or4" in url:
            return "原画/高码率"
        if "000hd" in url or "_hd" in url:
            return "高清"
        if "_md" in url:
            return "标清"
        if "000sd" in url or "_sd" in url:
            return "流畅"
        if "000ld" in url or "_ld" in url:
            return "极速"
        return "默认"

    @staticmethod
    def _sort_key(item: StreamCandidate) -> tuple[int, int]:
        quality_rank = {
            "原画/高码率": 0,
            "高清": 1,
            "默认": 2,
            "标清": 3,
            "流畅": 4,
            "极速": 5,
        }.get(item.quality, 9)
        type_rank = 0 if item.media_type == "flv" else 1
        return quality_rank, type_rank


class WeiboResolver:
    def resolve(self, share_url: str) -> tuple[str, list[StreamCandidate]]:
        parsed = urlsplit(share_url)
        match = re.fullmatch(r"/l/wblive/p/show/(1022:\d+)", parsed.path)
        if parsed.scheme not in {"http", "https"} or parsed.hostname not in {"weibo.com", "www.weibo.com"} or not match:
            raise RuntimeError("请输入微博直播间链接，例如 https://weibo.com/l/wblive/p/show/1022:...。")

        live_id = match.group(1)
        page_url = f"https://weibo.com/l/wblive/p/show/{live_id}"
        api_url = f"https://weibo.com/l/!/2/wblive/room/show_pc_live.json?live_id={quote(live_id)}"
        req = request.Request(api_url, headers={"User-Agent": USER_AGENT, "Referer": page_url})
        with request.urlopen(req, timeout=20) as resp:
            payload = json.load(resp)

        if payload.get("code") != 100000:
            raise RuntimeError(payload.get("msg") or "微博直播信息获取失败。")
        info = payload.get("data") or {}
        if str(info.get("status")) != "1" or str(info.get("play_switch")) != "1":
            raise Offline("这个微博直播间目前未开播，或直播不可观看。")
        candidates = []
        seen = set()
        for key in ("live_origin_flv_url", "live_origin_hls_url"):
            url = info.get(key)
            if not isinstance(url, str) or url in seen or not url.startswith(("http://", "https://")):
                continue
            media_type = "m3u8" if ".m3u8" in url.lower() else "flv" if ".flv" in url.lower() else None
            if not media_type:
                continue
            variants = [url]
            parts = urlsplit(url)
            match = re.search(r"_wb(\d{3,4})(?=avc\.flv$)", parts.path, re.I) if media_type == "flv" else None
            if match:
                for height in (1080, 720, 540, 480):
                    path = parts.path[:match.start(1)] + str(height) + parts.path[match.end(1):]
                    variant = parts._replace(path=path).geturl()
                    if variant != url and self._flv_available(variant, page_url):
                        variants.append(variant)
            for variant in variants:
                if variant in seen:
                    continue
                seen.add(variant)
                quality_match = re.search(r"_wb(\d{3,4})", urlsplit(variant).path, re.I)
                quality = f"{quality_match.group(1)}p" if quality_match else "默认"
                candidates.append(StreamCandidate(variant, media_type, quality, f"{media_type.upper()} - {quality}"))
        if not candidates:
            raise RuntimeError("微博接口没有返回可录制的直播流，可能直播刚结束或接口已变化。")
        candidates.sort(key=lambda item: (-int(item.quality[:-1]) if item.quality.endswith("p") else 0, item.media_type != "flv"))
        for stream in candidates:
            stream.broadcast_id = str(info.get("live_id") or live_id)
            stream.started = start_time(info)
        return page_url, candidates

    @staticmethod
    def _flv_available(url: str, page_url: str) -> bool:
        req = request.Request(url, headers={"User-Agent": USER_AGENT, "Referer": page_url}, method="HEAD")
        try:
            with request.urlopen(req, timeout=8) as resp:
                media_type = resp.headers.get_content_type()
                return resp.status == 200 and ("flv" in media_type or "octet-stream" in media_type)
        except (OSError, ValueError):
            return False


class Recorder:
    def __init__(self, on_event, get_ffmpeg_path):
        self.on_event = on_event
        self.get_ffmpeg_path = get_ffmpeg_path
        self.proc: subprocess.Popen | None = None
        self.written = 0.0
        self.output_file: Path | None = None
        self.candidate: StreamCandidate | None = None
        self.segment_start = 0.0
        self.segment_count = 0
        self.broadcast = None
        self._lock = threading.Lock()

    @property
    def is_recording(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, stream: StreamCandidate, output_dir: Path, platform: str, *, reconnect=False) -> None:
        ffmpeg_path = self.get_ffmpeg_path()
        if not ffmpeg_path:
            raise RuntimeError("没有找到 ffmpeg。请点击“选择 ffmpeg 文件夹”，选择 ffmpeg.exe 所在文件夹。")

        with self._lock:
            if self.is_recording:
                raise RuntimeError("已经在录制中。")

            self.broadcast,self.output_file = recording_path(
                output_dir,stream,platform,self.broadcast if reconnect else None)
            self.candidate = stream
            self.written = 0.0
            self.segment_start = 0.0
            self.segment_count = 0

            cmd = [
                str(ffmpeg_path),
                "-hide_banner",
                "-n", "-progress", "pipe:2", "-nostats", "-stats_period", "0.25",
                "-analyzeduration", "750000", "-probesize", "1000000",
                "-rw_timeout", "20000000",
                "-user_agent",
                USER_AGENT,
                "-headers",
                f"Referer: https://{'weibo.com' if platform == 'weibo' else 'live.douyin.com'}/\r\n",
                "-i",
                stream.url,
                "-flush_packets", "1",
                "-c",
                "copy",
            ]
            if platform == "pocket":
                # The original Pocket recorder uses direct input. RTMP rejects HTTP options.
                del cmd[cmd.index("-user_agent"):cmd.index("-i")]
            if stream.media_type == "m3u8":
                cmd.extend(["-movflags", "+frag_keyframe+empty_moov+default_base_moof", "-frag_duration", "1000000"])
            cmd.append(str(self.output_file))

            self.proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="ignore",
            )

        threading.Thread(target=self._watch_ffmpeg, args=(self.proc,self.output_file), daemon=False).start()
        self.on_event("status", "正在连接直播源…" if platform!="pocket" else f"开始录制：{self.output_file.name}")

    def stop(self) -> None:
        with self._lock:
            proc = self.proc
        if not proc or proc.poll() is not None:
            return
        try:
            proc.stdin.write("q\n")
            proc.stdin.flush()
        except OSError:
            pass
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        self.on_event("status", "录制已停止。")

    def elapsed(self) -> float:
        return self.written if self.is_recording else 0.0

    def cut_segment_now(self) -> None:
        if not self.is_recording:
            raise RuntimeError("请先开始录制。")
        end_time = self.elapsed()
        start = self.segment_start
        duration = max(0.0, end_time - start)
        if duration < 1:
            raise RuntimeError("这一段还太短，至少录 1 秒以上再切。")
        self._cut_async(start, duration, "segment")
        self.segment_start = end_time

    def cut_recent(self, seconds: int) -> None:
        if not self.is_recording:
            raise RuntimeError("请先开始录制。")
        end_time = self.elapsed()
        duration = min(float(seconds), end_time)
        start = max(0.0, end_time - duration)
        if duration < 1:
            raise RuntimeError("录制时间还太短，稍等一会儿再切。")
        self._cut_async(start, duration, f"last_{int(duration)}s")

    def _cut_async(self, start: float, duration: float, tag: str) -> None:
        index,out_file = self.broadcast.next_clip()
        self.segment_count = index
        threading.Thread(target=self._cut_worker, args=(self.output_file, index, start, duration, out_file), daemon=False).start()
        self.on_event("status", f"正在导出切片 #{index}，时长 {duration:.1f} 秒...")

    def _cut_worker(self, source, index: int, start: float, duration: float, out_file: Path) -> None:
        ffmpeg_path = self.get_ffmpeg_path()
        if not ffmpeg_path:
            self.on_event("error", "没有找到 ffmpeg，无法导出切片。")
            return

        time.sleep(1.0)
        if not source:
            return
        folder = out_file.parent
        temp = out_file.with_suffix(".part.mp4")
        cmd = [
            str(ffmpeg_path),
            "-hide_banner",
            "-y",
            "-ss",
            f"{start:.3f}",
            "-i",
            str(source),
            "-t",
            f"{duration:.3f}",
            "-c",
            "copy",
            "-avoid_negative_ts",
            "make_zero",
            str(temp),
        ]
        try:
            folder.mkdir(exist_ok=True)
            ret = subprocess.run(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if ret.returncode == 0 and temp.stat().st_size > 1024:
                temp.rename(out_file)
                storage.track(out_file)
                self.on_event("clip", out_file)
                return
            temp.unlink(missing_ok=True)
            self.on_event("error", f"切片 #{index} 导出失败，可以等录制多几秒后再试。")
        except OSError as exc:
            self.on_event("error", str(exc))

    def _watch_ffmpeg(self, proc, output) -> None:
        if not proc or not proc.stderr:
            return
        last_line = ""
        for line in proc.stderr:
            line = line.strip()
            if not line:
                continue
            last_line = line
            if line.startswith("out_time_us=") and proc is self.proc:
                value = line.partition("=")[2]
                if value.isdigit():
                    self.written = max(self.written, int(value)/1_000_000)
            if "time=" in line or "frame=" in line:
                self.on_event("ffmpeg", line)
        proc.stderr.close()
        code = proc.wait()
        try:
            if output.stat().st_size==0:
                output.unlink()
            else:
                storage.track(output)
        except OSError:
            pass
        if code != 0:
            self.on_event("error", f"ffmpeg 已退出，代码 {code}。最后信息：{last_line[:180]}")




def format_seconds(seconds: float) -> str:
    total = int(seconds)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"
