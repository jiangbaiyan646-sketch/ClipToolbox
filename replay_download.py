"""Pocket48 VOD: cache complete MPEG-TS segments and remux without transcoding."""
import hashlib
from contextlib import suppress
import tempfile
from pathlib import Path
import storage
import math
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import datetime
from http.client import HTTPException
from urllib import request
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit


class Interrupted(Exception):
    pass


class Retryable(Exception):
    pass


MISSING = "直播不存在或已删除"
PENDING = "回放生成中，请稍后再试"
EXPIRED = "回放链接已过期，请重新获取"
NETWORK = "网络连接异常，请稍后重试"
UNKNOWN = "回放解析失败，请稍后重试"


class ReplayError(Exception):
    """A resolved, user-facing error that reconnecting cannot fix."""


def replay_problem(exc):
    if isinstance(exc,ReplayError):
        return str(exc)
    cause = exc.__cause__ or exc
    if isinstance(cause,HTTPError):
        if cause.code in (401,403):
            return "访问被拒绝或链接已过期，请重新获取"
        if cause.code==429:
            return "请求过于频繁，请稍后重试"
        return NETWORK if cause.code>=500 or cause.code==408 else UNKNOWN
    if isinstance(cause,(OSError,HTTPException)):
        return NETWORK
    return UNKNOWN


def seconds_of(duration):
    result = 0
    for part in duration.split(":"):
        if not part.isdecimal():
            return 0
        result = result*60+int(part)
    return result


def progress_text(duration, micros, size):
    return format_progress(seconds_of(duration),micros/1000000,size)


def format_progress(seconds,done,size):
    pct = f"{min(99,int(max(0,done)*100/seconds))}%" if seconds else "下载中"
    if size and pct=="0%":
        pct = "不足 1%"
    return f"{pct} · {size/1048576:.1f} MB"


def manifest(url):
    with request.urlopen(url,timeout=60) as response:
        base = response.url
        lines = response.read().decode("utf-8-sig").splitlines()
    if not lines or lines[0].strip()!="#EXTM3U":
        raise Retryable("回放列表无效，地址可能已过期")
    if any(line.startswith(("#EXT-X-STREAM-INF","#EXT-X-KEY","#EXT-X-MAP",
                            "#EXT-X-BYTERANGE","#EXT-X-PART")) for line in lines):
        return None
    if "#EXT-X-ENDLIST" not in lines:
        raise Retryable("回放列表尚未完整")
    parts = []
    length = None
    for i,line in enumerate(lines):
        line = line.strip()
        if line.startswith("#EXTINF:"):
            length = float(line[8:].split(",")[0])
        elif line and not line.startswith("#"):
            target = urljoin(base,line)
            p = urlsplit(target)
            if (p.scheme not in ("https","http") or p.netloc!=urlsplit(base).netloc
                    or not p.path.lower().endswith(".ts")):
                return None
            if length is None or not math.isfinite(length) or length<0:
                raise Retryable("分片时长无效")
            name = f"{len(parts):06}.ts"
            lines[i] = name
            parts.append((name,target,length))
            length = None
    if not parts or length is not None:
        raise Retryable("回放分片列表不完整")
    # Never persist signed URLs. Only keep tags needed to read local segments.
    local = [s for s in lines if not s.startswith("#") or s.startswith(
        ("#EXTM3U","#EXTINF:","#EXT-X-TARGETDURATION:","#EXT-X-VERSION:",
         "#EXT-X-MEDIA-SEQUENCE:","#EXT-X-DISCONTINUITY","#EXT-X-ENDLIST"))]
    return parts,"\n".join(local)+"\n"


def fetch(url,cancel):
    data = bytearray()
    with request.urlopen(url,timeout=60) as src:
        while not cancel.is_set():
            block = src.read(128*1024)
            if not block:
                break
            data.extend(block)
        if cancel.is_set():
            raise Interrupted()
        expected = src.headers.get("Content-Length")
        if expected and len(data)!=int(expected):
            raise Retryable("分片传输不完整")
    if not data or len(data)%188 or data[0]!=0x47:
        raise Retryable("分片数据不完整")
    return data


def cache_key(parts):
    # A refreshed signature must not invalidate a previously fetched segment.
    return hashlib.sha256(repr([(urlsplit(u).path,t) for _,u,t in parts]).encode()).hexdigest()


