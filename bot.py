import io
import json
import os
import re
import time
import requests
from bs4 import BeautifulSoup, NavigableString, Tag

CHANNEL = "deerzone"
WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]
STATE_FILE = "last_id.txt"
MAX_VIDEO_BYTES = int(9.5 * 1024 * 1024)  # Лимит Discord — 10 МБ, берём с запасом
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


def get_last_id():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            content = f.read().strip()
            if content.isdigit():
                return int(content)
    return 0


def save_last_id(post_id):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        f.write(str(post_id))


def html_to_discord_md(node):
    """Переводит HTML-разметку Telegram в полноценный Markdown Discord."""
    if isinstance(node, NavigableString):
        return str(node)
    if not isinstance(node, Tag):
        return ""

    if node.name == "br":
        return "\n"

    inner = "".join(html_to_discord_md(child) for child in node.children)

    if node.name in ("b", "strong"):
        return f"**{inner}**" if inner.strip() else inner
    if node.name in ("i", "em"):
        return f"*{inner}*" if inner.strip() else inner
    if node.name in ("s", "del", "strike"):
        return f"~~{inner}~~" if inner.strip() else inner
    if node.name == "u":
        return f"__{inner}__" if inner.strip() else inner
    if node.name == "code":
        return f"`{inner}`"
    if node.name == "pre":
        return f"```\n{inner}\n```"
    if node.name == "tg-spoiler" or (
        node.name == "span" and "tg-spoiler" in node.get("class", [])
    ):
        return f"||{inner}||"
    if node.name == "a":
        href = node.get("href", "")
        if not href:
            return inner
        if inner.strip() == href.strip():
            return href
        return f"[{inner}]({href})"

    return inner


def extract_bg_url(el):
    style = el.get("style", "")
    match = re.search(r"url\(['\"]?([^'\")]+)['\"]?\)", style)
    return match.group(1) if match else None


def fetch_posts():
    url = f"https://t.me/s/{CHANNEL}"
    resp = requests.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    posts = []
    for msg in soup.select(".tgme_widget_message"):
        data_post = msg.get("data-post", "")
        if "/" not in data_post:
            continue
        post_id = int(data_post.split("/")[-1])

        parts = []

        # Ответ на другой пост (цитата)
        reply_el = msg.select_one(".tgme_widget_message_reply")
        if reply_el:
            reply_author = reply_el.select_one(".tgme_widget_message_author_name")
            reply_text = reply_el.select_one(".tgme_widget_message_metatext, .tgme_widget_message_text")
            author_str = reply_author.get_text(strip=True) if reply_author else ""
            text_str = reply_text.get_text(strip=True) if reply_text else ""
            if author_str or text_str:
                parts.append(f"> **{author_str}:** {text_str}" if author_str else f"> {text_str}")

        # Основной текст с форматированием
        text_el = msg.select_one(".tgme_widget_message_text")
        if text_el:
            formatted = html_to_discord_md(text_el).strip()
            if formatted:
                parts.append(formatted)

        # Опросы
        poll_el = msg.select_one(".tgme_widget_message_poll")
        if poll_el:
            q = poll_el.select_one(".tgme_widget_message_poll_question")
            opts = [o.get_text(strip=True) for o in poll_el.select(".tgme_widget_message_poll_option_text")]
            if q:
                poll_lines = [f"📊 **{q.get_text(strip=True)}**"]
                poll_lines.extend(f"• {opt}" for opt in opts)
                parts.append("\n".join(poll_lines))

        full_text = "\n\n".join(parts)

        # Все фотографии из поста/альбома
        photos = []
        for photo in msg.select(".tgme_widget_message_photo_wrap"):
            u = extract_bg_url(photo)
            if u and u not in photos:
                photos.append(u)

        # Видео (прямые ссылки на mp4, если Telegram их отдаёт в веб-версии)
        video_urls = []
        for v in msg.select("video"):
            src = v.get("src")
            if src and src not in video_urls:
                video_urls.append(src)

        # Превью видео (на случай, если само видео слишком тяжёлое)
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

        # Превью внешней ссылки (если нет фото и видео)
        link_preview_img = None
        if not photos and not video_thumbs:
            lp = msg.select_one(".link_preview_image")
            if lp:
                link_preview_img = extract_bg_url(lp)

        # Поиск ссылки на YouTube для встроенного плеера Discord
        yt_match = re.search(r"(https?://(?:www\.)?(?:youtube\.com/watch\?v=[\w-]+|youtu\.be/[\w-]+)[^\s\)]*)", full_text)
        youtube_url = yt_match.group(1) if yt_match else None

        posts.append({
            "id": post_id,
            "url": f"https://t.me/{CHANNEL}/{post_id}",
            "text": full_text,
            "photos": photos,
            "video_urls": video_urls,
            "video_thumbs": video_thumbs,
            "has_video": has_video,
            "link_preview_img": link_preview_img,
            "youtube_url": youtube_url,
        })

    return sorted(posts, key=lambda x: x["id"])


