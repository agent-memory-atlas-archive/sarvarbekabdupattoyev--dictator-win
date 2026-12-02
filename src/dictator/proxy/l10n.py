"""User-facing strings of the proxy (approval cards). Uzbek is the default; English and Russian follow.

Messages that go back to the model stay in English (as upstream): only what a person reads is here.
"""
from __future__ import annotations

from collections.abc import Callable

STRINGS: dict[str, dict[str, str]] = {
    "open.title": {
        "uz": "Agentga {0} ni ochishga ruxsat berilsinmi?",
        "en": "Let the agent open {0}?",
        "ru": "Разрешить агенту открыть {0}?",
    },
    "web.exact": {
        "uz": "Bu suhbat boshqalar yozgan matnni va shaxsiy ma’lumotlaringizni o‘qigan. Agent aynan shu manzilni "
              "ochmoqchi (manzil ichida ma’lumot bo‘lishi mumkin):\n{0}",
        "en": "This conversation has read text written by others and your private data. The agent wants to open "
              "exactly this address (it may carry data):\n{0}",
        "ru": "Этот разговор читал текст других людей и ваши личные данные. Агент хочет открыть именно этот адрес "
              "(в нём могут быть данные):\n{0}",
    },
    "web.host": {
        "uz": "Bu suhbat boshqalar yozgan matnni va shaxsiy ma’lumotlaringizni o‘qigan. Agent {0} saytidagi "
              "sahifalarni ochmoqchi.",
        "en": "This conversation has read text written by others and your private data. The agent wants to open "
              "pages on {0}.",
        "ru": "Этот разговор читал текст других людей и ваши личные данные. Агент хочет открыть страницы на {0}.",
    },
    "web.redirect": {
        "uz": "Ochilgan sahifa agentni {0} saytiga yo‘naltirdi.",
        "en": "A page the agent opened sent it on to {0}.",
        "ru": "Открытая страница перенаправила агента на {0}.",
    },
    "combined.title": {
        "uz": "Agent {0} ta ishga ruxsat so‘rayapti",
        "en": "The agent asks for {0} things",
        "ru": "Агент просит разрешения на {0} действия",
    },
    "combined.text": {
        "uz": "Bu suhbat boshqalar yozgan matnni o‘qigan. Hammasiga ruxsat berilsinmi?\n{0}",
        "en": "This conversation has read text written by others. Allow all of these?\n{0}",
        "ru": "Этот разговор читал текст других людей. Разрешить всё это?\n{0}",
    },
    "builtin.title": {
        "uz": "Agentga {0} dan foydalanishga ruxsat berilsinmi?",
        "en": "Let the agent use {0}?",
        "ru": "Разрешить агенту использовать {0}?",
    },
    "builtin.text": {
        "uz": "Bu suhbat boshqalar yozgan matnni o‘qigan, shuning uchun {0} so‘raladi:\n{1}",
        "en": "This conversation has read text written by others, so {0} asks first:\n{1}",
        "ru": "Этот разговор читал текст других людей, поэтому {0} требует разрешения:\n{1}",
    },
    "builtin.again": {
        "uz": "O‘shandan beri suhbat yana boshqalar yozgan matnni o‘qidi.",
        "en": "The conversation has read more text written by others since you last allowed it.",
        "ru": "С тех пор разговор прочитал ещё текст других людей.",
    },
    "builtin.skill": {"uz": "Agentga ko‘nikmani o‘zgartirishga ruxsat berilsinmi?",
                      "en": "Let the agent change a skill?", "ru": "Разрешить агенту изменить навык?"},
    "builtin.memory": {"uz": "Agentga o‘z xotirasini o‘zgartirishga ruxsat berilsinmi?",
                       "en": "Let the agent change its memory?", "ru": "Разрешить агенту изменить свою память?"},
    "builtin.cron": {"uz": "Agentga rejalashtirilgan ishni sozlashga ruxsat berilsinmi?",
                     "en": "Let the agent set up a scheduled job?", "ru": "Разрешить агенту настроить задание по расписанию?"},
    "builtin.connections": {"uz": "Agentga ulanishlarni o‘zgartirishga ruxsat berilsinmi?",
                            "en": "Let the agent change its connections?", "ru": "Разрешить агенту изменить подключения?"},
    "builtin.kanban": {"uz": "Agentga vazifalar taxtasini o‘zgartirishga ruxsat berilsinmi?",
                       "en": "Let the agent change its task board?", "ru": "Разрешить агенту изменить доску задач?"},
    "native.run.text": {
        "uz": "Agent sizning kompyuteringizda ishlaydi. Bu suhbat boshqalar yozgan matnni o‘qigan, shuning uchun "
              "{0} bajarilishidan oldin so‘raladi:\n{1}",
        "en": "The agent runs on this PC. This conversation has read text written by others, so {0} asks before it "
              "runs:\n{1}",
        "ru": "Агент работает на этом компьютере. Этот разговор читал текст других людей, поэтому {0} спрашивает "
              "перед запуском:\n{1}",
    },
    "native.protected.title": {
        "uz": "Agent Dictator sozlamalariga tegmoqchi",
        "en": "The agent wants to touch Dictator's own files",
        "ru": "Агент хочет затронуть файлы самого Dictator",
    },
    "native.protected.text": {
        "uz": "{0} Dictator’ning o‘z papkasidagi fayllarga (kalitlar, sozlamalar, himoya plagini) tegadi. Ruxsat "
              "berilsinmi?\n{1}",
        "en": "{0} touches files in Dictator's own folder (keys, settings, the guard plugin). Allow it?\n{1}",
        "ru": "{0} затрагивает файлы в папке Dictator (ключи, настройки, защитный плагин). Разрешить?\n{1}",
    },
    "change.text": {
        "uz": "Bu suhbat boshqalar yozgan matnni o‘qigan. {0}",
        "en": "This conversation has read text written by others. {0}",
        "ru": "Этот разговор читал текст других людей. {0}",
    },
    "remember.title": {"uz": "Agentga buni eslab qolishga ruxsat berilsinmi?", "en": "Let the agent remember this?",
                       "ru": "Разрешить агенту запомнить это?"},
    "remember.text": {"uz": "U buni keyingi barcha suhbatlar uchun eslab qolmoqchi: {0}",
                      "en": "It wants to remember this for every future chat: {0}",
                      "ru": "Он хочет запомнить это для всех будущих разговоров: {0}"},
    "setup.title": {"uz": "Agentga {0} ni sozlashga ruxsat berilsinmi?", "en": "Let the agent set up {0}?",
                    "ru": "Разрешить агенту настроить {0}?"},
    "setup.text": {"uz": "Bu ({0}) keyin ham o‘zi ishlashda davom etadi.",
                   "en": "This ({0}) keeps running on its own afterwards.",
                   "ru": "Это ({0}) будет и дальше работать само."},
    "packages.title": {"uz": "Agentga paketlar o‘rnatishga ruxsat berilsinmi?", "en": "Let the agent install packages?",
                       "ru": "Разрешить агенту установить пакеты?"},
    "packages.text": {"uz": "U o‘z muhitiga o‘rnatmoqchi: {0}", "en": "It wants to install into its environment: {0}",
                      "ru": "Он хочет установить в своё окружение: {0}"},
    "server.title": {"uz": "Agentga server qo‘shishga ruxsat berilsinmi?", "en": "Let the agent add a server?",
                     "ru": "Разрешить агенту добавить сервер?"},
    "server.text": {"uz": "U o‘ziga yangi asboblar serverini qo‘shmoqchi.", "en": "It wants to add a tool server to itself.",
                    "ru": "Он хочет добавить себе сервер инструментов."},
    "plugin.title": {"uz": "Agentga plagin o‘rnatishga ruxsat berilsinmi?", "en": "Let the agent install a plugin?",
                     "ru": "Разрешить агенту установить плагин?"},
    "plugin.text": {"uz": "U plagin o‘rnatmoqchi yoki ulamoqchi.", "en": "It wants to install or connect a plugin.",
                    "ru": "Он хочет установить или подключить плагин."},
    "network.title": {"uz": "Agent kompyuteri {0} ga ulansinmi?", "en": "Let the agent's computer connect to {0}?",
                      "ru": "Разрешить компьютеру агента подключиться к {0}?"},
    "network.text": {
        "uz": "Ishlayotgan suhbat boshqalar yozgan matnni o‘qigan. Agent kompyuteri {0}{1} ga ulanmoqchi.",
        "en": "A running conversation has read text written by others. The agent's computer wants to reach {0}{1}.",
        "ru": "Идущий разговор читал текст других людей. Компьютер агента хочет подключиться к {0}{1}.",
    },
    "network.program": {
        "uz": "{2} dasturi {0}{1} ga ulanmoqchi.",
        "en": "The program {2} wants to reach {0}{1}.",
        "ru": "Программа {2} хочет подключиться к {0}{1}.",
    },
    "network.hermes": {"uz": "Bu Hermes’ning o‘zi.", "en": "This is Hermes itself.", "ru": "Это сам Hermes."},
}

LANGUAGES = ("uz", "en", "ru")


def tr(key: str, lang: str = "uz", *args: object) -> str:
    table = STRINGS.get(key)
    if table is None:
        return key
    text = table.get(lang if lang in LANGUAGES else "uz") or table["en"]
    return text.format(*args)


def translator(language: Callable[[], str]) -> Callable[..., str]:
    def t(key: str, *args: object) -> str:
        return tr(key, language() or "uz", *args)
    return t
