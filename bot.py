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

        images = []
        for photo in msg.select(".tgme_widget_message_photo_wrap"):
            style = photo.get("style", "")
            match = re.search(r"url\('([^']+)'\)", style)
            if match:
                images.append(match.group(1))

        posts.append({
            "id": post_id,
            "url": f"https://t.me/{CHANNEL}/{post_id}",
            "text": text,
            "images": images,
        })

    return sorted(posts, key=lambda x: x["id"])


def send_to_discord(post):
    embed = {
        "description": post["text"][:4000] if post["text"] else "*Медиа-пост без текста*",
        "url": post["url"],
        "color": 0x5865F2,
        "footer": {"text": f"@{CHANNEL} • Открыть в Telegram"},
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

    # При самом первом запуске отправим только 1 последний пост, чтобы не спамить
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
