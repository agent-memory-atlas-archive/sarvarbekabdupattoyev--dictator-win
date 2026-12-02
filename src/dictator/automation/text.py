"""User-facing strings (Uzbek default, English, Russian) for automation, memory and tool commands.

Text sent to the agent (prompts, tool descriptions, tool errors) stays English as upstream; only what the user
reads in a chat or the app goes through `tr()`.
"""
from __future__ import annotations

from typing import Any

LANGS = ("uz", "en", "ru")

STRINGS: dict[str, tuple[str, str, str]] = {
    # --- automations ---
    "automation.failed": ("⚠️ «{0}» avtomatlashtirishi bajarilmadi: {1}",
                          "⚠️ The automation “{0}” failed: {1}",
                          "⚠️ Автоматизация «{0}» не выполнилась: {1}"),
    # --- loops ---
    "loop.usage": (
        "Bu chatda so'rovni takrorlash: /loop 5m deployni tekshir, /loop har 2 soatda deployni tekshir yoki "
        "/loop deployni tekshir — agent o'zi qachon qayta qarashni tanlaydi. /loop list bu chatdagi takrorlarni "
        "ko'rsatadi, /loop stop <id> (yoki all) to'xtatadi.",
        "Repeat a prompt in this chat: /loop 5m check the deploy, /loop check the deploy every 2 hours, or /loop "
        "check the deploy to let the agent pick when to look again. /loop list shows this chat's loops and /loop "
        "stop <id> (or all) ends them.",
        "Повтор запроса в этом чате: /loop 5m проверь деплой, /loop проверь деплой every 2 hours или /loop проверь "
        "деплой — агент сам выберет, когда посмотреть снова. /loop list показывает циклы чата, /loop stop <id> "
        "(или all) останавливает их."),
    "loop.stop.usage": ("/loop stop <id> yoki /loop stop all dan foydalaning.",
                        "Use /loop stop <id> or /loop stop all.",
                        "Используйте /loop stop <id> или /loop stop all."),
    "loop.what": ("Takror nima qilsin? Masalan: /loop 5m deployni tekshir.",
                  "What should the loop do? For example /loop 5m check the deploy.",
                  "Что должен делать цикл? Например: /loop 5m проверь деплой."),
    "loop.rounded": ("Har {0} ishlaydi — {1} ga eng yaqin qiymat.",
                     "Runs every {0}, the closest the loop can do to {1}.",
                     "Запускается каждые {0} — ближайшее к {1}, что умеет цикл."),
    "loop.started": ("🔁 #{0} takror boshlandi ({1}): {2}", "🔁 Loop #{0} started ({1}): {2}",
                     "🔁 Цикл #{0} запущен ({1}): {2}"),
    "loop.none": ("Bu chatda takrorlar yo'q.", "No loops in this chat.", "В этом чате нет циклов."),
    "loop.stopped": ("🔁 #{0} takror to'xtatildi.", "🔁 Loop #{0} stopped.", "🔁 Цикл #{0} остановлен."),
    "loop.stopped.all": ("🔁 {0} ta takror to'xtatildi.", "🔁 Stopped {0} loop(s).", "🔁 Остановлено циклов: {0}."),
    "loop.not.found": ("Bunday takror yo'q.", "There is no such loop.", "Такого цикла нет."),
    "loop.self.paced": ("o'zi tanlaydi", "self-paced", "сам выбирает"),
    "loop.every": ("har {0}", "every {0}", "каждые {0}"),
    "loop.agent.removed": ("🔁 #{0} takror tugadi: uning agenti o'chirildi.",
                           "🔁 Loop #{0} ended: its agent was removed.",
                           "🔁 Цикл #{0} завершён: его агент удалён."),
    "loop.week": ("#{0} takror tugadi: takrorlar ko'pi bilan 7 kun ishlaydi. Kerak bo'lsa /loop bilan qayta "
                  "boshlang.",
                  "Loop #{0} ended: loops run for 7 days at most. Start it again with /loop if you still need it.",
                  "Цикл #{0} завершён: циклы работают не больше 7 дней. Запустите снова через /loop, если нужно."),
    "loop.no.choice": ("#{0} takror tugadi: agent keyingi vaqtni tanlamadi.",
                       "Loop #{0} ended: the agent didn't choose when to run it again.",
                       "Цикл #{0} завершён: агент не выбрал, когда запустить снова."),
    "loop.done": ("#{0} takror bajarildi{1}", "Loop #{0} is done{1}", "Цикл #{0} выполнен{1}"),
    "loop.failures": ("#{0} takror ketma-ket {1} marta muvaffaqiyatsiz bo'lgani uchun to'xtadi. Muammo hal "
                      "bo'lgach /loop bilan qayta boshlang.",
                      "Loop #{0} stopped after {1} failed runs in a row. Start it again with /loop when the problem "
                      "is fixed.",
                      "Цикл #{0} остановлен после {1} неудачных запусков подряд. Запустите снова через /loop, когда "
                      "проблема будет решена."),
    "loop.run.failed": ("🔁 **{0}**: bu safar bajarilmadi: {1}", "🔁 **{0}**: this run failed: {1}",
                        "🔁 **{0}**: этот запуск не удался: {1}"),
    "loop.too.many": ("Allaqachon {0} ta takror bor. Avval /loop stop <id> bilan birini to'xtating.",
                      "There are already {0} loops. Stop one first with /loop stop <id>.",
                      "Уже есть {0} циклов. Сначала остановите один через /loop stop <id>."),
    "loop.chat.too.many": ("Bu chatda allaqachon {0} ta takror bor. Avval /loop stop <id> bilan birini to'xtating.",
                           "This chat already has {0} loops. Stop one first with /loop stop <id>.",
                           "В этом чате уже {0} циклов. Сначала остановите один через /loop stop <id>."),
    # --- goals ---
    "goal.usage": ("Maqsad qo'ying: /goal barcha testlar o'tadi [--turns=N] [--time=90m]. /goal holatni "
                   "ko'rsatadi, /goal clear to'xtatadi, /goal resume davom ettiradi.",
                   "Set a goal: /goal all tests pass [--turns=N] [--time=90m]. /goal shows the status, /goal clear "
                   "stops it, /goal resume continues a paused one.",
                   "Задайте цель: /goal все тесты проходят [--turns=N] [--time=90m]. /goal показывает статус, "
                   "/goal clear останавливает, /goal resume продолжает."),
    "goal.time.format": ("Vaqtni shunday yozing: --time=90m, 2h yoki 1h30m.",
                         "Write the time like --time=90m, 2h or 1h30m.",
                         "Укажите время так: --time=90m, 2h или 1h30m."),
    "goal.empty": ("Natija qanday bo'lishini yozing, masalan /goal barcha testlar o'tadi.",
                   "Say what done looks like, e.g. /goal all tests pass.",
                   "Опишите, что считается готовым, например /goal все тесты проходят."),
    "goal.too.long": ("Maqsad juda uzun; 4000 belgidan qisqa yozing.",
                      "The goal is too long; keep it under 4000 characters.",
                      "Цель слишком длинная; уложитесь в 4000 символов."),
    "goal.set": ("🎯 Maqsad qo'yildi ({1} navbat, {2}): {0}\nAgent ishni boshladi; /goal clear to'xtatadi.",
                 "🎯 Goal set ({1} turns, {2}): {0}\nThe agent is on it; /goal clear stops it.",
                 "🎯 Цель задана ({1} ходов, {2}): {0}\nАгент приступил; /goal clear останавливает."),
    "goal.none": ("Maqsad qo'yilmagan. Masalan: /goal barcha testlar o'tadi.",
                  "No goal is set. Try /goal all tests pass.",
                  "Цель не задана. Например: /goal все тесты проходят."),
    "goal.status": ("🎯 Maqsad: {0}\n{1}: {2}/{3} navbat, {4} / {5}.",
                    "🎯 Goal: {0}\n{1}: turn {2} of {3}, {4} of {5}.",
                    "🎯 Цель: {0}\n{1}: ход {2} из {3}, {4} из {5}."),
    "goal.running": ("Ishlamoqda", "Running", "В работе"),
    "goal.paused.word": ("To'xtatib turilgan", "Paused", "На паузе"),
    "goal.last.check": ("Oxirgi tekshiruv: {0}", "Last check: {0}", "Последняя проверка: {0}"),
    "goal.cleared": ("🎯 Maqsad bekor qilindi.", "🎯 Goal cleared.", "🎯 Цель снята."),
    "goal.resumed": ("🎯 Maqsad davom ettirildi.", "🎯 Goal resumed.", "🎯 Работа над целью продолжена."),
    "goal.not.paused": ("To'xtatib turilgan maqsad yo'q.", "There is no paused goal.", "Нет цели на паузе."),
    "goal.achieved": ("🎯 Maqsadga erishildi: {0}\n{1}", "🎯 Goal achieved: {0}\n{1}", "🎯 Цель достигнута: {0}\n{1}"),
    "goal.impossible": ("🎯 Maqsadga erishib bo'lmaydi: {0}\n{1}", "🎯 The goal can't be met: {0}\n{1}",
                        "🎯 Цель недостижима: {0}\n{1}"),
    "goal.exhausted": ("🎯 Maqsad uchun ajratilgan navbat yoki vaqt tugadi: {0}\n{1}",
                       "🎯 The goal ran out of budget: {0}\n{1}",
                       "🎯 Бюджет цели исчерпан: {0}\n{1}"),
    "goal.failed": ("🎯 Maqsad xato tufayli to'xtadi: {0}", "🎯 The goal stopped after an error: {0}",
                    "🎯 Работа над целью остановлена из-за ошибки: {0}"),
    "goal.paused": ("🎯 Maqsad to'xtatib turildi: {0}. Tayyor bo'lgach /goal resume yozing.",
                    "🎯 The goal is paused: {0}. Send /goal resume when it's fixed.",
                    "🎯 Цель на паузе: {0}. Отправьте /goal resume, когда всё исправлено."),
    "goal.limit.reached": ("model provayderining limiti tugadi; boshqa modelga o'ting yoki kuting",
                           "the model provider's limit is reached; switch models or wait",
                           "лимит провайдера модели исчерпан; смените модель или подождите"),
    "goal.key.refused": ("model provayderi kalit yoki kirishni rad etdi; Sozlamalarda tekshiring",
                         "the model provider refused the key or sign-in; check it in Settings",
                         "провайдер модели отклонил ключ или вход; проверьте в настройках"),
    "goal.lockdown": ("Lockdown rejimi yoqilgan, maqsad to'xtatib turildi",
                      "Lockdown mode is on, so the goal is paused",
                      "Включён режим Lockdown, поэтому цель на паузе"),
    # --- background tasks ---
    "task.done": ("**Fon vazifasi bajarildi:** {0}", "**Background task done:** {0}", "**Фоновая задача готова:** {0}"),
    "task.failed": ("**Fon vazifasi bajarilmadi:** {0}", "**Background task failed:** {0}",
                    "**Фоновая задача не выполнена:** {0}"),
    "task.agent.done": ("**{0} tugatdi:** {1}", "**{0} finished:** {1}", "**{0} закончил(а):** {1}"),
    "task.agent.failed": ("**{0} tugata olmadi:** {1}", "**{0} couldn't finish:** {1}",
                          "**{0} не смог(ла) закончить:** {1}"),
    # --- missions ---
    "mission.paused": ("🎯 **{0}**: missiya uch marta uyg'ona olmadi; 30 daqiqadan keyin yana urinib ko'riladi.",
                       "🎯 **{0}**: the mission couldn't wake three times; it tries again in 30 minutes.",
                       "🎯 **{0}**: миссия трижды не смогла проснуться; новая попытка через 30 минут."),
    # --- timers ---
    "timer.none": ("Faol taymerlar yo'q.", "No timers are running.", "Активных таймеров нет."),
    # --- tasks / automations commands ---
    "tasks.none": ("Fon vazifalari yo'q.", "No background tasks.", "Фоновых задач нет."),
    "automations.none": ("Avtomatlashtirishlar yo'q.", "No automations.", "Автоматизаций нет."),
    "agents.none": ("Shaxsiy agentlar yo'q.", "No custom agents.", "Своих агентов нет."),
    "hooks.none": ("Hooklar yo'q.", "No hooks.", "Хуков нет."),
    "not.found": ("Topilmadi: {0}", "Not found: {0}", "Не найдено: {0}"),
    "done": ("Bajarildi.", "Done.", "Готово."),
    "paused": ("⏸ #{0} to'xtatib turildi.", "⏸ #{0} paused.", "⏸ #{0} на паузе."),
    "resumed": ("▶️ #{0} davom ettirildi.", "▶️ #{0} resumed.", "▶️ #{0} возобновлено."),
    "removed": ("🗑 #{0} o'chirildi.", "🗑 #{0} removed.", "🗑 #{0} удалено."),
    "task.stopped": ("⏹ #{0} vazifa to'xtatildi.", "⏹ Task #{0} stopped.", "⏹ Задача #{0} остановлена."),
    "usage": ("Foydalanish: {0}", "Usage: {0}", "Использование: {0}"),
    # --- memory ---
    "memory.empty": ("Xotira bo'sh.", "The memory is empty.", "Память пуста."),
    "memory.header": ("🧠 Xotirada {0} ta yozuv:", "🧠 {0} memories:", "🧠 Записей в памяти: {0}:"),
    "memory.saved": ("🧠 Saqlandi (#{0}).", "🧠 Saved (#{0}).", "🧠 Сохранено (#{0})."),
    "memory.forgot": ("🧠 #{0} unutildi.", "🧠 Forgot #{0}.", "🧠 #{0} забыто."),
    "memory.cleared": ("🧠 Xotira tozalandi.", "🧠 The memory was cleared.", "🧠 Память очищена."),
    "memory.clear.confirm": ("Hamma narsani o'chirish uchun /memory clear confirm yozing.",
                             "Send /memory clear confirm to erase everything.",
                             "Отправьте /memory clear confirm, чтобы стереть всё."),
    "memory.reviewed": ("🧠 Ko'rib chiqildi: {0} ta o'zgarish.", "🧠 Reviewed: {0} change(s).",
                        "🧠 Пересмотрено: изменений {0}."),
    "memory.nothing": ("Hech narsa topilmadi.", "Nothing found.", "Ничего не найдено."),
    # --- plugins / secrets ---
    "plugins.none": ("Plaginlar yo'q.", "No plugins.", "Плагинов нет."),
    "secrets.none": ("Saqlangan maxfiy kalitlar yo'q.", "No stored secrets.", "Сохранённых секретов нет."),
    "secret.requested": ("🔑 Agent {0} kalitini so'rayapti: {1}\nDictator → Maxfiy kalitlar bo'limida kiriting.",
                         "🔑 The agent asks for {0}: {1}\nEnter it in Dictator → Secrets.",
                         "🔑 Агент просит {0}: {1}\nВведите его в Dictator → Секреты."),
}


def language(harness: Any = None) -> str:
    try:
        lang = (harness.config.language or "").lower() if harness is not None else ""
    except Exception:
        lang = ""
    return lang if lang in LANGS else "uz"


def tr(key: str, *args: Any, harness: Any = None, lang: str | None = None) -> str:
    variants = STRINGS.get(key)
    if variants is None:
        return key
    text = variants[LANGS.index(lang if lang in LANGS else language(harness))]
    return text.format(*args) if args else text
