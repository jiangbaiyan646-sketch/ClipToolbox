from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
from collections import Counter
from unittest import TestCase
from unittest.mock import patch

import replay_download as rd


class DownloadTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"42.mp4"
        self.cancel = Event()
        self.plan = ([(f"{i}.ts",f"https://example.org/{i}.ts?secret",5)
                      for i in range(2)],"#EXTM3U")

    def run_download(self):
        with patch.object(rd,"manifest",return_value=self.plan):
            rd.transfer(lambda:"https://example.org/list.m3u8","00:10",self.path,
                        "ffmpeg",self.cancel,lambda _:None)

    def test_resume_after_cancel_and_retry(self):
        cache = self.path.with_suffix(".parts")/rd.cache_key(self.plan[0])
        cache.mkdir(parents=True)
        (cache/"0.ts").write_bytes(b"G"*188)
        def mux(*args):
            args[4].write_bytes(b"merged")
        with patch.object(rd,"fetch",side_effect=[TimeoutError(),b"G"*188]) as get, \
                patch.object(rd,"mux",side_effect=mux), patch.object(self.cancel,"wait",return_value=False):
            self.run_download()
        self.assertEqual([call.args[0] for call in get.call_args_list],[self.plan[0][1][1]]*2)
        self.assertEqual(self.path.read_bytes(),b"merged")
        self.assertFalse(self.path.with_suffix(".parts").exists())
        log = (self.path.parent/"回放下载.log").read_text(encoding="utf-8")
        self.assertIn("连接超时",log)
        self.assertNotIn("secret",log)

    def test_no_retry_when_missing(self):
        with patch.object(self.cancel,"wait",return_value=False) as wait, \
                patch.object(rd,"mux") as mux:
            def missing():
                raise rd.ReplayError(rd.MISSING)
            with self.assertRaisesRegex(rd.ReplayError,rd.MISSING):
                rd.transfer(missing,"00:10",self.path,"ffmpeg",self.cancel,lambda _:None)
            wait.assert_not_called()
            mux.assert_not_called()

    def test_deleted_before_cache_or_migration(self):
        data = self.path.parent/"Data"
        data.mkdir()
        (data/"Logs").touch()
        def deleted():
            raise rd.ReplayError(rd.MISSING)
        with patch.object(rd.storage,"data",data),patch.object(rd.storage,"cache") as cache:
            with self.assertRaisesRegex(rd.ReplayError,rd.MISSING):
                rd.transfer(deleted,"00:10",self.path,"ffmpeg",self.cancel,lambda _:None,live_id="42")
            cache.assert_not_called()
        self.assertFalse((data/"Cache").exists())
        self.assertFalse(list(self.path.parent.glob("*.part.mp4")))

    def test_first_download_without_cache(self):
        data = self.path.parent/"Data"
        data.mkdir()
        def mux(*args):
            self.assertTrue((data/"Cache"/"42.parts").is_dir())
            args[4].write_bytes(b"merged")
        with patch.object(rd.storage,"data",data),patch.object(rd,"manifest",return_value=self.plan), \
                patch.object(rd,"fetch",return_value=b"G"*188),patch.object(rd,"mux",side_effect=mux):
            rd.transfer(lambda:"https://example.org/list.m3u8","00:10",self.path,
                        "ffmpeg",self.cancel,lambda _:None,live_id="42")
        self.assertEqual(self.path.read_bytes(),b"merged")
        self.assertFalse((data/"Cache"/"42.parts").exists())

    def test_bad_cache_path_is_local_error(self):
        data = self.path.parent/"Data"
        data.mkdir()
        (data/"Cache").touch()
        with patch.object(rd.storage,"data",data),patch.object(self.cancel,"wait") as wait:
            with self.assertRaisesRegex(RuntimeError,"本地文件操作失败") as error:
                rd.transfer(lambda:"https://example.org/video.mp4","00:10",self.path,
                            "ffmpeg",self.cancel,lambda _:None,live_id="42")
            wait.assert_not_called()
        self.assertNotIn(str(data),str(error.exception))

    def test_timeout_retries_and_is_not_deleted(self):
        def disconnected():
            raise RuntimeError("接口连接失败") from TimeoutError()
        with patch.object(self.cancel,"wait",return_value=False) as wait:
            with self.assertRaisesRegex(rd.ReplayError,rd.NETWORK):
                rd.transfer(disconnected,"00:10",self.path,"ffmpeg",self.cancel,lambda _:None)
            self.assertEqual(wait.call_count,5)
        self.assertNotEqual(rd.replay_problem(rd.HTTPError("url",404,"",{},None)),rd.MISSING)

    def test_cancel_before_merge(self):
        def stop(*args):
            self.cancel.set()
            return b"G"*188
        with patch.object(rd,"fetch",side_effect=stop),patch.object(rd,"mux") as mux:
            self.run_download()
        mux.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_three_workers_and_independent_retries(self):
        parts = [(f"{i}.ts",f"https://example.org/{i}.ts?old",5) for i in range(8)]
        fresh = [(n,u.replace("?old","?new"),t) for n,u,t in parts]
        gate = Barrier(3,timeout=3)
        seen = Counter()
        def get(url,cancel):
            seen[url] += 1
            if url in [p[1] for p in parts[:3]]:
                gate.wait()
            if url.endswith("?old"):
                raise TimeoutError()
            return b"G"*188
        updates = []
        with patch.object(rd,"manifest",return_value=(fresh,"body")), \
                patch.object(rd,"fetch",side_effect=get),patch.object(self.cancel,"wait",return_value=False):
            rd.cache_parts((parts,"body"),self.path.parent,self.cancel,updates.append,lambda:"new",lambda _:None)
        self.assertEqual(seen,Counter(u for _,u,_ in parts+fresh))
        self.assertTrue(any("补传" in t and "MB/s" in t and "约" in t for t in updates))

    def test_exhausted_segment_never_merged(self):
        def get(url,cancel):
            if "0.ts" in url:
                raise TimeoutError()
            return b"G"*188
        with patch.object(rd,"fetch",side_effect=get) as fetch,patch.object(rd,"mux") as mux, \
                patch.object(self.cancel,"wait",return_value=False):
            with self.assertRaisesRegex(RuntimeError,"1 个分片"):
                self.run_download()
        self.assertEqual(fetch.call_count,12)
        mux.assert_not_called()
        self.assertEqual(len(list(self.path.parent.rglob("*.ts"))),1)

    def test_reject_partial_data(self):
        src = BytesIO(b"G"*188)
        src.headers = {"Content-Length":"376"}
        with patch.object(rd.request,"urlopen",return_value=src):
            with self.assertRaises(rd.Retryable):
                rd.fetch("test",self.cancel)

    def test_merge_failure_preserves_cache(self):
        with patch.object(rd,"fetch",return_value=b"G"*188), \
                patch.object(rd,"mux",side_effect=RuntimeError("回放不完整")):
            with self.assertRaisesRegex(RuntimeError,"回放不完整"):
                self.run_download()
        self.assertFalse(self.path.exists())
        self.assertEqual(len(list(self.path.parent.rglob("*.ts"))),2)
