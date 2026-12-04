"""The packs area's user-facing words in Uzbek (default), English and Russian."""
from __future__ import annotations

from typing import Any

LANGS = ("uz", "en", "ru")

STRINGS: dict[str, tuple[str, str, str]] = {
    "approve.enable": ("{pack}dan {n} ta narsani yoqaymi?", "Turn on {n} item(s) from {pack}?",
                       "Включить {n} элемент(ов) из {pack}?"),
    "approve.add": ("Skill paketini qo'shaymi: {repo}?", "Add the skill pack {repo}?",
                    "Добавить пакет навыков {repo}?"),
    "approve.add.text": (
        "Repozitoriy {commit} commitida yuklab olinadi va tekshiriladi. Undagi narsalarni siz alohida yoqmaguningizcha "
        "agent ularni ishlatmaydi.",
        "The repository is downloaded at commit {commit} and scanned. Nothing in it reaches the agent until you turn "
        "items on.",
        "Репозиторий скачивается на коммите {commit} и проверяется. Агент ничего из него не получит, пока вы не "
        "включите элементы."),
    "declined": ("Foydalanuvchi rad etdi.", "The user declined.", "Пользователь отказал."),
    "usage": (
        "/skills — paketlar holati\n/skills search <so'z> — qidirish\n/skills on <paket> <id…> — yoqish\n"
        "/skills group <paket> <guruh> — guruhni yoqish\n/skills off <paket> <id…|all> — o'chirish\n"
        "/skills add <github url> — paket qo'shish\n/skills remove <paket>\n/skills audit — xavfsizlik tekshiruvi",
        "/skills — packs and what is on\n/skills search <words>\n/skills on <pack> <id…>\n"
        "/skills group <pack> <group>\n/skills off <pack> <id…|all>\n/skills add <github url>\n"
        "/skills remove <pack>\n/skills audit — security check",
        "/skills — пакеты и что включено\n/skills search <слова>\n/skills on <пакет> <id…>\n"
        "/skills group <пакет> <группа>\n/skills off <пакет> <id…|all>\n/skills add <github url>\n"
        "/skills remove <пакет>\n/skills audit — проверка безопасности"),
    "status.pack": ("{title}: {on} ta yoqilgan{state}", "{title}: {on} on{state}", "{title}: включено {on}{state}"),
    "status.not_downloaded": (" (hali yuklanmagan)", " (not downloaded yet)", " (ещё не скачан)"),
    "status.total": ("Jami {on}/{limit} yoqilgan, har so'rovga ~{tokens} token.",
                     "{on}/{limit} on in all, ~{tokens} tokens in every request.",
                     "Всего включено {on}/{limit}, ~{tokens} токенов в каждом запросе."),
    "status.warning": ("⚠ Ko'p skill yoqilgan: keraksizlarini o'chiring.", "⚠ Many items are on: turn off what you "
                       "don't use.", "⚠ Включено много: выключите ненужное."),
    "downloading": ("{pack} yuklanmoqda…", "Downloading {pack}…", "Скачиваю {pack}…"),
    "nothing": ("Hech narsa topilmadi.", "Nothing found.", "Ничего не найдено."),
    "on.done": ("✅ Yoqildi: {items}", "✅ On: {items}", "✅ Включено: {items}"),
    "off.done": ("O'chirildi: {items}", "Off: {items}", "Выключено: {items}"),
    "refused": ("Yoqilmadi: {items}", "Not turned on: {items}", "Не включено: {items}"),
    "refused.mcp": ("MCP serverlar Dictator plaginlari orqali ulanadi: assistentdan {name} ni ulashni so'rang",
                    "MCP servers are connected through Dictator's plugins: ask the assistant to connect {name}",
                    "MCP-серверы подключаются через плагины Dictator: попросите ассистента подключить {name}"),
    "refused.blocked": ("tekshiruv blokladi: {why}", "blocked by the scan: {why}", "заблокировано проверкой: {why}"),
    "refused.limit": ("bir vaqtda {n} tadan ortiq yoqib bo'lmaydi", "over the limit of {n} items on at once",
                      "больше {n} элементов одновременно включить нельзя"),
    "conflicts": ("Nomi band (o'tkazib yuborildi): {items}", "Name already taken (skipped): {items}",
                  "Имя занято (пропущено): {items}"),
    "docker": ("Paketlar agentga native (standart) rejimda qo'llanadi.",
               "Packs reach the agent in the native (default) mode.",
               "Пакеты применяются к агенту в нативном (стандартном) режиме."),
    "added": ("Qo'shildi: {pack} ({items} ta narsa). Yoqish: /skills on {pack} <id>",
              "Added: {pack} ({items} items). Turn on: /skills on {pack} <id>",
              "Добавлено: {pack} ({items} элементов). Включить: /skills on {pack} <id>"),
    "removed": ("O'chirildi: {pack}", "Removed: {pack}", "Удалён: {pack}"),
    "updated": ("{pack} yangilandi: {commit}", "{pack} updated: {commit}", "{pack} обновлён: {commit}"),
    "updated.same": ("{pack} allaqachon eng yangi: {commit}", "{pack} is already the newest: {commit}",
                     "{pack} уже самый новый: {commit}"),
    "updated.off": ("Yangi matni xavfli chiqqani uchun o'chirildi (qayta yoqsangiz, tasdiq so'raladi): {items}",
                    "Turned off because their new text looks risky (turning them on again asks first): {items}",
                    "Выключены, потому что их новый текст выглядит рискованным (повторное включение спросит): "
                    "{items}"),
    "approve.update": ("{pack} paketini eng yangi commitga yangilaymi?", "Update the skill pack {pack} to its newest "
                       "commit?", "Обновить пакет навыков {pack} до последнего коммита?"),
    "approve.update.text": (
        "{url}: yoqilgan {n} ta narsa yangi matnga o'tadi. Yangi tekshiruvda xavfli chiqqanlari o'chiriladi.",
        "{url}: the {n} item(s) that are on will follow the new text. Any the new scan finds risky are turned off.",
        "{url}: включённые элементы ({n}) перейдут на новый текст. Те, что новая проверка сочтёт рискованными, "
        "будут выключены."),
    "lockdown": ("Qat'iy rejim yoqilgan: assistent hozir skill qo'sha olmaydi (siz Sozlamalar → Skillar'da "
                 "qo'sha olasiz)",
                 "Lockdown is on: the assistant can't add skills now (you can, in Settings → Skills)",
                 "Режим блокировки включён: ассистент сейчас не может добавлять навыки (вы можете в Настройки → "
                 "Навыки)"),
    "audit.head": ("Xavfsizlik tekshiruvi: {high} jiddiy, {medium} e'tibor, {low} ma'lumot ({skills} skill ko'rildi).",
                   "Security check: {high} serious, {medium} to look at, {low} info ({skills} skills scanned).",
                   "Проверка безопасности: серьёзных {high}, обратить внимание {medium}, инфо {low} "
                   "(проверено навыков: {skills})."),
    "audit.clean": ("Muammo topilmadi.", "Nothing found.", "Проблем не найдено."),
    "audit.lockdown": ("Qat'iy rejim yoqilgan: agentning xavfli amallari rad etiladi",
                       "Lockdown is on: the agent's risky actions are refused",
                       "Режим блокировки включён: рискованные действия агента отклоняются"),
    "audit.bypass": ("Ruxsat so'rash o'chirilgan (bypass)", "Bypass permissions is on",
                     "Обход разрешений включён"),
    "audit.bypass.d": ("Tasdiqlar so'ralmasdan ma'qullanadi. Kerak bo'lmasa Sozlamalar → Agent'da o'chiring.",
                       "Confirmations are approved without asking. Turn it off in Settings → Agent when you don't "
                       "need it.",
                       "Подтверждения одобряются без вопроса. Выключите в Настройки → Агент, когда не нужно."),
    "audit.auto": ("Buyruqlar so'ralmasdan bajariladi (avto-tasdiq)", "Commands run without asking (auto-approve)",
                   "Команды выполняются без вопроса (автоодобрение)"),
    "audit.auto.d": ("Agentning terminal buyruqlari bajarilishidan oldin sizga ko'rsatilmaydi.",
                     "The agent's terminal commands are not shown to you before they run.",
                     "Команды терминала агента не показываются вам перед запуском."),
    "audit.remote": ("Agent fayllari bu kompyuterda emas (docker rejimi yoki o'rnatilmagan)",
                     "The agent's files are not on this PC (docker mode or not installed)",
                     "Файлов агента нет на этом ПК (режим docker или не установлен)"),
    "audit.remote.d": ("Faqat Dictator sozlamalari tekshirildi.", "Only Dictator's own settings were checked.",
                       "Проверены только настройки Dictator."),
    "audit.hook": ("Dictator qo'shmagan {event} hook", "A {event} hook Dictator didn't add",
                   "Хук {event}, добавленный не Dictator"),
    "audit.hook.d": ("U agentning har bir asbob chaqiruvida ishlaydi: {command}",
                     "It runs on the agent's tool calls: {command}",
                     "Он запускается при вызовах инструментов агента: {command}"),
    "audit.hook_auto": ("Hermes har qanday hook'ni so'ramasdan qabul qiladi",
                        "Hermes accepts every configured hook without asking",
                        "Hermes принимает любой хук без вопроса"),
    "audit.inline": ("Skill ochilganda shell buyruqlarini bajarishi mumkin",
                     "Skills may run shell commands when they are opened",
                     "Навыки могут выполнять команды shell при открытии"),
    "audit.external": ("Skill'lar tashqi papkadan o'qiladi", "Skills are read from an outside folder",
                       "Навыки читаются из внешней папки"),
    "audit.mcp": ("'{sid}' MCP serveri Dictator vositalaridan tashqarida qo'shilgan",
                  "MCP server '{sid}' was added outside Dictator's own tools",
                  "MCP-сервер '{sid}' добавлен не через инструменты Dictator"),
    "audit.mcp.d": ("Uni taniysizmi, tekshiring (ulagan plaginingiz ham qo'shadi): {command}",
                    "Check you recognise it (a plugin you connected adds one): {command}",
                    "Проверьте, знаком ли он вам (его добавляет и подключённый плагин): {command}"),
    "audit.plugin": ("'{name}' Hermes plagini Dictator tomonidan o'rnatilmagan",
                     "Hermes plugin '{name}' wasn't installed by Dictator",
                     "Плагин Hermes '{name}' установлен не Dictator"),
    "audit.plugin.d": ("Hermes plagini agent ichida ishlaydigan Python kodi.",
                       "A Hermes plugin is Python code that runs inside the agent.",
                       "Плагин Hermes — это код на Python, который работает внутри агента."),
    "audit.skill": ("Skill '{rel}' ({origin}) — {title}", "Skill '{rel}' ({origin}) — {title}",
                    "Навык '{rel}' ({origin}) — {title}"),
    "origin.bundled": ("Hermes'ning o'zidan", "Hermes built-in", "встроен в Hermes"),
    "origin.dictator": ("Dictator", "Dictator", "Dictator"),
    "origin.pack": ("{pack} paketi", "pack {pack}", "пакет {pack}"),
    "origin.agent": ("agentning o'zi saqlagan", "saved by the agent", "сохранён самим агентом"),
}


def language(harness: Any = None) -> str:
    try:
        lang = (harness.config.language or "").lower() if harness is not None else ""
    except Exception:  # noqa: BLE001
        lang = ""
    return lang if lang in LANGS else "uz"


def t(key: str, harness: Any = None, **kw: Any) -> str:
    variants = STRINGS.get(key)
    if variants is None:
        return key
    text = variants[LANGS.index(language(harness))]
    return text.format(**kw) if kw else text