def download_small_video(url):
    """Скачивает видео в память, только если оно влезает в лимит Discord."""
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


def send_to_discord(post):
    video_file = None
    for v_url in post["video_urls"]:
        video_file = download_small_video(v_url)
        if video_file:
            break

    # Собираем список картинок для отображения
    images = list(post["photos"])
    if not video_file and post["video_thumbs"]:
        images.extend(post["video_thumbs"])
    if not images and post["link_preview_img"]:
        images.append(post["link_preview_img"])

    footer_text = f"@{CHANNEL} • Открыть оригинал в Telegram"
    if post["has_video"] and not video_file:
        footer_text = f"@{CHANNEL} • 🎬 Видео слишком большое — смотреть в Telegram"

    main_embed = {
        "author": {
            "name": f"@{CHANNEL}",
            "url": post["url"],
        },
        "description": post["text"][:4096] if post["text"] else "*Медиа-пост без текста*",
        "url": post["url"],
        "color": 0x5865F2,
        "footer": {"text": footer_text},
    }

    embeds = [main_embed]
    # Первые 4 фото склеиваются Discord в одну сетку благодаря одинаковому url
    if images:
        main_embed["image"] = {"url": images[0]}
        for img_url in images[1:4]:
            embeds.append({"url": post["url"], "image": {"url": img_url}})

    payload = {"embeds": embeds}
    if post["youtube_url"]:
        payload["content"] = post["youtube_url"]

    if video_file:
        files = {"file": (f"{CHANNEL}_{post['id']}.mp4", video_file, "video/mp4")}
        r = requests.post(
            WEBHOOK_URL,
            data={"payload_json": json.dumps(payload)},
            files=files,
            timeout=30,
        )
    else:
        r = requests.post(WEBHOOK_URL, json=payload, timeout=20)
    r.raise_for_status()

    # Если в альбоме больше 4 фото — досылаем остальные пачками по 4
    remaining = images[4:]
    for i in range(0, len(remaining), 4):
        batch = remaining[i:i + 4]
        batch_url = f"{post['url']}?part={i}"
        extra_embeds = [{"url": batch_url, "image": {"url": u}} for u in batch]
        r2 = requests.post(WEBHOOK_URL, json={"embeds": extra_embeds}, timeout=20)
        r2.raise_for_status()
        time.sleep(1)


def main():
    last_id = get_last_id()
    posts = fetch_posts()
    if not posts:
        return

    if last_id == 0:
        latest = posts[-1]
        send_to_discord(latest)
        save_last_id(latest["id"])
        return

    new_posts = [p for p in posts if p["id"] > last_id]
    for post in new_posts:
        send_to_discord(post)
        save_last_id(post["id"])
        time.sleep(2)


if __name__ == "__main__":
    main()
