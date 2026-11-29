import io
import json
import os
import re
import time
import requests
from bs4 import BeautifulSoup, NavigableString, Tag

FEEDS = [
    {
        "channel": "deerzone",
        "webhook_env": "DISCORD_WEBHOOK_URL",
        "state_file": "last_id.txt",
        "color": 0x5865F2,
        "skip_forwarded": False,
        "skip_with_buttons": False,
        "block_keywords": ["erid:", "#реклама"],
        "strip_lines_with": [],
    },
    {
        "channel": "Fortnite_KH",
        "webhook_env": "DISCORD_WEBHOOK_FORTNITE",
        "state_file": "last_id_fortnite.txt",
        "color": 0x2BCAFF,
        "skip_forwarded": True,
        "skip_with_buttons": True,
        "block_keywords": [
            "donatov",
            "розыгрыш",
            "победителей",
            "участвовать",
            "скидки на v-баксы",
            "промокод",
            "erid:",
            "#реклама",
        ],
        "strip_lines_with": [
            "Поиск команды",
            "Fortnite News",
            "Loading...",
        ],
    },
    {
        "channel": "overfire_ru",
        "webhook_env": "DISCORD_WEBHOOK_OVERWATCH",
        "state_file": "last_id_overwatch.txt",
        "color": 0xCD7F32,
        "skip_forwarded": True,
        "skip_with_buttons": True,
        "block_keywords": [
            "erid:",
            "#реклама",
            "промокод",
            "розыгрыш",
            "победителей",
            "участвовать",
        ],
        "strip_lines_with": [
            "Буст канала",
            "Поддержать проект",
            "Предложить новость",
        ],
    },
    {
        "channel": "deadbydaylight_overhear",
        "webhook_env": "DISCORD_WEBHOOK_DBD",
        "state_file": "last_id_dbd.txt",
        "color": 0x8A0303,
        "skip_forwarded": True,
        "skip_with_buttons": True,
        "block_keywords": [
            "gearup",
            "пробный период",
            "попробуйте сейчас",
            "оптимизации соединения",
            "erid:",
            "#реклама",
            "промокод",
            "розыгрыш",
            "победителей",
            "участвовать",
        ],
        "strip_lines_with": [
            "У Костра | Dead by Daylight",
        ],
    },
]

MAX_VIDEO_BYTES = int(9.5 * 1024 * 1024)
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


def get_last_id(state_file):
    if os.path.exists(state_file):
        with open(state_file, "r", encoding="utf-8") as f:
            content = f.read().strip()
            if content.isdigit():
                return int(content)
    return 0


def save_last_id(state_file, post_id):
    with open(state_file, "w", encoding="utf-8") as f:
        f.write(str(post_id))


def wrap_md(text, marker):
    """Выносит пробелы за пределы Markdown-тегов, чтобы Discord не ломал форматирование."""
    if not text.strip():
        return text
    leading = text[:len(text) - len(text.lstrip())]
    trailing = text[len(text.rstrip()):]
    return f"{leading}{marker}{text.strip()}{marker}{trailing}"


def html_to_discord_md(node):
    if isinstance(node, NavigableString):
        return str(node)
    if not isinstance(node, Tag):
        return ""

    if node.name == "br":
        return "\n"

    inner = "".join(html_to_discord_md(child) for child in node.children)

    if node.name in ("b", "strong"):
        return wrap_md(inner, "**")
    if node.name in ("i", "em"):
        if "emoji" in node.get("class", []):
            return inner
        return wrap_md(inner, "*")
    if node.name in ("s", "del", "strike"):
        return wrap_md(inner, "~~")
    if node.name in ("u",):
        return wrap_md(inner, "__")
    if node.name == "code":
        return f"`{inner}`"
    if node.name == "pre":
        return f"```\n{inner}\n```"
    if node.name == "blockquote":
        lines = [f"> {line}" for line in inner.strip().splitlines()]
        return "\n".join(lines) + "\n"
    if node.name == "tg-spoiler" or (
        node.name == "span" and "tg-spoiler" in node.get("class", [])
    ):
        return wrap_md(inner, "||")
    if node.name == "a":
        href = node.get("href", "")
        if not href:
            return inner
        if inner.strip() == href.strip():
            return href
        return f"[{inner.strip()}]({href})"

    return inner


