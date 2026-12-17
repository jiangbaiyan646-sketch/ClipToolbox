import threading
import time
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QHeaderView, QLineEdit,
                               QTableWidget, QTableWidgetItem, QAbstractItemView)
import pocket
from tasks import Job, clean


class PocketView:
    def __init__(self, window, layout, line, label, button):
        self.w, self.button = window, button
        self.mode = 0
        self.shows = []
        self.temporary = {}
        self.pending = False
        self.error = ""
        self.next_poll = 0
        self.date, self.members = pocket.directory()
        self.group = QButtonGroup(window)
        tabs = []
        for i, title in enumerate(("直播大厅", "成员名单")):
            tab = button(title, lambda i=i:self.select(i), name="nav")
            tab.setCheckable(True)
            self.group.addButton(tab, i)
            tabs.append(tab)
        tabs[0].setChecked(True)
        self.refresh = button("刷新", self.reload, "rotate-ccw")
        line(layout, *tabs, None, self.refresh)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索已加载的成员、团体、日期或标题")
        self.search.textChanged.connect(self.draw)
        self.band = QComboBox()
        self.team = QComboBox()
        self.band.setMinimumWidth(135)
        self.team.setMinimumWidth(135)
        self.search.setClearButtonEnabled(True)
        line(layout,self.search,self.band,self.team).setStretch(0,1)
        self.populate_groups()
        self.band.currentIndexChanged.connect(self.populate_teams)
        self.team.currentIndexChanged.connect(self.draw)
        self.table = QTableWidget(0, 4)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(56)
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        self.table.setShowGrid(False)
        self.table.cellDoubleClicked.connect(self.open_history)
        for col, width in enumerate((144,110,122),1):
            self.table.setColumnWidth(col,width)
        layout.addWidget(self.table,1)
        self.info = label("", "muted")
        layout.addWidget(self.info)

    def populate_groups(self):
        self.fill_filter(self.band,"全部团体",(m.group for m in self.members))
        self.populate_teams()

    @staticmethod
    def fill_filter(combo,title,values):
        previous = combo.currentText()
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(title,"")
        for value in dict.fromkeys(values):
            combo.addItem(value,value)
        combo.setCurrentText(previous)
        combo.blockSignals(False)

    def populate_teams(self):
        group = self.band.currentData()
        teams = (m.team for m in self.members if not group or m.group==group)
        self.fill_filter(self.team,"全部队伍",teams)
        if hasattr(self,"table"):
            self.draw()

    def select(self, mode):
        self.mode = mode
        self.search.clear()
        self.search.setPlaceholderText("姓名、拼音、成员或直播间 ID" if mode==1 else "搜索成员或标题")
        self.band.setVisible(mode==1)
        self.team.setVisible(mode==1)
        self.refresh.setVisible(mode!=1)
        self.draw()
        if mode!=1 and time.monotonic()>=self.next_poll:
            self.load()

    def reload(self):
        self.load()

    def load(self):
        if self.pending:
            return
        self.pending = True
        self.next_poll = time.monotonic()+30
        self.summary()
        def fetch():
            try:
                result,error = pocket.listing(),""
            except Exception as exc:
                result,error = None,str(exc)
            self.w.events.put((self,"live",(result,error)))
        threading.Thread(target=fetch,daemon=True).start()

    def receive(self, kind, value):
        result,self.error = value
        self.pending = False
        if self.error:
            self.w.status(self.error)
        else:
            self.shows = result
            for show in self.shows:
                job = self.w.jobs.get(show.key)
                if job and job.state=="等待开播" and job.suppressed!=show.live and time.monotonic()>=job.next_check:
                    job.suppressed = None
                    job.show = show
                    job.probe(show.live)
        if self.mode!=1:
            self.draw()

    def poll(self):
        if time.monotonic()<self.next_poll:
            return
        if (self.w.stack.currentIndex()==7 and self.mode!=1) or any(
                j.platform=="口袋48" and j.state=="等待开播" for j in self.w.jobs.values()):
            self.load()

    def new_job(self, show):
        name = clean(show.name) or show.member
        if any(j.name==name and j.platform=="口袋48" for j in self.w.all_jobs()):
            name += "_" + show.member
        return Job(show.key,dict(name=name,auto=False,retry=True),self.w.events,self.w.ffmpeg)

    def follow(self, show):
        if show.key not in self.w.jobs:
            job = self.temporary.pop(show.key,None) or self.new_job(show)
            opts = job.opts
            member = next((m for m in self.members if m.member==show.member),None)
            if member and member.room:
                opts["liveRoomId"] = member.room
            self.w.rooms[show.key] = opts
            self.w.jobs[show.key] = job
            self.w.save()
            self.w.rows()
            self.draw()
        return self.w.jobs[show.key]

    def unfollow(self, job):
        if self.w.jobs.get(job.url) is not job:
            return
        job.opts["auto"] = False
        job.suppressed = None
        if job.state in ("等待开播","重连中","检测中"):
            job.stop()
        if job.busy:
            self.temporary[job.url] = job
        del self.w.jobs[job.url]
        del self.w.rooms[job.url]
        self.w.save()
        self.w.rows()
        self.draw()
        self.w.status("已取消关注："+job.name+("，本场录制继续" if job.rec.is_recording else ""))

    def record(self,show):
        job = self.w.jobs.get(show.key) or self.temporary.get(show.key)
        if not job or not job.busy or job.state=="等待开播":
            if not self.w.ffmpeg():
                return self.w.status("请先设置 FFmpeg")
            if not job:
                job = self.new_job(show)
                self.temporary[show.key] = job
            job.show = show
            job.retries = 0
            job.suppressed = None
            job.blocked = False
            job.probe(show.live)
        self.w.detail(job)

    def follow_button(self, item, job):
        if job:
            return self.button("取消关注",lambda:self.unfollow(job))
        return self.button("关注",lambda:self.follow(item))

    def summary(self):
        directory = self.mode==1
        self.refresh.setEnabled(not self.pending)
        n = self.table.rowCount()
        if directory:
            msg = f"显示 {n} / {len(self.members)} 位成员    ·    名单日期 {self.date}"
        else:
            msg = f"{n} 条" if n else ("没有匹配结果" if self.search.text() else "暂无公开直播")
        if not directory and self.pending:
            msg += "    ·    更新中…"
        elif not directory and self.error:
            msg += "    ·    更新失败，保留原数据"
        self.info.setText(msg)
        self.info.setToolTip("" if directory else self.error)

    def open_history(self,row,col=0):
        if self.mode==1 and col<4:
            self.member_history(self.visible_members[row])

    def member_history(self,member):
        job = self.w.jobs.get(member.key)
        self.w.history.open_member(member.member,job.name if job else member.name)

    def draw_members(self):
        t = self.table
        t.setColumnCount(6)
        t.setHorizontalHeaderLabels(["姓名 / 成员 ID","团体","队伍","直播间 ID","关注","回放"])
        for col,width in enumerate((90,94,116,104,104),1):
            t.setColumnWidth(col,width)
        members = [m for m in self.members if m.matches(self.search.text(),self.band.currentData(),self.team.currentData())]
        self.visible_members = members
        t.setRowCount(len(members))
        for row,member in enumerate(members):
            for col,text in enumerate((member.name+"\n"+member.member,member.group,member.team,member.room or "未提供")):
                cell = QTableWidgetItem(text)
                cell.setToolTip(text)
                t.setItem(row,col,cell)
            job = self.w.jobs.get(member.key)
            t.setCellWidget(row,4,self.follow_button(member,job))
            t.setCellWidget(row,5,self.button("历史直播",lambda m=member:self.member_history(m)))

    def draw(self):
        if self.w.stack.currentIndex()!=7:
            return
        table = self.table
        scroll = table.verticalScrollBar().value()
        table.setRowCount(0)
        if self.mode==1:
            self.draw_members()
            table.verticalScrollBar().setValue(scroll)
            self.summary()
            return
        table.setColumnCount(4)
        for col,width in enumerate((144,114,122),1):
            table.setColumnWidth(col,width)
        table.setHorizontalHeaderLabels(["成员 / 标题","开始时间","关注","直播"])
        visible = {s.key for s in self.shows}
        extra = [j.show for key,j in self.temporary.items() if key not in visible and j.busy]
        for item in extra + self.shows:
            job = self.w.jobs.get(item.key)
            title = item.name+"\n"+item.title
            detail = item.start.strftime("%m-%d %H:%M")
            if self.search.text().strip().casefold() not in (title+" "+detail).casefold():
                continue
            row = table.rowCount()
            table.insertRow(row)
            for col,text in enumerate((title,detail)):
                cell = QTableWidgetItem(text)
                cell.setToolTip(text)
                table.setItem(row,col,cell)
            active = job or self.temporary.get(item.key)
            action = self.button("录制详情" if active and active.busy and active.state!="等待开播" else "开始录制",
                                 lambda s=item:self.record(s),name="primary")
            table.setCellWidget(row,2,self.follow_button(item,job))
            table.setCellWidget(row,3,action)
        table.verticalScrollBar().setValue(scroll)
        self.summary()
