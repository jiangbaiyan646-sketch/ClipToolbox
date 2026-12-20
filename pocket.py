"""Public Pocket48 member broadcasts. No login data is stored."""
import json
from pathlib import Path
from dataclasses import dataclass
from datetime import datetime
from urllib import request
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from core import USER_AGENT, StreamCandidate
from naming import CHINA


@dataclass(frozen=True)
class Show:
    member: str
    name: str
    live: str
    title: str
    start: datetime
    duration: str

    @property
    def key(self):
        return "pocket48:" + self.member


def api(method, **params):
    req = request.Request("https://pocketapi.48.cn/live/api/v1/live/" + method,
                          json.dumps(params).encode(), {
                              "Content-Type": "application/json; charset=UTF-8",
                              "Origin": "https://h5.48.cn", "Referer": "https://h5.48.cn/",
                              "User-Agent": USER_AGENT})
    try:
        with request.urlopen(req, timeout=12) as response:
            data = json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"口袋接口 HTTP {exc.code}") from exc
    except (URLError, TimeoutError) as exc:
        raise RuntimeError(f"口袋接口连接失败：{exc}") from exc
    if data.get("status") != 200 or not isinstance(data.get("content"), dict):
        raise RuntimeError(data.get("message") or "口袋接口没有返回数据")
    return data["content"]


def listing():
    data = api("getLiveList", debug=True, next=0, groupId=0, record=False)
    shows = []
    for item in data["liveList"]:
        user = item.get("userInfo") or {}
        uid, lid = str(user.get("userId")), str(item.get("liveId"))
        if not uid.isdigit() or not lid.isdigit():
            continue
        shows.append(Show(uid, user.get("nickname") or user.get("starName") or uid,
                          lid, item.get("title") or "未命名",
                          datetime.fromtimestamp(int(item.get("ctime") or 0)/1000,CHINA),
                          str(item.get("duration") or "")))
    return shows


def source(live, attempt=0):
    data = api("getLiveOne", liveId=live)
    if data.get("review") in (True, "true", "1"):
        raise RuntimeError("本场已转为回放")
    urls = [data.get("playStreamPath"),
            data.get("streamPath"), data.get("playUrl")]
    urls.extend(s.get("streamPath") for s in data.get("playStreams") or [])
    # Alternate with the regular stream while the platform transitions between modes.
    urls.insert(0 if attempt % 2 else len(urls),data.get("mergeStreamUrl"))
    for url in filter(None, urls):
        if not isinstance(url,str):
            continue
        p = urlsplit(url)
        if p.scheme in ("rtmp", "rtmps"):
            return StreamCandidate(url, "flv", "默认", "RTMP")
        if p.scheme not in ("https", "http"):
            continue
        kind = p.path.lower().split(".")[-1]
        if kind in ("m3u8", "flv"):
            return StreamCandidate(url, kind, "默认", kind.upper())
    raise RuntimeError("未返回可用直播地址")




TEAM_ORDER = {
    "SNH48": ("TEAM SII", "TEAM NII", "TEAM HII", "TEAM X", "预备生"),
    "BEJ48": ("TEAM B", "TEAM E", "预备生"),
    "GNZ48": ("TEAM G", "TEAM NIII", "TEAM Z", "预备生"),
    "CKG48": ("TEAM C", "TEAM K", "预备生"),
    "CGT48": ("TEAM CII", "TEAM GII", "预备生"),
    "荣誉毕业生": ("荣誉毕业生",),
}
GROUP_RANK = {group: i for i, group in enumerate(TEAM_ORDER)}


def member_order(m):
    teams = TEAM_ORDER.get(m.group, ())
    rank = teams.index(m.team) if m.team in teams else len(teams)
    spelling = "".join(m.pinyin.casefold().split())
    # Older records lack pinyin. GB2312 level-one characters follow phonetic order.
    fallback = m.name.split("-")[-1].encode("gb2312", errors="replace")
    return (GROUP_RANK.get(m.group,len(GROUP_RANK)),m.group,rank,m.team,
            not spelling,spelling,fallback,m.member)


@dataclass(frozen=True)
class Member:
    member: str
    name: str
    group: str
    team: str
    room: str
    pinyin: str

    @property
    def key(self):
        return "pocket48:" + self.member

    def matches(self, query, group, team):
        if (group and group != self.group) or (team and team != self.team):
            return False
        text = " ".join((self.name, self.member, self.room, self.group, self.team, self.pinyin))
        return query.replace(" ", "").casefold() in text.replace(" ", "").casefold()


def parse_directory(data):
    members = {}
    for row in data["roomId"]:
        uid = str(row.get("id") or "")
        name = (row.get("ownerName") or "").strip()
        room = str(row.get("liveRoomId") or "")
        if uid.isdecimal() and name:
            group = (row.get("groupName") or "未分类").strip()
            team = (row.get("team") or "未分队").strip()
            if team == "荣誉毕业生":
                group = team
            elif group in TEAM_ORDER and group == team:
                team = "未分队"
            members[uid] = Member(uid, name, group, team, room if room.isdecimal() else "",
                                  row.get("pinyin") or "")
    if not members:
        raise ValueError("成员名单为空")
    return data["buildTime"][:10], sorted(members.values(), key=member_order)


def directory():
    # Curated roster takes precedence over any cached public directory.
    bundled = Path(__file__).resolve().parent/"assets"/"roster.json"
    return parse_directory(json.loads(bundled.read_text("utf8")))
