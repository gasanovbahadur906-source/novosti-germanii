"""AfD-Radar: собирает свежие новости и видео (RSS, Google News, YouTube)
и присылает в Telegram. Запускается по расписанию (GitHub Actions) или вручную.

Нужны переменные окружения:
  TG_TOKEN  — токен бота от @BotFather
  TG_CHAT   — id чата/канала, куда слать (например -1001234567890 или @mein_kanal)
"""
import calendar
import html
import json
import os
import re
import sys
import time
import urllib.parse

import feedparser
import requests
import yaml

from yt_page import yt_page

HERE = os.path.dirname(os.path.abspath(__file__))
SEEN_FILE = os.path.join(HERE, "seen.json")
CHANNELS_FILE = os.path.join(HERE, "yt_channels.json")
UA = {"User-Agent": "Mozilla/5.0 (AfD-Radar RSS bot)"}
MAX_AGE_H = 12  # старее — не присылаем


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=0)


def kw_match(text, keywords):
    t = text.lower()
    return [k for k in keywords if k.lower() in t]


def entry_time(e):
    for k in ("published_parsed", "updated_parsed"):
        v = e.get(k)
        if v:
            return calendar.timegm(v)
    return None


def resolve_youtube(handle, cache):
    if handle in cache:
        return cache[handle]
    try:
        r = requests.get(f"https://www.youtube.com/{handle}", headers=UA, timeout=20,
                         cookies={"CONSENT": "YES+1"})
        m = re.search(r'"channelId":"(UC[\w-]{22})"', r.text) or \
            re.search(r'<meta itemprop="identifier" content="(UC[\w-]{22})"', r.text)
        if m:
            cache[handle] = m.group(1)
            return m.group(1)
    except Exception as ex:
        print("youtube resolve fail", handle, ex)
    return None


def collect(cfg):
    kws = cfg.get("keywords", [])
    items = []
    feeds = []
    for s in cfg.get("rss", []):
        feeds.append((s["name"], s["url"], s.get("filter", True), "📰"))
    for q in cfg.get("google_news", []):
        url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
            {"q": q, "hl": "de", "gl": "DE", "ceid": "DE:de"})
        feeds.append(("Google News: " + q.split(" when:")[0], url, True, "🔎"))
    cache = load_json(CHANNELS_FILE, {})
    for y in cfg.get("youtube", []):
        cid = y.get("channel_id") or resolve_youtube(y["handle"], cache)
        if not cid:
            print("!! не нашёл YouTube-канал", y.get("handle"))
            continue
        feeds.append((y["name"], f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}",
                      y.get("filter", True), "▶️"))
    save_json(CHANNELS_FILE, cache)

    now = time.time()
    yt_n = yt_ok = 0
    for name, url, filt, icon in feeds:
        try:
            r = requests.get(url, headers=UA, timeout=25)
            if icon == "▶️" and r.status_code != 200:
                # лента YouTube не отвечает: читаем страницу канала, половину каналов за круг
                yt_n += 1
                if (yt_n + int(now // 240)) % 2:
                    continue
                entries = yt_page(url, now)
                yt_ok += entries is not None
                entries = entries or []
            else:
                entries = feedparser.parse(r.content).entries
        except Exception as ex:
            print("feed fail", name, ex)
            continue
        for e in entries[:40]:
            title = html.unescape(e.get("title", "")).strip()
            link = e.get("link", "")
            summary = re.sub("<[^>]+>", " ", html.unescape(e.get("summary", "")))
            ts = entry_time(e)
            if ts and now - ts > MAX_AGE_H * 3600:
                continue
            hits = kw_match(title + " " + summary, kws)
            if filt and not hits:
                continue
            uid = e.get("id") or link or title
            # одинаковые заголовки из разных лент считаем одной новостью
            key = re.sub(r"\W+", "", title.lower())[:80]
            items.append(dict(uid=uid, key=key, title=title, link=link, src=name,
                              icon=icon, ts=ts or now, hits=hits))
    if yt_n:
        print(f"лента YouTube не отвечает у {yt_n} каналов, прочитано страниц: {yt_ok}")
    for t in cfg.get("telegram", []):
        for p in telegram_channel(t["handle"]):
            if p["ts"] and now - p["ts"] > MAX_AGE_H * 3600:
                continue
            hits = kw_match(p["title"], kws)
            if t.get("filter", True) and not hits:
                continue
            key = re.sub(r"\W+", "", p["title"].lower())[:80]
            items.append(dict(uid=p["id"], key=key, title=p["title"], link=p["link"],
                              src=t["name"], icon="✈️", ts=p["ts"] or now, hits=hits,
                              video=p.get("video", False)))
    items.sort(key=lambda x: x["ts"])
    return items


VIDEO_WORDS = re.compile(r"(\bvideo\b|\bim video\b|\bvideo:|\bclip\b|/video/|/videos/|/mediathek/)", re.I)
VIDEO_PAGE = re.compile(
    r'(property="og:video|"@type"\s*:\s*"VideoObject"|<video[\s>]|youtube(?:-nocookie)?\.com/embed/'
    r'|player\.vimeo\.com|jwplayer|brightcove|glomex|dailymotion\.com/embed|"contentUrl"\s*:\s*"[^"]+\.(?:mp4|m3u8))',
    re.I)


def real_url(link):
    """Google News даёт ссылку-переадресацию — пробуем достать настоящую."""
    if "news.google.com" not in link:
        return link
    try:
        r = requests.get(link, headers=UA, timeout=15, cookies={"CONSENT": "YES+1"})
        if "news.google.com" not in r.url:
            return r.url
        m = re.search(r'data-n-au="([^"]+)"', r.text)
        if m:
            return html.unescape(m.group(1))
    except Exception:
        pass
    return None


def has_video(item):
    """True — в новости есть видео. Проверяем значок источника, слова в заголовке и саму страницу."""
    if item.get("icon") == "▶️" or item.get("video"):
        return True
    if VIDEO_WORDS.search(item["title"]) or VIDEO_WORDS.search(item["link"]):
        return True
    if item.get("icon") == "✈️":
        return False
    url = real_url(item["link"])
    if not url:
        return False
    try:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                         timeout=15)
        return bool(VIDEO_PAGE.search(r.text[:600000]))
    except Exception:
        return False


def translate_ru(text):
    """Бесплатный перевод на русский (Google Translate). Если не вышло — вернёт None."""
    try:
        r = requests.get("https://translate.googleapis.com/translate_a/single",
                         params={"client": "gtx", "sl": "auto", "tl": "ru", "dt": "t", "q": text},
                         headers=UA, timeout=15)
        return "".join(part[0] for part in r.json()[0] if part[0]).strip()
    except Exception:
        return None


def telegram_channel(handle):
    """Публичный Telegram-канал через t.me/s/<канал> (без входа)."""
    out = []
    try:
        r = requests.get(f"https://t.me/s/{handle}", headers=UA, timeout=20)
        blocks = r.text.split('data-post="')[1:]
        for blk in blocks:
            post = blk.split('"', 1)[0]
            mt = re.search(r'tgme_widget_message_text[^>]*>(.*?)</div>', blk, re.S)
            md = re.search(r'<time[^>]*datetime="([^"]+)"', blk)
            txt = html.unescape(re.sub("<[^>]+>", " ", mt.group(1))) if mt else ""
            txt = re.sub(r"\s+", " ", txt).strip()
            ts = None
            if md:
                try:
                    ts = calendar.timegm(time.strptime(md.group(1)[:19], "%Y-%m-%dT%H:%M:%S"))
                except Exception:
                    pass
            vid = ("tgme_widget_message_video" in blk or "tgme_widget_message_roundvideo" in blk)
            out.append(dict(id=post, title=txt[:300] or "(видео/фото без текста)",
                            link=f"https://t.me/{post}", ts=ts, video=vid))
    except Exception as ex:
        print("telegram channel fail", handle, ex)
    if not out:
        print("!! пусто или не канал:", handle)
    return out[-20:]


def send(token, chat, text):
    r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      data={"chat_id": chat, "text": text, "parse_mode": "HTML",
                            "disable_web_page_preview": "false"}, timeout=20)
    if not r.ok:
        print("telegram error", r.status_code, r.text[:200])
    return r.ok


