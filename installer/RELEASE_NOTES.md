**[O'zbekcha](#ozbekcha) · [English](#english) · [Русский](#русский)**

**Sayt · Website · Сайт: [diktator.uz](https://diktator.uz)**

**Privacy:** [PRIVACY.md](https://github.com/sarvarbekabdupattoyev/dictator-win/blob/main/PRIVACY.md)

## O'zbekcha

### 0.6.0 da nimalar yangi

- **Skill paketlari.** Agentga tayyor ish usullari: rejalashtirish, testdan boshlab dasturlash, kod tekshiruvi,
  xavfsizlik, tadqiqot, matn yozish. **ECC** (Everything Claude Code, MIT) ichida tayyor: 328 ta skill, 99 ta
  buyruq, 72 ta agent roli, 22 ta qoidalar to'plami. Istalgan GitHub skill repozitoriysini ham qo'shish mumkin.
  Siz yoqmaguningizcha agentga hech narsa yetib bormaydi: **Sozlamalar → Skillar** yoki chatda `/skills`.
- **Ishlatishdan oldin tekshiruv.** Har bir narsa yashirin ko'rsatmalar, kod yuklab ishga tushirish, parol va
  brauzer ma'lumotini o'qish, ma'lumotni tashqariga yuborish, yashirin belgilar va kalitlarga tekshiriladi.
  Bloklanganini yoqib bo'lmaydi, xavflisi avval so'raydi. Paket yangilanganda matni xavfli bo'lib qolgan narsalar
  o'zi o'chiriladi.
- **Himoya hook'lari.** ECC'ning ikkita hook'i: agent mavjud linter yoki formatlash sozlamasini yumshata olmaydi,
  kodda qolib ketgan console.log haqida ogohlantiriladi. Siz yoqmaguningizcha o'chiq.
- **Xavfsizlik tekshiruvi.** Bir bosishda agentning skill'lari (o'zi saqlaganlari ham), hook'lar, plaginlar, MCP
  serverlar va ruxsat sozlamalari ko'rib chiqiladi. Hech narsani o'zgartirmaydi.
- **Agent o'zi ham.** Agent paketlarni qidirib o'qiy oladi; biror narsani yoqish yoki repozitoriy qo'shish doim
  sizdan so'raladi, qat'iy rejimda esa rad etiladi.
- **Tuzatishlar.** Native rejimda agent yo'riqnomalari va `secrets.env` agentga aytilgan `~\.harness` papkasiga
  yoziladi. Kalit fayllari nomlari NTFS'da endi to'qnashmaydi (ikki kalit bitta faylga tushib qolmaydi); eski
  fayllar o'zi ko'chiriladi.

Skill paketlari standart to'liq boshqaruv rejimida ishlaydi, Docker rejimida hozircha yo'q.

0.3.0 dan: Dictator ichidan yangilanadi (chat ro'yxati ostidagi tugma). 0.2.0 dan: shu versiyani bir marta qo'lda
o'rnating (ma'lumotlar saqlanadi).

### O'rnatish

1. Quyidagi **Assets** bo'limidan `Dictator-Setup-<versiya>.exe` ni yuklab oling va ishga tushiring
   (Windows 10 1809+ yoki Windows 11, 64-bit). O'rnatuvchi o'zbek, ingliz va rus tillarida ishlaydi.
2. O'rnatuvchi avval ruxsat so'raydi: "barcha foydalanuvchilar uchun" (UAC, tavsiya) yoki "faqat men uchun".
3. Keyin ketma-ket: **Ruxsatlar** (mikrofon, Windows bilan ochilish, uyqu, to'liq boshqaruv yoki Docker'da
   izolyatsiya) → **AI model** → **Nutq modeli** (Whisper) → **Kerakli qismlar** (Hermes agenti, GPU tezlashtirish,
   chuqur xotira, Docker Desktop, PATH, yorliq).
4. Qolganini o'zi rasmiy manbalardan yuklab oladi va tekshiradi: uv va Python 3.12 (SHA-256 qat'iy), kutubxonalar
   (`uv.lock` xeshlari), Visual C++ runtime (Microsoft imzosi), Hermes agenti, Whisper modeli, chuqur xotira, kerak
   bo'lsa Ollama va Docker Desktop. Internet tezligiga qarab 5–20 daqiqa.
5. Dictator birinchi ochilganda API kalit yoki ChatGPT'ga kirish so'raladi.

**SmartScreen:** o'rnatuvchi hali kod imzosiga ega emas. Windows "Windows protected your PC" desa,
*More info → Run anyway* ni tanlang. Faylni `SHA256SUMS.txt` bilan solishtiring:

```powershell
Get-FileHash .\Dictator-Setup-*.exe -Algorithm SHA256
```

**Jim o'rnatish (IT uchun):** `Dictator-Setup-<versiya>.exe /VERYSILENT /PROVIDER=chatgpt /WHISPER=auto /MODE=native`
— barcha parametrlar `installer/dictator.iss` boshida.

## English

### What's new in 0.6.0

- **Skill packs.** Ready-made ways of working for the agent: planning, test-driven development, code review,
  security, research, writing. **ECC** (Everything Claude Code, MIT) is built in: 328 skills, 99 commands, 72 agent
  roles, 22 rule sets. Any GitHub repository of skills can be added too. Nothing reaches the agent until you turn
  it on: **Settings → Skills**, or `/skills` in a chat.
- **Checked before use.** Every item is scanned for hidden instructions, downloading and running code, reading
  passwords or browser data, sending data out, hidden characters and keys. Blocked items can't be turned on; risky
  ones ask first. When a pack is updated, items whose new text looks risky are turned off.
- **Guard hooks.** ECC's two hooks: the agent can't weaken an existing linter or formatter config, and you are
  warned about a console.log left in the code. Off until you turn them on.
- **Security check.** One click reviews the agent's skills (the ones it saved itself too), hooks, plugins, MCP
  servers and your permission switches. It changes nothing.
- **The agent too.** The agent can search and read the packs; turning anything on or adding a repository always
  asks you, and is refused under Lockdown.
- **Fixes.** In native mode the agent's guides and `secrets.env` are written to the `~\.harness` folder the agent
  is told about. Secret file names can no longer collide on NTFS (two secrets never share a file); old files move
  by themselves.

Skill packs work in the default full-control mode, not yet in Docker mode.

Coming from 0.3.0: Dictator updates from inside the app (the button under the chat list). Coming from 0.2.0: install
this version once by hand (your data is kept).

### Installation

1. Download `Dictator-Setup-<version>.exe` from **Assets** below and run it (Windows 10 1809+ or Windows 11,
   64-bit). The installer speaks Uzbek, English and Russian.
2. It first asks for access: "for all users" (UAC prompt, recommended) or "only for me".
3. Then, in order: **Permissions** (microphone, start with Windows, keep awake, full control or Docker isolation) →
   **AI model** → **Speech model** (Whisper) → **Required components** (Hermes agent, GPU acceleration, deep memory,
   Docker Desktop, PATH, shortcut).
4. Everything else is downloaded and verified from the official sources without further questions: uv and
   Python 3.12 (pinned SHA-256), the libraries (`uv.lock` hashes), the Visual C++ runtime (Microsoft signature), the
   Hermes agent, the Whisper model, deep memory, and Ollama and Docker Desktop if chosen. 5–20 minutes depending on
   your connection.
5. The API key or ChatGPT sign-in is asked when Dictator first opens.

**SmartScreen:** the installer is not code-signed yet. If Windows says "Windows protected your PC", choose
*More info → Run anyway*. Compare the file with `SHA256SUMS.txt`:

```powershell
Get-FileHash .\Dictator-Setup-*.exe -Algorithm SHA256
```

**Silent install (IT):** `Dictator-Setup-<version>.exe /VERYSILENT /PROVIDER=chatgpt /WHISPER=auto /MODE=native`
— all options are listed at the top of `installer/dictator.iss`.

## Русский

### Что нового в 0.6.0

- **Пакеты навыков.** Готовые способы работы для агента: планирование, разработка через тесты, ревью кода,
  безопасность, исследования, тексты. **ECC** (Everything Claude Code, MIT) уже встроен: 328 навыков, 99 команд,
  72 роли агентов, 22 набора правил. Можно добавить и любой репозиторий навыков с GitHub. Агент ничего не получит,
  пока вы это не включите: **Настройки → Навыки** или `/skills` в чате.
- **Проверка до использования.** Каждый элемент проверяется на скрытые инструкции, скачивание и запуск кода,
  чтение паролей и данных браузера, отправку данных наружу, скрытые символы и ключи. Заблокированное включить
  нельзя, рискованное сначала спросит. При обновлении пакета элементы, чей новый текст выглядит рискованным,
  выключаются.
- **Защитные хуки.** Два хука ECC: агент не может ослабить существующие настройки линтера или форматтера, а о
  забытом console.log вы получите предупреждение. Выключены, пока вы их не включите.
- **Проверка безопасности.** Одно нажатие проверяет навыки агента (и сохранённые им самим), хуки, плагины,
  MCP-серверы и ваши переключатели разрешений. Ничего не меняет.
- **И сам агент.** Агент может искать и читать пакеты; включение чего-либо или добавление репозитория всегда
  спрашивает вас, а в режиме блокировки запрещено.
- **Исправления.** В режиме native инструкции агента и `secrets.env` пишутся в папку `~\.harness`, о которой агенту
  сказано. Имена файлов секретов больше не совпадают на NTFS (два секрета не попадут в один файл); старые файлы
  переносятся сами.

Пакеты навыков работают в стандартном режиме полного управления, в режиме Docker пока нет.

С версии 0.3.0: Dictator обновляется из приложения (кнопка под списком чатов). С версии 0.2.0: установите эту
версию один раз вручную (данные сохранятся).

### Установка

1. Скачайте `Dictator-Setup-<версия>.exe` из раздела **Assets** ниже и запустите его (Windows 10 1809+ или
   Windows 11, 64-бит). Установщик работает на узбекском, английском и русском.
2. Сначала он запрашивает доступ: «для всех пользователей» (запрос UAC, рекомендуется) или «только для меня».
3. Затем по порядку: **Разрешения** (микрофон, запуск вместе с Windows, без сна, полный доступ или изоляция в
   Docker) → **AI-модель** → **Модель речи** (Whisper) → **Необходимые компоненты** (агент Hermes, ускорение на GPU,
   глубокая память, Docker Desktop, PATH, ярлык).
4. Всё остальное установщик сам, больше ничего не спрашивая, скачивает из официальных источников и проверяет: uv и
   Python 3.12 (фиксированный SHA-256), библиотеки (хеши из `uv.lock`), среду Visual C++ (подпись Microsoft), агента
   Hermes, модель Whisper, глубокую память, а при выборе — Ollama и Docker Desktop. 5–20 минут в зависимости от
   скорости интернета.
5. API-ключ или вход в ChatGPT спрашиваются при первом запуске Dictator.

**SmartScreen:** у установщика пока нет цифровой подписи. Если Windows пишет «Windows protected your PC», выберите
*More info → Run anyway*. Сверьте файл с `SHA256SUMS.txt`:

```powershell
Get-FileHash .\Dictator-Setup-*.exe -Algorithm SHA256
```

**Тихая установка (для IT):** `Dictator-Setup-<версия>.exe /VERYSILENT /PROVIDER=chatgpt /WHISPER=auto /MODE=native`
— все параметры перечислены в начале `installer/dictator.iss`.
