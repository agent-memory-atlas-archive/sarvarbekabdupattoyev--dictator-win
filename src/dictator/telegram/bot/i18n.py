"""Bot notices in Uzbek (default), English and Russian.

Only text the owner reads is localized. Notes meant for the agent (e.g. "[A shared location: …]") stay English, as
upstream. "the Mac" from upstream reads "the computer" on Windows.
"""
from __future__ import annotations

from collections.abc import Callable

LANGUAGES = ("uz", "en", "ru")

_S: dict[str, dict[str, str]] = {
    "paired": {
        "uz": "Ulandi. Bu yerga yozgan xabarlaringiz endi kompyuteringizdagi Dictator'ga boradi, javoblari shu "
              "yerga keladi.",
        "en": "Paired. Messages you send here now go to Dictator on your computer, and its replies come back here.",
        "ru": "Готово. Сообщения отсюда теперь идут в Dictator на вашем компьютере, а ответы приходят сюда.",
    },
    "forwarded": {
        "uz": "Uzatilgan xabarlar bajarilmaydi, chunki ularni boshqa odam yozgan. So'rovni o'zingiz yozing.",
        "en": "Forwarded messages aren't run, because someone else wrote them. Type the request yourself.",
        "ru": "Пересланные сообщения не выполняются: их написал кто-то другой. Напишите запрос сами.",
    },
    "via_bot": {
        "uz": "Boshqa botlar orqali yuborilgan xabarlar bajarilmaydi. So'rovni o'zingiz yozing.",
        "en": "Messages sent through other bots aren't run. Type the request yourself.",
        "ru": "Сообщения, отправленные через других ботов, не выполняются. Напишите запрос сами.",
    },
    "stale": {
        "uz": "Bu xabar Dictator o'chiq paytda kelgan, shuning uchun bajarilmadi. Hali kerak bo'lsa, qayta yuboring.",
        "en": "This message arrived while Dictator was offline, so it wasn't run. Send it again if you still need it.",
        "ru": "Это сообщение пришло, пока Dictator был выключен, поэтому не выполнено. Отправьте его ещё раз, "
              "если нужно.",
    },
    "unsupported": {
        "uz": "Bunday xabar Dictator'ga yuborilmaydi. Matn, ovozli xabar, rasm, fayl, joylashuv yoki kontakt "
              "yuboring.",
        "en": "This kind of message can't go to Dictator. Send text, a voice message, a photo, a file, a location or "
              "a contact.",
        "ru": "Такое сообщение нельзя передать в Dictator. Отправьте текст, голосовое, фото, файл, геопозицию или "
              "контакт.",
    },
    "hello": {
        "uz": "Dictator tinglayapti. Xabar yuboring — kompyuteringizdagi agent shu yerda javob beradi. /stop joriy "
              "javobni to'xtatadi.",
        "en": "Dictator is listening. Send a message and the agent on your computer answers here. /stop stops the "
              "current answer.",
        "ru": "Dictator слушает. Отправьте сообщение — агент на вашем компьютере ответит здесь. /stop "
              "останавливает текущий ответ.",
    },
    "already_paired": {
        "uz": "Bu bot allaqachon siz bilan ulangan.",
        "en": "This bot is already paired with you.",
        "ru": "Этот бот уже привязан к вам.",
    },
    "unavailable": {
        "uz": "Dictator hozir xabar qabul qila olmaydi.",
        "en": "Dictator can't take messages right now.",
        "ru": "Dictator сейчас не может принимать сообщения.",
    },
    "reset_done": {"uz": "Yangi suhbat boshlandi.", "en": "Started a new conversation.",
                   "ru": "Начат новый разговор."},
    "stopped": {"uz": "⏹ To'xtatildi.", "en": "⏹ Stopped.", "ru": "⏹ Остановлено."},
    "no_reply": {"uz": "(javob yo'q)", "en": "(no reply)", "ru": "(нет ответа)"},
    "thinking": {"uz": "O'ylayapman…", "en": "Thinking…", "ru": "Думаю…"},
    "thinking_draft": {"uz": "O'ylayapman", "en": "Thinking", "ru": "Думаю"},
    "late": {
        "uz": "⏳ Bu biroz vaqt olyapti. Javob tayyor bo'lganda shu yerga keladi.",
        "en": "⏳ This is taking a while. The answer will come here when it's ready.",
        "ru": "⏳ Это занимает время. Ответ придёт сюда, когда будет готов.",
    },
    "http_error": {
        "uz": "Dictator xabarni qabul qila olmadi ({detail}).",
        "en": "Dictator couldn't take the message ({detail}).",
        "ru": "Dictator не смог принять сообщение ({detail}).",
    },
    "confirm_elsewhere": {
        "uz": "⏸ Dictator kompyuteringizda so'rayapti: “{title}”. U yerda tasdiqlang yoki rad eting; Telegram'dan "
              "hech narsa tasdiqlanmaydi.",
        "en": "⏸ Dictator is asking on your computer: “{title}”. Confirm or decline it there; nothing is approved "
              "from Telegram.",
        "ru": "⏸ Dictator спрашивает на компьютере: «{title}». Подтвердите или отклоните там; из Telegram это не "
              "подтверждается.",
    },
    "confirm_footer": {
        "uz": "Shu yerda yoki kompyuterda javob bering; birinchi javob hisoblanadi.",
        "en": "Answer here or on the computer; the first answer counts.",
        "ru": "Ответьте здесь или на компьютере; засчитывается первый ответ.",
    },
    "allow": {"uz": "Ruxsat", "en": "Allow", "ru": "Разрешить"},
    "cancel": {"uz": "✖️ Bekor", "en": "✖️ Cancel", "ru": "✖️ Отмена"},
    "approved_here": {"uz": "✅ Shu yerda tasdiqlandi.", "en": "✅ Approved here.", "ru": "✅ Подтверждено здесь."},
    "declined_here": {"uz": "✖️ Shu yerda rad etildi.", "en": "✖️ Declined here.", "ru": "✖️ Отклонено здесь."},
    "approved_elsewhere": {"uz": "✅ Kompyuterda tasdiqlandi.", "en": "✅ Approved on the computer.",
                           "ru": "✅ Подтверждено на компьютере."},
    "declined_elsewhere": {"uz": "✖️ Kompyuterda rad etildi.", "en": "✖️ Declined on the computer.",
                           "ru": "✖️ Отклонено на компьютере."},
    "expired": {"uz": "⌛ O'z vaqtida javob bo'lmadi; hech narsa qilinmadi.",
                "en": "⌛ No answer in time; nothing was done.",
                "ru": "⌛ Ответа не было вовремя; ничего не сделано."},
    "not_waiting": {"uz": "Bu so'rov endi kutmayapti.", "en": "This request isn't waiting any more.",
                    "ru": "Этот запрос больше не ждёт ответа."},
    "too_big": {
        "uz": "“{name}”{size} — bot yuklab olishi mumkin bo'lgan 20 MB dan katta. Uni kompyuterdagi Dictator'ga "
              "yuboring.",
        "en": "“{name}”{size} is over the 20 MB a bot can download. Send it to Dictator on the computer instead.",
        "ru": "«{name}»{size} больше 20 МБ, которые может скачать бот. Отправьте его в Dictator на компьютере.",
    },
    "size_is": {"uz": " ({mb} MB)", "en": " ({mb} MB)", "ru": " ({mb} МБ)"},
    "voice_name": {"uz": "Ovozli xabar", "en": "The voice message", "ru": "Голосовое сообщение"},
    "room": {
        "uz": "“{name}” uzatilmadi: bitta xabar 40 MB gacha fayl oladi.",
        "en": "“{name}” wasn't passed on: one message takes up to 40 MB of files.",
        "ru": "«{name}» не передан: одно сообщение вмещает до 40 МБ файлов.",
    },
    "too_many": {
        "uz": "“{name}” uzatilmadi: bitta xabar 10 tagacha fayl oladi.",
        "en": "“{name}” wasn't passed on: one message takes up to 10 files.",
        "ru": "«{name}» не передан: одно сообщение вмещает до 10 файлов.",
    },
    "download_failed": {
        "uz": "“{name}” yuklab olinmadi: {error}",
        "en": "Couldn't download “{name}”: {error}",
        "ru": "Не удалось скачать «{name}»: {error}",
    },
    "widget": {
        "uz": "🧩 {title}\n\nBu interaktiv vidjet; uni faqat kompyuterdagi Dictator oynasi ko'rsata oladi.",
        "en": "🧩 {title}\n\nThis is an interactive widget; only the Dictator window on the computer can show it.",
        "ru": "🧩 {title}\n\nЭто интерактивный виджет; его может показать только окно Dictator на компьютере.",
    },
    "widget_default": {"uz": "Vidjet", "en": "A widget", "ru": "Виджет"},
    "group_only_owner": {
        "uz": "Buni faqat bot egasi tasdiqlay oladi.",
        "en": "Only the bot's owner can confirm this.",
        "ru": "Подтвердить это может только владелец бота.",
    },
    "answer_gone": {
        "uz": "Bu javob endi mavjud emas. Qaytadan so'rang.",
        "en": "This answer is no longer available. Ask again.",
        "ru": "Этот ответ больше недоступен. Спросите снова.",
    },
    "saved_toast": {"uz": "Bot chatida saqlandi.", "en": "Saved in the bot chat.", "ru": "Сохранено в чате бота."},
    "saved_button": {"uz": "✓ Saqlandi", "en": "✓ Saved", "ru": "✓ Сохранено"},
    "save_button": {"uz": "📌 Bot chatiga saqlash", "en": "📌 Save to bot chat", "ru": "📌 Сохранить в чат бота"},
    "saved_from": {"uz": "📌 “{title}” dan:\n\n{answer}", "en": "📌 From “{title}”:\n\n{answer}",
                   "ru": "📌 Из «{title}»:\n\n{answer}"},
    "full_in_dm": {"uz": "\n\nTo'liq javob bot chatida.", "en": "\n\nThe full answer is in the bot chat.",
                   "ru": "\n\nПолный ответ — в чате с ботом."},
    "ask_title": {"uz": "Dictator'dan so'rash", "en": "Ask Dictator", "ru": "Спросить Dictator"},
    "inline_private": {"uz": "🔒 Javob bot chatiga ketdi.", "en": "🔒 The answer went to the bot chat.",
                       "ru": "🔒 Ответ отправлен в чат с ботом."},
    "inline_private_dm": {
        "uz": "🔒 Inline savolingiz shaxsiy ma'lumot talab qildi, shuning uchun javob o'sha chatga joylanmadi:",
        "en": "🔒 Your inline question needed private data, so the answer wasn't posted in that chat:",
        "ru": "🔒 Ваш inline-вопрос потребовал личных данных, поэтому ответ не опубликован в том чате:",
    },
    "inline_failed": {"uz": "Dictator bunga javob bera olmadi.", "en": "Dictator couldn't answer this.",
                      "ru": "Dictator не смог ответить."},
    "cmd_ask": {"uz": "Agentdan bu chat kontekstida istalgan narsani so'rang",
                "en": "Ask the agent anything, with this chat as context",
                "ru": "Спросите агента о чём угодно в контексте этого чата"},
    "cmd_tldr": {"uz": "Chatning oxirgi xabarlarini qisqacha bayon qilish",
                 "en": "Summarize this chat's recent messages",
                 "ru": "Кратко изложить последние сообщения чата"},
    "cmd_draft": {"uz": "Bu chat uchun javob qoralamasi", "en": "Draft a reply for this chat",
                  "ru": "Черновик ответа для этого чата"},
    # UI errors
    "bad_token": {
        "uz": "Bu bot tokeniga o'xshamaydi. @BotFather yuborgan tokenni to'liq nusxalang, masalan 123456789:AA…",
        "en": "That doesn't look like a bot token. Copy the whole token @BotFather sent, like 123456789:AA…",
        "ru": "Это не похоже на токен бота. Скопируйте весь токен от @BotFather, например 123456789:AA…",
    },
    "need_token": {"uz": "Avval bot tokenini qo'shing.", "en": "Add the bot token first.",
                   "ru": "Сначала добавьте токен бота."},
    "already_owner": {"uz": "Bot allaqachon ulangan. Avval uni uzing.",
                      "en": "The bot is already paired. Unpair it first.",
                      "ru": "Бот уже привязан. Сначала отвяжите его."},
    "token_save_failed": {"uz": "Tokenni saqlab bo'lmadi: {error}", "en": "The token couldn't be saved: {error}",
                          "ru": "Не удалось сохранить токен: {error}"},
}


def translator(language: Callable[[], str]) -> Callable[..., str]:
    def tr(key: str, **kwargs: object) -> str:
        lang = language()
        table = _S[key]
        text = table.get(lang if lang in LANGUAGES else "uz", table["en"])
        return text.format(**kwargs) if kwargs else text

    return tr


def all_languages(key: str) -> dict[str, str]:
    return dict(_S[key])
