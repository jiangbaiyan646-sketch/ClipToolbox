import hashlib
import json
import os
from io import BytesIO
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
import main
import storage
import updates


class DistributionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = main.QApplication.instance() or main.QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.appdir = self.base/"app"
        self.old = self.base/"legacy"
        self.appdir.mkdir()
        self.old.mkdir()
        isolate = patch.multiple(storage,data=None,pointer=None,portable=False)
        isolate.start()
        self.addCleanup(isolate.stop)
        self.oldconfig = self.old/"settings.json"
        self.oldconfig.write_text('{"notes":{"clip":"old"},"rooms":{}}')

    def test_upgrade_move_and_uninstall(self):
        cfg = storage.initialize(self.appdir,self.old,False,self.base/"custom")
        self.assertEqual(json.loads(cfg.read_text())["notes"]["clip"],"old")
        self.assertTrue((storage.data/"settings-v2.bak").exists())
        cfg.write_text('{"notes":{}}')
        storage.relocate(self.base/"new")
        cfg = storage.initialize(self.appdir,self.old,False)
        self.assertEqual(json.loads(cfg.read_text())["notes"],{})
        user = storage.data/"Database"/"unrelated.sqlite3"
        user.parent.mkdir()
        user.write_bytes(b"retain")
        video = self.base/"2026-01-01"/"实时切片"/"ok.mp4"
        video.parent.mkdir(parents=True)
        video.write_bytes(b"ok")
        storage.track(video)
        self.assertEqual(list(storage.media(storage.data)),[video])
        video.write_bytes(b"changed")
        self.assertEqual(list(storage.media(storage.data)),[])
        with patch.object(main.QDialog,"exec",return_value=0):
            self.assertEqual(main.remove_data(self.old),1)
        self.assertTrue(cfg.exists())
        self.assertEqual(main.remove_data(self.old,True),0)
        self.assertFalse(cfg.exists())
        self.assertTrue(user.exists() and video.exists() and self.oldconfig.exists())

    def test_portable_does_not_import(self):
        cfg = storage.initialize(self.appdir,self.old,True)
        self.assertEqual(json.loads(cfg.read_text()),{})
        self.assertEqual(cfg.parent.parent,self.appdir/"Data")
        self.assertFalse(storage.pointer.exists())

    def test_tray_restore(self):
        w = main.Window(self.oldconfig)
        self.addCleanup(w.quit_all)
        w.show()
        with patch.object(main.QSystemTrayIcon,"isSystemTrayAvailable",return_value=True):
            w.showMinimized()
            self.app.processEvents()
            self.assertTrue(w.tray.isVisible())
            self.assertFalse(w.isVisible())
            w.restore()
            self.assertTrue(w.isVisible())
            self.assertFalse(w.tray.isVisible())

    def test_verified_update(self):
        self.assertGreater(updates.version("v0.3.10"),updates.version("0.3.9"))
        name = "ClipToolbox-Setup.exe"
        url = updates.RELEASES+"/download/v0.3.1/"+name
        item = dict(name=name,size=4,browser_download_url=url,
                    digest="sha256:"+hashlib.sha256(b"test").hexdigest())
        release = dict(tag_name="v0.3.1",assets=[item])
        self.assertIsNone(updates.asset(release,True))
        self.assertEqual(updates.asset(release,False),item)
        def run(content):
            src = BytesIO(content)
            src.url = url
            with patch.object(updates.request,"urlopen",return_value=src):
                return updates.download(item,self.base,lambda _:None,threading.Event())
        with self.assertRaises(ValueError):
            run(b"bad!")
        self.assertFalse((self.base/name).exists())
        self.assertEqual(run(b"test").read_bytes(),b"test")
