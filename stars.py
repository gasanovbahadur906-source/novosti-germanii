"""⭐ Радар звёзд и блогеров (Германия и Франция).

Отдельный бот: не трогает bot.py. Берёт Google News (имена, сайты сплетен, темы)
и YouTube-каналы блогеров, оставляет только «горячее» и шлёт в Telegram с переводом.
Два отдельных бота: TG_TOKEN_STARS_DE (Германия) и TG_TOKEN_STARS_FR (Франция).
Чат берётся из TG_CHAT, либо из TG_CHAT_STARS_DE / TG_CHAT_STARS_FR, если заданы.
Проверка без отправки: python stars.py --dry
"""
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import feedparser
import requests
import yaml

from bot import UA, entry_time, load_json, save_json, telegram_channel, translate_ru

HERE = os.path.dirname(os.path.abspath(__file__))
H = 3600
MAX_AGE_H = 5          # старее не шлём: нужны первыми
MULTI_WINDOW = 4 * H   # столько часов копим, сколько изданий пишут об одном человеке
RISE_VPH = 15000       # просмотров в час = видео разгоняется


def norm(s):
    s = unicodedata.normalize("NFKC", s or "").replace("’", "'").lower()
    return re.sub(r"\s+", " ", s)


def name_re(name):
    # имя целиком; в немецком допускаем родительный падеж: «Trymacs», «Knossis»
    return re.compile(r"(?<!\w)" + re.escape(norm(name)) + r"(?:s|')?(?!\w)")


def build(cfg):
    cfg["_names"] = [(n, name_re(n)) for n in cfg["names"]]
    cfg["_hot"] = []
    for reason, words in cfg["hot"].items():
        ws = [norm(w.strip()) for w in words.split(",") if w.strip()]
        # слово ищем с начала: «trennung» не поймает «einstellung», но поймает «trennungen»;
        # во французском — только целое слово (плюс мн. число)
        tail = r"\w*" if cfg["hl"] == "de" else r"s?(?!\w)"
        cfg["_hot"].append((reason, re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, ws)) + ")" + tail)))
    cfg["_stop"] = [norm(x) for x in cfg.get("stop", [])]
    return cfg


def analyse(cfg, title):
    t = norm(title)
    if any(x in t for x in cfg["_stop"]):
        return None
    people = [n for n, r in cfg["_names"] if r.search(t)]
    reasons = [r for r, rx in cfg["_hot"] if rx.search(t)]
    return people, reasons


def keep(kind, mode, people, reasons, vph=0):
    if kind == "yt":
        return mode == "all" or bool(reasons) or vph >= RISE_VPH
    if kind == "name":
        return bool(people and reasons)
    return bool(reasons)       # сайты сплетен и темы: достаточно горячего слова


def gnews(cfg, q):
    return "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": q, "hl": cfg["hl"], "gl": cfg["gl"], "ceid": f"{cfg['gl']}:{cfg['hl']}"})


def feeds_for(cfg, turn):
    out = []
    names = cfg["names"]
    groups = [names[i:i + 8] for i in range(0, len(names), 8)]
    for n, g in enumerate(groups):
        if n % 2 == turn % 2:   # имена по очереди, чтобы Google не блокировал
            out.append(("name", "", "", gnews(cfg, "(" + " OR ".join(f'"{x}"' for x in g) + ") when:4h")))
    for s in cfg["sites"]:
        out.append(("site", s, "", gnews(cfg, f"site:{s} when:4h")))
    if turn % 2:
        for t in cfg["topics"]:
            out.append(("topic", t, "", gnews(cfg, f"{t} when:4h")))
    for n, y in enumerate(cfg["youtube"]):
        if n % 3 == turn % 3:   # треть каналов за круг: иначе YouTube отвечает 503
            out.append(("yt", y["name"], y["mode"],
                        "https://www.youtube.com/feeds/videos.xml?channel_id=" + y["id"]))
    return out


AGO = re.compile(r"(\d+)\s*(second|sec|minute|min|month|mo|hour|hr|day|week|wk|year|yr|s|m|h|d|w|y)s?\s+ago", re.I)
UNIT = {"second": 1, "sec": 1, "s": 1, "minute": 60, "min": 60, "m": 60, "hour": H, "hr": H, "h": H,
        "day": 24 * H, "d": 24 * H}


