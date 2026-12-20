import json
import platform
import time
import storage
import updates
import queue
import re
import shutil
import sys
import threading
from pathlib import Path
from tasks import Job, link, clean, HIGHEST

ROOT = Path(__file__).resolve().parent
APP_DIR = Path(sys.executable).parent if getattr(sys,"frozen",False) else ROOT
sys.path.insert(0, str(ROOT / "runtime-qt"))
if __name__ == "__main__":
    try:
        from PySide6 import QtCore, QtGui, QtSvg, QtWidgets
    except (ImportError, OSError) as exc:
        print("无法加载界面组件。请检查 runtime-qt 文件夹，或在本目录运行以下命令修复：")
        print(f'"{sys.executable}" -m pip install --upgrade --target runtime-qt -r requirements.txt')
        sys.exit(str(exc))
from PySide6.QtCore import Qt, QTimer, QUrl, QStandardPaths, QSize, QProcess, QEvent, QLockFile
from PySide6.QtGui import QColor, QPixmap, QIcon, QPainter, QDesktopServices, QFontDatabase
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QTableWidget, QTableWidgetItem, QAbstractItemView, QHeaderView, QDialog,
    QCheckBox, QMenu, QSystemTrayIcon, QTextEdit, QTabWidget,
    QApplication, QWidget, QFrame, QLabel, QHBoxLayout, QVBoxLayout, QPushButton,
    QComboBox, QLineEdit, QListWidget, QListWidgetItem, QStackedWidget,
    QFileDialog, QColorDialog, QInputDialog, QMessageBox, QSlider, QGraphicsBlurEffect
)
from core import DouyinResolver, WeiboResolver, format_seconds
from pocket_view import PocketView
from replays import HistoryDialog

ASSETS = ROOT / "assets"
DEFAULT = json.loads((ASSETS / "defaults.json").read_text("utf8"))
APP_TITLE = f'{DEFAULT["app_name"]} v{DEFAULT["version"]}'
AUTHOR = "Nikolayevich Vladimir"
PROFILE = "https://github.com/jiangbaiyan646-sketch"
REPO = PROFILE+"/ClipToolbox"
GUIDE_URL = "https://zhuyixin-memory-web-d8bld7d9a80a-1379696668.tcloudbaseapp.com/cliptoolbox/guide/"
LICENSES = {
    "切片工具箱 · GPL-3.0-only": ROOT/"LICENSE",
    "Qt / PySide6 · LGPL-3.0": ASSETS/"LGPL-3.0.txt",
    "Lucide · 图标许可": ASSETS/"lucide/LICENSE",
}
EMAIL = "jiangbaiyan646@gmail.com"
PAGES = ["快速录制", "直播间管理", "录制记录", "切片管理", "帮助与反馈", "设置", "关于", "口袋48", "赞赏作者"]
ICONS = ["zap", "radio", "history", "library", "library", "settings", "info", "monitor", "heart"]


def tab_page(tabs,title):
    page = QWidget()
    tabs.addTab(page,title)
    layout = box(page,gap=14)
    layout.setContentsMargins(0,18,0,0)
    return layout


def box(parent=None, horizontal=False, margin=0, gap=12):
    layout = (QHBoxLayout if horizontal else QVBoxLayout)(parent)
    layout.setContentsMargins(*([margin] * 4))
    layout.setSpacing(gap)
    return layout


def line(parent, *items):
    row = box(horizontal=True)
    parent.addLayout(row)
    for item in items:
        if item is None:
            row.addStretch()
        else:
            row.addWidget(item)
    return row


def label(text, name=""):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    w.setObjectName(name)
    return w


def button(text, callback, icon="", name="", tip=""):
    b = QPushButton(text)
    b.setObjectName(name)
    b.setProperty("symbol", icon)
    b.setIconSize(QSize(18, 18))
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(lambda: callback())
    if tip:
        b.setToolTip(tip)
        b.setAccessibleName(tip)
    return b


def icon(symbol, color):
    svg = (ASSETS / "lucide" / (symbol + ".svg")).read_bytes()
    pix = QPixmap(36,36)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    QSvgRenderer(svg.replace(b"currentColor", color.encode())).render(painter)
    painter.end()
    pix.setDevicePixelRatio(2)
    return QIcon(pix)