def cache_parts(plan,folder,cancel,progress,resolve,log):
    parts,body = plan
    key = cache_key(parts)
    cache = folder/key
    cache.mkdir(parents=True,exist_ok=True)
    total = sum(t for _,_,t in parts)
    done = size = 0
    missing = []
    for index,(name,_,length) in enumerate(parts):
        if cancel.is_set():
            raise Interrupted()
        file = cache/name
        cached = file.stat().st_size if file.exists() else 0
        if not cached or cached%188:
            missing.append(index)
        else:
            size += cached
            done += length

    initial_size,initial_time = size,done
    started = refreshed = time.monotonic()
    refresh_needed = False

    def report():
        elapsed = max(.01,time.monotonic()-started)
        speed = (size-initial_size)/1048576/elapsed
        eta = "估算中"
        if done>initial_time:
            remaining = max(0,math.ceil((total-done)*elapsed/(done-initial_time)))
            eta = f"约 {remaining//3600:02}:{remaining//60%60:02}:{remaining%60:02}"
        phase = f" · 补传 {attempt}/10" if attempt else ""
        progress(format_progress(total,done,size)+phase+f"\n{speed:.2f} MB/s · {eta}")

    # Only the coordinator writes files and changes counters. Each round visits
    # each missing segment once, leaving healthy transfers free to continue.
    with ThreadPoolExecutor(max_workers=3) as pool:
        for attempt in range(11):
            if not missing:
                break
            if cancel.is_set():
                raise Interrupted()
            report()
            if attempt and cancel.wait(min(2**(attempt-1),15)):
                raise Interrupted()
            failed = []
            pending = {}
            cursor = 0
            while cursor<len(missing) or pending:
                if cancel.is_set():
                    raise Interrupted()
                now = time.monotonic()
                if now-refreshed>=900 or (refresh_needed and (now-refreshed>=5 or not pending)):
                    refreshed = now
                    try:
                        fresh = manifest(resolve())
                    except (OSError,HTTPException,RuntimeError,ValueError,Retryable) as exc:
                        log("刷新地址失败："+reason(exc))
                        refresh_needed = True
                    else:
                        if not fresh or cache_key(fresh[0])!=key:
                            raise RuntimeError("回放清单已变化，已保留缓存，请重新下载")
                        parts,body = fresh
                        refresh_needed = False
                while len(pending)<3 and cursor<len(missing):
                    if cancel.is_set():
                        raise Interrupted()
                    index = missing[cursor]
                    cursor += 1
                    pending[pool.submit(fetch,parts[index][1],cancel)] = index
                completed,_ = wait(pending,timeout=1,return_when=FIRST_COMPLETED)
                for future in completed:
                    index = pending.pop(future)
                    name,_,length = parts[index]
                    try:
                        data = future.result()
                    except (HTTPException,OSError,Retryable) as exc:
                        failed.append(index)
                        log(f"分片 {index+1}/{len(parts)} 第{attempt+1}次：{reason(exc)}")
                        if isinstance(exc,HTTPError) and exc.code in (401,403,404,410):
                            refresh_needed = True
                        continue
                    file = cache/name
                    tmp = file.with_suffix(".tmp")
                    tmp.write_bytes(data)
                    tmp.replace(file)
                    size += len(data)
                    done += length
                report()
            missing = failed
            refresh_needed = bool(failed)
    if missing:
        raise RuntimeError(f"仍有 {len(missing)} 个分片未完成，已保留缓存，点击重试可续传")
    listing = cache/"local.m3u8"
    listing.write_text(body,encoding="utf-8")
    progress(f"合并中 · {size/1048576:.1f} MB")
    return str(listing.resolve()),total


def mux(source,local,expected,duration,temp,exe,cancel,progress):
    options = ["-protocol_whitelist","file"] if local else [
        "-rw_timeout","60000000","-protocol_whitelist","http,https,tcp,tls,crypto"]
    cmd = [str(exe),"-nostdin","-v","error","-y",*options,"-i",source,
           "-map","0:v?","-map","0:a?","-c","copy","-progress","pipe:1",
           "-stats_period","0.4",str(temp)]
    written = 0
    detail = ""
    with subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                          creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)) as proc:
        def read_progress():
            nonlocal written, detail
            for raw in proc.stdout:
                key,_,value = raw.strip().partition(b"=")
                if key==b"out_time_us" and value.isdigit():
                    written = max(written,int(value))
                    if not local and temp.exists():
                        progress(progress_text(duration,written,temp.stat().st_size))
                for token,label in ((b"403","访问被拒绝或链接过期"),(b"404","媒体地址不可用"),
                                    (b"timed out","连接超时"),(b"No space left","磁盘空间不足"),
                                    (b"Invalid data","音视频数据无效")):
                    if token in raw and key.startswith(b"["):
                        detail = label
        reader = threading.Thread(target=read_progress,daemon=True)
        reader.start()
        try:
            while proc.poll() is None:
                if cancel.wait(.2):
                    raise Interrupted()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            reader.join()
        error = RuntimeError if local else Retryable
        if proc.returncode or not temp.exists() or temp.stat().st_size<1024 or not written:
            raise error(detail or f"FFmpeg 处理失败，退出码 {proc.returncode}")
        actual = written/1000000
        if actual+max(1,min(5,expected*.02))<expected:
            raise error(f"回放不完整：实际 {actual:.1f} 秒，预计 {expected:.1f} 秒")


