from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from itertools import count
from replay_download import (progress_text, transfer, ReplayError,
                             MISSING, PENDING, EXPIRED, NETWORK, UNKNOWN)
import threading
from urllib.parse import urlsplit

import pocket
from playback import Player
from PySide6.QtCore import Qt, QDate, QUrl, QTimer
from PySide6.QtGui import QDesktopServices, QKeySequence, QFont, QFontMetrics
from PySide6.QtWidgets import (QApplication, QDialog, QComboBox, QDateEdit, QTableWidget,
                               QTableWidgetItem, QHeaderView, QAbstractItemView, QCheckBox)
from tasks import clean
from naming import replay_path, replay_names
import sqlite3


@dataclass(frozen=True)
class Replay:
    member: str
    live: str
    start: datetime
    title: str
    kind: str
    duration: str


def history(member, cursor, start, end, cancel, progress):
    """Walk newest-first pages, stopping at the lower date boundary."""
    found = {}
    visited = set()
    for page in count(1):
        if cancel.is_set():
            return [], 0
        visited.add(cursor)
        data = pocket.api("getLiveList",debug=True,groupId=0,record=True,
                          userId=int(member),next=cursor)
        oldest = None
        for item in data["liveList"]:
            if str((item.get("userInfo") or {}).get("userId")) != member:
                continue
            live = str(item.get("liveId"))
            if not live.isdecimal() or not item.get("ctime"):
                continue
            stamp = datetime.fromtimestamp(int(item["ctime"])/1000,timezone(timedelta(hours=8)))
            day = stamp.date()
            oldest = min(oldest or day,day)
            if start and not start<=day<=end:
                continue
            kind = {"1":"视频","2":"电台"}.get(str(item.get("liveType")),"其他")
            found[live] = Replay(member,live,stamp,item.get("title") or "未命名",
                                 kind,str(item.get("duration") or ""))
        cursor = int(data.get("next") or 0)
        if cursor<=0 or cursor in visited or (start and oldest and oldest<start):
            cursor = 0
            break
        if not start:
            break
        progress(page,oldest)
        if cancel.wait(.25):
            return [],0
    return list(found.values()),cursor


def replay_url(show):
    try:
        data = pocket.api("getLiveOne",liveId=show.live)
    except (ValueError,AttributeError) as exc:
        raise ReplayError(UNKNOWN) from exc
    except RuntimeError as exc:
        if exc.__cause__:
            raise
        msg = str(exc)
        if any(word in msg for word in ("直播不存在","直播已删除","直播已被删除","回放不存在","回放已删除","直播源不存在")):
            raise ReplayError(MISSING) from exc
        if any(word in msg for word in ("回放生成中","转码中","尚未转为回放")):
            raise ReplayError(PENDING) from exc
        if "过期" in msg and any(word in msg for word in ("链接","地址","签名")):
            raise ReplayError(EXPIRED) from exc
        raise ReplayError(UNKNOWN) from exc
    if not isinstance(data,dict):
        raise ReplayError(UNKNOWN)
    user = data.get("user") or {}
    uid = user.get("userId") if isinstance(user,dict) else None
    if uid and str(uid)!=show.member:
        raise ReplayError("回放成员不匹配，请重新查询")
    review = data.get("review")
    if review in (False,"false","0"):
        raise ReplayError(PENDING)
    fields = ("playStreamPath","reviewUrl","streamPath")
    urls = [data.get(key) for key in fields]
    streams = data.get("playStreams") or []
    if not isinstance(streams,list):
        raise ReplayError(UNKNOWN)
    urls.extend(s.get("streamPath") for s in streams if isinstance(s,dict))
    for url in urls:
        if isinstance(url,str):
            try:
                p = urlsplit(url)
            except ValueError:
                continue
            if p.scheme in ("https","http") and p.hostname and p.path.lower().endswith((".m3u8",".mp4",".m4a")):
                return url
    # A missing source on a known replay is different from an unfamiliar format.
    known = review in (True,"true","1") or any(key in data for key in (*fields,"playStreams"))
    empty = all(url is None or isinstance(url,str) and not url.strip() for url in urls)
    if known and empty and all(isinstance(s,dict) and "streamPath" in s for s in streams):
        raise ReplayError(MISSING)
    raise ReplayError(UNKNOWN)