class Window(QWidget):
    def __init__(self, config):
        super().__init__()
        if sys.platform == "win32" and not QFontDatabase.families():
            for file in ("msyh.ttc","msyhbd.ttc","consola.ttf","consolab.ttf"):
                QFontDatabase.addApplicationFont("C:/Windows/Fonts/"+file)
        self.config = config
        try:
            self.cfg = json.loads(config.read_text("utf8"))
        except (OSError, ValueError):
            self.cfg = {}
        self.rooms = self.cfg.setdefault("rooms", {})
        default_folder = APP_DIR/"Recordings" if storage.portable else Path.home()/"Videos"/"切片工具箱"
        self.folder = Path(self.cfg.get("folder") or default_folder)
        self.events = queue.Queue()
        self.notes = self.cfg.setdefault("notes",{})
        self.jobs = {}
        for url,opts in self.rooms.items():
            if isinstance(opts,str):
                opts = self.rooms[url] = {"name":opts}
            self.jobs[url] = Job(url,opts,self.events,self.ffmpeg)
        self.quick = self.current = Job("",dict(name="快速录制",retry=False),self.events,self.ffmpeg)
        self.exiting = False
        self.streams = []
        self.version = 0
        self.setWindowTitle(APP_TITLE)
        self.setWindowIcon(QIcon(str(ASSETS / DEFAULT["icon"])))
        self.resize(1130, 780)
        self.setMinimumSize(920, 710)
        self.wall = QLabel(self)
        self.wall.setScaledContents(True)
        self.blur = QGraphicsBlurEffect(self.wall)
        self.wall.setGraphicsEffect(self.blur)
        self.shade = QWidget(self)
        self.shade.setObjectName("shade")
        root = box(self, True, gap=0)
        sidebar = QFrame(objectName="sidebar")
        sidebar.setFixedWidth(204)
        root.addWidget(sidebar)
        nav = box(sidebar, margin=15, gap=6)
        logo = label("")
        logo.setPixmap(QPixmap(str(ASSETS / "app.png")).scaled(38,38, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        nav.addSpacing(9)
        line(nav, logo, label(DEFAULT["app_name"], "brand"), None)
        nav.addSpacing(28)
        self.nav = []
        self.stack = QStackedWidget()
        main = box(margin=30, gap=17)
        root.addLayout(main, 1)
        self.heading = label("", "title")
        self.heading.setMinimumWidth(0)
        self.badge = button("", lambda:self.go(1), "circle-dot", "flat")
        line(main, self.heading, None, self.badge)
        main.addWidget(self.stack)
        self.notice = label("", "muted")
        self.notice.setMinimumWidth(0)
        self.notice.setFixedHeight(23)
        self.notice.setTextInteractionFlags(Qt.TextSelectableByMouse)
        line(main, self.notice, None, button("打开目录", self.open_folder,"folder-open","flat"))
        self.views = {}
        for i in range(len(PAGES)):
            page = QWidget()
            self.stack.addWidget(page)
            self.views[i] = box(page,gap=16)
        self.nav = [None]*len(PAGES)
        for i in [1,0,7,2,3,5,4,8,6]:
            name = PAGES[i]
            if i == 5:
                nav.addStretch()
            b = button("   "+name, lambda i=i:self.go(i), ICONS[i], "nav")
            b.setCheckable(True)
            nav.addWidget(b)
            self.nav[i] = b
        self.build_home()
        self.pocket = PocketView(self,self.views[7],line,label,button)
        self.history = HistoryDialog(self,box,line,label,button)
        self.build_lists()
        self.build_preferences()
        self.build_help()
        self.build_support()
        self.theme()
        self.setup_tray()
        self.go(1)
        if "--check" not in sys.argv:
            for j in self.jobs.values():
                if j.opts.get("auto"):
                    j.probe()
        self.status("已就绪" if self.ffmpeg() else "请到设置中选择 FFmpeg 文件夹")
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(300)
        self.update_timer = QTimer(self)
        self.update_timer.timeout.connect(self.auto_update)
        if storage.data and "--check" not in sys.argv:
            self.update_timer.start(3600000)
            QTimer.singleShot(3500,self.auto_update)
        self.tick()

    def build_home(self):
        v = self.views[0]
        self.url = QLineEdit(placeholderText="粘贴抖音分享文案、直播间号或微博直播链接")
        self.url.setClearButtonEnabled(True)
        self.url.textChanged.connect(self.invalidate)
        self.url.returnPressed.connect(self.resolve)
        self.paste = button("", lambda:self.url.setText(QApplication.clipboard().text()),"clipboard",tip="粘贴链接")
        self.resolve_btn = button("解析直播源",self.resolve,"link","primary")
        self.star = button("",lambda:self.edit(raw=self.url.text()),"star",tip="收藏直播间")
        for b in (self.paste,self.star):
            b.setFixedWidth(46)
        self.inputs = (self.url,self.paste,self.star,self.resolve_btn)
        self.back = button("返回直播间管理",lambda:self.go(self.detail_origin),"radio","flat")
        self.room_status = label("","sub")
        self.selected = label("","sub")
        line(v,self.back,self.room_status,None)
        line(v,self.url,self.paste,self.star,self.resolve_btn).setStretch(0,1)
        self.platform = label("自动识别","sub")
        self.quality = QComboBox()
        self.quality.setMinimumWidth(190)
        self.quality.setPlaceholderText("等待解析")
        self.start = button("开始录制",lambda:self.switch(self.current),"circle-play","primary")
        self.start.setMinimumWidth(142)
        line(v,label("平台","muted"),self.platform,None,label("清晰度","muted"),self.quality,self.selected,self.start)
        frame = QFrame(objectName="deck")
        v.addWidget(frame)
        deck = box(frame,margin=21,gap=10)
        self.clock = label("00:00:00","clock")
        self.size_label = label("0 MB","metric")
        self.section = label("00:00:00","metric")
        row = box(horizontal=True)
        deck.addLayout(row)
        for title,w in [("录制时长",self.clock),("当前段时长",self.section),("文件大小",self.size_label)]:
            col = box(gap=2)
            col.addWidget(label(title,"muted"))
            col.addWidget(w)
            row.addLayout(col, 2 if w is self.clock else 1)
        self.cut_buttons = [
            button("最近 30 秒",lambda:self.cut(30),"history"),
            button("最近 60 秒",lambda:self.cut(60),"history"),
            button("自定义",self.custom,"clock-3"),
            button("一键切出当前段",lambda:self.cut(0),"scissors","primary")]
        line(deck,*self.cut_buttons).setStretch(3,1)
        line(v,label("最近切片","sub"),None,button("播放",lambda:self.play(self.recent),"play","flat"),button("查看全部",lambda:self.go(3),name="flat"))
        self.recent = self.make_list(v,3)

    def make_list(self,v,kind):
        w = QListWidget()
        w.setMinimumHeight(84)
        w.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        w.itemActivated.connect(lambda item:self.open_item(kind,item))
        v.addWidget(w,1)
        return w

    def build_lists(self):
        v = self.views[1]
        self.summary = label("", "muted")
        line(v,self.summary,None,button("添加直播间",self.edit,"plus","primary"))
        self.table = QTableWidget(0,5)
        self.table.setHorizontalHeaderLabels(["直播间 / 平台","状态","画质","录制时长","操作"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(68)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        for i,width in enumerate([100,103,102,169],1):
            self.table.setColumnWidth(i,width)
        self.table.cellDoubleClicked.connect(lambda r,c:self.detail(list(self.jobs.values())[r]))
        v.addWidget(self.table)
        self.empty = label("还没有收藏直播间","muted")
        self.empty.setAlignment(Qt.AlignCenter)
        v.addWidget(self.empty,1)
        self.lists = {}
        self.search = QLineEdit(placeholderText="搜索直播间、日期、文件名或备注")
        self.views[3].addWidget(self.search)
        self.search.textChanged.connect(self.refresh)
        for i in (2,3):
            v = self.views[i]
            w = self.make_list(v,i)
            self.lists[i] = w
            line(v,button("刷新",self.refresh,"rotate-ccw"),None,
                 button("打开所在目录",lambda w=w:self.play(w,True),"folder-open"),
                 button("播放",lambda w=w:self.play(w),"play","primary"))
        self.colors = ('#ffffff','#111111')
        self.accent = DEFAULT['accent']
        self.rows()

    def rows(self):
        self.table.setRowCount(0)
        self.table.setRowCount(len(self.jobs))
        self.empty.setVisible(not self.jobs)
        self.table.setVisible(bool(self.jobs))
        for r,j in enumerate(self.jobs.values()):
            for c in range(4):
                self.table.setItem(r,c,QTableWidgetItem())
            self.table.item(r,0).setText(j.title)
            self.table.item(r,0).setToolTip(j.room_url)
            cell = QWidget()
            row = box(cell,True,gap=4)
            j.action = button("",lambda j=j:self.room_action(j),name="pill")
            j.action.setFixedWidth(114)
            more = button("",lambda j=j:self.menu(j),"settings","more","直播间设置")
            more.setIcon(icon("settings",self.colors[0]))
            more.setFixedWidth(38)
            row.addWidget(j.action)
            row.addWidget(more)
            self.table.setCellWidget(r,4,cell)
        self.update_rows()

    def all_jobs(self):
        return [self.quick,*self.jobs.values(),*self.pocket.temporary.values()]

    def update_rows(self):
        count = sum(j.recording for j in self.jobs.values())
        waiting = sum(j.busy and not j.recording and j.state!="保存中" for j in self.jobs.values())
        self.summary.setText(f"已收藏  {len(self.jobs)}      录制中  {count}      等待与检测  {waiting}")
        total = sum(j.recording for j in self.all_jobs())
        self.badge.setText(f"{total} 个录制中" if total else "待机中")
        for r,j in enumerate(self.jobs.values()):
            active = j.recording
            for c,t in enumerate([j.state,j.rec.candidate.quality if active else j.opts.get("quality",HIGHEST),
                                  format_seconds(j.rec.elapsed()) if active else "--:--:--"],1):
                self.table.item(r,c).setText(t)
            self.table.item(r,1).setToolTip(j.error)
            self.table.item(r,1).setForeground(QColor("#38ae87" if active else "#dd8547" if j.busy or j.error else self.colors[0]))
            j.action.setText("录制详情" if j.show_details else self.action_text(j))
            j.action.setEnabled(j.state!="保存中")
            cancel = j.busy and not j.show_details
            color = "#ffce91" if cancel else self.accent
            ink = "#1a2026" if cancel else self.colors[1]
            style = f"background:{color};color:{ink};border-radius:18px;min-height:36px;max-height:36px;padding:0;font-weight:600"
            if j.action.styleSheet()!=style:
                j.action.setStyleSheet(style)

    def room_action(self,j):
        # A state change between UI refreshes must never stop a recording.
        if j.show_details or j.action.text()=="录制详情":
            self.detail(j)
        elif j.action.text()==self.action_text(j):
            self.switch(j)
        else:
            self.update_rows()

    def menu(self,j):
        menu = QMenu(self)
        history = menu.addAction("历史直播")
        history.setVisible(j.platform=="口袋48")
        edit = menu.addAction("直播间设置")
        folder = menu.addAction("打开直播间目录")
        copy = menu.addAction("复制链接")
        pocket = j.platform=="口袋48"
        copy.setVisible(not pocket)
        menu.addSeparator()
        remove = menu.addAction("取消关注" if pocket else "移除收藏")
        remove.setEnabled(pocket or not j.busy)
        action = menu.exec(j.action.mapToGlobal(j.action.rect().bottomRight()))
        if action==history:
            self.history.open_member(j.url.split(":")[1],j.name)
        elif action==edit:
            self.edit(j)
        elif action==remove and pocket:
            self.pocket.unfollow(j)
        elif action==folder:
            self.open_folder(self.folder/j.title)
        elif action==copy:
            QApplication.clipboard().setText(j.room_url)
        elif action==remove and not j.busy:
            if QMessageBox.question(self,"移除收藏","移除 "+j.title+"？已保存的视频将保留。")==QMessageBox.Yes:
                del self.jobs[j.url]
                del self.rooms[j.url]
                self.save()
                self.rows()
        menu.deleteLater()

    def edit(self,j=None,raw=""):
        d = QDialog(self)
        d.setWindowTitle("直播间设置" if j else "添加直播间")
        d.setMinimumWidth(480)
        v = box(d,margin=22)
        name = QLineEdit(j.name if j else "")
        url = QLineEdit(j.url if j else raw)
        url.setPlaceholderText("抖音分享文案、直播间号或微博直播链接")
        platform = label("")
        pref = QComboBox()
        opts = j.opts if j else {}
        def detect():
            p = link(url.text())[1]
            match = re.search(r"【([^】]+)】正在直播",url.text())
            if not j and p=="抖音" and match and not name.text().strip():
                name.setText(clean(match[1]))
            platform.setText(p or "自动识别")
            pref.clear()
            pref.addItems([HIGHEST]+(["1080p","720p","540p","480p"] if p=="微博" else ["原画/高码率","高清","标清","流畅","极速"]))
            pref.setCurrentText(opts.get("quality",HIGHEST))
        url.textChanged.connect(detect)
        detect()
        pocket = j and j.platform=="口袋48"
        fields = [("直播间名称",name)]
        if pocket:
            member = next((m for m in self.pocket.members if m.key==j.url),None)
            room = (member.room if member else opts.get("liveRoomId")) or "未提供"
            fields.extend([("平台",label(j.platform)),("成员 ID",label(j.url.split(":")[1])),
                           ("直播间 ID",label(str(room))),("画质",label("默认可用画质"))])
        else:
            fields.extend([("直播间链接",url),("平台",platform),("优先画质",pref)])
        for title,field in fields:
            line(v,label(title),field).setStretch(1,1)
        if j:
            hint = label("录制、重连或保存期间无法修改名称和链接。","muted")
            v.addWidget(hint)
            def sync_lock():
                locked = j.identity_locked if not pocket else j.busy
                if locked:
                    name.setText(j.name)
                    if url.text()!=j.url:
                        url.setText(j.url)
                name.setReadOnly(locked)
                url.setReadOnly(locked)
                hint.setVisible(locked and not pocket)
            sync_lock()
            watch = QTimer(d)
            watch.timeout.connect(sync_lock)
            watch.start(200)
        auto = QCheckBox("程序运行时自动检测开播并录制")
        retry = QCheckBox("意外断流后自动重连")
        auto.setChecked(opts.get("auto",False))
        retry.setChecked(opts.get("retry",True))
        v.addWidget(auto)
        v.addWidget(retry)
        error = label("","muted")
        v.addWidget(error)
        line(v,None,button("取消",d.reject),button("保存",d.accept,"check","primary"))
        while d.exec():
            u,p = (j.url,j.platform) if pocket else link(url.text())
            if j and url.text()==j.url:
                u,p = j.url,j.platform
            n = clean(name.text())
            if j and j.identity_locked and (n!=j.name or u!=j.url):
                sync_lock()
                error.setText("任务已开始，名称和链接未修改。")
                continue
            if not p or not n:
                error.setText("请填写名称" if pocket else "请填写名称和抖音或微博直播间链接")
                continue
            if any(x is not j and (u in (x.url,x.room_url) or x.title.casefold()==f"{n}（{p}）".casefold()) for x in self.jobs.values()):
                error.setText("链接或同平台名称重复，请修改")
                continue
            if j and u==j.url:
                was_auto = j.opts.get("auto",False)
                j.name = n
                j.opts.update(name=n,quality=HIGHEST if pocket else pref.currentText(),
                              auto=auto.isChecked(),retry=retry.isChecked())
                if was_auto and not auto.isChecked() and j.busy and not j.identity_locked:
                    j.stop()
                elif auto.isChecked() and not j.busy:
                    self.switch(j)
                self.save()
                self.rows()
                self.status("已保存 "+j.title)
                break
            resume = j and j.busy and not (j.opts.get("auto") and not auto.isChecked())
            if j:
                j.version += 1
                del self.rooms[j.url]
                del self.jobs[j.url]
            self.rooms[u] = dict(name=n,quality=pref.currentText(),auto=auto.isChecked(),retry=retry.isChecked())
            job = Job(u,self.rooms[u],self.events,self.ffmpeg)
            self.jobs[u] = job
            if j and self.current is j:
                self.current = job
            self.save()
            self.rows()
            if auto.isChecked() or resume:
                job.probe()
            self.status("已保存 "+job.title)
            break
        if j:
            watch.stop()
        d.deleteLater()

    def play(self,w,folder=False):
        item = w.currentItem()
        if item and (p:=item.data(Qt.UserRole)):
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(p).parent) if folder else p)):
                self.status("无法打开文件或目录")

    def open_item(self,i,item):
        if i==2:
            return self.play(self.lists[2])
        value = item.data(Qt.UserRole)
        if not value:
            return
        p = Path(value)
        key = str(p.relative_to(self.folder))
        d = QDialog(self)
        d.setWindowTitle("切片备注")
        d.setMinimumWidth(460)
        v = box(d,margin=20)
        v.addWidget(label(p.name,"sub"))
        note = QTextEdit()
        note.setPlaceholderText("备注（选填）")
        note.setPlainText(self.notes.get(key,""))
        v.addWidget(note)
        sync = QCheckBox("同步修改视频文件名")
        v.addWidget(sync)
        line(v,None,button("取消",d.reject),button("保存",d.accept,"check","primary"))
        if d.exec():
            try:
                self.save_note(p,note.toPlainText().strip(),sync.isChecked())
                self.refresh()
            except (OSError,ValueError) as exc:
                QMessageBox.warning(self,"保存失败",str(exc))

    def save_note(self,p,note,sync):
        key = str(p.relative_to(self.folder))
        if sync:
            stem = p.stem.split("【",1)[0]
            suffix = clean(note).replace("【","(").replace("】",")")
            dest = p.with_name(stem+(f"【{suffix}】" if suffix else "")+p.suffix)
            if dest!=p:
                if dest.exists():
                    raise ValueError("同名文件已存在")
                p.rename(dest)
                p = dest
        self.notes.pop(key,None)
        if note:
            self.notes[str(p.relative_to(self.folder))] = note
        self.save()

    def refresh(self):
        i = self.stack.currentIndex()
        if i not in (0,2,3):
            return
        w = self.recent if i==0 else self.lists[i]
        w.clear()
        kind = "完整录播" if i==2 else "实时切片"
        if i==0:
            j = self.current
            paths = []
            if j.session:
                prefix = j.rec.broadcast.prefix if j.rec.broadcast else j.session.stem.split("_完整")[0]+"_切片"
                paths = (j.session.parent.parent/kind).glob(prefix+"*.mp4")
        else:
            paths = list(self.folder.glob("*/*/"+kind+"/*"))
            if i==2:
                paths.extend(self.folder.glob("*/*/直播回放/*.mp4"))
            paths.extend(p for p in self.folder.glob("*_live_*") if ("_clip_" in p.stem)==(i==3))
        entries = []
        for p in paths:
            if p.suffix.lower() not in (".mp4",".flv") or p.name.endswith(".part.mp4"):
                continue
            key = str(p.relative_to(self.folder))
            note = self.notes.get(key,"")
            if i==3 and self.search.text().lower() not in (key+note).lower():
                continue
            try:
                stat = p.stat()
            except OSError:
                continue
            title = p.name if i==0 or p.parent==self.folder else f"{p.parents[2].name}    {p.parents[1].name}    {p.name}"
            entries.append((stat.st_mtime,p,title,note,stat.st_size))
        for _,p,title,note,size in sorted(entries,reverse=True):
            it = QListWidgetItem(icon("file-video",self.accent),title+f"    {size/1048576:.1f} MB"+("    "+note.replace("\n"," ") if note else ""))
            it.setData(Qt.UserRole,str(p))
            it.setToolTip(note or str(p))
            w.addItem(it)
        if not entries:
            it = QListWidgetItem("暂无录制文件" if i==2 else "暂无切片")
            it.setTextAlignment(Qt.AlignCenter)
            it.setFlags(Qt.NoItemFlags)
            w.addItem(it)
        else:
            w.setCurrentRow(0)

    def build_preferences(self):
        tabs = QTabWidget()
        self.views[5].addWidget(tabs)
        s = tab_page(tabs,"常规设置")
        store = tab_page(tabs,"存储管理")
        v = tab_page(tabs,"个性化")
        self.mode = QComboBox()
        self.mode.addItems(["深色","浅色","跟随系统"])
        self.mode.setCurrentIndex(self.cfg.get("mode",2))
        self.mode.currentIndexChanged.connect(lambda n:self.pref("mode",n))
        line(v,label("主题模式","sub"),None,self.mode)
        self.color = button("",self.pick_color,"palette","primary")
        line(v,label("强调色","sub"),None,self.color)
        line(v,label("背景图片","sub"),None,button("选择图片",self.pick_wall,"plus"),button("移除",lambda:self.pref("wall",""),"x"))
        self.sliders = {}
        for k,t,n,maxval in [("opacity","图片不透明度",32,100),("blur","背景模糊",10,48)]:
            slider = QSlider(Qt.Horizontal)
            slider.setRange(0,maxval)
            slider.setValue(self.cfg.get(k,n))
            num = label(str(slider.value()))
            num.setFixedWidth(36)
            slider.valueChanged.connect(lambda x,key=k:self.pref(key,x))
            slider.valueChanged.connect(lambda x,l=num:l.setText(str(x)))
            line(v,label(t),None,slider,num).setStretch(2,2)
            self.sliders[k] = slider
        v.addStretch()
        line(v,None,button("恢复默认外观",self.reset_theme,"rotate-ccw"))
        self.paths = {}
        self.ffmode = QComboBox()
        self.ffmode.addItems(["内置优先","自定义文件夹"])
        self.ffmode.setCurrentIndex(int(bool(self.cfg.get("bin"))))
        self.ffmode.activated.connect(self.set_ffmode)
        self.ffresult = label("","muted")
        line(s,label("FFmpeg","sub"),None,self.ffmode,button("检测版本",self.read_diagnostic,"activity"))
        for key,title in [("bin","FFmpeg"),("folder","录制文件位置"),("data","软件数据位置（含缓存）")]:
            pane = s if key=="bin" else store
            if key!="bin":
                pane.addWidget(label(title,"sub"))
            field = QLineEdit()
            field.setReadOnly(True)
            self.paths[key] = field
            line(pane,field,button("选择文件夹",lambda k=key:self.choose(k),"folder-open")).setStretch(0,1)
        s.addWidget(self.ffresult)
        self.space = label("","muted")
        store.addWidget(self.space)
        line(store,button("打开数据目录",lambda:self.open_folder(self.config.parent.parent),"folder-open"),
             None,button("清理下载缓存",self.clear_cache,"trash-2"))
        store.addStretch()
        line(store,button("导入旧版收藏与备注",self.import_old,"history"),None)
        tabs.currentChanged.connect(lambda i:self.show_paths() if i==1 else None)
        self.show_paths()
        self.close_mode = QComboBox()
        self.close_mode.addItems(["每次询问","最小化到托盘","停止全部并退出"])
        self.close_mode.setCurrentIndex(self.cfg.get("close",0))
        self.close_mode.currentIndexChanged.connect(lambda n:self.pref("close",n))
        line(s,label("关闭窗口时","sub"),None,self.close_mode)
        self.check_auto = QCheckBox("自动检查更新")
        self.check_auto.setChecked(self.cfg.get("updates",True))
        self.check_auto.toggled.connect(lambda on:self.pref("updates",on))
        self.check_button = button("检查更新",self.check_release,"rotate-ccw")
        self.update_text = label("","muted")
        self.updating = False
        self.cancel_update = threading.Event()
        self.abort_update = button("取消下载",self.cancel_update.set,"x")
        self.abort_update.hide()
        line(s,label(APP_TITLE,"sub"),None,self.check_auto,self.check_button)
        line(s,self.update_text,None,self.abort_update,button("GitHub 发布页",lambda:self.open_link(updates.RELEASES),"link","flat"))
        s.addStretch()
        about = self.views[6]
        about.addStretch()
        image = label("")
        logo = QPixmap(str(ASSETS/DEFAULT["icon"])).scaledToWidth(192,Qt.SmoothTransformation)
        logo.setDevicePixelRatio(2)
        image.setPixmap(logo)
        for item in (image,label(DEFAULT["app_name"],"title"),
                     label(f'ClipToolbox   ·   v{DEFAULT["version"]}',"sub"),
                     label("抖音、微博、口袋48直播录制与实时切片","muted")):
            about.addWidget(item,0,Qt.AlignHCenter)
        about.addSpacing(8)
        line(about,None,
             button("GitHub 项目",lambda:self.open_link(REPO),"link","flat",REPO),
             button("反馈问题",lambda:self.open_link(REPO+"/issues"),"info","flat",REPO+"/issues"),
             button("开源许可",self.show_licenses,"library","flat"),None)
        about.addStretch()
        about.addWidget(button("Presented by "+AUTHOR,lambda:self.open_link(PROFILE),
                               name="credit",tip=PROFILE),0,Qt.AlignHCenter)
        rule = QFrame(objectName="creditRule")
        rule.setFixedHeight(1)
        about.addWidget(rule)
        about.addWidget(label("Copyright © 2026 "+AUTHOR,"muted"),0,Qt.AlignHCenter)
        about.addStretch()

    def build_help(self):
        contact = self.views[4]
        contact.addWidget(label("使用帮助","sub"))
        line(contact,button("使用教程",self.open_guide,"link"),
             button("常见问题",lambda:self.open_guide(True),"info"),None,
             button("选择网页文件",self.choose_guide,"folder-open"),
             button("设置教程网址",self.guide_url,"link"))
        contact.addSpacing(12)
        contact.addWidget(label("邮件反馈","sub"))
        address = QLineEdit(EMAIL)
        address.setReadOnly(True)
        line(contact,address,button("复制邮箱",lambda:self.copy_feedback(EMAIL,"邮箱"),"clipboard")).setStretch(0,1)
        line(contact,button("GitHub Issues",lambda:self.open_link(REPO+"/issues"),"link"),
             button("更新日志",lambda:self.open_link(REPO+"/releases"),"history"),None)
        contact.addSpacing(12)
        contact.addWidget(label("诊断信息","sub"))
        self.diagnostic = label("")
        self.diagnostic.setTextInteractionFlags(Qt.TextSelectableByMouse)
        contact.addWidget(self.diagnostic)
        line(contact,button("复制诊断信息",lambda:self.copy_feedback(self.diagnostic.text(),"诊断信息"),"clipboard"),None)
        contact.addStretch()
        self.ffprobe_version = QProcess(self)
        self.ffprobe_version.finished.connect(self.version_ready)
        self.ffprobe_version.errorOccurred.connect(lambda *_:self.show_diagnostic("读取失败"))


    def choose_guide(self):
        file,_ = QFileDialog.getOpenFileName(self,"选择使用教程","","网页 (*.html *.htm)")
        if file:
            self.cfg["guide"] = QUrl.fromLocalFile(file).toString()
            self.save()
            self.status("已设置教程文件")
        return bool(file)

    def guide_url(self):
        address,ok = QInputDialog.getText(self,"设置教程网址","HTTPS 网址",text=self.cfg.get("guide",GUIDE_URL))
        if not ok:
            return
        url = QUrl(address.strip())
        if not url.isValid() or url.scheme()!="https" or not url.host():
            return self.status("请输入有效的 HTTPS 网址")
        self.cfg["guide"] = url.toString()
        self.save()
        self.status("已设置教程网址")

    def open_guide(self,faq=False):
        url = QUrl(self.cfg.get("guide") or GUIDE_URL)
        if url.scheme()!="https" and not (url.isLocalFile() and Path(url.toLocalFile()).is_file()
                                           and Path(url.toLocalFile()).suffix.lower() in (".html",".htm")):
            if not self.choose_guide():
                return
            url = QUrl(self.cfg["guide"])
        if faq:
            url.setFragment("faq")
        self.open_link(url.toString())

    def import_old(self):
        folder = QStandardPaths.writableLocation(QStandardPaths.AppConfigLocation)
        file,_ = QFileDialog.getOpenFileName(self,"选择旧版 settings.json",folder,"配置文件 (*.json)")
        if not file:
            return
        try:
            old = json.loads(Path(file).read_text("utf-8-sig"))
            rooms,notes = old.get("rooms",{}),old.get("notes",{})
            new = {}
            for url,opts in rooms.items():
                if url in self.rooms or not url.startswith(("https://","http://","pocket48:")):
                    continue
                name = opts if isinstance(opts,str) else opts.get("name")
                if isinstance(name,str) and name.strip():
                    new[url] = dict(name=name,auto=False,retry=True)
            added = {k:v for k,v in notes.items() if k not in self.notes and isinstance(v,str)}
        except (ValueError,OSError,AttributeError,TypeError):
            return self.status("无法读取旧版配置")
        if not new and not added:
            return self.status("没有新的收藏或备注")
        if QMessageBox.question(self,"导入旧版数据",f"新增 {len(new)} 个收藏、{len(added)} 条备注。保留现有内容，不开启自动录制。继续吗？")!=QMessageBox.Yes:
            return
        self.rooms.update(new)
        self.notes.update(added)
        for url,opts in new.items():
            self.jobs[url] = Job(url,opts,self.events,self.ffmpeg)
        self.save()
        self.rows()
        self.status("导入完成")

    def copy_feedback(self,value,title):
        QApplication.clipboard().setText(value)
        self.status(title+"已复制")

    def show_diagnostic(self,version):
        self.ffresult.setText("FFmpeg "+version)
        self.diagnostic.setText(f"{APP_TITLE}\n{platform.system()} {platform.release()} · {platform.machine()}\nFFmpeg {version}")

    def read_diagnostic(self):
        proc = self.ffprobe_version
        if proc.state()!=QProcess.NotRunning:
            return
        exe = self.ffmpeg()
        self.show_diagnostic("检测中…" if exe else "未找到")
        if exe:
            proc.start(str(exe),["-version"])

    def version_ready(self,*_):
        output = bytes(self.ffprobe_version.readAllStandardOutput()).decode(errors="replace")
        match = re.match(r"ffmpeg version ([\w.+-]{1,60})",output)
        self.show_diagnostic(match[1] if match else "读取失败")

    def build_support(self):
        layout = self.views[8]
        layout.addStretch()
        layout.addWidget(label("感谢你对切片工具箱的支持","brand"),0,Qt.AlignHCenter)
        layout.addWidget(label("赞赏完全自愿，不影响任何功能的使用。","muted"),0,Qt.AlignHCenter)
        codes = box(horizontal=True,gap=28)
        layout.addLayout(codes)
        codes.addStretch()
        for name,title in (("wechat","微信支付"),("alipay","支付宝")):
            path = ASSETS/"support"/(name+".png")
            if not path.exists():
                continue
            pix = QPixmap(str(path))
            if pix.isNull():
                continue
            column = box(gap=6)
            codes.addLayout(column)
            code = button("",lambda p=pix,t=title:self.enlarge_code(p,t),name="code",tip="放大"+title+"收款码")
            code.setFixedSize(264,356)
            code.setIcon(QIcon(pix))
            code.setIconSize(QSize(258,350))
            column.addWidget(code)
            column.addWidget(label(title,"sub"),0,Qt.AlignHCenter)
        if codes.count()==1:
            codes.addWidget(label("此版本未附带赞赏码","muted"))
        codes.addStretch()
        layout.addStretch()

    def enlarge_code(self,pix,title):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        area = self.screen().availableGeometry()
        image = label("")
        image.setPixmap(pix.scaled(int(area.width()*.8),int(area.height()*.8),
                                   Qt.KeepAspectRatio,Qt.SmoothTransformation))
        box(dialog,margin=10).addWidget(image)
        dialog.exec()

    def open_link(self,url):
        if not QDesktopServices.openUrl(QUrl(url)):
            self.status("无法打开浏览器："+url)

    def show_licenses(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("开源许可")
        dialog.resize(730,540)
        layout = box(dialog,margin=18)
        selector = QComboBox()
        selector.addItems([*LICENSES,"第三方组件与源码"])
        layout.addWidget(selector)
        text = QTextEdit()
        text.setReadOnly(True)
        layout.addWidget(text,1)
        def display(name):
            if name in LICENSES:
                body = LICENSES[name].read_text("utf8")
            else:
                body = ("切片工具箱的原创代码采用 GPL-3.0-only，不提供任何担保。\n"
                        "第三方组件保留各自的许可。\n\n"
                        "Qt / PySide6 6.8.3 · LGPLv3（须结合 GPLv3 正文阅读）\n"
                        "https://download.qt.io/archive/qt/6.8/6.8.3/\n\n"
                        "Windows 内置 FFmpeg · 独立进程，实际许可取决于构建选项\n"
                        "https://ffmpeg.org/legal.html\n\n"
                        "Python · https://www.python.org/downloads/source/\n"
                        "PyInstaller · https://pyinstaller.org/\n"
                        "imageio-ffmpeg · https://github.com/imageio/imageio-ffmpeg\n"
                        "Lucide · https://lucide.dev/")
            text.setPlainText(body)
        selector.currentTextChanged.connect(display)
        display(selector.currentText())
        line(layout,button("项目源码",lambda:self.open_link(REPO)),None,button("关闭",dialog.accept))
        dialog.exec()

    def show_paths(self):
        self.paths["folder"].setText(str(self.folder))
        self.paths["data"].setText(str(storage.data or self.config.parent))
        self.paths["bin"].setText(str(self.ffmpeg() or "未找到 FFmpeg"))
        for field in self.paths.values():
            field.setCursorPosition(0)
        if storage.data:
            try:
                disk = next(p for p in (self.folder,*self.folder.parents) if p.exists())
                used = sum(p.stat().st_size for p in storage.managed(storage.data,True))
                self.space.setText(f"录制盘可用 {shutil.disk_usage(disk).free/2**30:.1f} GB    数据盘可用 {shutil.disk_usage(storage.data).free/2**30:.1f} GB    缓存 {used/2**20:.1f} MB")
            except (OSError,ValueError,StopIteration):
                self.space.setText("暂时无法读取存储信息")

    def clear_cache(self):
        if not storage.data or self.history.queue:
            return self.status("请先停止回放下载")
        if QMessageBox.question(self,"清理缓存","清理未完成的回放分片？这些回放将需要重新下载。",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:
            try:
                storage.cleanup(storage.data,True)
                self.show_paths()
            except (OSError,ValueError) as exc:
                self.status(str(exc))

    def set_ffmode(self,index):
        if index:
            self.choose("bin")
        elif not self.history.queue and not any(j.busy for j in self.all_jobs()):
            self.cfg.pop("bin",None)
            self.save()
            self.show_paths()
            self.read_diagnostic()
        else:
            self.status("请先停止所有任务")
        self.ffmode.setCurrentIndex(int(bool(self.cfg.get("bin"))))

    def ffmpeg(self):
        name = "ffmpeg.exe" if sys.platform=="win32" else "ffmpeg"
        for base in [Path(self.cfg.get("bin") or APP_DIR),APP_DIR,ROOT]:
            for f in (base/name,base/"bin"/name,base/"ffmpeg"/"bin"/name):
                if f.is_file():
                    return f
        return shutil.which(name)

    def choose(self,key):
        if self.updating or self.history.queue or any(j.busy for j in self.all_jobs()):
            return self.status("录制和下载停止后可以更改路径")
        chosen = QFileDialog.getExistingDirectory(self,"选择文件夹")
        if not chosen:
            return
        path = Path(chosen)
        if key=="data":
            if not storage.data:
                return
            if path.resolve().is_relative_to(self.folder.resolve()) or self.folder.resolve().is_relative_to(path.resolve()):
                return self.status("软件数据和录制文件目录不能相互包含")
            if QMessageBox.question(self,"迁移软件数据","迁移配置、记录和缓存到此空目录？视频文件保持原位。",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
                return
            try:
                storage.relocate(path)
            except (OSError,ValueError) as exc:
                self.status(str(exc))
            self.config = storage.data/"Config/settings.json"
            self.show_paths()
            return
        if key=="folder":
            if storage.data and (path.resolve().is_relative_to(storage.data) or storage.data.is_relative_to(path.resolve())):
                return self.status("软件数据和录制文件目录不能相互包含")
            self.folder = path
        else:
            name = "ffmpeg.exe" if sys.platform=="win32" else "ffmpeg"
            if not any((d/name).is_file() for d in (path,path/"bin",path/"ffmpeg"/"bin")):
                return self.status("该目录中没有找到 FFmpeg")
            self.ffmode.setCurrentIndex(1)
        self.cfg[key] = chosen
        self.save()
        self.show_paths()

    def open_folder(self,path=None):
        path = path or self.folder
        try:
            path.mkdir(exist_ok=True,parents=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        except OSError as e:
            self.status(str(e))

    def save(self):
        try:
            self.config.parent.mkdir(parents=True,exist_ok=True)
            storage.write(self.config,json.dumps(self.cfg,ensure_ascii=False,indent=2))
        except OSError as e:
            self.status(str(e))

    def pref(self,key,value):
        self.cfg[key] = value
        self.save()
        if key in self.sliders:
            self.set_shade()
        else:
            self.theme()

    def pick_color(self):
        c = QColorDialog.getColor(QColor(self.accent),self)
        if c.isValid():
            self.pref("accent",c.name())

    def pick_wall(self):
        path,_ = QFileDialog.getOpenFileName(self,"选择背景图片","","图片 (*.jpg *.jpeg *.png *.webp *.bmp)")
        if path and not QPixmap(path).isNull():
            self.pref("wall",path)

    def reset_theme(self):
        self.mode.setCurrentIndex(2)
        self.sliders["opacity"].setValue(32)
        self.sliders["blur"].setValue(10)
        self.cfg.update(accent=DEFAULT["accent"],wall="")
        self.save()
        self.theme()

    def resizeEvent(self,event):
        self.wall.setGeometry(self.rect())
        self.shade.setGeometry(self.rect())
        self.fit_wall()

    def fit_wall(self):
        if hasattr(self,"photo") and not self.photo.isNull():
            p = self.photo.scaled(self.size(),Qt.KeepAspectRatioByExpanding,Qt.SmoothTransformation)
            self.wall.setPixmap(p.copy((p.width()-self.width())//2,(p.height()-self.height())//2,self.width(),self.height()))

    def set_shade(self):
        self.blur.setBlurRadius(self.sliders["blur"].value())
        c = QColor(self.bg)
        alpha = 255 if self.photo.isNull() else round(255-2.55*self.sliders["opacity"].value())
        self.shade.setStyleSheet(f"background:rgba({c.red()},{c.green()},{c.blue()},{alpha})")

    def theme(self):
        self.accent = a = self.cfg.get("accent",DEFAULT["accent"])
        self.color.setText(a.upper())
        light = self.mode.currentIndex()==1 or (self.mode.currentIndex()==2 and
            QApplication.styleHints().colorScheme()!=Qt.ColorScheme.Dark)
        bg,side,deck,field,edge,fg,muted,hover = (
            ("#f3f6f8","#ffffff","#ffffff","#edf1f4","#d2dae0","#19222c","#55616c","#dde7ee") if light else
            ("#121418","#191c21","#1c2026","#242931","#333943","#f2f5f8","#a4aebc","#303742"))
        self.bg = bg
        self.photo = QPixmap(self.cfg["wall"]) if self.cfg.get("wall") else QPixmap()
        self.wall.clear()
        self.fit_wall()
        self.set_shade()
        ink = "#11212b" if QColor(a).lightness()>135 else "#ffffff"
        self.setStyleSheet(f"""
        QWidget {{background: transparent; color:{fg};font:15px 'Microsoft YaHei UI','PingFang SC','Noto Sans CJK SC';}}
        QTableWidget,QMenu,QTextEdit {{background:{deck};border:1px solid {edge};selection-background-color:{hover};selection-color:{fg}}}
        QTableWidget::item,QHeaderView::section {{padding:7px;border:none;border-bottom:1px solid {edge}}}
        QHeaderView::section {{background:{field};color:{muted};min-height:27px}}
        QMenu::item {{padding:9px 16px}}
        QMenu::item:selected {{background:{hover}}}
        QMenu::item:disabled {{color:{muted}}}
        QPushButton#more {{font-size:24px;padding:0;border:none;background:transparent}}
        QFrame#sidebar {{background:{side};border-right:1px solid {edge}}}
        QTabWidget::pane {{border:none;border-top:1px solid {edge}}}
        QTabBar::tab {{padding:10px 19px;color:{muted};background:transparent;border-bottom:3px solid transparent}}
        QTabBar::tab:selected {{color:{fg};font-weight:600;border-bottom:3px solid {a}}}
        QTabBar::tab:hover {{background:{hover}}}
        QPushButton#code {{background:transparent;padding:0;border:1px solid transparent}}
        QPushButton#code:hover {{border-color:{muted}}}
        QTextEdit:read-only {{border-radius:6px}}
        QFrame#deck, QListWidget {{background:{deck};border:1px solid {edge};border-radius:8px}}
        QLabel#title {{font-size:25px;font-weight:700}}
        QLabel#brand {{font-size:19px;font-weight:700}}
        QLabel#sub {{font-size:16px;font-weight:600}}
        QLabel#muted {{color:{muted};font-size:14px}}
        QFrame#creditRule {{background:{edge};border:none}}
        QPushButton#credit {{background:transparent;border:none;color:{muted};font-size:15px}}
        QPushButton#credit:hover,QPushButton#credit:focus {{color:{fg};text-decoration:underline}}
        QLabel#clock {{font: bold 46px Consolas,monospace;color:{fg if light else a}}}
        QLabel#metric {{font: 23px Consolas,monospace}}
        QPushButton,QLineEdit,QComboBox {{background:{field};border:1px solid {edge};border-radius:6px;padding:0 14px;min-height:40px}}
        QPushButton:hover {{background:{hover};border-color:{muted}}}
        QPushButton#nav,QPushButton#flat {{border:none;background:transparent;color:{muted};text-align:left}}
        QPushButton#nav {{min-height:45px}}
        QPushButton#nav:hover,QPushButton#flat:hover {{background:{hover};color:{fg}}}
        QPushButton#nav:checked,QPushButton#primary {{background:{a};color:{ink};font-weight:bold;border:none}}
        QPushButton#primary:hover {{background:{QColor(a).darker(110).name()}}}
        QPushButton#primary:disabled,QPushButton:disabled {{background:{field};color:{muted};border:1px solid {edge}}}
        QPushButton#stop {{background:#ff939b;color:#221214}}
        QPushButton:focus,QLineEdit:focus,QComboBox:focus {{border:1px solid {a}}}
        QComboBox QAbstractItemView,QDialog,QMessageBox,QToolTip {{background:{side};color:{fg};selection-background-color:{hover}}}
        QDateEdit {{background:{field};border:1px solid {edge};border-radius:6px;min-height:40px;padding-left:9px}}
        QDateEdit::drop-down {{background:#cdecfe;width:24px}}
        QDateEdit::down-arrow {{image:url("{(ASSETS/'lucide'/'clock-3.svg').as_posix()}");width:16px;height:16px}}
        QCalendarWidget QWidget {{background:{side};color:{fg}}}
        QCalendarWidget QAbstractItemView {{selection-background-color:{a};selection-color:{ink}}}
        QListWidget::item {{padding:12px;border-bottom:1px solid {edge}}}
        QListWidget#topics::item {{padding:8px 12px}}
        QListWidget::item:selected {{background:{hover};color:{fg}}}
        QListWidget::item:disabled {{color:{muted}}}
        QCheckBox {{spacing:9px;min-height:26px}}
        QCheckBox::indicator {{width:18px;height:18px;border-radius:4px;border:2px solid {muted};background:{deck}}}
        QCheckBox::indicator:hover {{border-color:{fg}}}
        QCheckBox::indicator:checked {{background:{a};border-color:{muted};image:url("{(ASSETS/'lucide'/'check.svg').as_posix()}")}}
        QSlider::groove:horizontal {{height:5px;background:{edge}}}
        QSlider::sub-page:horizontal {{background:{a}}}
        QSlider::handle:horizontal {{background:{a};width:16px;margin:-6px 0;border-radius:8px;border:1px solid {muted}}}
        """)
        self.colors = (fg,ink)
        self.tint()

    def tint(self):
        fg,ink = self.colors
        for b in self.findChildren(QPushButton):
            if sym:=b.property("symbol"):
                color = ink if b.objectName()=="primary" or b.isChecked() else fg
                b.setIcon(icon(sym,"#221214" if b.objectName()=="stop" else color))

    def go(self,i,job=None):
        if job:
            self.detail_origin = 7 if self.stack.currentIndex()==7 else 1
            self.back.setText("返回口袋48" if self.detail_origin==7 else "返回直播间管理")
        self.stack.setCurrentIndex(i)
        if i==4:
            self.read_diagnostic()
        if i==7:
            self.pocket.select(self.pocket.mode)
        if i==0:
            self.current = job or self.quick
            for w in self.inputs:
                w.setVisible(not job)
            self.back.setVisible(bool(job))
            self.room_status.setVisible(bool(job))
            self.platform.setText(job.platform if job else link(self.url.text())[1] or "自动识别")
            self.quality.setVisible(not job)
            self.selected.setVisible(bool(job))
            self.show_controls()
        title = job.title if job else PAGES[i]
        self.heading.setText(self.heading.fontMetrics().elidedText(title,Qt.ElideMiddle,max(350,self.width()-490)))
        self.heading.setToolTip(title)
        for n,b in enumerate(self.nav):
            b.setChecked(n==(self.detail_origin if job else i))
        self.tint()
        self.refresh()

    def detail(self,job):
        self.go(0,job)

    def invalidate(self):
        self.version += 1
        self.streams = []
        self.quality.clear()
        self.platform.setText(link(self.url.text())[1] or "自动识别")
        self.resolve_btn.setEnabled(True)
        self.resolve_btn.setText("解析直播源")
        self.start.setEnabled(False)
        self.quick.session = None
        self.refresh()

    def resolve(self):
        url,platform = link(self.url.text())
        if self.quick.busy or not self.resolve_btn.isEnabled():
            return
        if not platform:
            return self.status("请输入有效的抖音或微博直播间链接")
        self.invalidate()
        version = self.version
        self.resolve_btn.setEnabled(False)
        self.resolve_btn.setText("解析中…")
        self.status("正在获取"+platform+"直播源…")
        def work():
            try:
                resolver = WeiboResolver() if platform=="微博" else DouyinResolver()
                streams = resolver.resolve(url)[1]
                self.events.put((self.quick,"result",(version,streams,"")))
            except Exception as e:
                self.events.put((self.quick,"result",(version,[],str(e))))
        threading.Thread(target=work,daemon=True).start()

    def status(self,msg):
        self.notice.setText(self.notice.fontMetrics().elidedText(msg,Qt.ElideMiddle,max(460,self.width()-420)))
        self.notice.setToolTip(msg)

    def action_text(self,j):
        if j.state=="保存中":
            return "保存中…"
        if j.show_details:
            return "停止录制"
        if j.state=="检测中":
            return "取消检测"
        if j.state=="连接中":
            return "取消连接"
        return "取消等待" if j.busy else "开始录制"

    def switch(self,j):
        if j.state=="保存中":
            return
        if j.busy:
            if j.platform=="口袋48" and j.state=="等待开播" and j.opts.get("auto"):
                j.opts["auto"] = False
                self.save()
            j.stop()
            self.status(j.title+" 已请求停止")
        elif not self.ffmpeg():
            return self.status("请先到设置中选择 FFmpeg 文件夹")
        elif j is self.quick:
            idx = self.quality.currentIndex()
            if idx<0:
                return
            j.url,j.platform = link(self.url.text())
            j.name = "快速录制"
            j.begin(self.folder,[self.streams[idx]])
            self.refresh()
        elif self.pocket.temporary.get(j.url) is j:
            j.retries = 0
            j.probe(j.show.live)
        else:
            j.retries = 0
            j.blocked = False
            j.failed_routes.clear()
            if j.platform=="口袋48":
                j.next_check = self.pocket.next_poll = 0
                j.suppressed = None
            j.probe()
        self.update_rows()
        self.show_controls()

    def show_controls(self):
        j = self.current
        if j is self.quick:
            self.url.setEnabled(not j.busy)
            self.paste.setEnabled(not j.busy)
            self.resolve_btn.setEnabled(not j.busy and self.resolve_btn.text()!="解析中…")
            self.quality.setEnabled(not j.busy)
        self.start.setEnabled(j.state!="保存中" and (j is not self.quick or bool(self.streams)))
        self.start.setText(self.action_text(j))
        role = "stop" if j.busy else "primary"
        if self.start.objectName()!=role:
            self.start.setObjectName(role)
            self.start.setProperty("symbol","square" if j.busy else "circle-play")
            self.start.style().unpolish(self.start)
            self.start.style().polish(self.start)
            self.tint()
        self.room_status.setText(j.state)
        self.selected.setText(j.rec.candidate.quality if j.rec.is_recording else j.opts.get("quality",HIGHEST))
        sec = j.rec.elapsed()
        for b in self.cut_buttons:
            b.setEnabled(sec>=1 and j.state=="录制中")
        self.clock.setText(format_seconds(sec))
        self.section.setText(format_seconds(max(0,sec-j.rec.segment_start)))
        try:
            size = j.session.stat().st_size if j.session else 0
        except OSError:
            size = 0
        self.size_label.setText(f"{size/2**30:.2f} GB" if size>=2**30 else f"{size/2**20:.1f} MB")

    def custom(self):
        sec,ok = QInputDialog.getInt(self,"保存最近片段","时长（秒）",90,1,86400)
        if ok:
            self.cut(sec)

    def cut(self,seconds):
        rec = self.current.rec
        try:
            if seconds:
                rec.cut_recent(seconds)
            else:
                rec.cut_segment_now()
        except Exception as e:
            self.status(str(e))

    def tick(self):
        while not self.events.empty():
            j,k,v = self.events.get_nowait()
            if j is self:
                self.handle_update(k,v)
                continue
            if j is self.history:
                self.history.receive(k,v)
                continue
            if j is self.pocket:
                self.pocket.receive(k,v)
                continue
            if k=="result":
                version,streams,error = v
                if version!=self.version:
                    continue
                self.streams = streams
                self.quality.addItems([s.label for s in streams])
                self.quality.setCurrentIndex(0)
                self.resolve_btn.setText("解析直播源")
                self.status(error or f"解析成功，找到 {len(streams)} 个直播源")
            elif k=="anchor":
                token,identity = v
                if token==j.version and self.jobs.get(j.url) is j:
                    j.opts["anchor"] = identity
                    self.save()
                    self.rows()
            elif k=="probe":
                token,streams,error = v
                temporary = self.pocket.temporary.get(j.url) is j
                if token!=j.version or (not temporary and self.jobs.get(j.url) is not j):
                    continue
                if streams:
                    j.begin(self.folder,streams)
                    self.refresh()
                elif j.platform=="口袋48" and j.retries:
                    j.retry_pocket(error)
                elif temporary or (j.retries and not j.opts.get("auto")):
                    j.state = "已结束"
                    self.status(j.title+" "+error)
                else:
                    j.wait(error)
                    self.status(j.title+" 30 秒后重新检测 · "+error)
            elif k=="clip":
                self.status(j.title+" 已保存 "+v.name)
                self.refresh()
            else:
                self.status(j.title+" "+v)
        self.pocket.poll()
        for j in self.all_jobs():
            old = j.state
            temporary = self.pocket.temporary.get(j.url) is j
            j.advance()
            if temporary and not j.busy and not (self.stack.currentIndex()==0 and self.current is j):
                del self.pocket.temporary[j.url]
            if j.state!=old:
                self.refresh()
        if self.stack.currentIndex()==7:
            states = tuple((j.url,j.state) for j in self.all_jobs() if j.platform=="口袋48")
            if states!=getattr(self,"pocket_states",None):
                self.pocket_states = states
                self.pocket.draw()
        self.update_rows()
        self.show_controls()

    def auto_update(self):
        if self.check_auto.isChecked() and time.time()-self.cfg.get("checked_at",0)>=86400:
            self.check_release(True)

    def check_release(self,automatic=False):
        if self.updating:
            return
        self.updating = True
        self.check_button.setEnabled(False)
        self.update_text.setText("正在检查更新…")
        def work():
            try:
                self.events.put((self,"release",(updates.latest(),automatic)))
            except Exception:
                self.events.put((self,"failed","检查失败，可稍后重试或打开发布页"))
        threading.Thread(target=work,daemon=True).start()

    def handle_update(self,kind,value):
        if kind=="percent":
            self.update_text.setText(f"正在下载更新 {value}%")
            return
        self.updating = False
        self.check_button.setEnabled(True)
        self.abort_update.hide()
        if kind=="failed":
            self.update_text.setText(value)
            return
        if kind=="downloaded":
            self.update_text.setText("下载完成，文件校验通过")
            if storage.portable:
                self.open_folder(value.parent)
                return self.status("请退出后将便携包解压至原目录，保留 Data 文件夹")
            if self.history.queue or any(j.busy for j in self.all_jobs()):
                self.open_folder(value.parent)
                return self.status("任务进行中，结束并退出后请手动运行安装包")
            if QMessageBox.question(self,"安装更新","现在退出切片工具箱并运行已校验的安装包？",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:
                if not self.history.queue and not any(j.busy for j in self.all_jobs()):
                    if QProcess.startDetached(str(value),["/UPDATE"]):
                        self.quit_all()
                        return
            self.open_folder(value.parent)
            return
        release,automatic = value
        tag = release["tag_name"]
        self.cfg["checked_at"] = int(time.time())
        self.save()
        if updates.version(tag)<=updates.version(DEFAULT["version"]):
            self.update_text.setText("当前已是最新版本")
            return
        self.update_text.setText("发现新版本 "+tag)
        if automatic and self.cfg.get("skip")==tag:
            return
        if not self.isVisible():
            self.tray.showMessage(APP_TITLE,"发现新版本 "+tag+"，可在常规设置中更新")
            return
        item = updates.asset(release,storage.portable)
        dlg = QMessageBox(self)
        dlg.setWindowTitle("发现新版本 "+tag)
        dlg.setTextFormat(Qt.PlainText)
        dlg.setText((release.get("body") or "新版本已发布")[:500])
        get = dlg.addButton("下载更新" if item else "前往发布页",QMessageBox.AcceptRole)
        skip = dlg.addButton("跳过此版本",QMessageBox.ActionRole)
        dlg.addButton("稍后提醒",QMessageBox.RejectRole)
        dlg.exec()
        if dlg.clickedButton()==skip:
            self.cfg["skip"] = tag
            self.save()
        elif dlg.clickedButton()==get:
            if not item or not storage.data:
                return self.open_link(updates.RELEASES)
            self.cancel_update.clear()
            self.updating = True
            self.check_button.setEnabled(False)
            self.abort_update.show()
            self.update_text.setText("连接下载服务器…")
            def work():
                try:
                    path = updates.download(item,storage.data/"Updates",
                        lambda n:self.events.put((self,"percent",n)),self.cancel_update)
                    self.events.put((self,"downloaded",path) if path else (self,"failed","已取消更新"))
                except Exception:
                    self.events.put((self,"failed","下载或校验失败，可前往发布页"))
            threading.Thread(target=work,daemon=True).start()

    def changeEvent(self,event):
        super().changeEvent(event)
        if (event.type()==QEvent.WindowStateChange and self.isMinimized()
                and hasattr(self,"tray") and QSystemTrayIcon.isSystemTrayAvailable()):
            self.tray.show()
            QTimer.singleShot(0,lambda:self.hide() if self.isMinimized() and self.tray.isVisible() else None)

    def setup_tray(self):
        self.tray = QSystemTrayIcon(self.windowIcon(),self)
        menu = QMenu(self)
        menu.addAction("打开切片工具箱",self.restore)
        menu.addAction("停止全部并退出",self.quit_all)
        self.tray.setContextMenu(menu)
        self.tray.setToolTip(DEFAULT["app_name"])
        self.tray.activated.connect(lambda reason:self.restore() if reason in
            (QSystemTrayIcon.Trigger,QSystemTrayIcon.DoubleClick) else None)

    def restore(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.tray.hide()

    def quit_all(self):
        self.exiting = True
        self.close()

    def closeEvent(self,event):
        tray_ok = QSystemTrayIcon.isSystemTrayAvailable()
        mode = 2 if self.exiting else self.close_mode.currentIndex()
        if mode==0 or (mode==1 and not tray_ok):
            dlg = QMessageBox(self)
            dlg.setWindowTitle("关闭切片工具箱")
            dlg.setText("关闭窗口后如何处理录制、下载和开播检测？" if tray_ok else "系统托盘不可用，停止所有任务并退出？")
            check = QCheckBox("记住我的选择")
            dlg.setCheckBox(check)
            hide = dlg.addButton("最小化到托盘",QMessageBox.AcceptRole) if tray_ok else None
            quit_btn = dlg.addButton("停止全部并退出",QMessageBox.DestructiveRole)
            cancel = dlg.addButton("取消",QMessageBox.RejectRole)
            dlg.setDefaultButton(cancel)
            dlg.exec()
            if dlg.clickedButton()==quit_btn:
                mode = 2
            elif hide and dlg.clickedButton()==hide:
                mode = 1
            else:
                event.ignore()
                return
            if check.isChecked():
                self.close_mode.setCurrentIndex(mode)
        if mode==1:
            self.tray.show()
            self.hide()
            event.ignore()
            return
        self.timer.stop()
        self.cancel_update.set()
        self.history.reject()
        self.history.cancel_downloads()
        self.tray.hide()
        for j in self.all_jobs():
            if j.busy and j.state!="保存中":
                j.stop()
        event.accept()
        QApplication.quit()


def remove_data(legacy,silent=False):
    pointer = legacy/"storage-v3.txt"
    if not pointer.is_file():
        return 0
    root = Path(pointer.read_text("utf8"))
    if not root.is_absolute() or not storage.owned(root):
        return 2
    files = list(storage.media(root))
    if not silent:
        dialog = QDialog()
        dialog.setWindowTitle("卸载切片工具箱")
        layout = box(dialog,margin=24)
        required = QCheckBox("删除程序及快捷方式")
        required.setChecked(True)
        required.setEnabled(False)
        layout.addWidget(required)
        layout.addWidget(label("同时清除新版的设置、收藏、备注、录制数据库、日志和下载缓存。"))
        videos = QCheckBox("同时删除已登记的完整录播、实时切片和下载完成的回放")
        videos.setEnabled(bool(files))
        layout.addWidget(videos)
        size = sum(p.stat().st_size for p in files)
        layout.addWidget(label(f"可确认归属的文件：{len(files)} 个，共 {size/2**30:.2f} GB。旧版和已变更的文件保留。"))
        line(layout,None,button("取消",dialog.reject),button("继续卸载",dialog.accept))
        if not dialog.exec():
            return 1
        if videos.isChecked():
            if QMessageBox.warning(None,"永久删除视频",f"确定永久删除 {len(files)} 个文件？不会进入回收站。",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
                return 1
            for path in storage.media(root):
                if path in files:
                    path.unlink()
    storage.cleanup(root)
    pointer.unlink()
    return 0


if __name__=="__main__":
    app = QApplication(sys.argv)
    app.setApplicationName(DEFAULT["app_name"])
    app.setApplicationVersion(DEFAULT["version"])
    app.setStyle("Fusion")
    if "--check" in sys.argv:
        import ssl
        import tempfile
        ssl.create_default_context()
        sandbox = tempfile.TemporaryDirectory()
        config = Path(sandbox.name)/"settings.json"
        config.write_text(json.dumps({"folder":sandbox.name}), encoding="utf8")
    else:
        legacy = Path(QStandardPaths.writableLocation(QStandardPaths.AppConfigLocation))
        if sys.platform=="win32" and not any(arg in sys.argv for arg in ("--configure","--remove-data")):
            import ctypes
            mutex = ctypes.windll.kernel32.CreateMutexW(None,False,r"Local\ClipToolboxWindowsV3")
        is_portable = bool(getattr(sys,"frozen",False) and not (APP_DIR/"installed.ini").exists())
        location = APP_DIR if is_portable else legacy
        location.mkdir(parents=True,exist_ok=True)
        lock = QLockFile(str(location/"ClipToolbox.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(1000):
            QMessageBox.warning(None,APP_TITLE,"切片工具箱正在运行，请从托盘打开或先退出。")
            sys.exit(2)
        try:
            if "--remove-data" in sys.argv and not is_portable:
                sys.exit(remove_data(legacy,"--quiet" in sys.argv))
            if "--configure" in sys.argv and len(sys.argv)==4:
                migrate = sys.argv[3]=="--import-old"
                storage.initialize(APP_DIR,legacy,False,sys.argv[2],None if migrate else sys.argv[3],migrate)
                sys.exit(0)
            installed = getattr(sys,"frozen",False) and not is_portable
            default = APP_DIR/"Data" if installed and not (legacy/"storage-v3.txt").exists() else None
            config = storage.initialize(APP_DIR,legacy,is_portable,default,import_old=not installed)
        except (ValueError,OSError) as exc:
            QMessageBox.critical(None,APP_TITLE,str(exc))
            sys.exit(2)
    window = Window(config)
    app.styleHints().colorSchemeChanged.connect(lambda *_:window.theme())
    window.show()
    if "--check" in sys.argv:
        from playback import load_backend, QMediaPlayer
        if any(not path.read_text("utf8").strip() for path in LICENSES.values()):
            sys.exit(3)
        load_backend()
        if not QMediaPlayer().isAvailable():
            sys.exit(2)
        if getattr(sys, "frozen", False):
            import subprocess
            subprocess.run([str(APP_DIR / "bin" / "ffmpeg.exe"), "-version"], check=True,
                           capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
        if "--test-live" in sys.argv:
            from smoke_live import verify
            try:
                verify(app,window,sys.argv[sys.argv.index("--test-live")+1])
            except Exception:
                window.quit_all()
                sys.exit(1)
        QTimer.singleShot(500, window.quit_all)
    sys.exit(app.exec())
