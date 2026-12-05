"""Allowlisted Telegram channel control; no personal chats or history polling."""
import base64
import hashlib
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
COMMAND = "telegram-control/command.json"
LEDGER = "telegram-control/ledger.json"
TARGETS = {
    "chekhov": ("chehov_books", "", "TG_CHEKHOV_BOT_TOKEN"),
    "wells": ("HW_books", "WellsReadingRoomBot", "TG_WELLS_BOT_TOKEN"),
}

class ControlError(Exception):
    pass

def need(ok, message):
    if not ok:
        raise ControlError(message)

def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

def fingerprint(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()

def validate(c):
    need(type(c) is dict, "Command must be an object.")
    op = c.get("action")
    fields = {"selftest": set(), "check": set(), "list": {"count"},
              "publish": {"text", "read_button"}, "edit": {"message_id", "expected_sha256", "text", "read_button"}}
    need(isinstance(op, str) and op in fields, "Unknown action.")
    need(set(c) <= {"action", "request_id", "target"} | fields[op], "Unexpected field.")
    need(isinstance(c.get("request_id"), str) and re.fullmatch(r"[a-zA-Z0-9_-]{8,80}", c["request_id"]), "Invalid request ID.")
    if op != "selftest":
        need(isinstance(c.get("target"), str) and c["target"] in TARGETS, "Unknown target.")
    else:
        need("target" not in c, "Selftest takes no target.")
    if op == "list":
        need(type(c.get("count", 10)) is int and 1 <= c.get("count", 10) <= 20, "Count must be 1..20.")
    if op in ("publish", "edit"):
        need(isinstance(c.get("text"), str) and 0 < len(c["text"].strip()) <= 4000, "Invalid text.")
        need(len(c["text"].encode("utf-16-le")) // 2 <= 4096, "Text too long.")
        if "read_button" in c:
            need(type(c["read_button"]) is bool, "read_button must be boolean.")
    if op == "edit":
        need(type(c.get("message_id")) is int and c["message_id"] > 0, "Invalid message ID.")
        need(isinstance(c.get("expected_sha256"), str) and re.fullmatch(r"[a-f0-9]{64}", c["expected_sha256"]), "Invalid expected hash.")
    return c

def payload(c, previous=None):
    if "read_button" in c:
        button = c["read_button"]
    else:
        button = previous["read_button"] if previous else False
    return {"text": c["text"], "read_button": button}

def request(url, data=None, headers=None, method=None, label="API"):
    req = urllib.request.Request(url, data=None if data is None else canonical(data).encode(),
        headers={"Content-Type": "application/json", **(headers or {})}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=25) as response:
            return json.load(response)
    except Exception as exc:
        # Never print an exception, request URL, response body or token.
        raise ControlError(label + " request failed; no automatic retry.") from None

def telegram(token, method, data=None):
    need(method in {"getMe", "getChat", "getChatMember", "sendMessage", "editMessageText"}, "Forbidden method.")
    result = request("https://api.telegram.org/bot" + token + "/" + method, data or {}, label="Telegram " + method)
    need(result.get("ok") is True and "result" in result, "Telegram rejected " + method + ".")
    return result["result"]

def gh(path, data=None):
    repo = os.environ.get("GITHUB_REPOSITORY")
    token = os.environ.get("GH_LEDGER_TOKEN")
    need(repo == "Sivition/herbert-wells-reader" and bool(token), "Unexpected GitHub context.")
    return request("https://api.github.com/repos/" + repo + "/contents/" + path,
        data, {"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json"},
        "PUT" if data is not None else "GET", "GitHub state")

def load(path):
    r = gh(path)
    return json.loads(base64.b64decode(r["content"])), r["sha"]

def save(ledger, sha, request_id):
    r = gh(LEDGER, {"message": "Telegram receipt " + request_id, "branch": "main",
                    "sha": sha, "content": base64.b64encode((canonical(ledger) + "\n").encode()).decode()})
    return r["content"]["sha"]

def connect(target, allow_discovery=False):
    channel, bot, secret = TARGETS[target]
    token = os.environ.get(secret, "").strip()
    need(bool(re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token)), "Missing or invalid Actions secret " + secret + ".")
    me = telegram(token, "getMe")
    actual_bot = me.get("username", "")
    need(me.get("is_bot") is True and isinstance(actual_bot, str) and re.fullmatch(r"[A-Za-z0-9_]{5,32}", actual_bot), "Invalid bot identity.")
    if bot:
        need(actual_bot.lower() == bot.lower(), "Unexpected bot identity.")
    else:
        need(allow_discovery, "Bot identity not yet bound; perform check and confirm username first.")
        bot = actual_bot
    chat = telegram(token, "getChat", {"chat_id": "@" + channel})
    need(chat.get("type") == "channel" and chat.get("username", "").lower() == channel.lower(), "Unexpected channel identity.")
    need(type(chat.get("id")) is int and chat["id"] < 0, "Invalid channel ID.")
    member = telegram(token, "getChatMember", {"chat_id": chat["id"], "user_id": me["id"]})
    need(member.get("user", {}).get("id") == me["id"], "Unexpected member identity.")
    need(member.get("status") == "administrator", "Bot is not channel administrator.")
    return token, bot, chat, member

def reserve(c, ledger, chat, member):
    target, rid, op = c["target"], c["request_id"], c["action"]
    requests, posts = ledger["requests"], ledger["posts"]
    need(rid not in requests, "Request ID already reserved; inspect receipt, do not retry.")
    need(not any(r["target"] == target and r["status"] == "pending" for r in requests.values()),
         "Unresolved prior request for this channel; reconcile manually.")
    prev = None
    if op == "publish":
        need(member.get("can_post_messages") is True, "Bot lacks posting rights.")
    else:
        need(member.get("can_edit_messages") is True, "Bot lacks editing rights.")
        prev = posts.get(target + ":" + str(c["message_id"]))
        need(prev is not None, "Only text posts previously sent by this controller may be edited.")
        need(prev["chat_id"] == chat["id"], "Receipt channel mismatch.")
        need(prev["sha256"] == c["expected_sha256"], "Stored version mismatch.")
        need((chat.get("pinned_message") or {}).get("message_id") != c["message_id"], "Pinned post protected.")
    p = payload(c, prev)
    h = fingerprint(p)
    if op == "publish":
        need(not any(r["target"] == target and r["action"] == "publish" and r["sha256"] == h
                     for r in requests.values()), "Duplicate publication in controller history.")
        need(not any(r["target"] == target and r["sha256"] == h for r in posts.values()), "Duplicate current post.")
    else:
        need(h != prev["sha256"], "No changes.")
    requests[rid] = {"target": target, "action": op, "status": "pending", "sha256": h}
    return p, h

def emit(c, **values):
    print("TG_RESULT " + canonical({"request_id": c["request_id"], "action": c["action"], **values}))

def main():
    c = validate(json.loads((ROOT / "command.json").read_text(encoding="utf-8")))
    op = c["action"]
    if op == "selftest":
        emit(c, status="selftest_ok")
        return
    need(os.environ.get("GITHUB_REF") == "refs/heads/main", "Wrong branch.")
    live, _ = load(COMMAND)
    need(live == c, "Command superseded; no operation performed.")
    target = c["target"]
    token, bot, chat, member = connect(target, allow_discovery=op == "check")
    if op == "check":
        emit(c, target=target, bot=bot, channel=chat["username"], pinned=bool(chat.get("pinned_message")),
             can_post=bool(member.get("can_post_messages")), can_edit=bool(member.get("can_edit_messages")))
        return
    ledger, sha = load(LEDGER)
    need(ledger.get("version") == 1, "Unknown ledger schema.")
    if op == "list":
        posts = [r for r in ledger["posts"].values() if r["target"] == target]
        posts.sort(key=lambda r:r["message_id"], reverse=True)
        pending = [rid for rid,r in ledger["requests"].items() if r["target"] == target and r["status"] == "pending"]
        emit(c, scope="controller_receipts_only", posts=posts[:c.get("count",10)], pending=pending)
        return
    need(os.environ.get("GITHUB_RUN_ATTEMPT") == "1", "Mutation reruns forbidden.")
    p, h = reserve(c, ledger, chat, member)
    rid = c["request_id"]
    # Persist reservation before the first and only mutating Telegram call.
    sha = save(ledger, sha, rid)
    markup = {"inline_keyboard": [[{"text": "Читать", "url": "https://t.me/" + bot + "?startapp"}]] if p["read_button"] else []}
    params = {"chat_id":chat["id"], "text":p["text"], "reply_markup":markup,
              "link_preview_options":{"is_disabled":True}}
    if op == "edit":
        params["message_id"] = c["message_id"]
    result = telegram(token, "sendMessage" if op == "publish" else "editMessageText", params)
    need(isinstance(result,dict) and result.get("chat",{}).get("id") == chat["id"]
         and type(result.get("message_id")) is int and result["message_id"] > 0
         and result.get("text") == p["text"], "Telegram response could not be verified; reservation stays pending.")
    mid = result["message_id"]
    need(op != "edit" or mid == c["message_id"], "Unexpected edited message ID.")
    actual_buttons = (result.get("reply_markup") or {}).get("inline_keyboard", [])
    need(actual_buttons == markup["inline_keyboard"], "Unexpected buttons; reservation stays pending.")
    receipt = {"target":target,"chat_id":chat["id"],"message_id":mid,
               "url":"https://t.me/" + chat["username"] + "/" + str(mid),
               "sha256":h, **p}
    ledger["posts"][target+":"+str(mid)] = receipt
    ledger["requests"][rid].update(status="success",message_id=mid)
    save(ledger, sha, rid)
    emit(c, receipt=receipt)

if __name__ == "__main__":
    try:
        main()
    except ControlError as e:
        print("TG_ERROR " + str(e), file=sys.stderr)
        sys.exit(1)
    except Exception:
        print("TG_ERROR unexpected failure; inspect receipts before retrying.", file=sys.stderr)
        sys.exit(1)
