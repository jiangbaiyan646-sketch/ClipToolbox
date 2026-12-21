from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from dataclasses import replace
import subprocess
import threading
import json
from io import BytesIO

import main
from core import Recorder, StreamCandidate, DouyinResolver, WeiboResolver
from naming import CHINA, recording_path, replay_path, start_time
from replays import Replay, download


class NamingTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)/"主播（口袋48）"
        self.start = datetime(2026,12,20,23,30,tzinfo=CHINA)
        self.stream = StreamCandidate("test","flv","HD","HD","101",self.start)
        self.replay = Replay("1","101",self.start,"晚安：聊天","视频","00:30")

    def record(self,stream):
        return recording_path(self.root,stream,"pocket")

    def test_midnight_and_restart(self):
        first,_ = self.record(replace(self.stream,broadcast_id="100",started=self.start-timedelta(hours=8)))
        self.assertEqual(first.next_clip()[1].name,"2026-12-20_01_001.mp4")
        second,full = self.record(self.stream)
        self.assertEqual(full.name,"2026-12-20 23-30-00.flv")
        full.write_bytes(b"saved")
        self.assertEqual(second.next_clip()[1].name,"2026-12-20_02_001.mp4")
        again,part = self.record(replace(self.stream,started=None))
        self.assertEqual(part.name,"2026-12-20 23-30-00_02.flv")
        self.assertEqual(again.next_clip()[1].name,"2026-12-20_02_002.mp4")
        third,_ = self.record(replace(self.stream,broadcast_id="102",started=self.start+timedelta(hours=2)))
        self.assertEqual(third.next_clip()[1].name,"2026-12-21_01_001.mp4")
        self.assertEqual(full.read_bytes(),b"saved")

    def test_missing_metadata_reconnect(self):
        stream = replace(self.stream,started=None,broadcast_id="")
        show,_ = recording_path(self.root,stream,"douyin")
        show.next_clip()
        again,_ = recording_path(self.root,stream,"douyin",show)
        self.assertEqual(show,again)
        self.assertEqual(again.next_clip()[0],2)
        next_show,_ = recording_path(self.root,stream,"douyin")
        self.assertEqual(next_show.number,2)

    def test_weibo_start(self):
        body = dict(code=100000,data=dict(status=1,play_switch=1,start_time="2025-05-01 15:30:00",
                                         live_origin_flv_url="https://example.org/a.flv"))
        with patch("core.request.urlopen",return_value=BytesIO(json.dumps(body).encode())):
            _,streams = WeiboResolver().resolve("https://weibo.com/l/wblive/p/show/1022:123")
        self.assertEqual(streams[0].started,datetime(2025,5,1,15,30,tzinfo=CHINA))
        self.assertEqual(streams[0].broadcast_id,"1022:123")

    def test_notes_and_parallel_exports(self):
        folder = self.root/"2026-12-20"/"实时切片"
        folder.mkdir(parents=True)
        (folder/"2026-12-20_01_002【保留】.mp4").touch()
        show,_ = self.record(self.stream)
        self.assertEqual(show.number,2)
        (folder/"2026-12-20_02_007【备注】.mp4").touch()
        with ThreadPoolExecutor(max_workers=4) as pool:
            nums = list(pool.map(lambda _:show.next_clip()[0],range(8)))
        self.assertEqual(sorted(nums),list(range(8,16)))

    def test_times_and_id(self):
        dt = datetime(2025,10,11,0,5,tzinfo=CHINA)
        room = dict(id_str="123456",status=2,create_time=int(dt.timestamp()),
                    stream_url={"a":"https://example.org/live.flv"})
        stream = DouyinResolver()._streams("url",room)[1][0]
        self.assertEqual(stream.broadcast_id,"123456")
        self.assertEqual(stream.started,dt)
        self.assertEqual(start_time({"startTime":int(dt.timestamp()*1000)}),dt)
        self.assertIsNone(start_time({"start_time":"0"}))

    def test_replay_names_and_cache(self):
        x = replace(self.replay,title='晚/安*?')
        dest = replay_path(self.root,x,True)
        self.assertEqual(dest.name,"2026-12-20 23-30-00_晚安.mp4")
        self.assertEqual(replay_path(self.root,replace(x,title="换标题")),dest)
        other = replay_path(self.root,replace(x,live="102"),True)
        self.assertEqual(other.name,"2026-12-20 23-30-00_晚安_02.mp4")
        for title in ["未命名"," ",":*/"]:
            self.assertEqual(replay_path(self.root,replace(x,live="103",title=title)).name,
                             "2026-12-20 23-30-00_直播回放.mp4")
        with patch("replays.replay_url",return_value="https://example.org/101.mp4"), \
                patch("replay_download.storage.data",None),patch("replay_download.mux",side_effect=RuntimeError("中断")) as mux:
            with self.assertRaisesRegex(RuntimeError,"中断"):
                download(x,dest,"ffmpeg",threading.Event(),None)
            self.assertEqual(mux.call_args.args[4].parent,dest.parent/"101.parts")
            self.assertTrue((dest.parent/"101.parts").is_dir())
        old = dest.parent/"101.mp4"
        old.touch()
        self.assertEqual(replay_path(self.root,x,True),old)

    def test_local_record_and_cut(self):
        exe = Path("build/tools/ffmpeg.exe").absolute()
        if not exe.is_file():
            self.skipTest("Requires bundled FFmpeg")
        source = self.root.parent/"source.flv"
        subprocess.run([str(exe),"-v","error","-f","lavfi","-i","sine=frequency=440:duration=4",
                        "-c:a","aac",str(source)],check=True,timeout=15)
        saved = []
        ready = threading.Event()
        def notify(kind,data):
            if kind=="clip":
                saved.append(data)
                ready.set()
        rec = Recorder(notify,lambda:exe)
        rec.start(replace(self.stream,url=str(source)),self.root,"pocket")
        self.assertEqual(rec.proc.wait(timeout=15),0)
        rec.proc.stdin.close()
        self.assertGreater(rec.output_file.stat().st_size,1024)
        rec._cut_async(0,2,"segment")
        self.assertTrue(ready.wait(15))
        self.assertEqual(saved[0].name,"2026-12-20_01_001.mp4")
        subprocess.run([str(exe),"-v","error","-xerror","-i",str(saved[0]),"-f","null","-"],
                       check=True,timeout=15)
