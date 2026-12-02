---
name: inbox-audit
description: Go through months of emails, receipts, invoices and chats to find money and opportunities: duplicate or unnecessary charges, commissions, wrong plans, forgotten subscriptions, refunds, perks and upgrade offers. Use for audits, "where does my money go", or checking what assistants or vendors charged.
---

# Inbox audit

Run it as a background task (start_background_task): it reads a lot.

1. Agree the scope: which accounts, how far back, which vendors or people.
2. Collect: search mail for receipts, invoices, "subscription", "renewal", "charged", "commission", "fee", "refund", booking confirmations and plan names. Search Telegram (search_messages) for the same in chats with assistants or vendors. Download attachments and read PDFs when the body isn't enough.
3. Extract one row per charge into a CSV in ~/work: date, vendor, item, amount, currency, who ordered it, source link.
4. Analyse with code, not by eye: totals per vendor and month, duplicates, prices above the usual, fees and commissions, plans that don't match the usage seen elsewhere (for example an annual plan never used, or a monthly plan paid for twelve months), renewals coming up.
5. Look for upside too: loyalty programs, hotel and airline perks, upgrade offers, unused credits, refundable items.
6. Report: the top findings with money at stake first, each with evidence links; then the full table (mcp__widgets__show_table) or the CSV as a file. Suggest the exact message to send to fix each one, but don't send anything.