def extract_bg_url(el):
    style = el.get("style", "")
    match = re.search(r"url\(['\"]?([^'\")]+)['\"]?\)", style)
    return match.group(1) if match else None


def clean_text(text, strip_lines_with):
    if not strip_lines_with or not text:
        return text
    cleaned_lines = []
    for line in text.splitlines():
        line_lower = line.lower()
        if any(marker.lower() in line_lower for marker in strip_lines_with):
            continue
        cleaned_lines.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(cleaned_lines)).strip()


def should_skip_post(post, feed):
    if feed.get("skip_forwarded") and post["is_forwarded"]:
        return True
    if feed.get("skip_with_buttons") and post["has_buttons"]:
        return True
    text_lower = post["text"].lower()
    for kw in feed.get("block_keywords", []):
        if kw.lower() in text_lower:
            return True
    return False


def fetch_posts(channel):
    url = f"https://t.me/s/{channel}"
    resp = requests.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    posts = []
    for msg in soup.select(".tgme_widget_message"):
        data_post = msg.get("data-post", "")
        if "/" not in data_post:
            continue
        post_id = int(data_post.split("/")[-1])

        is_forwarded = bool(msg.select_one(".tgme_widget_message_forwarded_from"))
        has_buttons = bool(
            msg.select_one(".tgme_widget_message_inline_keyboard, .tgme_widget_message_inline_button")
        )

        parts = []

        reply_el = msg.select_one(".tgme_widget_message_reply")
        if reply_el:
            reply_author = reply_el.select_one(".tgme_widget_message_author_name")
            reply_text = reply_el.select_one(".tgme_widget_message_metatext, .tgme_widget_message_text")
            author_str = reply_author.get_text(strip=True) if reply_author else ""
            text_str = reply_text.get_text(strip=True) if reply_text else ""
            if author_str or text_str:
                parts.append(f"> **{author_str}:** {text_str}" if author_str else f"> {text_str}")

        text_el = msg.select_one(".tgme_widget_message_text")
        if text_el:
            formatted = html_to_discord_md(text_el).strip()
            if formatted:
                parts.append(formatted)

        poll_el = msg.select_one(".tgme_widget_message_poll")
        if poll_el:
            q = poll_el.select_one(".tgme_widget_message_poll_question")
            opts = [o.get_text(strip=True) for o in poll_el.select(".tgme_widget_message_poll_option_text")]
            if q:
                poll_lines = [f"📊 **{q.get_text(strip=True)}**"]
                poll_lines.extend(f"• {opt}" for opt in opts)
                parts.append("\n".join(poll_lines))

        full_text = "\n\n".join(parts)

        photos = []
        for photo in msg.select(".tgme_widget_message_photo_wrap"):
            u = extract_bg_url(photo)
            if u and u not in photos:
                photos.append(u)

        video_urls = []
        for v in msg.select("video"):
            src = v.get("src")
            if src and src not in video_urls:
                video_urls.append(src)

        video_thumbs = []
        for thumb in msg.select(".tgme_widget_message_video_thumb, .tgme_widget_message_roundvideo_thumb"):
            u = extract_bg_url(thumb)
            if u and u not in video_thumbs:
                video_thumbs.append(u)

        has_video = bool(
            video_urls
            or video_thumbs
            or msg.select_one(".tgme_widget_message_video_wrap, .tgme_widget_message_roundvideo_wrap")
        )

        link_preview_img = None
        if not photos and not video_thumbs:
            lp = msg.select_one(".link_preview_image")
            if lp:
                link_preview_img = extract_bg_url(lp)

        yt_match = re.search(r"(https?://(?:www\.)?(?:youtube\.com/watch\?v=[\w-]+|youtu\.be/[\w-]+)[^\s\)]*)", full_text)
        youtube_url = yt_match.group(1) if yt_match else None

        posts.append({
            "id": post_id,
            "url": f"https://t.me/{channel}/{post_id}",
            "text": full_text,
            "photos": photos,
            "video_urls": video_urls,
            "video_thumbs": video_thumbs,
            "has_video": has_video,
            "link_preview_img": link_preview_img,
            "youtube_url": youtube_url,
            "is_forwarded": is_forwarded,
            "has_buttons": has_buttons,
        })

    return sorted(posts, key=lambda x: x["id"])


