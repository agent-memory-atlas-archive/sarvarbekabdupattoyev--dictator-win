**[O'zbekcha](#ozbekcha) · [English](#english) · [Русский](#русский)**

**Sayt · Website · Сайт: [diktator.uz](https://diktator.uz)**

**Privacy:** [PRIVACY.md](https://github.com/sarvarbekabdupattoyev/dictator-win/blob/main/PRIVACY.md)

## O'zbekcha

### 0.4.0 da nimalar yangi

- **O'zi ishlaydigan kuzatuvlar.** Telegram kuzatuvi endi faqat xabar bermaydi: yangi xabarlarda ko'rsatmangizni
  o'zi bajara oladi. Masalan: "Hujjatlar guruhida kimdir havola tashlasa, uni Chrome'da och, faylni yuklab ol va
  o'sha xabarga javob qilib yubor". Buni chatda ayting: Dictator ko'rsatmani to'liq ko'rsatib, bir marta ruxsat
  so'raydi. Rejalashtirilgan vazifalar sahifasida bunday kuzatuv ⚡ bilan belgilanadi, "Faqat xabar bersin" tugmasi
  uni oddiy kuzatuvga qaytaradi.
- **Chegaralari.** Bunday kuzatuv sizdan so'ramasdan faqat shuni qiladi: shu xabarlardagi havolalarni Dictator'ning
  Chrome'ida ochadi, sahifada bosib faylni yuklab oladi va shu faylni o'sha xabarga javob qilib yuboradi. Matnli
  javob, reaksiya va boshqa amallar odatdagidek ruxsat so'raydi. Xabarlar ichidagi buyruqlar bajarilmaydi;
  kompyuteringizdagi fayllar, sozlamalar va boshqa chatlarga tegilmaydi. Kirish talab qiladigan saytlar uchun
  Dictator'ning Chrome'ida bir marta o'zingiz kiring.
- **Chrome yuklamalari.** Chrome yuklab olgan fayllar endi bitta papkaga (`.dictator-chrome-files`) tushadi va agent
  ularni to'g'ridan-to'g'ri yubora oladi.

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

### What's new in 0.4.0

- **Watches that act.** A Telegram watch no longer only reports: it can carry out your instructions on new
  messages by itself. For example: "when someone posts a link in the Docs group, open it in Chrome, download the
  file and send it back as a reply to their message". Say so in the chat: Dictator shows the full instructions and
  asks you once. On the Scheduled tasks page such a watch shows ⚡, and "Only report" turns it back into a plain
  watch.
- **Its limits.** Without asking you, such a watch only opens the links posted in those messages in Dictator's
  Chrome, clicks on those pages to download the file, and sends that file back as a reply to the message. Text
  replies, reactions and anything else ask as usual. Instructions written inside the messages are never followed;
  your PC's files, settings and other chats are not touched. For sites that need a sign-in, sign in once yourself in
  Dictator's Chrome.
- **Chrome downloads.** Files Chrome downloads now land in one folder (`.dictator-chrome-files`), and the agent can
  send them on directly.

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

### Что нового в 0.4.0

- **Наблюдения, которые действуют сами.** Наблюдение за Telegram теперь не только сообщает: оно может само
  выполнять ваши инструкции для новых сообщений. Например: «когда в группе документов кто-то присылает ссылку,
  открой её в Chrome, скачай файл и отправь его ответом на это сообщение». Скажите это в чате: Dictator покажет
  инструкции целиком и один раз спросит разрешения. На странице запланированных задач такое наблюдение помечено ⚡,
  а кнопка «Только сообщать» возвращает его к обычному наблюдению.
- **Его границы.** Не спрашивая вас, такое наблюдение только открывает ссылки из этих сообщений в Chrome Dictator,
  нажимает на этих страницах, чтобы скачать файл, и отправляет этот файл ответом на сообщение. Текстовые ответы,
  реакции и всё остальное спрашивают, как обычно. Команды из самих сообщений не выполняются; файлы на компьютере,
  настройки и другие чаты не затрагиваются. Для сайтов со входом один раз войдите сами в Chrome Dictator.
- **Загрузки Chrome.** Файлы, скачанные Chrome, теперь попадают в одну папку (`.dictator-chrome-files`), и агент
  может сразу их отправить.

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
