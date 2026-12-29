"""Запасной путь для YouTube: когда лента видео отвечает ошибкой, читаем обычную страницу канала.
Им пользуются оба бота: bot.py (ADLER) и stars.py (звёзды)."""
import json
import re
import time

import requests

UA = {"User-Agent": "Mozilla/5.0 (AfD-Radar RSS bot)"}
H = 3600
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
