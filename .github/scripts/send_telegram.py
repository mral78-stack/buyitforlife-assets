"""Send the phone-queue post that is due now to a Telegram chat.

GitHub starts scheduled runs late or not at all, so each run sends every unsent slot of the last
CATCH_UP_H hours, then waits for the next slot if it is near. Sent slots are kept in phone/sent-<account>.json.

Reads phone/<account>/<yyyy-MM-dd-HH>.json (key = slot in Brasilia time, UTC-3).
Sends the slides as one album, then the title and the caption as separate plain messages.
Env: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, optional KEY (force a slot), DRY_RUN=1.
"""
import datetime, json, os, pathlib, subprocess, sys, time, urllib.error, urllib.request

ACCOUNT = os.environ.get("ACCOUNT", "br")
CATCH_UP_H = 14  # a missed slot is still sent this long after its time
WAIT_H = 3       # a run waits for the next slot if it is this close


def slot_time(f):
    """Slot of a queue file, as naive UTC (Brasilia is UTC-3)."""
    return datetime.datetime.strptime(f.stem, "%Y-%m-%d-%H") + datetime.timedelta(hours=3)


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def sent_path():
    return pathlib.Path("phone") / f"sent-{ACCOUNT}.json"


def load_sent():
    return set(json.loads(sent_path().read_text())) if sent_path().exists() else set()


def plan(folder, now, sent):
    """Return (files due now, seconds until the next near slot or None)."""
    due, wait = [], None
    for f in sorted(folder.glob("*.json")):
        if f.stem in sent:
            continue
        ahead = (slot_time(f) - now).total_seconds()
        if -CATCH_UP_H * 3600 < ahead <= 0:
            due.append(f)
        elif 0 < ahead <= WAIT_H * 3600 and wait is None:
            wait = ahead
    return due, wait


def git(*args):
    return subprocess.run(["git", "-c", "user.name=github-actions[bot]", "-c",
                           "user.email=41898282+github-actions[bot]@users.noreply.github.com", *args]).returncode


def mark_sent(key):
    on_ci = os.environ.get("GITHUB_ACTIONS")
    for attempt in range(5):
        sent_path().write_text(json.dumps(sorted(load_sent() | {key}), indent=1) + "\n")
        if not on_ci:
            return
        git("add", str(sent_path()))
        if git("diff", "--cached", "--quiet") == 0:  # already recorded
            return
        git("commit", "-q", "-m", f"Sent {key} [skip ci]")
        if git("push", "-q", "origin", "HEAD:main") == 0:
            return
        git("fetch", "-q", "origin", "main")
        git("reset", "-q", "--hard", "origin/main")
        time.sleep(3)
    sys.exit(f"Could not record {key} as sent")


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
    folder = pathlib.Path("phone") / ACCOUNT
    key = os.environ.get("KEY")
    if key == "selftest":  # checks that a run can record a sent slot; sends nothing
        mark_sent("selftest")
        return print("Selftest ok.")
    if key:
        f = folder / f"{key}.json"
        if not f.exists():
            sys.exit(f"No queue file for {key}")
        return send(f)
    while True:
        if os.environ.get("GITHUB_ACTIONS"):  # pick up new posts and sends made by other runs
            git("fetch", "-q", "origin", "main")
            git("reset", "-q", "--hard", "origin/main")
        due, wait = plan(folder, utc_now(), load_sent())
        if due:
            if not send(due[0]):
                return
            continue
        if wait is None or os.environ.get("DRY_RUN"):
            print("No post due now.")
            return
        print(f"Next slot in {wait / 60:.0f} min: waiting.", flush=True)
        time.sleep(wait + 1)


def send(f):
    post = json.loads(f.read_text())
    print("Due:", f.name, post["number"])
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if os.environ.get("DRY_RUN") or not token or not chat:
        print("Dry run or secrets missing: nothing sent.")
        return False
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
    mark_sent(f.stem)
    print("Sent.", flush=True)
    return True


if __name__ == "__main__":
    main()