def yt_page(url, now):
    """Запасной путь: лента YouTube отвечает 503, читаем обычную страницу канала."""
    cid = url.split("channel_id=")[1]
    r = requests.get(f"https://www.youtube.com/channel/{cid}/videos?hl=en&gl=US", timeout=25,
                     headers={**UA, "Accept-Language": "en-US,en"}, cookies={"CONSENT": "YES+1", "SOCS": "CAI"})
    k = r.text.find("var ytInitialData = ")
    if r.status_code != 200 or k < 0:
        return None
    data = json.JSONDecoder().raw_decode(r.text, k + 20)[0]
    cards, out, stack = [], [], [data]
    while stack:
        o = stack.pop()
        if isinstance(o, dict):
            if "lockupViewModel" in o:
                cards.append(o["lockupViewModel"])
            else:
                stack.extend(o.values())
        elif isinstance(o, list):
            stack.extend(o)
    for c in cards:
        try:
            m = c["metadata"]["lockupMetadataViewModel"]
            parts = [p["text"]["content"] for row in m["metadata"]["contentMetadataViewModel"]["metadataRows"]
                     for p in row.get("metadataParts", []) if p.get("text")]
            title, vid = m["title"]["content"], c["contentId"]
        except (KeyError, TypeError):
            continue
        age = next((a for a in map(AGO.search, parts) if a), None)
        if not age or age.group(2).lower() not in UNIT:
            continue
        v = next((x for x in (re.match(r"([\d.,]+)\s*([KMB]?)(?:\s+views?)?$", p.strip(), re.I) for p in parts) if x), None)
        views = int(float(v.group(1).replace(",", "")) * {"": 1, "K": 1e3, "M": 1e6, "B": 1e9}[v.group(2).upper()]) if v else 0
        out.append({"id": "yt:video:" + vid, "title": title, "link": "https://www.youtube.com/watch?v=" + vid,
                    "published_parsed": time.gmtime(now - int(age.group(1)) * UNIT[age.group(2).lower()]),
                    "media_statistics": {"views": views}})
    return out if cards else None


def fetch(f):
    try:
        if f[0] == "yt":
            r = requests.get(f[3], headers=UA, timeout=20)
            if r.status_code == 200:
                return f, feedparser.parse(r.content).entries[:40], 200
            page = yt_page(f[3], time.time())
            return f, page, "страница" if page is not None else r.status_code
        r = requests.get(f[3], headers=UA, timeout=20)
        if r.status_code != 200:
            return f, None, r.status_code
        return f, feedparser.parse(r.content).entries[:40], 200
    except Exception as ex:
        return f, None, type(ex).__name__


def telegram_items(cfg, now):
    """Телеграм-каналы (там дублируют посты из X): только имя из базы + горячее слово."""
    out = []
    for t in cfg.get("telegram", []):
        for p in telegram_channel(t["handle"]):
            if not p["ts"] or now - p["ts"] > MAX_AGE_H * H:
                continue
            a = analyse(cfg, p["title"])
            if not a or not keep("name", "", *a):
                continue
            out.append(dict(uid=p["id"], key=re.sub(r"\W+", "", norm(p["title"]))[:80], title=p["title"],
                            link=p["link"], src=t["name"] + " (Telegram)", ts=p["ts"], kind="tg",
                            people=a[0], reasons=a[1], vph=0, views=0))
    return out


def split_source(e, title):
    src = (e.get("source") or {}).get("title", "")
    if src and title.endswith(" - " + src):
        title = title[: -len(src) - 3]
    return title.strip(), src


def parse(cfg, f, entries, now):
    kind, name, mode, _ = f
    out = []
    for e in entries:
        title = html.unescape(e.get("title", "")).strip()
        ts = entry_time(e)
        if not title or not ts or now - ts > MAX_AGE_H * H or ts > now + H:
            continue
        src, vph, views = name, 0, 0
        if kind == "yt":
            try:
                views = int((e.get("media_statistics") or {}).get("views", 0))
            except (TypeError, ValueError):
                views = 0
            vph = views / max((now - ts) / H, 0.5)
        else:
            title, s = split_source(e, title)
            src = s or name
        a = analyse(cfg, title)
        if a is None:
            continue
        people, reasons = a
        if kind == "yt" and not people:
            people = [name]
        if not keep(kind, mode, people, reasons, vph):
            continue
        out.append(dict(uid=e.get("id") or e.get("link"), key=re.sub(r"\W+", "", norm(title))[:80],
                        title=title, link=e.get("link", ""), src=src, ts=ts, kind=kind,
                        people=people, reasons=reasons, vph=vph, views=views))
    return out


def message(cfg, i, ru, papers):
    e = html.escape
    age = max(0, int((time.time() - i["ts"]) / 60))
    old = f"{age} мин назад" if age < 60 else f"{age // 60} ч {age % 60} мин назад"
    head = f"⭐ <b>ЗВЁЗДЫ · {cfg['country']}</b> {cfg['flag']}"
    marks = []
    if papers >= 3:
        marks.append(f"🔥 пишут {papers} изданий")
    if i["vph"] >= RISE_VPH:
        marks.append(f"🚀 разгоняется: {i['views'] // 1000} тыс. просмотров")
    if i["kind"] == "yt":
        marks.append("🎥 видео YouTube")
    who = ", ".join(i["people"][:3])
    why = ", ".join(i["reasons"][:2])
    return "\n".join(x for x in [
        head, " · ".join(marks), f"👤 <b>{e(who)}</b>" if who else "", f"⚡ {e(why)}" if why else "",
        f"🇷🇺 <b>{e(ru)}</b>" if ru else "", f"{cfg['flag']} {e(i['title'])}",
        f"📰 {e(i['src'])} · {old}", i["link"]] if x)


