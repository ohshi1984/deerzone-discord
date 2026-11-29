import os
import re
import time
import requests
from bs4 import BeautifulSoup

CHANNEL = "deerzone"
WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]
STATE_FILE = "last_id.txt"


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


def fetch_posts():
    url = f"https://t.me/s/{CHANNEL}"
    resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    posts = []
    for msg in soup.select(".tgme_widget_message"):
        data_post = msg.get("data-post", "")
        if "/" not in data_post:
            continue
        post_id = int(data_post.split("/")[-1])

        text_el = msg.select_one(".tgme_widget_message_text")
        text = ""
        if text_el:
            for br in text_el.find_all("br"):
                br.replace_with("\n")
            text = text_el.get_text().strip()

        # Собираем обычные фото, превью видео, кружочков и превью ссылок
        images = []
        media_selectors = (
            ".tgme_widget_message_photo_wrap, "
            ".tgme_widget_message_video_thumb, "
            ".tgme_widget_message_roundvideo_thumb, "
            ".link_preview_image"
        )
        for media in msg.select(media_selectors):
            style = media.get("style", "")
            match = re.search(r"url\(['\"]?([^'\")]+)['\"]?\)", style)
            if match:
                images.append(match.group(1))

        has_video = bool(
            msg.select_one(
                ".tgme_widget_message_video_wrap, .tgme_widget_message_roundvideo_wrap"
            )
        )

        posts.append({
            "id": post_id,
            "url": f"https://t.me/{CHANNEL}/{post_id}",
            "text": text,
            "images": images,
            "has_video": has_video,
        })

    return sorted(posts, key=lambda x: x["id"])


def send_to_discord(post):
    footer_text = f"@{CHANNEL} • 🎬 Смотреть видео в Telegram" if post["has_video"] else f"@{CHANNEL} • Открыть в Telegram"
    embed = {
        "description": post["text"][:4000] if post["text"] else "*Медиа-пост без текста*",
        "url": post["url"],
        "color": 0x5865F2,
        "footer": {"text": footer_text},
    }
    if post["images"]:
        embed["image"] = {"url": post["images"][0]}

    payload = {
        "content": post["url"],
        "embeds": [embed],
    }

    r = requests.post(WEBHOOK_URL, json=payload, timeout=15)
    r.raise_for_status()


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
