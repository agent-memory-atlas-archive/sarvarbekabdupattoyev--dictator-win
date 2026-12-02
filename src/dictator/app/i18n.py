"""UI strings: Uzbek (default), English, Russian. tr("key", **fmt); unknown keys fall back to English, then key."""
from __future__ import annotations

import locale

STRINGS: dict[str, dict[str, str]] = {
    "app.name": {"uz": "Dictator", "en": "Dictator", "ru": "Dictator"},
    "tray.open": {"uz": "Dictator'ni ochish", "en": "Open Dictator", "ru": "Открыть Dictator"},
    "tray.chat": {"uz": "Chat", "en": "Chat", "ru": "Чат"},
    "tray.start": {"uz": "Agentni ishga tushirish", "en": "Start the agent", "ru": "Запустить агента"},
    "tray.stop": {"uz": "Agentni to'xtatish", "en": "Stop the agent", "ru": "Остановить агента"},
    "tray.quit": {"uz": "Chiqish", "en": "Quit", "ru": "Выход"},
    "page.home": {"uz": "Bosh sahifa", "en": "Home", "ru": "Главная"},
    "page.chat": {"uz": "Chat", "en": "Chat", "ru": "Чат"},
    "page.model": {"uz": "Model", "en": "Model", "ru": "Модель"},
    "page.agent": {"uz": "Agent kompyuteri", "en": "Agent computer", "ru": "Компьютер агента"},
    "page.telegram": {"uz": "Telegram", "en": "Telegram", "ru": "Telegram"},
    "page.bot": {"uz": "Telegram bot", "en": "Telegram bot", "ru": "Telegram-бот"},
    "page.dictation": {"uz": "Diktovka", "en": "Dictation", "ru": "Диктовка"},
    "page.windows": {"uz": "Windows boshqaruvi", "en": "Windows control", "ru": "Управление Windows"},
    "page.memory": {"uz": "Xotira", "en": "Memory", "ru": "Память"},
    "page.secrets": {"uz": "Maxfiy kalitlar", "en": "Secrets", "ru": "Секреты"},
    "page.activity": {"uz": "Faoliyat jurnali", "en": "Activity", "ru": "Журнал"},
    "page.about": {"uz": "Dastur haqida", "en": "About", "ru": "О программе"},
    "phase.stopped": {"uz": "To'xtatilgan", "en": "Stopped", "ru": "Остановлен"},
    "phase.provisioning": {"uz": "Tayyorlanmoqda", "en": "Preparing", "ru": "Подготовка"},
    "phase.starting": {"uz": "Ishga tushmoqda", "en": "Starting", "ru": "Запуск"},
    "phase.ready": {"uz": "Tayyor", "en": "Ready", "ru": "Готов"},
    "phase.stopping": {"uz": "To'xtatilmoqda", "en": "Stopping", "ru": "Остановка"},
    "phase.failed": {"uz": "Xatolik", "en": "Failed", "ru": "Ошибка"},
    "btn.start": {"uz": "Ishga tushirish", "en": "Start", "ru": "Запустить"},
    "btn.stop": {"uz": "To'xtatish", "en": "Stop", "ru": "Остановить"},
    "btn.restart": {"uz": "Qayta ishga tushirish", "en": "Restart", "ru": "Перезапустить"},
    "btn.send": {"uz": "Yuborish", "en": "Send", "ru": "Отправить"},
    "btn.attach": {"uz": "Fayl", "en": "File", "ru": "Файл"},
    "btn.new_chat": {"uz": "Yangi suhbat", "en": "New chat", "ru": "Новый чат"},
    "btn.save": {"uz": "Saqlash", "en": "Save", "ru": "Сохранить"},
    "btn.add": {"uz": "Qo'shish", "en": "Add", "ru": "Добавить"},
    "btn.remove": {"uz": "O'chirish", "en": "Remove", "ru": "Удалить"},
    "btn.allow": {"uz": "Ruxsat berish", "en": "Allow", "ru": "Разрешить"},
    "btn.deny": {"uz": "Rad etish", "en": "Don't Allow", "ru": "Запретить"},
    "btn.reset_agent": {"uz": "Agentni tozalash", "en": "Reset the agent", "ru": "Сбросить агента"},
    "chk.always": {"uz": "Doim shunday javob berish", "en": "Always", "ru": "Всегда"},
    "home.title": {"uz": "Agentingizni sozlang", "en": "Set up your agent", "ru": "Настройте агента"},
    "home.step.model": {"uz": "Modelni tanlang va kalit kiriting", "en": "Choose a model and add a key",
                        "ru": "Выберите модель и добавьте ключ"},
    "home.step.agent": {"uz": "Agent kompyuterini tayyorlang", "en": "Prepare the agent's computer",
                        "ru": "Подготовьте компьютер агента"},
    "home.step.telegram": {"uz": "Telegram akkauntini ulang", "en": "Connect your Telegram account",
                           "ru": "Подключите аккаунт Telegram"},
    "home.step.bot": {"uz": "Telegram botni ulang (ixtiyoriy)", "en": "Connect a Telegram bot (optional)",
                      "ru": "Подключите Telegram-бота (необязательно)"},
    "chat.placeholder": {"uz": "Xabar yozing… (Enter — yuborish, Shift+Enter — yangi qator)",
                         "en": "Message… (Enter to send, Shift+Enter for a new line)",
                         "ru": "Сообщение… (Enter — отправить, Shift+Enter — новая строка)"},
    "chat.not_ready": {"uz": "Agent hali tayyor emas.", "en": "The agent isn't ready yet.",
                       "ru": "Агент ещё не готов."},
    "model.provider": {"uz": "Provayder", "en": "Provider", "ru": "Провайдер"},
    "model.model": {"uz": "Model", "en": "Model", "ru": "Модель"},
    "model.key": {"uz": "API kalit", "en": "API key", "ru": "API-ключ"},
    "model.key_saved": {"uz": "Kalit saqlangan (shifrlangan)", "en": "Key saved (encrypted)",
                        "ru": "Ключ сохранён (зашифрован)"},
    "model.base_url": {"uz": "Manzil (OpenAI-mos)", "en": "Base URL (OpenAI-compatible)",
                       "ru": "Адрес (совместимый с OpenAI)"},
    "agent.mode": {"uz": "Ishlash rejimi", "en": "Run mode", "ru": "Режим работы"},
    "agent.mode.native": {"uz": "To'liq boshqaruv (Windows'da)", "en": "Full control (on Windows)",
                          "ru": "Полный контроль (в Windows)"},
    "agent.mode.docker": {"uz": "Izolyatsiya (Docker)", "en": "Isolated (Docker)", "ru": "Изоляция (Docker)"},
    "agent.mode.native_warning": {
        "uz": "Bu rejimda agent kompyuteringizda siz kabi ishlaydi: dastur o'rnatadi, fayllarni o'zgartiradi, "
              "PowerShell buyruqlarini bajaradi. Begona xabarlarni o'qigan sessiyadagi xavfli amallar baribir "
              "sizdan so'raladi.",
        "en": "In this mode the agent acts on your PC as you: it can install programs, change files and run "
              "PowerShell. Risky actions after it read other people's messages still ask you first.",
        "ru": "В этом режиме агент работает на вашем ПК от вашего имени: устанавливает программы, меняет файлы, "
              "выполняет PowerShell. Рискованные действия после чтения чужих сообщений всё равно требуют "
              "подтверждения."},
    "agent.internet": {"uz": "Agentga internet", "en": "Internet for the agent", "ru": "Интернет для агента"},
    "agent.auto_approve": {"uz": "Buyruqlarni so'ramasdan bajarish", "en": "Run commands without asking",
                           "ru": "Выполнять команды без подтверждения"},
    "agent.cpus": {"uz": "Protsessorlar", "en": "CPUs", "ru": "Процессоры"},
    "agent.memory": {"uz": "Xotira (MB)", "en": "Memory (MB)", "ru": "Память (МБ)"},
    "agent.restart_needed": {"uz": "O'zgarish agent qayta ishga tushganda kuchga kiradi.",
                             "en": "Takes effect when the agent restarts.",
                             "ru": "Вступит в силу после перезапуска агента."},
    "secrets.hint": {"uz": "Agent kalitlarni nomi bilan so'raydi; qiymatlar faqat shu yerda kiritiladi va chatga "
                           "hech qachon chiqmaydi.",
                     "en": "The agent asks for keys by name; values are typed only here and never go through "
                           "the chat.",
                     "ru": "Агент запрашивает ключи по имени; значения вводятся только здесь и никогда не "
                           "попадают в чат."},
    "secrets.name": {"uz": "Nomi (masalan GITHUB_TOKEN)", "en": "Name (e.g. GITHUB_TOKEN)",
                     "ru": "Имя (например GITHUB_TOKEN)"},
    "secrets.value": {"uz": "Qiymati", "en": "Value", "ru": "Значение"},
    "area.unavailable": {"uz": "Bu bo'lim hali o'rnatilmagan.", "en": "This part isn't installed yet.",
                         "ru": "Этот раздел ещё не установлен."},
    "approve.title": {"uz": "Dictator ruxsat so'rayapti", "en": "Dictator asks for permission",
                      "ru": "Dictator запрашивает разрешение"},
    "loosen.confirm": {"uz": "Bu xavfsizlikni kamaytiradi. Davom etasizmi?",
                       "en": "This loosens security. Continue?", "ru": "Это снижает защиту. Продолжить?"},
    "about.text": {
        "uz": "Dictator for Windows — Telegram'ning macOS uchun Dictator dasturining Windows versiyasi. Agent "
              "(Hermes) kompyuteringizda yoki izolyatsiyalangan Docker konteynerida ishlaydi; model kaliti faqat "
              "Dictator proksisida qo'shiladi.",
        "en": "Dictator for Windows — a Windows port of Telegram's Dictator for macOS. The agent (Hermes) runs on "
              "your PC or in an isolated Docker container; the model key is added only by Dictator's proxy.",
        "ru": "Dictator for Windows — порт Dictator для macOS от Telegram. Агент (Hermes) работает на вашем ПК или "
              "в изолированном контейнере Docker; ключ модели добавляет только прокси Dictator."},
}