def main():
    cfg = yaml.safe_load(open(os.path.join(HERE, "config.yaml"), encoding="utf-8"))
    token, chat = os.environ.get("TG_TOKEN"), os.environ.get("TG_CHAT")
    dry = "--dry" in sys.argv or not token or not chat
    seen = load_json(SEEN_FILE, {"uids": [], "keys": []})
    first_run = not seen["uids"]
    items = collect(cfg)
    new, keys_now = [], set()
    for i in items:
        if i["uid"] in seen["uids"] or i["key"] in seen["keys"] or i["key"] in keys_now:
            continue
        keys_now.add(i["key"])
        new.append(i)
    print(f"найдено {len(items)}, новых {len(new)}")

    limit = cfg.get("max_per_run", 15)
    to_send = [] if first_run else new[-limit:]  # первый запуск: только запоминаем, не спамим
    if first_run and token and chat and not dry:
        send(token, chat, "✅ Новости Германии запущены. Свежее про AfD будет приходить сюда — с переводом на русский.")
    for i in to_send:
        t = time.strftime("%H:%M", time.gmtime(i["ts"] + 3600))  # время Берлина (зимнее)
        tags = (" · " + ", ".join(i["hits"][:3])) if i["hits"] else ""
        ru = translate_ru(i["title"]) if cfg.get("russian", True) else None
        vid = has_video(i)
        badge = ("🎥 <b>ВИДЕО YouTube</b>\n" if i["icon"] == "▶️"
                 else "🎥 <b>ЕСТЬ ВИДЕО</b>\n" if vid else "")
        text = (badge + f"{i['icon']} <b>{html.escape(i['src'])}</b> · {t}{html.escape(tags)}\n"
                + (f"🇷🇺 <b>{html.escape(ru)}</b>\n" if ru else "")
                + f"🇩🇪 {html.escape(i['title'])}\n{i['link']}")
        if dry:
            print("---\n" + text)
        else:
            send(token, chat, text)
            time.sleep(1.2)
    for i in new:
        seen["uids"].append(i["uid"])
        seen["keys"].append(i["key"])
    seen["uids"] = seen["uids"][-3000:]
    seen["keys"] = seen["keys"][-3000:]
    if not dry or first_run:
        save_json(SEEN_FILE, seen)


if __name__ == "__main__":
    main()
