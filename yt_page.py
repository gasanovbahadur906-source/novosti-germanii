"""Запасной путь для YouTube: когда лента видео отвечает ошибкой, читаем обычную страницу канала.
Им пользуются оба бота: bot.py (ADLER) и stars.py (звёзды)."""
import json
import re
import time

import requests

UA = {"User-Agent": "Mozilla/5.0 (AfD-Radar RSS bot)"}
H = 3600
DAY = 24 * H
# «2 hours ago» / «vor 2 Std.» / «il y a 2 heures»: единица нужна только по первым буквам, крупнее дня не берём
AGO = [
    (re.compile(r"(\d+)\s*(second|sec|s|minute|min|m|hour|hr|h|day|d)s?\.?\s+ago", re.I),
     {"s": 1, "m": 60, "h": H, "d": DAY}),
    (re.compile(r"vor\s+(\d+)\s*(sek|min|std|stunde|tag|t\b)", re.I), {"se": 1, "m": 60, "st": H, "t": DAY}),
    (re.compile(r"il y a\s+(\d+)\s*(s\b|sec|min|heure|h\b|jour|j\b)", re.I), {"s": 1, "m": 60, "h": H, "j": DAY}),
]
VIEWS = re.compile(r"^([\d.,\s]*\d)\s*(k|m|b|tsd\.?|mio\.?|mrd\.?|md)?\s*(?:de\s+)?(?:views?|aufrufe?|vues?)?$", re.I)


def seconds_ago(text):
    for rx, units in AGO:
        m = rx.search(text)
        if m:
            u = m.group(2).lower()
            return int(m.group(1)) * next(v for k, v in units.items() if u.startswith(k))
    return None


def view_count(text):
    m = VIEWS.match(text.replace("\u00a0", " ").replace("\u202f", " ").strip())
    if not m:
        return None
    num, suf = m.group(1).replace(" ", ""), (m.group(2) or "").lower().rstrip(".")
    if not suf:
        return int(re.sub(r"[.,]", "", num))
    return int(float(num.replace(",", ".")) * {"k": 1e3, "tsd": 1e3, "m": 1e6, "mio": 1e6}.get(suf, 1e9))


def yt_page(url, now, lang="de"):
    """Запасной путь: лента YouTube отвечает 503, читаем обычную страницу канала."""
    cid = url.split("channel_id=")[1]
    # язык страны: иначе YouTube подменяет заголовки английским переводом
    r = requests.get(f"https://www.youtube.com/channel/{cid}/videos?hl={lang}&gl={lang.upper()}", timeout=25,
                     headers={**UA, "Accept-Language": lang}, cookies={"CONSENT": "YES+1", "SOCS": "CAI"})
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
        age = next((a for a in map(seconds_ago, parts) if a is not None), None)
        if age is None:
            continue
        views = next((v for v in map(view_count, parts) if v is not None), 0)
        out.append({"id": "yt:video:" + vid, "title": title, "link": "https://www.youtube.com/watch?v=" + vid,
                    "published_parsed": time.gmtime(now - age),
                    "media_statistics": {"views": views}})
    return out if cards else None