def send(token, chat, text, silent):
    r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      data={"chat_id": chat, "text": text, "parse_mode": "HTML",
                            "disable_notification": "true" if silent else "false"}, timeout=20)
    if not r.ok:
        print("telegram error", r.status_code)   # токен в журнал не пишем
    return r.ok


def run(code, dry):
    # у каждой страны свой бот; в бот ADLER (TG_TOKEN) звёзды не попадают никогда
    token = os.environ.get(f"TG_TOKEN_STARS_{code.upper()}")
    chat = os.environ.get(f"TG_CHAT_STARS_{code.upper()}") or os.environ.get("TG_CHAT")
    if not dry and not (token and chat):
        print(f"[{code}] бот не подключён: нет секрета TG_TOKEN_STARS_{code.upper()}")
        return
    cfg = build(yaml.safe_load(open(os.path.join(HERE, f"config_stars_{code}.yaml"), encoding="utf-8")))
    path = os.path.join(HERE, f"seen_stars_{code}.json")
    st = load_json(path, {})
    first = not st.get("uids")
    st = {"uids": st.get("uids", []), "keys": st.get("keys", []), "turn": st.get("turn", 0),
          "log": st.get("log", []), "day": st.get("day", ""), "sent": st.get("sent", 0)}
    now = time.time()
    fs = feeds_for(cfg, st["turn"])
    items, bad, pages = [], [], 0
    with ThreadPoolExecutor(6) as ex:
        for f, entries, code_ in ex.map(fetch, fs):
            if entries is None:
                bad.append(f"{f[1] or 'имена'}:{code_}")
            else:
                pages += code_ == "страница"
                items += parse(cfg, f, entries, now)
    items += telegram_items(cfg, now)
    uids, keys, new = set(st["uids"]), set(st["keys"]), []
    for i in items:
        if i["uid"] in uids or i["key"] in keys:
            continue
        uids.add(i["uid"])
        keys.add(i["key"])
        new.append(i)
    # сколько разных изданий пишут об одном человеке
    st["log"] = [x for x in st["log"] if now - x[2] < MULTI_WINDOW]
    st["log"] += [[p, i["src"], now] for i in new if i["kind"] != "yt" for p in i["people"]]

    def papers(i):
        return max([len({s for p, s, _ in st["log"] if p == q}) for q in i["people"]] or [0])

    def score(i):
        return (3 * bool(i["people"]) + 2 * len(i["reasons"][:2]) + min(papers(i), 5)
                + (3 if i["vph"] >= RISE_VPH else 0))

    new.sort(key=score, reverse=True)
    today = time.strftime("%Y-%m-%d", time.gmtime(now))
    if st["day"] != today:
        st["day"], st["sent"] = today, 0
    # первые три круга (все ленты) только запоминает, чтобы не завалить старым
    left = max(0, cfg["max_per_day"] - st["sent"])
    out = new if dry else [] if first or st["turn"] < 3 else new[: min(cfg["max_per_run"], left)]
    hour = time.gmtime(now + H).tm_hour
    for i in out:
        text = message(cfg, i, translate_ru(i["title"]), papers(i))
        if dry:
            print("---\n" + text)
        elif send(token, chat, text, silent=hour < 7):
            st["sent"] += 1
            time.sleep(1.2)
        else:                                  # не ушло: попробуем в следующий раз
            uids.discard(i["uid"])
            keys.discard(i["key"])
    if first and not dry:
        send(token, chat, f"✅ Радар звёзд запущен: {cfg['country']} {cfg['flag']}. "
                          f"Слежу: {len(cfg['names'])} имён и {len(cfg['youtube'])} каналов YouTube.", False)
    print(f"[{code}] лент {len(fs)}, ошибок {len(bad)}, YouTube со страниц {pages}, горячих {len(items)}, новых {len(new)}", bad[:8])
    if not dry:
        fresh = [i for i in new if i["uid"] in uids]
        st["uids"] = (st["uids"] + [i["uid"] for i in fresh])[-3000:] or ["start"]
        st["keys"] = (st["keys"] + [i["key"] for i in fresh])[-3000:]
        st["turn"] += 1
        save_json(path, st)


if __name__ == "__main__":
    for c in ("de", "fr"):
        try:
            run(c, "--dry" in sys.argv)
        except Exception as ex:
            print("ошибка", c, type(ex).__name__, ex)