def download_small_video(url):
    try:
        r = requests.get(url, headers=HEADERS, stream=True, timeout=25)
        r.raise_for_status()
        content_len = r.headers.get("Content-Length")
        if content_len and int(content_len) > MAX_VIDEO_BYTES:
            return None

        buf = io.BytesIO()
        total = 0
        for chunk in r.iter_content(chunk_size=65536):
            total += len(chunk)
            if total > MAX_VIDEO_BYTES:
                return None
            buf.write(chunk)
        buf.seek(0)
        return buf
    except Exception:
        return None


def send_to_discord(post, channel, webhook_url, color):
    video_file = None
    for v_url in post["video_urls"]:
        video_file = download_small_video(v_url)
        if video_file:
            break

    images = list(post["photos"])
    if not video_file and post["video_thumbs"]:
        images.extend(post["video_thumbs"])
    if not images and post["link_preview_img"]:
        images.append(post["link_preview_img"])

    footer_text = f"@{channel} • Открыть оригинал в Telegram"
    if post["has_video"] and not video_file:
        footer_text = f"@{channel} • 🎬 Видео слишком большое — смотреть в Telegram"

    main_embed = {
        "author": {
            "name": f"@{channel}",
            "url": post["url"],
        },
        "description": post["text"][:4096] if post["text"] else "*Медиа-пост без текста*",
        "url": post["url"],
        "color": color,
        "footer": {"text": footer_text},
    }

    embeds = [main_embed]
    if images:
        main_embed["image"] = {"url": images[0]}
        for img_url in images[1:4]:
            embeds.append({"url": post["url"], "image": {"url": img_url}})

    payload = {"embeds": embeds}
    if post["youtube_url"]:
        payload["content"] = post["youtube_url"]

    if video_file:
        files = {"file": (f"{channel}_{post['id']}.mp4", video_file, "video/mp4")}
        r = requests.post(
            webhook_url,
            data={"payload_json": json.dumps(payload)},
            files=files,
            timeout=30,
        )
    else:
        r = requests.post(webhook_url, json=payload, timeout=20)
    r.raise_for_status()

    remaining = images[4:]
    for i in range(0, len(remaining), 4):
        batch = remaining[i:i + 4]
        batch_url = f"{post['url']}?part={i}"
        extra_embeds = [{"url": batch_url, "image": {"url": u}} for u in batch]
        r2 = requests.post(webhook_url, json={"embeds": extra_embeds}, timeout=20)
        r2.raise_for_status()
        time.sleep(1)


def process_feed(feed):
    webhook_url = os.environ.get(feed["webhook_env"])
    if not webhook_url:
        print(f"Пропуск {feed['channel']}: не задан секрет {feed['webhook_env']}")
        return

    channel = feed["channel"]
    state_file = feed["state_file"]
    last_id = get_last_id(state_file)
    posts = fetch_posts(channel)
    if not posts:
        return

    if last_id == 0:
        valid_posts = [p for p in posts if not should_skip_post(p, feed)]
        if valid_posts:
            latest = valid_posts[-1]
            latest["text"] = clean_text(latest["text"], feed.get("strip_lines_with", []))
            send_to_discord(latest, channel, webhook_url, feed["color"])
        save_last_id(state_file, posts[-1]["id"])
        return

    new_posts = [p for p in posts if p["id"] > last_id]
    for post in new_posts:
        if should_skip_post(post, feed):
            print(f"Пропущен рекламный/нежелательный пост {channel}/{post['id']}")
            save_last_id(state_file, post["id"])
            continue

        post["text"] = clean_text(post["text"], feed.get("strip_lines_with", []))
        send_to_discord(post, channel, webhook_url, feed["color"])
        save_last_id(state_file, post["id"])
        time.sleep(2)


def main():
    for feed in FEEDS:
        try:
            process_feed(feed)
        except Exception as e:
            print(f"Ошибка при обработке {feed['channel']}: {e}")


if __name__ == "__main__":
    main()
