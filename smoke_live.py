"""Opt-in live smoke test. Media stays in the disposable --check directory."""
import subprocess
import time
from tasks import Job, link


def verify(app, window, raw):
    def wait(predicate, seconds=35):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            app.processEvents()
            if predicate():
                return
            time.sleep(.05)
        raise TimeoutError()

    url, platform = link(raw)
    if not platform:
        raise ValueError("Unsupported URL")
    window.url.setText(raw)
    window.resolve()
    wait(lambda: window.streams)
    saved = Job(url, {"name":"test"}, window.events, window.ffmpeg)
    window.jobs[url] = saved
    window.rows()
    jobs = (window.quick, saved)
    try:
        for job in jobs:
            window.switch(job)
        wait(lambda: all(j.rec.elapsed() >= 6 for j in jobs))
        for job in jobs:
            job.rec.cut_segment_now()
        wait(lambda: len(list(window.folder.rglob("*001.mp4"))) == 2, 15)
    finally:
        for job in jobs:
            job.rec.stop()
    for path in [j.session for j in jobs] + list(window.folder.rglob("*001.mp4")):
        subprocess.run([str(window.ffmpeg()), "-v", "error", "-xerror", "-i", str(path),
                        "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"],
                       check=True, timeout=20, capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
