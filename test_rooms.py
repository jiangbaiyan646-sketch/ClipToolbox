import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
import main
from core import StreamCandidate
from datetime import datetime
from naming import recording_path


class RoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = main.QApplication.instance() or main.QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config = Path(temp.name)/"settings.json"
        rooms = {"https://v.douyin.com/abc/":dict(name="甲", anchor=["123","456"],quality="高清"),
                 "https://weibo.com/1":dict(name="乙"),
                 "pocket48:101":dict(name="丙")}
        self.config.write_text(json.dumps(dict(folder=temp.name,rooms=rooms)),"utf8")
        self.w = main.Window(self.config)
        self.w.timer.stop()
        self.addCleanup(self.w.quit_all)
        self.jobs = list(self.w.jobs.values())

    def test_offline_guide_and_contact(self):
        w = self.w
        w.go(4)
        with patch.object(w,"open_link") as op:
            w.open_guide()
            op.assert_called_once_with(main.GUIDE_URL)
            w.open_guide(True)
            op.assert_called_with(main.GUIDE_URL+"#faq")
        w.cfg["guide"] = "https://example.org/guide/"
        with patch.object(w,"open_link") as op:
            w.open_guide(True)
            op.assert_called_once_with("https://example.org/guide/#faq")
        with patch.object(main.QApplication,"clipboard") as clipboard:
            next(b for b in w.stack.currentWidget().findChildren(main.QPushButton)
                 if b.text()=="复制邮箱").click()
            clipboard.return_value.setText.assert_called_once_with(main.EMAIL)

    def test_sidebar_order_and_settings(self):
        w = self.w
        self.assertEqual(w.mode.currentText(),"跟随系统")
        w.mode.setCurrentIndex(0)
        self.assertEqual(w.cfg["mode"],0)
        w.reset_theme()
        self.assertEqual(w.mode.currentText(),"跟随系统")
        for i,name in enumerate(main.PAGES):
            self.assertEqual(w.nav[i].text().strip(),name)
        w.nav[5].click()
        settings = w.stack.currentWidget().findChild(main.QTabWidget)
        self.assertEqual(settings.tabText(1),"存储管理")
        self.assertEqual(settings.tabText(2),"个性化")
        self.assertTrue(settings.widget(2).isAncestorOf(w.mode))

    def test_recent_clips_follow_broadcast(self):
        j = self.jobs[0]
        root = self.w.folder/j.title
        stream = StreamCandidate("test","flv","HD","HD","1",datetime(2026,12,20,14))
        first,_ = recording_path(root,stream,"douyin")
        _,old = first.next_clip()
        old.parent.mkdir(parents=True)
        old.touch()
        stream.broadcast_id = "2"
        stream.started = datetime(2026,12,20,22)
        j.rec.broadcast,j.session = recording_path(root,stream,"douyin")
        _,path = j.rec.broadcast.next_clip()
        path.touch()
        self.w.save_note(path,"精彩",True)
        j.rec.broadcast,j.session = recording_path(root,stream,"douyin")
        self.w.detail(j)
        self.assertEqual(self.w.recent.count(),1)
        self.assertIn("2026-12-20_02_001【精彩】.mp4",self.w.recent.item(0).text())
        self.w.go(3)
        self.assertEqual(self.w.lists[3].count(),2)

    def test_actions(self):
        for i,j in enumerate(self.jobs):
            self.w.go(1)
            for state,caption in [("待机","开始录制"),("等待开播","取消等待"),
                                  ("检测中","取消检测"),("保存中","保存中…"),
                                  ("重连中","录制详情"),("录制中","录制详情")]:
                j.state = state
                self.w.update_rows()
                self.assertEqual(j.action.text(),caption)
                self.assertEqual(j.action.isEnabled(),state!="保存中")
            j.action.click()
            self.assertEqual(self.w.stack.currentIndex(),0)
            self.assertIs(self.w.current,j)
            self.assertEqual(j.state,"录制中")
            self.assertEqual(self.w.start.text(),"停止录制")
            self.w.start.click()
            self.assertEqual(j.state,"已停止")
            self.w.go(1)
            self.w.table.cellDoubleClicked.emit(i,0)
            self.assertIs(self.w.current,j)
            self.assertEqual(self.w.stack.currentIndex(),0)

    def test_menu(self):
        for j in self.jobs:
            entries = []
            def inspect():
                menu = self.app.activePopupWidget()
                entries.extend(a.text() for a in menu.actions() if a.isVisible())
                menu.close()
            main.QTimer.singleShot(0,inspect)
            self.w.menu(j)
            self.assertIn("直播间设置",entries)
            self.assertNotIn("查看录制详情",entries)
            self.assertEqual("历史直播" in entries,j.platform=="口袋48")

    def test_replace(self):
        for j,state,new in zip(self.jobs,["等待开播","检测中"],["https://live.douyin.com/234","https://weibo.com/2"]):
            j.state = state
            token = j.version
            def edit():
                d = self.app.activeModalWidget()
                name,url = d.findChildren(main.QLineEdit)
                name.setText(j.name+"新")
                url.setText(new)
                d.accept()
            main.QTimer.singleShot(0,edit)
            with patch.object(main.Job,"probe") as probe:
                self.w.edit(j)
                probe.assert_called_once()
            saved = json.loads(self.config.read_text("utf8"))["rooms"]
            self.assertNotIn(j.url,saved)
            self.assertNotIn("anchor",saved[new])
            self.assertEqual(saved[new]["name"],j.name+"新")
            self.assertNotEqual(j.version,token)
        self.assertEqual(saved["https://live.douyin.com/234"]["quality"],"高清")

    def test_locked(self):
        for j in self.jobs[:2]:
            for state in ("等待开播","检测中","连接失败","已停止","连接中","录制中","重连中","保存中"):
                j.state = state
                readonly = []
                def check():
                    d = self.app.activeModalWidget()
                    readonly.extend(x.isReadOnly() for x in d.findChildren(main.QLineEdit))
                    d.reject()
                main.QTimer.singleShot(0,check)
                self.w.edit(j)
                self.assertEqual(readonly,[state in ("连接中","录制中","重连中","保存中")]*2)

    def test_live_during_edit(self):
        j = self.jobs[0]
        j.state = "等待开播"
        def edit():
            d = self.app.activeModalWidget()
            name,url = d.findChildren(main.QLineEdit)
            name.setText("修改")
            url.setText("789")
            j.state = "录制中"
            main.QTimer.singleShot(0,d.reject)
            d.accept()
        main.QTimer.singleShot(0,edit)
        self.w.edit(j)
        self.assertEqual(j.name,"甲")
        self.assertIs(self.w.jobs.get(j.url),j)
