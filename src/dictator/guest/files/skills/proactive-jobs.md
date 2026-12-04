---
name: proactive-jobs
description: Turn "keep an eye on", "remind me", "every morning", "tell me when" into automations that run on their own and only speak up when it matters. Use whenever a request repeats over time or depends on something that hasn't happened yet.
---

# Proactive jobs

Anything the user wants done again and again, or later, becomes an automation instead of a one-off answer.

## Pick the trigger
- A plain reminder or timer within 24 hours ("remind me in 20 minutes to call Anna"): mcp__tasks__set_timer. It rings on time and runs nothing.
- One chat to watch for new messages: mcp__tasks__watch_chat. The job sees only the new messages since its last check.
- Something to do by itself on each new message in one chat ("when someone posts a link in the Docs group, open it in Chrome, download the file and send it back as a reply to their message"): mcp__tasks__watch_chat with act=true and the exact steps in instructions. Dictator asks the user once to allow it; don't ask again in the chat, and don't tell them a watch can't do it.
- Everything else (a time of day, every N minutes, several sources, email, the web): mcp__tasks__schedule_task. Pick the longest interval that still feels timely: 60 minutes for follow-ups, daily for briefs, 5 to 15 minutes only for something urgent.
- Long one-time work: mcp__tasks__start_background_task.

## Write instructions that work unattended
The job runs with none of this conversation, so the instructions must say:
1. Where to look: Telegram tools, plugins such as Gmail, the web, files.
2. What counts as worth reporting, with the user's own examples.
3. What the report looks like: short, grouped, with links (mcp__telegram__message_link) so they can jump in.
4. Answer NOTHING when there is nothing new. Silence is the default.
Each run is told what the previous run reported. Report only what is new or still unresolved, and use memory (remember/recall) for anything it must track longer, such as who was already nudged and when.

## Rules
- A job only reports, unless the user asked it to act: then a watch with act=true does the steps they named for new messages in that chat: opening the links posted there in Chrome and replying with the files it downloads need no further approval; text replies and anything else still ask. Never pay, delete or unsubscribe from a job, and never send anywhere the user didn't name; report and offer, and the user approves in the chat.
- Use the user's memory for who and what matters to them, and update it when they react to a report ("don't tell me about X").
- When a job is waiting for one event and it happens, report it and remove the job.
- After creating a job, tell the user in one line what it watches, how often, and how to stop it.
