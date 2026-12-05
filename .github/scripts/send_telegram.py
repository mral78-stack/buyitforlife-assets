"""Send the phone-queue post that is due now to a Telegram chat.

Reads phone/<account>/<yyyy-MM-dd-HH>.json (key = slot in Brasilia time, UTC-3).
Sends the slides as one album, then the title and the caption as separate plain messages.
Env: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, optional KEY (force a slot), DRY_RUN=1.
"""
import datetime, json, os, pathlib, sys, time, urllib.error, urllib.request

ACCOUNT = os.environ.get("ACCOUNT", "br")
WINDOW_MIN = 150  # a slot is "due" from its time until 150 minutes later


def due_file(folder, now_utc, key=None):
    if key:
        f = folder / f"{key}.json"
        return f if f.exists() else None
    local = now_utc - datetime.timedelta(hours=3)
    for f in sorted(folder.glob("*.json")):
        slot = datetime.datetime.strptime(f.stem, "%Y-%m-%d-%H")
        late = (local - slot).total_seconds() / 60
        if 0 <= late < WINDOW_MIN:
            return f
    return None


def post(token, method, data, content_type):
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}", data=data,
                                 headers={"Content-Type": content_type})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            body = json.load(r)
    except urllib.error.HTTPError as e:  # show Telegram's reason, never the URL (it holds the token)
        sys.exit(f"Telegram {method} failed: {e.code} {e.read().decode(errors='replace')[:300]}")
    if not body.get("ok"):
        sys.exit(f"Telegram {method} failed")


def call(token, method, payload):
    post(token, method, json.dumps(payload).encode(), "application/json")


def send_album(token, chat, urls):
    """Upload the slides as files: more reliable than letting Telegram fetch the URLs."""
    boundary = "----phonequeue7d1f"
    media = [{"type": "photo", "media": f"attach://p{i}"} for i in range(len(urls))]
    parts = []
    for name, value in (("chat_id", str(chat)), ("media", json.dumps(media))):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    for i, u in enumerate(urls):
        local = pathlib.Path(u.split("/main/", 1)[1])
        blob = local.read_bytes() if local.exists() else urllib.request.urlopen(u, timeout=60).read()
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="p{i}"; filename="{i + 1}.jpg"\r\n'
                     f'Content-Type: image/jpeg\r\n\r\n'.encode() + blob + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    post(token, "sendMediaGroup", b"".join(parts), f"multipart/form-data; boundary={boundary}")


def setup(token):
    """Reply to whoever wrote to the bot most recently with their chat id (never printed in logs)."""
    with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getUpdates", timeout=60) as r:
        updates = json.load(r).get("result", [])
    chats = [u["message"]["chat"]["id"] for u in updates if "message" in u]
    if not chats:
        sys.exit("No message found: write something to the bot, then run setup again.")
    call(token, "sendMessage", {"chat_id": chats[-1], "parse_mode": "HTML", "text":
         f"Il tuo ID chat è:\n<code>{chats[-1]}</code>\n\nCopialo nel segreto TELEGRAM_CHAT_ID su GitHub."})
    print("Chat id sent to the chat.")


def main():
    if os.environ.get("KEY") == "setup":
        if not os.environ.get("TELEGRAM_BOT_TOKEN"):
            sys.exit("TELEGRAM_BOT_TOKEN secret is missing.")
        return setup(os.environ["TELEGRAM_BOT_TOKEN"])
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    f = due_file(pathlib.Path("phone") / ACCOUNT, now, os.environ.get("KEY") or None)
    if not f:
        print("No post due now.")
        return
    post = json.loads(f.read_text())
    print("Due:", f.name, post["number"])
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if os.environ.get("DRY_RUN") or not token or not chat:
        print("Dry run or secrets missing: nothing sent.")
        return
    send_album(token, chat, post["images"])
    # One message per piece, so each can be copied whole with a long press.
    parts = [f"{post['number']} · @compreumavez · {post['slot_brasilia'][-5:]}\nTikTok, titolo:", post["title"],
             "TikTok, descrizione:", post["caption"]]
    if post.get("instagram_caption"):
        parts += ["Instagram, descrizione:", post["instagram_caption"]]
    if post.get("instagram_first_comment"):
        parts += ["Instagram, primo commento:", post["instagram_first_comment"]]
    for text in parts:
        call(token, "sendMessage", {"chat_id": chat, "text": text})
        time.sleep(1)
    print("Sent.")


if __name__ == "__main__":
    main()