# Area settings pages (app/pages)
STRINGS.update({
    "ui.saved": {"uz": "Saqlandi.", "en": "Saved.", "ru": "Сохранено."},
    "ui.refresh": {"uz": "Yangilash", "en": "Refresh", "ru": "Обновить"},
    "ui.loop_not_running": {"uz": "Dictator hali ishga tushmagan, birozdan so'ng qayta urinib ko'ring.",
                            "en": "Dictator hasn't finished starting; try again in a moment.",
                            "ru": "Dictator ещё запускается; попробуйте чуть позже."},
    "rule.allow": {"uz": "Ruxsat", "en": "Allow", "ru": "Разрешить"},
    "rule.confirm": {"uz": "So'rash", "en": "Ask", "ru": "Спрашивать"},
    "rule.deny": {"uz": "Hech qachon", "en": "Never", "ru": "Никогда"},
    # Telegram
    "tg.tab.account": {"uz": "Akkaunt", "en": "Account", "ru": "Аккаунт"},
    "tg.tab.permissions": {"uz": "Ruxsatlar", "en": "Permissions", "ru": "Разрешения"},
    "tg.tab.activity": {"uz": "Agent nima qildi", "en": "Agent activity", "ru": "Действия агента"},
    "tg.state.no_api": {"uz": "Avval api_id va api_hash kiriting", "en": "Enter api_id and api_hash first",
                        "ru": "Сначала введите api_id и api_hash"},
    "tg.state.signed_out": {"uz": "Telegram akkaunti ulanmagan", "en": "No Telegram account signed in",
                            "ru": "Аккаунт Telegram не подключён"},
    "tg.state.code_sent": {"uz": "Kod yuborildi", "en": "Code sent", "ru": "Код отправлен"},
    "tg.state.password_needed": {"uz": "Ikki bosqichli parol kerak", "en": "Two-step password needed",
                                 "ru": "Нужен пароль двухэтапной проверки"},
    "tg.state.qr_waiting": {"uz": "QR kod skanerlanishi kutilmoqda", "en": "Waiting for the QR code scan",
                            "ru": "Ожидание сканирования QR-кода"},
    "tg.state.ready": {"uz": "Telegram ulangan", "en": "Telegram connected", "ru": "Telegram подключён"},
    "tg.api.title": {"uz": "Telegram API kaliti", "en": "Telegram API key", "ru": "Ключ Telegram API"},
    "tg.api.hint": {
        "uz": "Dictator Telegram'ga sizning nomingizdan ulanishi uchun <b>api_id</b> va <b>api_hash</b> kerak. "
              "Ularni <a href='https://my.telegram.org'>my.telegram.org</a> saytida olasiz: telefon raqamingiz "
              "bilan kiring → «API development tools» → ilova yarating (nomi va tavsifi ixtiyoriy) → chiqqan "
              "api_id va api_hash ni shu yerga yozing. Ular faqat shu kompyuterda shifrlangan holda saqlanadi.",
        "en": "Dictator needs an <b>api_id</b> and <b>api_hash</b> to connect to Telegram as you. Get them at "
              "<a href='https://my.telegram.org'>my.telegram.org</a>: sign in with your phone number → "
              "\"API development tools\" → create an app (any name) → copy api_id and api_hash here. They are "
              "stored encrypted on this PC only.",
        "ru": "Чтобы Dictator подключился к Telegram от вашего имени, нужны <b>api_id</b> и <b>api_hash</b>. "
              "Получите их на <a href='https://my.telegram.org'>my.telegram.org</a>: войдите по номеру телефона → "
              "«API development tools» → создайте приложение (любое название) → скопируйте api_id и api_hash "
              "сюда. Они хранятся в зашифрованном виде только на этом ПК."},
    "tg.api.saved": {"uz": "saqlangan (shifrlangan)", "en": "saved (encrypted)", "ru": "сохранён (зашифрован)"},
    "tg.login.title": {"uz": "Telegram'ga kirish", "en": "Sign in to Telegram", "ru": "Вход в Telegram"},
    "tg.login.hint": {
        "uz": "Kirish kodi Telegram ilovangizga keladi. Kodni va (bo'lsa) ikki bosqichli parolni faqat shu "
              "oynaga o'zingiz yozasiz — ular agentga, chatga yoki jurnalga hech qachon tushmaydi.",
        "en": "The login code arrives in your Telegram app. You type the code and (if set) your two-step password "
              "only in this window — they never reach the agent, the chat or the log.",
        "ru": "Код входа придёт в ваше приложение Telegram. Код и (если есть) пароль двухэтапной проверки вы "
              "вводите только в этом окне — они никогда не попадают к агенту, в чат или в журнал."},
    "tg.login.phone": {"uz": "Telefon:", "en": "Phone:", "ru": "Телефон:"},
    "tg.login.send_code": {"uz": "Kod yuborish", "en": "Send code", "ru": "Отправить код"},
    "tg.login.qr": {"uz": "QR kod bilan kirish", "en": "Sign in with a QR code", "ru": "Войти по QR-коду"},
    "tg.login.code": {"uz": "Kod:", "en": "Code:", "ru": "Код:"},
    "tg.login.confirm": {"uz": "Tasdiqlash", "en": "Confirm", "ru": "Подтвердить"},
    "tg.login.password": {"uz": "Parol:", "en": "Password:", "ru": "Пароль:"},
    "tg.login.sign_in": {"uz": "Kirish", "en": "Sign in", "ru": "Войти"},
    "tg.login.qr_hint": {
        "uz": "Telefoningizda Telegram → Sozlamalar → Qurilmalar → «Qurilmani ulash» ni bosing va shu kodni "
              "skanerlang.",
        "en": "On your phone open Telegram → Settings → Devices → \"Link Desktop Device\" and scan this code.",
        "ru": "На телефоне откройте Telegram → Настройки → Устройства → «Подключить устройство» и отсканируйте "
              "этот код."},
    "tg.login.qr_no_image": {
        "uz": "QR rasm uchun «qrcode» paketi o'rnatilmagan. Bu havolani QR kodga aylantirib skanerlang:",
        "en": "The \"qrcode\" package isn't installed, so here is the link to turn into a QR code and scan:",
        "ru": "Пакет «qrcode» не установлен; превратите эту ссылку в QR-код и отсканируйте:"},
    "tg.login.qr_refresh": {"uz": "Yangi QR kod", "en": "New QR code", "ru": "Новый QR-код"},
    "tg.login.cancel": {"uz": "Bekor qilish", "en": "Cancel", "ru": "Отмена"},
    "tg.ready.title": {"uz": "Ulangan akkaunt", "en": "Signed-in account", "ru": "Подключённый аккаунт"},
    "tg.ready.as": {"uz": "Kirilgan: <b>{name}</b>", "en": "Signed in as <b>{name}</b>",
                    "ru": "Вход выполнен: <b>{name}</b>"},
    "tg.ready.logout": {"uz": "Chiqish", "en": "Sign out", "ru": "Выйти"},
    "tg.ready.logout_confirm": {
        "uz": "Bu sessiya Telegram'da yakunlanadi va agent akkauntingizdan foydalana olmaydi. Chiqasizmi?",
        "en": "This ends the session at Telegram and the agent can no longer use your account. Sign out?",
        "ru": "Сессия в Telegram будет завершена, и агент больше не сможет пользоваться аккаунтом. Выйти?"},
    "tg.perm.enabled": {"uz": "Agent Telegram'da amal bajara oladi", "en": "The agent may act in Telegram",
                        "ru": "Агент может действовать в Telegram"},
    "tg.perm.full": {"uz": "To'liq ruxsat (Full Access)", "en": "Full Access", "ru": "Полный доступ"},
    "tg.perm.full_hint": {
        "uz": "To'liq ruxsatda «So'rash» qoidali amallar sizdan so'ramasdan bajariladi. Eng xavfli amallar, "
              "avtomatik (hook, jadval) yozuvlar va ko'p narsaga tegadigan amallar baribir so'raladi.",
        "en": "With Full Access, actions set to Ask run without asking. The riskiest actions, writes made by hooks "
              "or schedules, and actions that touch many items still ask.",
        "ru": "При полном доступе действия с правилом «Спрашивать» выполняются без вопроса. Самые рискованные "
              "действия, записи из хуков и расписаний и массовые действия всё равно спрашивают."},
    "tg.perm.max_messages": {"uz": "Bir martada o'qiladigan xabarlar:", "en": "Messages read at once:",
                             "ru": "Сообщений за один раз:"},
    "tg.perm.actions": {"uz": "Amallar bo'yicha qoidalar", "en": "Rules per action", "ru": "Правила по действиям"},
    "tg.perm.search": {"uz": "Amalni qidirish…", "en": "Search actions…", "ru": "Поиск действия…"},
    "tg.perm.action": {"uz": "Amal", "en": "Action", "ru": "Действие"},
    "tg.perm.rule": {"uz": "Qoida", "en": "Rule", "ru": "Правило"},
    "tg.perm.other": {"uz": "Boshqa", "en": "Other", "ru": "Другое"},
    "tg.perm.set_selected": {"uz": "Tanlanganlarga:", "en": "Set selected to:", "ru": "Для выбранных:"},
    "tg.perm.select_first": {"uz": "Avval ro'yxatdan amal yoki guruhni tanlang.",
                             "en": "Select an action or a group first.",
                             "ru": "Сначала выберите действие или группу."},
    "tg.perm.blocked": {"uz": "Agentdan yopilgan chatlar", "en": "Chats blocked for the agent",
                        "ru": "Чаты, закрытые для агента"},
    "tg.perm.blocked_hint": {"uz": "Agent bu chatlarni o'qiy olmaydi va ularga yoza olmaydi.",
                             "en": "The agent can't read or write these chats.",
                             "ru": "Агент не может читать эти чаты и писать в них."},
    "tg.perm.block": {"uz": "Chatni yopish", "en": "Block a chat", "ru": "Закрыть чат"},
    "tg.perm.block_prompt": {"uz": "Chat ID yoki @username:", "en": "Chat id or @username:",
                             "ru": "ID чата или @username:"},
    "tg.perm.unblock": {"uz": "Ochish", "en": "Unblock", "ru": "Открыть"},
    "tg.act.hint": {"uz": "Agent Telegram'da nima qilgani (eng yangisi tepada).",
                    "en": "What the agent did in Telegram (newest first).",
                    "ru": "Что агент делал в Telegram (новые сверху)."},
    "tg.act.time": {"uz": "Vaqt", "en": "Time", "ru": "Время"},
    "tg.act.chat": {"uz": "Chat", "en": "Chat", "ru": "Чат"},
    "tg.act.outcome": {"uz": "Natija", "en": "Outcome", "ru": "Итог"},
    "tg.act.detail": {"uz": "Tafsilot", "en": "Details", "ru": "Подробности"},
    "tg.act.count": {"uz": "Jami: {n}", "en": "Total: {n}", "ru": "Всего: {n}"},
    "tg.act.empty": {"uz": "Hozircha hech narsa yo'q.", "en": "Nothing yet.", "ru": "Пока ничего."},
    "tg.act.clear": {"uz": "Tozalash", "en": "Clear", "ru": "Очистить"},
    "tg.act.clear_confirm": {"uz": "Faoliyat ro'yxati o'chiriladi. Davom etasizmi?",
                             "en": "Clear the activity list?", "ru": "Очистить список действий?"},
    "tg.act.bot_ignored": {"uz": "Botga begona yozdi", "en": "Stranger wrote to the bot",
                           "ru": "Боту написал посторонний"},
    "tg.outcome.done": {"uz": "Bajarildi", "en": "Done", "ru": "Выполнено"},
    "tg.outcome.declined": {"uz": "Rad etildi", "en": "Declined", "ru": "Отклонено"},
    "tg.outcome.blocked": {"uz": "To'sildi", "en": "Blocked", "ru": "Заблокировано"},
    "tg.outcome.failed": {"uz": "Xato", "en": "Failed", "ru": "Ошибка"},
    # Bot
    "bot.hint": {
        "uz": "Bot orqali Dictator'ga telefoningizdan yozasiz. Bot yaratish: Telegram'da "
              "<a href='https://t.me/BotFather'>@BotFather</a> ni oching → <b>/newbot</b> yuboring → botga nom "
              "bering → «bot» bilan tugaydigan username tanlang → BotFather bergan tokenni shu yerga qo'ying. "
              "Bot faqat siz bilan gaplashadi: quyidagi kod bilan uni o'zingizga ulaysiz.",
        "en": "The bot lets you message Dictator from your phone. To create one, open "
              "<a href='https://t.me/BotFather'>@BotFather</a> in Telegram → send <b>/newbot</b> → pick a name and a "
              "username ending in \"bot\" → paste the token BotFather gives you here. The bot talks only to you: "
              "pair it with the code below.",
        "ru": "Через бота вы пишете Dictator с телефона. Создание: откройте в Telegram "
              "<a href='https://t.me/BotFather'>@BotFather</a> → отправьте <b>/newbot</b> → задайте имя и username, "
              "оканчивающийся на «bot» → вставьте сюда токен от BotFather. Бот общается только с вами: привяжите "
              "его кодом ниже."},
    "bot.state.off": {"uz": "Bot o'chiq", "en": "Bot is off", "ru": "Бот выключен"},
    "bot.state.validating": {"uz": "Token tekshirilmoqda…", "en": "Checking the token…",
                             "ru": "Проверка токена…"},
    "bot.state.polling": {"uz": "Bot ishlayapti", "en": "Bot is running", "ru": "Бот работает"},
    "bot.state.backoff": {"uz": "Ulanib bo'lmadi, qayta urinilmoqda", "en": "Couldn't connect, retrying",
                          "ru": "Не удалось подключиться, повтор"},
    "bot.state.failed": {"uz": "Bot to'xtadi", "en": "Bot stopped", "ru": "Бот остановлен"},
    "bot.no_token": {"uz": "Bot tokeni kiritilmagan", "en": "No bot token yet", "ru": "Токен бота не задан"},
    "bot.busy": {"uz": "javob yozmoqda", "en": "replying", "ru": "отвечает"},
    "bot.conflict": {"uz": "Shu token bilan boshqa dastur ham ishlayapti (bir vaqtda faqat bittasi mumkin).",
                     "en": "Another program is polling with this token (only one can at a time).",
                     "ru": "С этим токеном работает другая программа (одновременно можно только одной)."},
    "bot.token.title": {"uz": "Bot tokeni", "en": "Bot token", "ru": "Токен бота"},
    "bot.token.hint": {"uz": "Token parol kabi: uni hech kimga bermang. U shifrlangan holda saqlanadi.",
                       "en": "The token is like a password: don't share it. It is stored encrypted.",
                       "ru": "Токен — как пароль: никому его не передавайте. Он хранится в зашифрованном виде."},
    "bot.token.saved": {"uz": "Token saqlangan (shifrlangan)", "en": "Token saved (encrypted)",
                        "ru": "Токен сохранён (зашифрован)"},
    "bot.token.saved_note": {"uz": "Token saqlandi.", "en": "Token saved.", "ru": "Токен сохранён."},
    "bot.token.remove": {"uz": "Tokenni o'chirish", "en": "Remove token", "ru": "Удалить токен"},
    "bot.token.remove_confirm": {"uz": "Token va bot ulanishi o'chiriladi. Davom etasizmi?",
                                 "en": "Remove the token and the pairing?", "ru": "Удалить токен и привязку?"},
    "bot.token.removed": {"uz": "Token o'chirildi.", "en": "Token removed.", "ru": "Токен удалён."},
    "bot.enabled": {"uz": "Botni yoqish", "en": "Turn the bot on", "ru": "Включить бота"},
    "bot.pair.title": {"uz": "Botni o'zingizga ulash", "en": "Pair the bot with you", "ru": "Привязка бота"},
    "bot.pair.none": {"uz": "Bot hali hech kimga ulanmagan.", "en": "The bot isn't paired yet.",
                      "ru": "Бот ещё ни к кому не привязан."},
    "bot.pair.owner": {"uz": "Bot egasi: <b>{owner}</b>", "en": "Paired with <b>{owner}</b>",
                       "ru": "Владелец бота: <b>{owner}</b>"},
    "bot.pair.burned": {"uz": "Kod juda ko'p noto'g'ri kiritildi va bekor qilindi. Yangi kod oling.",
                        "en": "Too many wrong attempts cancelled the code. Get a new one.",
                        "ru": "Код отменён из-за неверных попыток. Получите новый."},
    "bot.pair.start": {"uz": "Ulash kodini olish", "en": "Get a pairing code", "ru": "Получить код привязки"},
    "bot.pair.instructions": {"uz": "Botingizga ({bot}) 10 daqiqa ichida <b>/pair {code}</b> deb yozing.",
                              "en": "Send <b>/pair {code}</b> to your bot ({bot}) within 10 minutes.",
                              "ru": "Отправьте <b>/pair {code}</b> своему боту ({bot}) в течение 10 минут."},
    "bot.pair.left": {"uz": "Qolgan vaqt: {time}", "en": "Time left: {time}", "ru": "Осталось: {time}"},
    "bot.pair.not_running": {"uz": "Kod ishlashi uchun bot yoqilgan bo'lishi kerak.",
                             "en": "The bot must be on for the code to work.",
                             "ru": "Чтобы код сработал, бот должен быть включён."},
    "bot.your_bot": {"uz": "botingiz", "en": "your bot", "ru": "ваш бот"},
    "bot.pair.cancel": {"uz": "Kodni bekor qilish", "en": "Cancel the code", "ru": "Отменить код"},
    "bot.pair.unpair": {"uz": "Ulanishni uzish", "en": "Unpair", "ru": "Отвязать"},
    "bot.pair.unpair_confirm": {"uz": "Bot egasidan uziladi. Davom etasizmi?",
                                "en": "Unpair the bot from its owner?", "ru": "Отвязать бота от владельца?"},
    "bot.pair.unpaired": {"uz": "Ulanish uzildi.", "en": "Unpaired.", "ru": "Бот отвязан."},
    "bot.webhook.text": {"uz": "Botda webhook o'rnatilgan ({url}), shuning uchun Dictator xabarlarni ololmaydi.",
                         "en": "The bot has a webhook ({url}), so Dictator can't receive messages.",
                         "ru": "У бота настроен webhook ({url}), поэтому Dictator не получает сообщения."},
    "bot.webhook.remove": {"uz": "Webhookni o'chirish", "en": "Remove the webhook", "ru": "Удалить webhook"},
    "bot.webhook.confirm": {"uz": "Webhook o'chirilsa, uni o'rnatgan boshqa xizmat xabar olmay qoladi. Davom "
                                  "etasizmi?",
                            "en": "Whatever set the webhook stops receiving messages. Remove it?",
                            "ru": "Сервис, установивший webhook, перестанет получать сообщения. Удалить?"},
    "bot.security.title": {"uz": "Botga yozgan begonalar", "en": "Strangers who wrote to the bot",
                           "ru": "Посторонние, писавшие боту"},
    "bot.security.hint": {"uz": "Bot ularga javob bermaydi; bu ro'yxat faqat siz bilishingiz uchun.",
                          "en": "The bot ignores them; this list is just for you to know.",
                          "ru": "Бот им не отвечает; список — только для вашего сведения."},
    "bot.security.who": {"uz": "Kim", "en": "Who", "ru": "Кто"},
    "bot.security.empty": {"uz": "Hech kim yo'q", "en": "Nobody", "ru": "Никого"},
    # Dictation
    "dict.hint": {
        "uz": "Tugmalar birikmasini bosib turing, gapiring — matn kursor turgan joyga yoziladi. Nutq shu "
              "kompyuterda (Whisper) matnga aylantiriladi.",
        "en": "Hold the shortcut and speak — the text is typed where the cursor is. Speech is transcribed on "
              "this PC (Whisper).",
        "ru": "Удерживайте сочетание клавиш и говорите — текст появится там, где курсор. Речь распознаётся на "
              "этом ПК (Whisper)."},
    "dict.enabled": {"uz": "Diktovkani yoqish", "en": "Turn dictation on", "ru": "Включить диктовку"},
    "dict.state.off": {"uz": "Diktovka o'chiq", "en": "Dictation is off", "ru": "Диктовка выключена"},
    "dict.last": {"uz": "Oxirgi matn", "en": "Last text", "ru": "Последний текст"},
    "dict.shortcut.title": {"uz": "Tugmalar va rejim", "en": "Shortcut and mode", "ru": "Клавиши и режим"},
    "dict.shortcut.label": {"uz": "Tugmalar birikmasi", "en": "Shortcut", "ru": "Сочетание клавиш"},
    "dict.shortcut.preset": {"uz": "Tayyorlaridan…", "en": "Presets…", "ru": "Готовые…"},
    "dict.shortcut.record": {"uz": "Yangisini yozib olish", "en": "Record a new one", "ru": "Записать новое"},
    "dict.shortcut.cancel": {"uz": "Bekor qilish", "en": "Cancel", "ru": "Отмена"},
    "dict.shortcut.recording": {"uz": "Yangi tugmalar birikmasini bosing (Esc — bekor qilish)…",
                                "en": "Press the new shortcut (Esc cancels)…",
                                "ru": "Нажмите новое сочетание (Esc — отмена)…"},
    "dict.shortcut.holding": {"uz": "Bosilgan: {keys} — qo'yib yuboring yoki tugma qo'shing",
                              "en": "Holding {keys} — release, or add a key",
                              "ru": "Нажато: {keys} — отпустите или добавьте клавишу"},
    "dict.shortcut.recorded": {"uz": "Yangi birikma: {keys}", "en": "New shortcut: {keys}",
                               "ru": "Новое сочетание: {keys}"},
    "dict.shortcut.cancelled": {"uz": "Bekor qilindi.", "en": "Cancelled.", "ru": "Отменено."},
    "dict.shortcut.timeout": {"uz": "Vaqt tugadi, birikma o'zgarmadi.",
                              "en": "Timed out; the shortcut didn't change.",
                              "ru": "Время вышло; сочетание не изменилось."},
    "dict.shortcut.need_on": {"uz": "Yozib olish uchun avval diktovkani yoqing (yoki tayyorlaridan tanlang).",
                              "en": "Turn dictation on to record (or pick a preset).",
                              "ru": "Чтобы записать, включите диктовку (или выберите готовое)."},
    "dict.mode": {"uz": "Rejim", "en": "Mode", "ru": "Режим"},
    "dict.mode.holdOrDoubleTap": {"uz": "Bosib turish yoki ikki marta bosish (qo'l bo'sh)",
                                  "en": "Hold, or double-tap for hands-free",
                                  "ru": "Удерживать или дважды нажать (без рук)"},
    "dict.mode.hold": {"uz": "Faqat bosib turish", "en": "Hold only", "ru": "Только удерживать"},
    "dict.mode.tap": {"uz": "Bir marta bosib yoqish / o'chirish", "en": "Tap to start / stop",
                      "ru": "Нажать для старта / остановки"},
    "dict.mode.doubleTap": {"uz": "Ikki marta bosish", "en": "Double-tap", "ru": "Двойное нажатие"},
    "dict.engine.title": {"uz": "Nutqni tanish", "en": "Speech recognition", "ru": "Распознавание речи"},
    "dict.engine": {"uz": "Usul", "en": "Engine", "ru": "Движок"},
    "dict.engine.automatic": {"uz": "Avtomatik", "en": "Automatic", "ru": "Автоматически"},
    "dict.engine.whisper": {"uz": "Whisper (shu kompyuterda)", "en": "Whisper (on this PC)",
                            "ru": "Whisper (на этом ПК)"},
    "dict.engine.external": {"uz": "Tashqi xizmat", "en": "External service", "ru": "Внешний сервис"},
    "dict.model": {"uz": "Model hajmi", "en": "Model size", "ru": "Размер модели"},
    "dict.model.auto": {"uz": "Avtomatik (GPU'da katta, CPU'da small)",
                        "en": "Automatic (large on GPU, small on CPU)",
                        "ru": "Автоматически (большая на GPU, small на CPU)"},
    "dict.device": {"uz": "Qurilma", "en": "Device", "ru": "Устройство"},
    "dict.device.auto": {"uz": "Avtomatik", "en": "Automatic", "ru": "Автоматически"},
    "dict.device.cpu": {"uz": "Protsessor (CPU)", "en": "Processor (CPU)", "ru": "Процессор (CPU)"},
    "dict.device.cuda": {"uz": "Videokarta (CUDA)", "en": "Graphics card (CUDA)", "ru": "Видеокарта (CUDA)"},
    "dict.lang.main": {"uz": "Til", "en": "Language", "ru": "Язык"},
    "dict.lang.auto": {"uz": "Avtomatik aniqlash", "en": "Detect automatically",
                       "ru": "Определять автоматически"},
    "dict.lang.extra": {"uz": "Gapiradigan tillar", "en": "Languages you speak",
                        "ru": "Языки, на которых говорите"},
    "dict.lang.hint": {"uz": "Avtomatik aniqlash shu tillar orasidan tanlaydi.",
                       "en": "Automatic detection chooses among these languages.",
                       "ru": "Автоопределение выбирает среди этих языков."},
    "dict.paste.title": {"uz": "Matnni qo'yish", "en": "Inserting the text", "ru": "Вставка текста"},
    "dict.paste.restore": {"uz": "Qo'ygandan keyin buferni avvalgi holiga qaytarish",
                           "en": "Restore the clipboard after pasting",
                           "ru": "Восстанавливать буфер после вставки"},
    "dict.paste.copy_only": {"uz": "Faqat nusxalash (o'zim Ctrl+V bosaman)", "en": "Copy only (I press Ctrl+V)",
                             "ru": "Только копировать (нажму Ctrl+V сам)"},
    "dict.paste.live_preview": {"uz": "Gapirayotganda matnni oldindan ko'rsatish",
                                "en": "Show a live preview while I speak",
                                "ru": "Показывать текст во время речи"},
    "dict.paste.sounds": {"uz": "Boshlash / tugatish ovozlari", "en": "Start / stop sounds",
                          "ru": "Звуки начала / окончания"},
    "dict.paste.mute": {"uz": "Gapirganda boshqa ovozlarni o'chirish", "en": "Mute other audio while I speak",
                        "ru": "Приглушать другие звуки во время речи"},
    "dict.cleanup": {"uz": "Matnni model bilan tozalash", "en": "Clean up the text with the model",
                     "ru": "Очищать текст моделью"},
    "dict.cleanup.hint": {
        "uz": "Tinish belgilari, «ee»/«hmm» va takrorlarni model tuzatadi. Buning uchun matn tanlangan modelga "
              "yuboriladi; parol maydonlarida hech qachon ishlamaydi.",
        "en": "The model fixes punctuation, fillers and repeats. The text is sent to your chosen model for this; "
              "never in password fields.",
        "ru": "Модель исправляет пунктуацию, слова-паразиты и повторы. Для этого текст отправляется выбранной "
              "модели; в полях пароля — никогда."},
    "dict.hud": {"uz": "Indikator:", "en": "Indicator:", "ru": "Индикатор:"},
    "dict.hud.top": {"uz": "Ekran tepasida", "en": "Top of the screen", "ru": "Вверху экрана"},
    "dict.hud.bottom": {"uz": "Ekran pastida", "en": "Bottom of the screen", "ru": "Внизу экрана"},
    "dict.hud.hidden": {"uz": "Ko'rsatmaslik", "en": "Hidden", "ru": "Не показывать"},
    "dict.test.title": {"uz": "Mikrofon va sinov", "en": "Microphone and a test", "ru": "Микрофон и проверка"},
    "dict.mic.check": {"uz": "Mikrofonni tekshirish", "en": "Check the microphone", "ru": "Проверить микрофон"},
    "dict.mic.checking": {"uz": "Tekshirilmoqda (1 soniya)…", "en": "Checking (1 second)…",
                          "ru": "Проверка (1 секунда)…"},
    "dict.mic.open_settings": {"uz": "Windows sozlamalarini ochish", "en": "Open Windows settings",
                               "ru": "Открыть настройки Windows"},
    "dict.test.hint": {"uz": "«Sinab ko'rish» ni bosing, gapiring, so'ng «To'xtatish» ni bosing — matn shu "
                             "maydonga yoziladi.",
                       "en": "Press Try it, speak, then press Stop — the text lands in this box.",
                       "ru": "Нажмите «Попробовать», говорите, затем «Остановить» — текст появится в этом поле."},
    "dict.test.placeholder": {"uz": "Sinov matni shu yerga yoziladi", "en": "The test text appears here",
                              "ru": "Здесь появится тестовый текст"},
    "dict.test.start": {"uz": "Sinab ko'rish", "en": "Try it", "ru": "Попробовать"},
    "dict.test.stop": {"uz": "To'xtatish", "en": "Stop", "ru": "Остановить"},
    # Windows
    "win.hint": {"uz": "Agent Windows'da nimalarni qila olishi. «So'rash» — har safar sizdan ruxsat so'raladi.",
                 "en": "What the agent may do on Windows. Ask means it asks you every time.",
                 "ru": "Что агент может делать в Windows. «Спрашивать» — каждый раз спросит вас."},
    "win.perm.title": {"uz": "Agent amallari", "en": "Agent actions", "ru": "Действия агента"},
    "win.perm.enabled": {"uz": "Agent Windows amallaridan foydalana oladi",
                         "en": "The agent may use Windows actions",
                         "ru": "Агент может использовать действия Windows"},
    "win.perm.data_drives": {"uz": "Boshqa disklardagi fayllarga ham ruxsat (D:\\ va h.k.)",
                             "en": "Also allow files on other drives (D:\\ etc.)",
                             "ru": "Разрешить файлы и на других дисках (D:\\ и т. д.)"},
    "win.perm.reset": {"uz": "Standart holatga qaytarish", "en": "Reset to defaults", "ru": "Сбросить"},
    "win.perm.reset_confirm": {"uz": "Barcha qoidalar standart holatga qaytariladi. Davom etasizmi?",
                               "en": "Reset all rules to their defaults?", "ru": "Сбросить все правила?"},
    "win.script.show_notification": {"uz": "Bildirishnoma ko'rsatish", "en": "Show a notification",
                                     "ru": "Показать уведомление"},
    "win.script.set_volume": {"uz": "Ovoz balandligini o'zgartirish", "en": "Change the volume",
                              "ru": "Изменить громкость"},
    "win.script.add_reminder": {"uz": "Eslatma qo'shish", "en": "Add a reminder", "ru": "Добавить напоминание"},
    "win.script.create_note": {"uz": "Qayd yaratish", "en": "Create a note", "ru": "Создать заметку"},
    "win.script.today_events": {"uz": "Bugungi tadbirlarni o'qish", "en": "Read today's events",
                                "ru": "Прочитать события на сегодня"},
    "win.script.open_link": {"uz": "Havolani ochish", "en": "Open a link", "ru": "Открыть ссылку"},
    "win.script.run_powershell": {"uz": "PowerShell buyruqlari", "en": "PowerShell commands",
                                  "ru": "Команды PowerShell"},
    "win.script.inspect_windows_apps": {"uz": "Ilovalar oynalarini ko'rish", "en": "Look at app windows",
                                        "ru": "Смотреть окна приложений"},
    "win.script.operate_windows_apps": {"uz": "Ilovalarni boshqarish (bosish, yozish)",
                                        "en": "Operate apps (click, type)",
                                        "ru": "Управлять приложениями (нажатия, ввод)"},
    "win.system.title": {"uz": "Tizim", "en": "System", "ru": "Система"},
    "win.login": {"uz": "Windows'ga kirganda Dictator'ni ochish", "en": "Open Dictator when I sign in to Windows",
                  "ru": "Открывать Dictator при входе в Windows"},
    "win.login.blocked": {"uz": "Windows sozlamalarida o'chirilgan. <a href='#'>Ishga tushish sozlamalarini "
                                "ochish</a>",
                          "en": "Turned off in Windows settings. <a href='#'>Open Startup apps</a>",
                          "ru": "Отключено в настройках Windows. <a href='#'>Открыть автозагрузку</a>"},
    "win.keep_awake": {"uz": "Kompyuterni uyquga ketkazmaslik", "en": "Keep the PC awake",
                       "ru": "Не давать компьютеру засыпать"},
    "win.keep_awake.hint": {"uz": "Agent telefoningizdan kelgan xabarlarga javob bera olishi uchun.",
                            "en": "So the agent can answer messages from your phone.",
                            "ru": "Чтобы агент мог отвечать на сообщения с телефона."},
    "win.toast.test": {"uz": "Sinov bildirishnomasi", "en": "Test notification", "ru": "Тестовое уведомление"},
    "win.toast.text": {"uz": "Bildirishnomalar ishlayapti.", "en": "Notifications work.",
                       "ru": "Уведомления работают."},
    "win.toast.sent": {"uz": "Bildirishnoma yuborildi.", "en": "Notification sent.",
                       "ru": "Уведомление отправлено."},
    "win.toast.failed": {"uz": "Bildirishnoma ko'rsatilmadi: {error}", "en": "Couldn't show it: {error}",
                         "ru": "Не удалось показать: {error}"},
    "win.forget_apps": {"uz": "Ruxsat berilgan ilovalarni unutish", "en": "Forget approved apps",
                        "ru": "Забыть разрешённые приложения"},
    "win.forget_apps.done": {"uz": "Agent ilovalardan foydalanishdan oldin yana so'raydi.",
                             "en": "The agent will ask again before using apps.",
                             "ru": "Агент снова спросит перед использованием приложений."},
    # Memory
    "mem.hint": {"uz": "Dictator siz haqingizda eslab qolgan narsalar. Barcha chatlar va agentlar shu xotiradan "
                       "foydalanadi; u faqat shu kompyuterda saqlanadi.",
                 "en": "What Dictator remembers about you. All chats and agents share this memory; it stays on "
                       "this PC.",
                 "ru": "Что Dictator помнит о вас. Эту память используют все чаты и агенты; она хранится на "
                       "этом ПК."},
    "mem.search": {"uz": "Qidirish…", "en": "Search…", "ru": "Поиск…"},
    "mem.text": {"uz": "Matn", "en": "Text", "ru": "Текст"},
    "mem.kind": {"uz": "Turi", "en": "Kind", "ru": "Тип"},
    "mem.source": {"uz": "Manba", "en": "Source", "ru": "Источник"},
    "mem.updated": {"uz": "Yangilangan", "en": "Updated", "ru": "Обновлено"},
    "mem.kind.all": {"uz": "Hammasi", "en": "All", "ru": "Все"},
    "mem.kind.profile": {"uz": "Profil", "en": "Profile", "ru": "Профиль"},
    "mem.kind.preference": {"uz": "Afzallik", "en": "Preference", "ru": "Предпочтение"},
    "mem.kind.person": {"uz": "Odam", "en": "Person", "ru": "Человек"},
    "mem.kind.project": {"uz": "Loyiha", "en": "Project", "ru": "Проект"},
    "mem.kind.routine": {"uz": "Odat", "en": "Routine", "ru": "Привычка"},
    "mem.kind.fact": {"uz": "Fakt", "en": "Fact", "ru": "Факт"},
    "mem.add": {"uz": "Yangi xotira", "en": "New memory", "ru": "Новая запись"},
    "mem.edit": {"uz": "Tahrirlash", "en": "Edit", "ru": "Изменить"},
    "mem.forget": {"uz": "Unutish", "en": "Forget", "ru": "Забыть"},
    "mem.forget_confirm": {"uz": "Unutilsinmi?\n\n{text}", "en": "Forget this?\n\n{text}",
                           "ru": "Забыть?\n\n{text}"},
    "mem.forgotten": {"uz": "Unutildi.", "en": "Forgotten.", "ru": "Забыто."},
    "mem.select_first": {"uz": "Avval ro'yxatdan birini tanlang.", "en": "Select an item first.",
                         "ru": "Сначала выберите запись."},
    "mem.clear": {"uz": "Hammasini o'chirish", "en": "Clear all", "ru": "Очистить всё"},
    "mem.clear_confirm": {"uz": "Butun xotira (suhbatlar tarixi ham) o'chiriladi va qaytarib bo'lmaydi. Davom "
                                "etasizmi?",
                          "en": "All memory (including conversation history) is deleted for good. Continue?",
                          "ru": "Вся память (включая историю разговоров) будет удалена безвозвратно. Продолжить?"},
    "mem.cleared": {"uz": "Xotira tozalandi.", "en": "Memory cleared.", "ru": "Память очищена."},
    "mem.count": {"uz": "{n} ta", "en": "{n} items", "ru": "{n} шт."},
    "mem.settings": {"uz": "Sozlamalar", "en": "Settings", "ru": "Настройки"},
    "mem.model": {"uz": "Ma'no bo'yicha qidirish modeli", "en": "Semantic search model",
                  "ru": "Модель смыслового поиска"},
    "mem.model.placeholder": {"uz": "bo'sh — avtomatik; «off» — o'chirish",
                              "en": "empty — automatic; \"off\" — off",
                              "ru": "пусто — автоматически; «off» — выключить"},
    "mem.stats": {"uz": "{items} ta xotira, {turns} ta suhbat bo'lagi, {vectors} ta vektor. {semantic} "
                        "Oxirgi ko'rib chiqish: {review}.",
                  "en": "{items} memories, {turns} conversation turns, {vectors} vectors. {semantic} "
                        "Last review: {review}.",
                  "ru": "{items} записей, {turns} реплик, {vectors} векторов. {semantic} "
                        "Последний обзор: {review}."},
    "mem.semantic.on": {"uz": "Ma'no bo'yicha qidirish yoqilgan ({model}).", "en": "Semantic search on ({model}).",
                        "ru": "Смысловой поиск включён ({model})."},
    "mem.semantic.off": {"uz": "Ma'no bo'yicha qidirish o'chiq.", "en": "Semantic search off.",
                         "ru": "Смысловой поиск выключен."},
    "mem.never": {"uz": "hali bo'lmagan", "en": "never", "ru": "ещё не было"},
    "mem.deep.paused": {"uz": "Chuqur xotirani to'xtatib turish", "en": "Pause deep memory",
                        "ru": "Приостановить глубокую память"},
    "mem.deep.none": {"uz": "Chuqur xotira (Hindsight) sozlanmagan.", "en": "Deep memory (Hindsight) isn't set up.",
                      "ru": "Глубокая память (Hindsight) не настроена."},
    "mem.deep.check": {"uz": "Chuqur xotira holati", "en": "Deep memory status",
                       "ru": "Состояние глубокой памяти"},
    "mem.deep.checking": {"uz": "Tekshirilmoqda…", "en": "Checking…", "ru": "Проверка…"},
    "mem.deep.running": {"uz": "ishlayapti", "en": "running", "ru": "работает"},
    "mem.deep.stopped": {"uz": "ishlamayapti", "en": "not running", "ru": "не работает"},
    "mem.deep.status": {"uz": "Chuqur xotira {state}: {facts} fakt, {observations} kuzatuv, {pending} ta "
                              "yuborilmagan suhbat.",
                        "en": "Deep memory {state}: {facts} facts, {observations} observations, {pending} turns "
                              "not synced yet.",
                        "ru": "Глубокая память {state}: {facts} фактов, {observations} наблюдений, {pending} "
                              "реплик ждут синхронизации."},
    "mem.deep.last_sync": {"uz": "oxirgi sinxron: {when}", "en": "last sync {when}",
                           "ru": "синхронизация: {when}"},
    "mem.review": {"uz": "Hozir ko'rib chiqish", "en": "Review now", "ru": "Пересмотреть сейчас"},
    "mem.review.running": {"uz": "Agent xotirani ko'rib chiqmoqda…", "en": "The agent is reviewing the memory…",
                           "ru": "Агент пересматривает память…"},
    "mem.review.done": {"uz": "Ko'rib chiqildi: {n} ta o'zgarish.", "en": "Reviewed: {n} changes.",
                        "ru": "Готово: {n} изменений."},
})

_lang = "uz"


def system_language() -> str:
    try:
        code = (locale.getlocale()[0] or "").lower()
    except ValueError:
        code = ""
    if code.startswith(("ru", "russian")):
        return "ru"
    if code.startswith(("en", "english")):
        return "en"
    return "uz"


def set_language(lang: str) -> None:
    global _lang
    _lang = lang if lang in ("uz", "en", "ru") else system_language()


def language() -> str:
    return _lang


def tr(key: str, **fmt: object) -> str:
    entry = STRINGS.get(key)
    text = (entry.get(_lang) or entry.get("en") or key) if entry else key
    return text.format(**fmt) if fmt else text
