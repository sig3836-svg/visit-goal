#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SV팀일정 공개 캘린더(.ics) → team-events.json

GitHub Actions 가 30분마다 이 스크립트를 돌려, 공개 구글 캘린더의
basic.ics 를 읽어 team-events.json 으로 저장한다. (비밀값 0 · 로그인 0)

- 공개 캘린더가 '모든 일정 세부정보 보기'로 공유되면 SUMMARY/DESCRIPTION 에
  실제 일정 제목·인원이 들어온다.
- '바쁨만 보기(무료/바쁨)'로 공유되면 SUMMARY 가 Busy 로만 들어와서
  날짜만 표시된다. (그때는 busy_only = true)
- 내용이 이전 team-events.json 과 똑같으면 파일을 건드리지 않는다(불필요한 커밋 방지).
"""
import datetime as dt
import json
import os
import re
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, 'team-events.json')

CAL_ID = 'e47f9ab99ce9e98a92bdf38916e1de78febd9594131be521334024676fb629b1@group.calendar.google.com'
ICS_URL = os.environ.get(
    'TEAM_ICS_URL',
    'https://calendar.google.com/calendar/ical/' + CAL_ID.replace('@', '%40') + '/public/basic.ics',
)
KST = dt.timezone(dt.timedelta(hours=9))
BUSY_WORDS = {'busy', '바쁨', '바쁜 시간', '바쁨(무료/바쁨)'}


def fetch_ics(url):
    req = urllib.request.Request(url, headers={
        'User-Agent': 'sv-visit-goal-calendar-sync/1.0 (+https://sig3836-svg.github.io/visit-goal/)',
        'Accept': 'text/calendar, */*',
    })
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
    # Google 은 보통 UTF-8
    return raw.decode('utf-8', 'replace')


def unfold(text):
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    return re.sub(r'\n[ \t]', '', text)


def unescape(v):
    v = v.replace('\\n', '\n').replace('\\N', '\n')
    v = v.replace('\\,', ',').replace('\\;', ';').replace('\\\\', '\\')
    return v.strip()


def prop(block, name):
    """블록에서 이름이 name 인 첫 값(: 뒤 전체)을 꺼낸다. (파라미터 무시)"""
    m = re.search(r'^' + re.escape(name) + r'(?:;[^:\n]*)?:(.*)$', block, re.M)
    return m.group(1).strip() if m else ''


def parse_dt(val, params):
    """(날짜 'YYYY-MM-DD', 시각 'HH:MM' 또는 '') — dtstart/dtend 값"""
    val = val.strip()
    if 'VALUE=DATE' in params or re.fullmatch(r'\d{8}', val):
        return val[:4] + '-' + val[4:6] + '-' + val[6:8], ''
    m = re.match(r'^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})?(Z)?$', val)
    if not m:
        d = val[:10]
        return (d if re.fullmatch(r'\d{4}-\d{2}-\d{2}', d) else ''), ''
    y, mo, d, h, mi, s, z = m.groups()
    when = dt.datetime(int(y), int(mo), int(d), int(h), int(mi), int(s or 0),
                       tzinfo=dt.timezone.utc if z else KST)
    if z:
        when = when.astimezone(KST)
    return when.strftime('%Y-%m-%d'), when.strftime('%H:%M')


def add_day(ymd, n=1):
    d = dt.date(int(ymd[:4]), int(ymd[5:7]), int(ymd[8:10]))
    return (d + dt.timedelta(days=n)).isoformat()


def parse_ics(text):
    text = unfold(text)
    events = []
    for block in re.findall(r'BEGIN:VEVENT\n(.*?)END:VEVENT', text, re.S):
        s_line = re.search(r'^DTSTART(;[^:\n]*)?:(.*)$', block, re.M)
        if not s_line:
            continue
        sd, stime = parse_dt(s_line.group(2), s_line.group(1) or '')
        if not sd:
            continue
        e_line = re.search(r'^DTEND(;[^:\n]*)?:(.*)$', block, re.M)
        ed = ''
        if e_line:
            ed, _ = parse_dt(e_line.group(2), e_line.group(1) or '')
        if not ed or ed <= sd:
            ed = add_day(sd, 1)
        summary = unescape(prop(block, 'SUMMARY')) or '(제목 없음)'
        desc = unescape(prop(block, 'DESCRIPTION'))
        ev = {
            'id': prop(block, 'UID') or (sd + '-' + summary),
            'summary': summary[:120],
            'start': sd,
            'end': ed,
            'time': stime,
            'description': desc[:400],
        }
        events.append(ev)
    events.sort(key=lambda e: (e['start'], e['time'], e['summary'], e['id']))
    return events


def is_busy_only(events):
    if not events:
        return False
    return all(e['summary'].strip().lower() in BUSY_WORDS for e in events)


def main():
    text = fetch_ics(ICS_URL)
    events = parse_ics(text)
    busy_only = is_busy_only(events)
    calname = ''
    m = re.search(r'^X-WR-CALNAME:(.*)$', unfold(text), re.M)
    if m:
        calname = unescape(m.group(1))

    prev = None
    try:
        with open(OUT, encoding='utf-8') as f:
            prev = json.load(f)
    except Exception:
        prev = None

    if isinstance(prev, dict) and prev.get('events') == events and prev.get('busy_only') == busy_only:
        print('변경 없음 — team-events.json 그대로 (%d건 · busy_only=%s)' % (len(events), busy_only))
        return 0

    now = dt.datetime.now(KST).strftime('%Y-%m-%d %H:%M KST')
    payload = {
        'ok': True,
        'calendar': calname or 'SV팀일정',
        'source': 'google-calendar-public-basic-ics',
        'updated': now,
        'busy_only': busy_only,
        'count': len(events),
        'events': events,
    }
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
        f.write('\n')
    print('team-events.json 갱신 — %d건 · busy_only=%s · updated=%s' % (len(events), busy_only, now))
    return 0


if __name__ == '__main__':
    sys.exit(main())
