"""Persistent broadcast numbers within one recording directory."""
from contextlib import contextmanager, closing
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
import re
import sqlite3
import uuid
import storage


CHINA = timezone(timedelta(hours=8))
STAMP = "%Y-%m-%d %H-%M-%S"


def start_time(info):
    for name in ("start_time","startTime","live_start_time","liveStartTime","live_starttime","create_time","createTime"):
        raw = str(info.get(name) or "").strip()
        try:
            if re.fullmatch(r"\d{10}|\d{13}",raw):
                value = datetime.fromtimestamp(int(raw)/(1000 if len(raw)==13 else 1),CHINA)
            else:
                value = datetime.fromisoformat(raw)
                value = value.replace(tzinfo=CHINA) if not value.tzinfo else value.astimezone(CHINA)
            if 2010 <= value.year and value <= datetime.now(CHINA)+timedelta(minutes=5):
                return value
        except (ValueError,OverflowError,OSError):
            continue


@contextmanager
def index(root):
    root.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(storage.database(root))) as db, db:
        db.execute("BEGIN IMMEDIATE")
        yield db


@dataclass(frozen=True)
class Broadcast:
    root: Path
    key: str
    stamp: str
    number: int

    @property
    def day(self):
        return self.stamp[:10]

    @property
    def prefix(self):
        return f"{self.day}_{self.number:02d}_"

    def next_clip(self):
        folder = self.root/self.day/"实时切片"
        with index(self.root) as db:
            last, = db.execute("SELECT last_clip FROM shows WHERE id=?", (self.key,)).fetchone()
            for path in folder.glob(self.prefix+"*.mp4"):
                match = re.match(r"(\d+)",path.name[len(self.prefix):])
                if match:
                    last = max(last,int(match[1]))
            db.execute("UPDATE shows SET last_clip=? WHERE id=?",(last+1,self.key))
            return last+1, folder/f"{self.prefix}{last+1:03d}.mp4"


def recording_path(root,stream,platform,previous=None):
    stamp = (stream.started or datetime.now(CHINA)).strftime(STAMP)
    identity = stream.broadcast_id or (stamp if stream.started else "")
    key = platform+":"+(identity or uuid.uuid4().hex)
    if previous and previous.root==root and (not identity or previous.key==key):
        key,stamp = previous.key,previous.stamp
    with index(root) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS shows(
            id TEXT PRIMARY KEY, stamp TEXT, number INTEGER, last_clip INTEGER DEFAULT 0)""")
        row = db.execute("SELECT stamp,number FROM shows WHERE id=?",(key,)).fetchone()
        if row:
            stamp,number = row
        else:
            day = stamp[:10]
            last, = db.execute("SELECT COALESCE(MAX(number),0) FROM shows WHERE stamp LIKE ?",(day+" %",)).fetchone()
            for path in (root/day/"实时切片").glob(day+"_*.mp4"):
                match = re.match(day+r"_(\d+)_\d+",path.name)
                if match:
                    last = max(last,int(match[1]))
            number = last+1
            db.execute("INSERT INTO shows(id,stamp,number) VALUES(?,?,?)",(key,stamp,number))
        show = Broadcast(root,key,stamp,number)
        folder = root/show.day/"完整录播"
        folder.mkdir(parents=True,exist_ok=True)
        ext = ".flv" if stream.media_type=="flv" else ".mp4"
        part = 1
        while True:
            stem = stamp if part==1 else f"{stamp}_{part:02d}"
            if not any((folder/(stem+suffix)).exists() for suffix in (".flv",".mp4")):
                return show,folder/(stem+ext)
            part += 1


def replay_names(root):
    path = storage.database(root)
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.absolute().as_uri()+"?mode=ro",uri=True)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='replays'").fetchone():
            return dict(db.execute("SELECT id,name FROM replays"))
    return {}


def replay_path(root,x,reserve=False,names=None):
    folder = root/x.start.strftime("%Y-%m-%d")/"直播回放"
    legacy = folder/(x.live+".mp4")
    if legacy.is_file():
        return legacy
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]',"",x.title or "").strip(" .")
    budget = min(80, 230-len(str(folder.absolute()).encode("utf-16-le"))//2)
    title = title[:max(0,budget)].rstrip(" .")
    if not title or title=="未命名":
        title = "直播回放"
    stem = x.start.strftime(STAMP)+"_"+title
    if not reserve:
        if names is None:
            names = replay_names(root)
        if x.live in names:
            return folder/names[x.live]
        name = stem+".mp4"
        part = 1
        while (folder/name).exists():
            part += 1
            name = f"{stem}_{part:02d}.mp4"
        return folder/name
    with index(root) as db:
        db.execute("CREATE TABLE IF NOT EXISTS replays(id TEXT PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE)")
        row = db.execute("SELECT name FROM replays WHERE id=?",(x.live,)).fetchone()
        if row:
            return folder/row[0]
        part = 1
        while True:
            name = stem+("" if part==1 else f"_{part:02d}")+".mp4"
            if not db.execute("SELECT 1 FROM replays WHERE name=?",(name,)).fetchone() and not (folder/name).exists():
                if reserve:
                    db.execute("INSERT INTO replays VALUES(?,?)",(x.live,name))
                return folder/name
            part += 1
