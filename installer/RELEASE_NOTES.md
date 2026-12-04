**[O'zbekcha](#ozbekcha) · [English](#english) · [Русский](#русский)**

**Sayt · Website · Сайт: [diktator.uz](https://diktator.uz)**

**Privacy:** [PRIVACY.md](https://github.com/sarvarbekabdupattoyev/dictator-win/blob/main/PRIVACY.md)

## O'zbekcha

### 0.5.0 da nimalar yangi

- **Bog'langan xotira.** Eslatmalar Obsidian'dagidek bir-biriga `[[havola]]` bilan bog'lanadi. Har bir odam, joy
  yoki loyihaning o'z sahifasi bor: unga havola qilgan eslatmalar, uni faqat tilga olganlari (o'zbek va rus
  qo'shimchalari bilan: "Jasurning", "Анной"), u bilan birga uchraydigan nomlar va chuqur xotira o'rgangani.
  Tilga olishni bir bosishda havolaga aylantirasiz. Eslashda xotira havolalar bo'ylab bir qadam yuradi.
- **Graf va "Qanday ishlaydi".** Xotira sahifasida barcha eslatmalar, sahifalar, teglar va chuqur xotira topganlari
  bitta grafda; uni alohida oynada ham ochish mumkin. "Qanday ishlaydi" tabi chatlar → eslatmalar → indeks →
  chuqur xotira → eslash yo'lini jonli raqamlar va lenta bilan ko'rsatadi. Xotira ☰ menyusida ham bor.
- **Istalgan chatni tepaga qadash.** Chat ustida o'ng tugma yoki chat sarlavhasidagi ⋯ menyusi → "Tepaga qadash".
  Qadalgan chatlar ro'yxat tepasida turadi.
- **Har bir chatning sozlamalari.** Chat sarlavhasida model va bypass tugmasi: shu chat uchun boshqa model yoki
  o'z bypass holati. Chatda: `/model`, `/bypass`.
- **Agent sizning Chrome'ingizda.** Playwright Extension o'rnatilgan bo'lsa, agent sizning Chrome'ingizda alohida
  "Dictator" tab guruhida ishlaydi va boshqa tablaringizga tegmaydi. Bo'lmasa Dictator profili, inkognito oyna
  yoki Edge ishlatiladi; rejim Windows sahifasida tanlanadi.
- **Katta fayllar Telegram'ga.** Kompyuterdagi fayl Telegram chegarasigacha (2 GB, Premium bilan 4 GB) yuboriladi.
  40 MB dan kattasi fonda yuklanadi, tugaganda chatga xabar keladi. Agent ko'rmagan fayl uchun doim ruxsat
  so'raladi.
- **Silliqroq interfeys.** Fokus ramkasi endi sichqoncha bosganda chiqmaydi, faqat klaviatura bilan yurganda
  ko'rinadi. Menyu silliq ochilib-yopiladi; chat, ikonkalar va fon keshlanadi, xotira sahifasi oynani qotirmaydi.
- **Xavfsizroq.** Butun kod qayta ko'rib chiqildi. Agent endi Telegram havolasi, stiker yoki sahifadagi matn
  orqali so'ramasdan fayl ocha yoki o'qiy olmaydi. Windows tugmalari va Run oynasi orqali buyruq ishga tushira
  olmaydi, terminalga yoza olmaydi. Xabar boshqa odamga ketib qolmaydi: ism aniq mos kelmasa, agent qaysi chat
  ekanini so'raydi, ruxsat oynasi esa topilgan chatni ko'rsatadi. ChatGPT orqali ishlaganda ham kalitlar
  yashiriladi. O'rnatuvchi umumiy papkadan hech narsa ishga tushirmaydi. Parol maydoniga diktovka qilingan matn
  modelga yuborilmaydi.
- **Tuzatishlar.** Tarmoq yoki Telegram serveri xato bersa, Telegram sessiyasi o'chib ketmaydi, o'zi qayta
  ulanadi. Xotira katta bo'lsa ham ilova qotmaydi (vektorlar fayli 7 baravar kichik). Yangi eslatma darhol
  o'chib ketmaydi. Bot chati har yangi xabarda qayta chizilmaydi. O'zini qayta rejalashtirgan vazifa
  o'chmaydi. Native rejimda agent buyruqlar haqiqiy kompyuterda bajarilishini biladi.
- Ilgari "Doim" deb berilgan Telegram ruxsatlari endi aniq chatga bog'lanadi, shuning uchun bir marta qayta
  so'raladi.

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

### What's new in 0.5.0

- **Linked memory.** Notes link to each other with `[[links]]`, like in Obsidian. Every person, place or project
  has its own page: the notes that link to it, the ones that only name it (Uzbek and Russian endings count:
  "Jasurning", "Анной"), the names that come up with it, and what deep memory learned. One click turns a mention
  into a link. When recalling, memory follows the links one step.
- **Graph and "How it works".** The memory page shows every note, page, tag and deep-memory finding in one graph,
  which can also open in a window of its own. The "How it works" tab shows the path chats → notes → index → deep
  memory → recall with live numbers and a feed. Memory is in the ☰ menu too.
- **Pin any chat.** Right-click a chat, or open the ⋯ menu in its header → "Pin to top". Pinned chats stay at the
  top of the list.
- **Settings for each chat.** A model pill and a bypass button in the chat header: another model, or its own bypass
  state, for that chat alone. In a chat: `/model`, `/bypass`.
- **The agent in your own Chrome.** With the Playwright Extension, the agent works in your Chrome, in its own
  "Dictator" tab group, and never touches your other tabs. Without it, Dictator's profile, an incognito window or
  Edge is used; pick the mode on the Windows page.
- **Big files to Telegram.** A file on your PC can be sent up to Telegram's own limit (2 GB, 4 GB with Premium).
  Over 40 MB it uploads in the background and the chat is told when it's done. A file the agent hasn't been shown
  always asks first.
- **Smoother interface.** Focus rings no longer appear on a mouse click, only when you move with the keyboard. The
  menu slides open and closed; chats, icons and the wallpaper are cached, and the memory page never freezes the
  window.
- **Safer.** The whole codebase was reviewed. The agent can no longer open or read a file without asking through
  a Telegram link, a sticker or text on a page. It can't start commands through Windows-key shortcuts or the Run
  dialog, and it can't type into terminals. A message no longer goes to the wrong person: when a name doesn't
  match exactly, the agent asks which chat, and the approval shows the chat it found. Keys are hidden on the
  ChatGPT path too. The installer runs nothing from a folder other users can write to. Text dictated into a
  password field is never sent to the model.
- **Fixes.** A network or Telegram server error no longer deletes your Telegram session; it reconnects by itself.
  A large memory no longer freezes the app (the vectors file is 7 times smaller). A new note is no longer dropped
  right away. The bot chat isn't redrawn on every new message. A task that reschedules itself is kept. In native
  mode the agent knows its commands run on your real PC.
- Telegram "Always" answers are now tied to the exact chat, so they are asked once more.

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

### Что нового в 0.5.0

- **Связанная память.** Заметки ссылаются друг на друга через `[[ссылки]]`, как в Obsidian. У каждого человека,
  места или проекта своя страница: заметки со ссылкой на него, заметки, где он только упомянут (узбекские и
  русские окончания учитываются: «Jasurning», «Анной»), имена, которые встречаются рядом, и то, что узнала глубокая
  память. Упоминание превращается в ссылку одним щелчком. При вспоминании память проходит по ссылкам на один шаг.
- **Граф и «Как это работает».** На странице памяти все заметки, страницы, теги и находки глубокой памяти на одном
  графе; его можно открыть в отдельном окне. Вкладка «Как это работает» показывает путь чаты → заметки → индекс →
  глубокая память → вспоминание с живыми цифрами и лентой. Память есть и в меню ☰.
- **Закрепление любого чата.** Правый щелчок по чату или меню ⋯ в его заголовке → «Закрепить». Закреплённые чаты
  стоят вверху списка.
- **Настройки каждого чата.** В заголовке чата кнопки модели и bypass: другая модель или своё состояние bypass
  только для этого чата. В чате: `/model`, `/bypass`.
- **Агент в вашем Chrome.** С Playwright Extension агент работает в вашем Chrome, в своей группе вкладок
  «Dictator», и не трогает остальные вкладки. Без него используется профиль Dictator, окно инкогнито или Edge;
  режим выбирается на странице Windows.
- **Большие файлы в Telegram.** Файл с компьютера отправляется до предела самого Telegram (2 ГБ, с Premium 4 ГБ).
  Больше 40 МБ загружается в фоне, и чат получает сообщение, когда всё готово. Файл, который агенту не показывали,
  всегда требует разрешения.
- **Плавнее интерфейс.** Рамка фокуса больше не появляется при щелчке мышью, только при переходе с клавиатуры.
  Меню плавно открывается и закрывается; чат, значки и фон кешируются, а страница памяти не подвешивает окно.
- **Безопаснее.** Весь код заново проверен. Агент больше не может без спроса открыть или прочитать файл через
  ссылку Telegram, стикер или текст на странице. Он не может запускать команды через сочетания с клавишей Windows
  или окно «Выполнить» и не может печатать в терминалы. Сообщение больше не уйдёт не тому человеку: если имя не
  совпадает точно, агент спросит, какой это чат, а окно разрешения покажет найденный чат. Ключи скрываются и при
  работе через ChatGPT. Установщик ничего не запускает из папки, доступной другим пользователям для записи. Текст,
  надиктованный в поле пароля, никогда не уходит модели.
- **Исправления.** Ошибка сети или сервера Telegram больше не удаляет сессию Telegram: она переподключается сама.
  Большая память больше не подвешивает приложение (файл векторов в 7 раз меньше). Новая заметка больше не
  удаляется сразу. Чат бота не перерисовывается при каждом сообщении. Задача, которая сама себя перенесла,
  сохраняется. В режиме native агент знает, что его команды выполняются на вашем настоящем компьютере.
- Разрешения Telegram «Всегда» теперь привязаны к конкретному чату, поэтому их спросят ещё раз.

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
