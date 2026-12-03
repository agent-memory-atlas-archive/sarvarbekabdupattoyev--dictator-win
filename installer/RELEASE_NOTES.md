**[O'zbekcha](#ozbekcha) · [English](#english) · [Русский](#русский)**

**Sayt · Website · Сайт: [diktator.uz](https://diktator.uz)**

Free code signing provided by [SignPath.io](https://about.signpath.io), certificate by [SignPath Foundation](https://signpath.org).
**Code signing policy:** [CODE_SIGNING_POLICY.md](https://github.com/sarvarbekabdupattoyev/dictator-win/blob/main/CODE_SIGNING_POLICY.md) · **Privacy:** [PRIVACY.md](https://github.com/sarvarbekabdupattoyev/dictator-win/blob/main/PRIVACY.md)

## O'zbekcha

### 0.3.0 da nimalar yangi

- **Ilova ichida yangilanish.** Dictator GitHub'dagi yangi versiyani o'zi topadi: chat ro'yxati ostida
  "Dictator X ga yangilash" tugmasi chiqadi. Yangilash sozlamalar, kalitlar, chatlar, xotira va modellarni saqlab
  qoladi, faqat dastur fayllarini almashtiradi va Dictator'ni o'zi qayta ochadi. O'rnatuvchi hajmi, SHA-256 va relizning
  Ed25519 imzosi bilan tekshiriladi.
- **Model ro'yxati.** Model endi provayderning o'z ro'yxatidan tanlanadi (nomi, fikrlash darajalari, kontekst, narx).
- **Foydalanish va limitlar.** ChatGPT obunasining 5 soatlik va haftalik limitlari, API kalitlarining limitlari,
  OpenRouter krediti va Dictator'ning bugungi so'rovlari.
- **Claude Code.** Uning modelini tanlash, obuna limitlari (status line orqali, ixtiyoriy) va modellar bo'yicha
  tokenlar.

0.2.0 dan yangilash: shu versiyani bir marta qo'lda o'rnating (ma'lumotlar saqlanadi). Keyingi versiyalar ilova
ichidan yangilanadi.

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

### What's new in 0.3.0

- **In-app updates.** Dictator finds a new version on GitHub by itself: an "Update Dictator to X" button shows
  under the chat list. Updating keeps settings, keys, chats, memory and models, replaces only the program files and
  opens Dictator again. The installer is checked against its size, SHA-256 and
  the release's Ed25519 signature.
- **Model list.** Pick the model from the provider's own list (names, reasoning levels, context, price).
- **Usage and limits.** The ChatGPT plan's 5-hour and weekly limits, API keys' rate limits, OpenRouter credit and
  Dictator's requests today.
- **Claude Code.** Choose its model, see its plan limits (through its status line, opt-in) and tokens per model.

Coming from 0.2.0: install this version once by hand (your data is kept). Later versions update from inside the app.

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

### Что нового в 0.3.0

- **Обновление внутри приложения.** Dictator сам находит новую версию на GitHub: под списком чатов появляется
  кнопка «Обновить Dictator до X». Обновление сохраняет настройки, ключи, чаты, память и модели, заменяет только
  файлы программы и снова открывает Dictator. Установщик проверяется по размеру, SHA-256 и
  подписи Ed25519 релиза.
- **Список моделей.** Модель выбирается из списка самого провайдера (названия, уровни рассуждения, контекст, цена).
- **Использование и лимиты.** Лимиты подписки ChatGPT на 5 часов и неделю, лимиты API-ключей, кредит OpenRouter и
  запросы Dictator за сегодня.
- **Claude Code.** Выбор его модели, лимиты подписки (через строку состояния, по желанию) и токены по моделям.

С версии 0.2.0: установите эту версию один раз вручную (данные сохранятся). Следующие версии обновляются из
приложения.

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