def download(show, path, exe, cancel, progress):
    transfer(lambda:replay_url(show), show.duration, path, exe, cancel, progress,
             live_id=show.live)


class DateInput(QDateEdit):
    def keyPressEvent(self,event):
        if event.matches(QKeySequence.Paste):
            text = QApplication.clipboard().text().strip().replace("/","-")
            for fmt in ("yyyy-MM-dd","yyyy-M-d","yyyyMMdd"):
                value = QDate.fromString(text,fmt)
                if value.isValid():
                    self.setDate(value)
                    return
        super().keyPressEvent(event)


class HistoryDialog(QDialog):
    def __init__(self, window, box, line, label, button):
        super().__init__(window)
        self.w, self.button = window,button
        self.resize(1180,700)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint,True)
        self.player = None
        self.helpers = box,line,label,button
        self.progress = {}
        self.cells = {}
        self.setMinimumSize(800,460)
        self.member = None
        self.request = None
        self.results = {}
        self.selected = set()
        self.cursor = 0
        self.queue = {}
        self.running = None
        self.messages = {}
        layout = box(self,margin=18)
        self.period = QComboBox()
        self.period.addItems(["全部日期","指定日期","日期范围"])
        self.auto_query = QTimer(self)
        self.auto_query.setSingleShot(True)
        self.auto_query.setInterval(400)
        self.auto_query.timeout.connect(self.search)
        self.first,self.last = DateInput(),DateInput()
        for field in (self.first,self.last):
            field.setDisplayFormat("yyyy-MM-dd")
            field.setCalendarPopup(True)
            field.setKeyboardTracking(False)
            field.setDate(QDate.currentDate())
            field.setFixedWidth(144)
            field.dateChanged.connect(self.date_changed)
        self.kind = QComboBox()
        self.kind.addItems(["全部类型","视频","电台"])
        self.kind.currentIndexChanged.connect(self.draw)
        self.query = button("查询",self.search,name="primary")
        self.query.setDefault(True)
        self.to = label("至")
        line(layout,self.period,self.first,self.to,self.last,self.kind,None,self.query)
        self.period.currentIndexChanged.connect(self.date_changed)
        self.table = QTableWidget(0,8)
        self.table.setHorizontalHeaderLabels(["选取","开播时间","标题","类型","下载进度","时长","播放","下载"])
        self.table.horizontalHeader().setSectionResizeMode(2,QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(60)
        self.table.setShowGrid(False)
        self.title_font = QFont()
        self.title_font.setFamilies(["Microsoft YaHei UI","Segoe UI Emoji","Noto Color Emoji","Apple Color Emoji"])
        self.metrics = QFontMetrics(self.title_font)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        for i,width in ((0,56),(1,162),(3,64),(4,260),(5,94),(6,92),(7,116)):
            self.table.setColumnWidth(i,width)
        layout.addWidget(self.table,1)
        self.info = label("","muted")
        self.info.setMinimumWidth(0)
        layout.addWidget(self.info)
        self.more = button("加载更多",lambda:self.load(self.cursor))
        self.batch = button("下载所选",self.enqueue_selected,name="primary")
        self.jobs = label("","muted")
        self.cancel_all = button("取消全部下载",self.cancel_downloads)
        line(layout,self.more,self.jobs,None,self.cancel_all,self.batch)
        self.invalidate()

    def open_member(self,member,name):
        self.setWindowTitle(name+" · 历史直播")
        if member!=self.member:
            self.member = member
            self.folder_name = clean(name) or member
            self.period.setCurrentIndex(0)
            self.kind.setCurrentIndex(0)
            self.invalidate()
        self.show()
        self.raise_()
        if not self.results and not self.request:
            self.search()
        self.draw()

    def date_changed(self):
        self.invalidate()
        if self.member and self.period.currentIndex():
            self.auto_query.start()

    def invalidate(self):
        self.auto_query.stop()
        mode = self.period.currentIndex()
        self.first.setVisible(mode>0)
        self.last.setVisible(mode==2)
        self.to.setVisible(mode==2)
        if self.request:
            self.request.set()
            self.request = None
        self.query.setText("查询")
        self.results.clear()
        self.selected.clear()
        self.cursor = 0
        self.info.setText("按开播日期查询")
        self.draw()

    def search(self):
        if self.request:
            self.request.set()
            self.request = None
            self.query.setText("查询")
            self.info.setText("已停止查询")
            self.draw()
            return
        self.invalidate()
        self.load(0)

    def load(self,cursor):
        mode = self.period.currentIndex()
        start = self.first.date().toPython() if mode else None
        end = self.last.date().toPython() if mode==2 else start
        if start and end<start:
            self.info.setText("结束日期不能早于开始日期")
            return
        self.request = cancel = threading.Event()
        member = self.member
        self.more.hide()
        self.query.setText("停止查询")
        self.info.setText("正在查询历史直播…")
        def progress(page,day):
            text = f"已查询 {page} 页" + (f"，查至 {day}" if day else "")
            self.w.events.put((self,"page",(cancel,text)))
        def run():
            try:
                result = history(member,cursor,start,end,cancel,progress)
                error = ""
            except Exception as exc:
                result,error = None,str(exc)
            self.w.events.put((self,"history",(cancel,result,error)))
        threading.Thread(target=run,daemon=True).start()

    def receive(self,kind,data):
        if kind=="page":
            if self.request is data[0]:
                self.info.setText(data[1])
        elif kind=="history":
            token,result,error = data
            if token is not self.request:
                return
            self.request = None
            self.query.setText("查询")
            if error:
                self.info.setText("查询失败："+error[:65])
            else:
                rows,self.cursor = result
                self.results.update((x.live,x) for x in rows)
                text = f"已找到 {len(self.results)} 场"
                if not self.results:
                    text = "所选日期内暂无公开回放" if self.period.currentIndex() else "未找到公开回放"
                self.info.setText(text)
            self.draw()
        elif kind=="progress":
            key,text = data
            if key==self.running:
                self.progress[key] = text
                if key in self.cells:
                    self.cells[key].setText(text)
        elif kind=="done":
            key,msg = data
            self.progress.pop(key,None)
            self.queue.pop(key,None)
            self.running = None
            self.messages[key] = msg
            if key in self.results:
                self.info.setText(msg[:72])
            self.w.status(msg)
            self.w.refresh()
            self.start_next()
            self.draw()

    def path(self,x,**kwargs):
        return replay_path(self.w.folder/(self.folder_name+"（口袋48）"),x,**kwargs)

    def toggle(self,key,on):
        if on:
            self.selected.add(key)
        else:
            self.selected.discard(key)
        self.update_selection()

    def update_selection(self):
        self.batch.setEnabled(bool(self.selected))
        self.batch.setText(f"下载所选 ({len(self.selected)})")

    def play(self,x,path):
        if self.player is None:
            self.player = Player(self,*self.helpers)
        title = f"{x.title} · {x.start:%Y-%m-%d %H:%M}"
        self.player.play(title,lambda:QUrl.fromLocalFile(str(path)).toString() if path.is_file() else replay_url(x))

    def draw(self):
        t = self.table
        self.cells.clear()
        scroll = t.verticalScrollBar().value()
        t.setRowCount(0)
        available = set()
        names = {}
        if self.results:
            try:
                names = replay_names(self.w.folder/(self.folder_name+"（口袋48）"))
            except (OSError,sqlite3.Error) as exc:
                self.info.setText("读取回放记录失败："+str(exc))
        for key,x in self.results.items():
            if self.kind.currentIndex() and self.kind.currentText()!=x.kind:
                continue
            row = t.rowCount()
            t.insertRow(row)
            for col,value in enumerate((x.start.strftime("%Y-%m-%d %H:%M"),x.title,x.kind,"",x.duration),1):
                cell = QTableWidgetItem(value)
                if col==2:
                    cell.setFont(self.title_font)
                    if not any(self.metrics.inFontUcs4(ord(ch)) for ch in value.strip()):
                        cell.setText(x.kind+"直播")
                cell.setToolTip(value)
                t.setItem(row,col,cell)
            path = self.path(x,names=names)
            play = self.button("播放",lambda x=x,p=path:self.play(x,p),
                               tip="播放本地文件" if path.is_file() else "在线播放")
            play.setAutoDefault(False)
            t.setCellWidget(row,6,play)
            self.cells[key] = cell = t.item(row,4)
            cell.setTextAlignment(Qt.AlignCenter)
            if path.is_file():
                cell.setText(f"100% · {path.stat().st_size/1048576:.1f} MB")
                action = self.button("打开目录",lambda p=path:self.w.open_folder(p.parent))
            elif key in self.queue:
                cell.setText(self.progress.get(key,"连接中" if key==self.running else "排队中"))
                cell.setToolTip("百分比按回放时长估算。取消后保留已缓存的分片，可重新下载续传。")
                action = self.button("取消下载" if key==self.running else "取消排队",lambda k=key:self.cancel(k))
            else:
                available.add(key)
                check = QCheckBox()
                check.setChecked(key in self.selected)
                check.toggled.connect(lambda on,k=key:self.toggle(k,on))
                t.setCellWidget(row,0,check)
                msg = self.messages.get(key,"")
                summary = msg if msg in (MISSING,PENDING,EXPIRED,NETWORK,UNKNOWN) else "下载失败"
                cell.setText(("已取消" if msg=="已取消下载" else summary) if msg else "未下载")
                cell.setToolTip(msg)
                action = self.button("重试" if msg else "下载",lambda x=x:self.enqueue([x]),tip=msg)
            action.setAutoDefault(False)
            t.setCellWidget(row,7,action)
        t.verticalScrollBar().setValue(scroll)
        self.selected.intersection_update(available)
        self.update_selection()
        self.more.setVisible(not self.period.currentIndex() and bool(self.cursor) and not self.request)
        self.jobs.setText(f"下载任务 {len(self.queue)}" if self.queue else "")
        self.cancel_all.setVisible(bool(self.queue))

    def enqueue_selected(self):
        self.enqueue([x for k,x in self.results.items() if k in self.selected])

    def enqueue(self,items):
        if not self.w.ffmpeg():
            self.info.setText("请先在设置中选择 FFmpeg")
            return
        for x in items:
            if x.live not in self.queue:
                try:
                    self.queue[x.live] = (x,self.path(x,reserve=True),threading.Event())
                except (OSError,sqlite3.Error) as exc:
                    self.info.setText("无法保存回放："+str(exc))
                    break
        self.start_next()
        self.draw()

    def start_next(self):
        if self.running or not self.queue:
            return
        self.running = next(iter(self.queue))
        x,path,cancel = self.queue[self.running]
        exe = self.w.ffmpeg()
        def progress(text):
            self.w.events.put((self,"progress",(x.live,text)))
        def run():
            try:
                download(x,path,exe,cancel,progress)
                msg = "回放已保存："+path.name if path.exists() else "已取消下载"
            except Exception as exc:
                msg = str(exc)
            self.w.events.put((self,"done",(x.live,msg)))
        threading.Thread(target=run,daemon=False).start()

    def cancel(self,key):
        if key==self.running:
            self.queue[key][2].set()
        else:
            self.queue.pop(key,None)
        self.draw()

    def cancel_downloads(self):
        for key in list(self.queue):
            if key==self.running:
                self.queue[key][2].set()
            else:
                self.queue.pop(key,None)
        self.draw()

    def reject(self):
        self.auto_query.stop()
        if self.player:
            self.player.close()
        if self.request:
            self.search()
        super().reject()
