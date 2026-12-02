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
