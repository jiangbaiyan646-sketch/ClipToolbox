from dataclasses import replace
from datetime import datetime
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
import main
import pocket
import replays
import threading
from datetime import date
from core import StreamCandidate


class PocketTest(unittest.TestCase):
    def test_replay_source_states(self):
        for data,message in [
            ({"review":True,"playStreams":[]},replays.MISSING),
            ({"reviewUrl":""},replays.MISSING),
            ({"review":False,"playStreams":[]},replays.PENDING),
            ({"reviewUrl":"https://example.org/unknown"},replays.UNKNOWN),
            ({},replays.UNKNOWN),
            ({"playStreams":[None]},replays.UNKNOWN),
        ]:
            with self.subTest(data=data),patch.object(pocket,"api",return_value=data):
                with self.assertRaisesRegex(replays.ReplayError,message):
                    replays.replay_url(self.show)
        url = "https://example.org/video.mp4?token=abc"
        with patch.object(pocket,"api",return_value={"review":True,"playStreams":[{"streamPath":url}]}):
            self.assertEqual(replays.replay_url(self.show),url)

    def test_replay_api_errors(self):
        for msg,expected in [("该直播已被删除",replays.MISSING),("回放地址已过期",replays.EXPIRED),
                             ("服务器未知错误",replays.UNKNOWN)]:
            with patch.object(pocket,"api",side_effect=RuntimeError(msg)):
                with self.assertRaisesRegex(replays.ReplayError,expected):
                    replays.replay_url(self.show)

    def test_replay_progress(self):
        from replays import progress_text
        self.assertEqual(progress_text("01:00:00",1800000000,1048576),"50% · 1.0 MB")
        self.assertEqual(progress_text("38:57",1000000,1048576),"不足 1% · 1.0 MB")
        self.assertEqual(progress_text("00:01",2000000,0),"99% · 0.0 MB")
        self.assertEqual(progress_text("--",1000000,524288),"下载中 · 0.5 MB")

    @classmethod
    def setUpClass(cls):
        cls.app = main.QApplication.instance() or main.QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config = Path(temp.name)/"settings.json"
        self.config.write_text(json.dumps({"folder":temp.name}))
        self.w = main.Window(self.config)
        self.addCleanup(self.w.quit_all)
        self.view = self.w.pocket
        self.view.next_poll = float("inf")
        self.w.go(7)
        self.show = pocket.Show("1","Test","101","Title",datetime.now(),"00:10")

    def test_follow(self):
        job = self.view.follow(self.show)
        self.assertIs(job,self.view.follow(self.show))
        with patch.object(self.w,"ffmpeg",return_value="ffmpeg"):
            def save():
                dialog = self.app.activeModalWidget()
                dialog.findChildren(main.QCheckBox)[0].setChecked(True)
                dialog.accept()
            main.QTimer.singleShot(0,save)
            self.w.edit(job)
        self.assertTrue(json.loads(self.config.read_text("utf8"))["rooms"][self.show.key]["auto"])
        self.assertEqual(job.state,"等待开播")
        stream = StreamCandidate("rtmp://test","flv","默认","RTMP")
        with patch("pocket.source",return_value=stream),patch.object(job.rec,"start") as start:
            self.view.receive("live",([self.show],""))
            _,_,(_,streams,error) = self.w.events.get(timeout=3)
            self.assertFalse(error)
            job.begin(self.w.folder,streams)
            self.assertEqual(start.call_args.args[-1],"pocket")
        job.stop()
        job.advance()
        with patch.object(job,"probe") as probe:
            self.view.receive("live",([self.show],""))
            probe.assert_not_called()
            self.view.receive("live",([replace(self.show,live="102")],""))
            probe.assert_called_once_with("102")

    def test_temporary_follow_and_unfollow(self):
        v = self.view
        v.receive("live",([self.show],""))
        before = self.config.read_bytes()
        with patch.object(self.w,"ffmpeg",return_value="ffmpeg"), patch("tasks.Job.probe") as probe:
            v.table.cellWidget(0,3).click()
            probe.assert_called_once_with(self.show.live)
        job = v.temporary[self.show.key]
        self.assertFalse(self.w.jobs or self.w.rooms)
        self.assertEqual(self.config.read_bytes(),before)
        self.assertEqual(self.w.table.rowCount(),0)
        self.w.back.click()
        self.assertEqual(self.w.stack.currentIndex(),7)
        job.state = "录制中"
        v.table.cellWidget(0,2).click()
        self.assertIs(self.w.jobs[self.show.key],job)
        self.assertFalse(v.temporary)
        v.table.cellWidget(0,2).click()
        self.assertFalse(json.loads(self.config.read_text("utf8"))["rooms"])
        self.assertEqual(job.state,"录制中")
        self.assertIs(v.temporary[self.show.key],job)
        v.receive("live",([],""))
        v.group.button(0).click()
        self.assertEqual(v.table.cellWidget(0,3).text(),"录制详情")

    def test_unfollow_waiting(self):
        job = self.view.follow(self.show)
        job.probe()
        self.view.unfollow(job)
        self.assertFalse(job.busy)
        self.assertNotIn(job,self.w.all_jobs())
        self.assertEqual(self.w.table.rowCount(),0)

    def test_members(self):
        v = self.view
        v.group.button(1).click()
        self.assertEqual(v.table.rowCount(),len(v.members))
        v.band.setCurrentText("GNZ48")
        self.assertEqual(v.team.findText("TEAM SII"),-1)
        v.team.setCurrentText("TEAM Z")
        target = next(m for m in v.members if m.name=="朱怡欣")
        for query in [target.name,target.pinyin,target.member,target.room]:
            v.search.setText(query)
            self.assertEqual(v.table.rowCount(),1)
        v.table.cellWidget(0,4).click()
        self.assertEqual(self.w.rooms[target.key]["liveRoomId"],target.room)
        self.assertEqual(v.table.cellWidget(0,4).text(),"取消关注")
        v.receive("live",(None,"offline"))
        self.assertEqual(v.table.rowCount(),1)
        v.table.cellWidget(0,4).click()
        self.assertNotIn(target.key,self.w.jobs)
        self.assertEqual(self.w.table.rowCount(),0)
        self.assertEqual(v.table.columnCount(),6)

    def test_directory_order(self):
        v = self.view
        v.group.button(1).click()
        groups = ["SNH48","BEJ48","GNZ48","CKG48","CGT48","荣誉毕业生"]
        self.assertEqual([v.band.itemText(i) for i in range(1,v.band.count())],groups)
        self.assertEqual(len(v.members),218)
        self.assertEqual(sum(not m.room for m in v.members),2)
        for group in groups:
            v.band.setCurrentText(group)
            present = {m.team for m in v.members if m.group==group}
            order = tuple(t for t in pocket.TEAM_ORDER[group] if t in present)
            self.assertEqual(tuple(v.team.itemText(i) for i in range(1,v.team.count())),order)
            for team in order:
                names = [m.pinyin.lower().replace(" ","") for m in v.members
                         if m.group==group and m.team==team and m.pinyin]
                self.assertEqual(names,sorted(names))
        self.assertTrue(all(m.group=="荣誉毕业生" for m in v.members if m.team=="荣誉毕业生"))

    def test_reconnect(self):
        job = self.view.follow(self.show)
        job.live_id = "101"
        job.state = "录制中"
        job.advance()
        self.assertEqual(job.state,"重连中")
        job.next_check = 0
        with patch.object(job,"probe") as probe:
            job.advance()
            probe.assert_called_once_with("101")
        job.stop()
        job.advance()
        self.assertFalse(job.busy)

    def test_mixed_stream(self):
        info = dict(mergeStreamUrl="rtmp://test/mix",playStreamPath="rtmp://test/base")
        with patch("pocket.api",return_value=info):
            self.assertEqual(pocket.source("101",1).url,info["mergeStreamUrl"])
            self.assertEqual(pocket.source("101",2).url,info["playStreamPath"])
            info["review"] = True
            with self.assertRaises(RuntimeError):
                pocket.source("101",1)

    def test_single_day_paging(self):
        def row(i,stamp,uid="1"):
            return dict(liveId=i,userInfo=dict(userId=uid),ctime=stamp,liveType=2)
        pages = [
            dict(liveList=[row(1,86400000),row(2,57600000)],next=99),
            dict(liveList=[row(2,57600000),row(3,57600000,"2"),row(4,57599999)],next=88)]
        day = date(1970,1,2)
        with patch("pocket.api",side_effect=pages) as api:
            found,cursor = replays.history("1",0,day,day,threading.Event(),lambda *_:None)
            self.assertEqual(api.call_args.kwargs["next"],99)
        self.assertEqual([r.live for r in found],["1","2"])
        self.assertEqual(found[0].kind,"电台")
        self.assertEqual(cursor,0)

    def test_range_beyond_twenty_pages(self):
        def page(i,day):
            row = dict(liveId=i,userInfo=dict(userId="1"),ctime=day*86400000)
            return dict(liveList=[row],next=i)
        pages = [page(i,30) for i in range(1,21)]
        pages += [page(21,3),page(22,2),page(23,2),page(24,1)]
        cancel = threading.Event()
        with patch("pocket.api",side_effect=pages) as api,patch.object(cancel,"wait",return_value=False):
            rows,cursor = replays.history("1",0,date(1970,1,3),date(1970,1,4),cancel,lambda *_:None)
        self.assertEqual(api.call_count,24)
        self.assertEqual([r.live for r in rows],["21","22","23"])
        self.assertEqual(cursor,0)

    def test_all_dates_one_page_and_date_cancel(self):
        cancel = threading.Event()
        page = dict(liveList=[],next=42)
        with patch("pocket.api",return_value=page) as api:
            self.assertEqual(replays.history("1",0,None,None,cancel,lambda *_:None),([],42))
            api.assert_called_once()
            day = date.today()
            self.assertEqual(replays.history("1",0,day,day,cancel,lambda *_:cancel.set()),([],0))
            self.assertEqual(api.call_count,2)

    def test_date_changes_auto_query_once(self):
        from PySide6.QtTest import QTest
        h = self.w.history
        h.member = "1"
        h.auto_query.setInterval(20)
        with patch.object(h,"load") as load:
            h.period.setCurrentIndex(2)
            h.first.setDate(h.first.date().addDays(-5))
            h.last.setDate(h.last.date().addDays(-1))
            QTest.qWait(100)
            load.assert_called_once_with(0)
            h.period.setCurrentIndex(1)
            h.period.setCurrentIndex(0)
            self.assertFalse(h.auto_query.isActive())
            h.period.setCurrentIndex(1)
            h.reject()
            self.assertFalse(h.auto_query.isActive())
        h.request = threading.Event()
        h.receive("history",(h.request,([],0),""))
        self.assertEqual(h.info.text(),"所选日期内暂无公开回放")
        self.assertTrue(h.more.isHidden())

    def test_history_isolated(self):
        h = self.w.history
        with patch("replays.history",return_value=([],0)):
            self.view.group.button(1).click()
            self.view.table.cellWidget(0,5).click()
            self.assertEqual(h.member,self.view.visible_members[0].member)
            self.assertFalse(self.w.rooms)
            token=h.request
            h.period.setCurrentIndex(1)
            self.assertTrue(token.is_set())
            h.receive("history",(token,([],42),""))
            self.assertEqual(h.cursor,0)
            h.period.setCurrentIndex(2)
            h.last.setDate(h.first.date().addDays(-1))
            h.search()
            self.assertIn("结束日期",h.info.text())
