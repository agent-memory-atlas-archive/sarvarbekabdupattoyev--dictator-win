# Dictator for Windows

Telegram'ning macOS uchun [Dictator](https://github.com/TelegramMessenger/Dictator) dasturining Windows 11 versiyasi.
AI agent ([Hermes Agent](https://github.com/NousResearch/hermes-agent)) kompyuteringizda ishlaydi. U Telegram'da
sizning nomingizdan o'qiydi va yozadi (siz bergan ruxsatlar doirasida), Windows'ni boshqaradi, ovozli diktovkani
istalgan dasturga yozib beradi. Agent bilan dastur oynasidagi chatda yoki o'zingizning Telegram botingiz orqali
gaplashasiz.

## O'rnatish

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1            # native (to'liq boshqaruv) rejim
powershell -ExecutionPolicy Bypass -File install.ps1 -Mode docker  # izolyatsiyalangan rejim
```

Keyin Start menyusidan **Dictator**'ni oching:
1. **Model** sahifasida provayderni tanlang:
   - **ChatGPT obunasi (Codex orqali kirish)**: *ChatGPT bilan kirish* tugmasini bosing. Dastur kod ko'rsatadi va
     `auth.openai.com/codex/device` sahifasini ochadi; kodni kiritib, ruxsat bering. API kalit kerak emas,
     ChatGPT Plus/Pro/Business limitidan foydalaniladi. Codex ilovangiz yoki CLI'dagi kirish buzilmaydi
     (Dictator alohida sessiya oladi).
   - Boshqa provayderlar: API kalitni kiriting (kalit DPAPI bilan shifrlanib saqlanadi).
2. **Bosh sahifa** → *Ishga tushirish*. Agent tayyor bo'lgach, **Chat** sahifasida yozishingiz mumkin.
3. **Telegram** sahifasida akkauntingizni ulang (my.telegram.org'dan api_id/api_hash, telefon va kodni o'zingiz kiritasiz).
4. Ixtiyoriy: **Telegram bot** sahifasida @BotFather'dan olingan bot tokenini kiriting va `/pair` bilan bog'lang.

## Ishlash rejimlari

| | Native (sukut bo'yicha) | Docker |
|---|---|---|
| Agent qayerda | Windows'da, `%LOCALAPPDATA%\Dictator\hermes` | `dictator-agent` konteynerida |
| Kompyuterni boshqarish | To'liq: terminal, fayllar, dasturlar + UI Automation | Faqat Dictator vositalari orqali (UI Automation, PowerShell — so'rov bilan) |
| Model kaliti | Proksida qo'shiladi, lekin agent siz bilan bir foydalanuvchi | Konteynerga hech qachon kirmaydi |
| Internetsiz rejim | Yo'q | Bor (`--network none`) |

Ikkala rejimda ham agentning har bir model so'rovi Dictator proksisi orqali o'tadi (har ishga tushishda yangi token).
Begonalarning xabarlarini o'qigan sessiya xavfli amal bajarmoqchi bo'lsa, sizdan so'raladi (injection guard).
Telegram amallari uchun Allow/Ask/Never qoidalari amal qiladi.

## Buyruq qatori

```powershell
agent-harness status | start | stop | restart | reset | journal
agent-harness ask local-1 "salom"
agent-harness config show
dictator doctor          # sozlash bosqichlari (boshqa AI agentlar uchun ham)
dictator mcp             # Claude Code / Claude Desktop uchun MCP server: claude mcp add dictator -- dictator mcp
```

## macOS versiyasidan farqlar

- Telegram Desktop'da ichki "AI Assistant" chati yo'q. Uning o'rnida dastur oynasidagi chat va Telegram bot ishlatiladi.
  Agentning Telegram amallarini akkauntingizda Telethon bajaradi.
- Loom vidjetlari va Telegram ekranlarini o'zgartiruvchi add-on'lar faqat Telegram for macOS'da mavjud. Windows'da
  agent javobni matn, jadval, rasm yoki fayl ko'rinishida beradi.
- AppleScript'lar o'rnini PowerShell/COM skriptlari va UI Automation egalladi.

## Ishlab chiquvchilar uchun

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — tuzilma; `docs/study/` — asl loyihaning batafsil tahlili.
Testlar: `uv run --extra dev pytest -q`. Smoke testlar (API kalitisiz, soxta model bilan): `scripts/smoke_native.py`,
`scripts/smoke_docker.py`.
