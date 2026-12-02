---
name: follow-ups
description: Find messages and emails the user read but hasn't answered, or was asked about and forgot, and remind them before it's too late. Use for "who's waiting on me", "what haven't I answered", or as a scheduled follow-up check; a plain unread summary ("what did I miss") comes straight from unread_chats without this skill.
---

# Follow-ups

## Telegram
Two tool rounds are enough; don't call the same list twice.
1. One mcp__telegram__batch: list_chats (limit 100), unread_chats (messages 3) and unread_mentions. A chat whose last_message.from_me is false is waiting on the user: unread > 0 means unseen, unread 0 means read but not answered.
2. Keep private chats with people and small groups. Skip channels, bots, muted chats and anything the user said doesn't matter (use the memories you were given).
3. For the candidates that unread_chats didn't already show, one more batch of read_messages (limit 5 each, at most 10 chats) to check it actually needs an answer: a question, a request, a date, money, a decision. "Thanks" and stickers don't.
4. Age matters: a few hours for close people and work threads, a day or two for the rest.

## Email
If a mail plugin is installed (list_plugins), search recent inbox threads whose last message isn't from the user and which ask something or set a deadline. Ignore newsletters, receipts and notifications.

## Report
Most important first: who, what they need, how long ago, a link. Offer a draft reply for each (mcp__telegram__draft_message puts it in the chat's input without sending). Remember what you reported so a scheduled check doesn't nag about the same thing twice in a day.
