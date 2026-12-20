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
