import json
from pathlib import Path
from queue import Queue
from unittest import TestCase
from unittest.mock import Mock, patch

import main
from core import DouyinResolver, Offline, StreamCandidate
from tasks import Job


def page(key, data):
    payload = json.dumps({key:data},separators=(",",":"))
    return "self.__rsc_f.push("+json.dumps([1,payload])+")"


class LiveTest(TestCase):
    def test_follow_anchor_across_sessions(self):
        old = dict(status=4,owner=dict(webRid="123",idStr="9871"),ownerUserId=9870,
                   streamUrl={"url":"https://example.org/stale.flv"})
        info = dict(web_rid="123",anchor=dict(id_str="9871"),room=old)
        url = "https://live.douyin.com/123"
        d = DouyinResolver()
        with patch.object(d,"_page") as get:
            get.side_effect = [("https://webcast.amemv.com/reflow/1",page("room",old)),
                               (url,page("roomInfo",info))]
            with self.assertRaises(Offline):
                d.resolve("https://v.douyin.com/abc/")
            get.assert_called_with(url)
            self.assertEqual(d.identity,["123","9871"])
            get.side_effect = None
            info["room"] = dict(status=2,stream_url=dict(url="https://example.org/new.flv"))
            get.return_value = (url,page("roomInfo",info))
            streams = d.resolve("old")[1]
            get.assert_called_with(url)
            self.assertEqual([s.url for s in streams],["https://example.org/new.flv"])
            info["anchor"]["id_str"] = "22"
            get.return_value = (url,page("roomInfo",info))
            with self.assertRaisesRegex(RuntimeError,"主播身份"):
                d.resolve("old")

    def test_wait_for_data(self):
        for url in ["https://live.douyin.com/123","https://weibo.com/123"]:
            job = Job(url,dict(name="test"),Queue(),lambda:None)
            job.rec = Mock(is_recording=True,written=0,output_file=Path("test.flv"))
            job.begin(Path("."),[StreamCandidate("test","flv","HD","HD")])
            job.advance()
            self.assertFalse(job.recording)
            self.assertEqual(job.state,"连接中")
            job.rec.written = 1
            job.advance()
            self.assertTrue(job.recording)
            job.last_progress -= 21
            job.advance()
            self.assertFalse(job.recording)
            self.assertEqual(job.state,"重新检测中")
