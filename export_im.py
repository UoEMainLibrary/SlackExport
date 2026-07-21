import requests, json, time, os
import re
from datetime import datetime, timezone
from html import unescape

# ======= CONFIGURE YOUR TOKEN HERE =======
TOKEN = ""  # DO NOT share publicly
HEADERS = {"Authorization": f"Bearer {TOKEN}"}

# Folder to save the exported messages
EXPORT_DIR = "slack_dm_export"
os.makedirs(EXPORT_DIR, exist_ok=True)

def build_user_lookup():
    lookup = {}
    cursor = None

    while True:
        params = {"limit": 200}
        if cursor:
            params["cursor"] = cursor

        users_resp = requests.get(
            "https://slack.com/api/users.list",
            headers=HEADERS,
            params=params
        ).json()

        if not users_resp.get("ok"):
            raise Exception(f"Error fetching users: {users_resp}")

        for member in users_resp.get("members", []):
            user_id = member.get("id")
            if not user_id:
                continue
            profile = member.get("profile", {})
            handle = (
                profile.get("display_name")
                or profile.get("real_name")
                or member.get("real_name")
                or member.get("name")
                or user_id
            )
            lookup[user_id] = handle

        cursor = users_resp.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            break

    return lookup

def resolve_sender(msg, user_lookup):
    user_id = msg.get("user")
    if user_id:
        return user_lookup.get(user_id, user_id)
    return msg.get("username") or msg.get("bot_id") or "unknown"

def format_ts(ts_value):
    try:
        return datetime.fromtimestamp(float(ts_value), tz=timezone.utc).isoformat()
    except (TypeError, ValueError):
        return ""

def clean_text(text_value, user_lookup):
    cleaned = unescape(text_value or "")
    cleaned = cleaned.replace("’", "'").replace("‘", "'")
    cleaned = cleaned.replace("\\n", "\n")
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")

    def replace_user_mention(match):
        user_id = match.group(1)
        label = match.group(2)
        if label:
            return f"@{label}"
        return f"@{user_lookup.get(user_id, user_id)}"

    cleaned = re.sub(r"<@([A-Z0-9]+)(?:\|([^>]+))?>", replace_user_mention, cleaned)
    cleaned = re.sub(r"<#([A-Z0-9]+)\|([^>]+)>", r"#\2", cleaned)
    cleaned = re.sub(r"<!([a-zA-Z0-9_]+)(?:\|([^>]+))?>", r"@\1", cleaned)
    cleaned = re.sub(r"<(https?://[^>|]+)\|([^>]+)>", r"\2 (\1)", cleaned)
    cleaned = re.sub(r"<(https?://[^>]+)>", r"\1", cleaned)
    cleaned = re.sub(r"<mailto:([^>|]+)\|([^>]+)>", r"\2", cleaned)

    return cleaned

USER_LOOKUP = build_user_lookup()

def safe_filename(value):
    return "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in value).strip("_") or "unknown"

def build_im_conversations():
    conversations = []
    cursor = None

    while True:
        params = {"types": "im,mpim", "limit": 1000}
        if cursor:
            params["cursor"] = cursor

        resp = requests.get(
            "https://slack.com/api/users.conversations",
            headers=HEADERS,
            params=params
        ).json()

        if not resp.get("ok"):
            raise Exception(f"Error fetching IM/MPIM conversations: {resp}")

        conversations.extend(resp.get("channels", []))
        cursor = resp.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            break

    return conversations

def conversation_label(conversation):
    if conversation.get("is_im"):
        user_id = conversation.get("user", "")
        return USER_LOOKUP.get(user_id, user_id)

    name = conversation.get("name")
    if name:
        return name

    members = conversation.get("members", [])
    if members:
        member_names = [USER_LOOKUP.get(member_id, member_id) for member_id in members]
        return "_".join(member_names)

    return conversation.get("id", "unknown")

conversations = build_im_conversations()

for conversation in conversations:
    channel_id = conversation["id"]
    label = conversation_label(conversation)
    is_im = conversation.get("is_im", False)
    all_messages = []
    cursor = None

    if is_im:
        print(f"Fetching messages for DM with user {label}...")
    else:
        print(f"Fetching messages for group DM {label}...")

    while True:
        params = {"channel": channel_id, "limit": 200}
        if cursor:
            params["cursor"] = cursor

        resp = requests.get(
            "https://slack.com/api/conversations.history",
            headers=HEADERS,
            params=params
        ).json()

        if not resp.get("ok"):
            print(f"Error fetching messages for {label}: {resp}")
            break

        messages = [
            {
                "user": resolve_sender(msg, USER_LOOKUP),
                "text": clean_text(msg.get("text"), USER_LOOKUP),
                "timestamp": format_ts(msg.get("ts")),
            }
            for msg in resp.get("messages", [])
        ]
        all_messages.extend(messages)

        cursor = resp.get("response_metadata", {}).get("next_cursor")


        if not cursor:
            break
        time.sleep(1)  # avoid rate limits

    # Slack returns newest first; reverse to oldest first.
    all_messages.reverse()

    # Save conversation history to JSON
    filename_prefix = "dm_with" if is_im else "mpim_with"
    filename = os.path.join(EXPORT_DIR, f"{filename_prefix}_{safe_filename(label)}.json")
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(all_messages, f, indent=2, ensure_ascii=False)

    if is_im:
        print(f"Saved {len(all_messages)} messages for DM with user {label} to {filename}")
    else:
        print(f"Saved {len(all_messages)} messages for group DM {label} to {filename}")