def reason(exc):
    if isinstance(exc,HTTPError):
        return f"HTTP {exc.code} "+{403:"访问被拒绝或链接过期",404:"回放或分片不存在",
                                  429:"请求过于频繁"}.get(exc.code,"服务器响应异常")
    if isinstance(exc,URLError):
        exc = exc.reason
    if isinstance(exc,TimeoutError):
        return "网络连接超时"
    if isinstance(exc,(ConnectionError,HTTPException)):
        return "网络连接中断"
    if isinstance(exc,Retryable):
        return str(exc)
    return f"连接异常（{type(exc).__name__}）"


def transfer(resolve,duration,path,exe,cancel,progress,*,cache_dir=None,live_id=None):
    if path.exists() or cancel.is_set():
        return
    log_dir = storage.data/"Logs" if storage.data else path.parent
    def log(message):
        # Missing or read-only log directories must not mask the original error.
        with suppress(OSError):
            log_dir.mkdir(parents=True,exist_ok=True)
            with (log_dir/"回放下载.log").open("a",encoding="utf-8") as out:
                out.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {path.stem} {message}\n")
            return True
        return False

    for attempt in range(6):
        temp = None
        try:
            if cancel.is_set():
                return
            try:
                url = resolve()
                plan = manifest(url) if urlsplit(url).path.lower().endswith(".m3u8") else None
            except (OSError,HTTPException,RuntimeError) as exc:
                raise Retryable(reason(exc.__cause__ or exc)) from exc
            if cancel.is_set():
                return
            # storage.cache may migrate old segments, so defer it until resolution succeeds.
            folder = cache_dir or (storage.cache(path,live_id) if live_id else path.with_suffix(".parts"))
            folder.mkdir(parents=True,exist_ok=True)
            path.parent.mkdir(parents=True,exist_ok=True)
            source,expected = (cache_parts(plan,folder,cancel,progress,resolve,log) if plan
                               else (url,seconds_of(duration)))
            if cancel.is_set():
                return
            if storage.data:
                with tempfile.NamedTemporaryFile(dir=path.parent,prefix=".cliptoolbox-",suffix=".part.mp4",delete=False) as handle:
                    temp = Path(handle.name)
            else:
                temp = folder/"output.part.mp4"
            mux(source,bool(plan),expected,duration,temp,exe,cancel,progress)
            if not cancel.is_set() and not path.exists():
                temp.rename(path)
                storage.track(path)
                shutil.rmtree(folder,ignore_errors=True)
            return
        except Interrupted:
            return
        except ReplayError as exc:
            if not cancel.is_set():
                log(str(exc))
                raise
            return
        except (Retryable,RuntimeError,OSError,ValueError) as exc:
            if cancel.is_set():
                return
            if isinstance(exc,OSError):
                msg = "本地文件操作失败，请检查保存位置、写入权限和磁盘空间"
            elif isinstance(exc,ValueError):
                msg = "回放地址或格式不可用"
            else:
                msg = str(exc)
            logged = log(f"第{attempt+1}次 {exc if isinstance(exc,OSError) else msg}")
            if attempt==5 or not isinstance(exc,Retryable):
                if isinstance(exc,Retryable) and exc.__cause__:
                    raise ReplayError(replay_problem(exc.__cause__)) from exc
                raise RuntimeError(msg+("（详见回放下载.log）" if logged else "")) from exc
            progress(f"重新连接 {attempt+1}/5")
            if cancel.wait(min(2**attempt,15)):
                return
        finally:
            if temp is not None:
                with suppress(OSError):
                    temp.unlink(missing_ok=True)
