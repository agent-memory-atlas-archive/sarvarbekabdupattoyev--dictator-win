; Dictator o'rnatuvchisining o'z matnlari (o'zbekcha). Kalitlar custom-en.isl va custom-ru.isl bilan bir xil.
[CustomMessages]
AppDescription=Windows va Telegram uchun AI agent, ovozli diktovka bilan

; Ruxsatlar sahifasi
PermCaption=Ruxsatlar
PermDesc=Dictator bu kompyuterda nimalardan foydalana oladi?
PermIntro=Dictator kompyuteringizda AI agentni (Hermes) ishga tushiradi. Agent faqat quyidagi ruxsatlar doirasida ishlaydi; har birini keyin Sozlamalarda o'zgartirishingiz mumkin.
PermMic=&Mikrofon: ovozli diktovka (gapirasiz, matn istalgan dasturga yoziladi)
PermAutostart=&Windows yonganda Dictator'ni ochish (laganchada belgi)
PermAwake=Agent ishlayotganda kompyuter &uxlab qolmasin
ModeGroup=Agent kompyuterni qanday boshqaradi:
ModeNative=&To'liq boshqaruv (tavsiya): terminal, fayllar, dasturlar va oynalar - sizning qoidalaringiz bilan (Ruxsat / So'rash / Hech qachon)
ModeDocker=&Izolyatsiya: agent Docker konteynerida yashaydi, kompyuterga faqat tasdiqlangan vositalar orqali tegadi (Docker Desktop kerak, avtomatik o'rnatiladi)

; AI model sahifasi
ModelCaption=AI model
ModelDesc=Agentning "miyasi" qaysi model bo'lsin?
ModelIntro=Kalit yoki hisobga kirish Dictator birinchi ochilganda so'raladi: ular Windows (DPAPI) bilan shifrlanadi va provayderdan boshqa joyga chiqmaydi.
ProvChatgpt=ChatGPT obunasi (Plus / Pro / Business): ChatGPT bilan kirasiz, API kalit kerak emas
ProvAnthropic=Claude (Anthropic API kaliti)
ProvOpenai=OpenAI API kaliti
ProvOpenrouter=OpenRouter: bitta kalit, yuzlab modellar
ProvXai=Grok (xAI API kaliti)
ProvOllamaCloud=Ollama Cloud (API kalit)
ProvOllama=Lokal model (Ollama): shu kompyuterda, internetsiz ishlaydi (Ollama ~1.9 GB + model yuklanadi)
ProvLmstudio=LM Studio (LM Studio'da o'zingiz ishga tushirgan model)
ProvLater=Keyinroq Dictator'da tanlayman
OllamaQwen4=qwen3:4b (~2.6 GB, 8 GB RAM)
OllamaQwen8=qwen3:8b (~5.2 GB, 16 GB RAM) - tavsiya
OllamaQwen14=qwen3:14b (~9.3 GB, 32 GB RAM yoki 12 GB GPU)
OllamaGptOss=gpt-oss:20b (~14 GB, 32 GB RAM yoki 16 GB GPU)

; Ovoz modeli sahifasi
VoiceCaption=Nutqni tanish modeli
VoiceDesc=Ovozingizni matnga qaysi Whisper modeli aylantirsin?
VoiceIntro=Model shu kompyuterda ishlaydi (internetga hech narsa yuborilmaydi). Katta modellar aniqroq, lekin GPU'siz sekinroq.
VoiceGpuFound=NVIDIA videokartasi topildi: diktovka GPU'da ishlaydi.
VoiceNoGpu=NVIDIA videokartasi topilmadi: diktovka protsessorda ishlaydi.
WhisperAuto=Avtomatik (%1)
WhisperTiny=tiny (~75 MB): eng tez, eng kam aniq
WhisperBase=base (~145 MB)
WhisperSmall=small (~480 MB): protsessorda yaxshi ishlaydi
WhisperMedium=medium (~1.5 GB)
WhisperTurbo=large-v3-turbo (~1.6 GB): eng aniq, GPU bilan eng yaxshi
WhisperNone=Hozir yuklamaslik (diktovka birinchi ishlatilganda yuklaydi)

; Vazifalar sahifasi ("kerakli narsalar")
NeedsCaption=Kerakli qismlar
NeedsDesc=O'rnatuvchi bularni o'zi rasmiy manbalardan yuklab oladi.
GroupNeeds=Avtomatik yuklab o'rnatiladi:
TaskAgent=Hermes agenti: agentning o'zi (~700 MB, rasmiy o'rnatuvchi, qat'iy versiya)
TaskGpu=Diktovka uchun NVIDIA GPU tezlashtirish (CUDA kutubxonalari, ~1.5 GB)
TaskMemory=Shu kompyuterdagi chuqur xotira: suhbatlar va faktlarni eslab qoladi (Hindsight + PostgreSQL, ~1 GB)
TaskDocker=Izolyatsiya rejimi uchun Docker Desktop (~600 MB; kompyuterni qayta yoqish kerak bo'lishi mumkin)
TaskPath=&dictator va agent-harness buyruqlarini PATH'ga qo'shish
GroupShortcuts=Yorliqlar:

; Tayyor sahifasi
ReadyPerms=Ruxsatlar:
ReadyModel=AI model:
ReadyVoice=Nutq modeli:
ReadyDownloads=O'rnatuvchi yuklab oladi (rasmiy manbalardan, tekshirilgan holda):
ReadyDlRuntime=Python 3.12 va kutubxonalar (~600 MB, PyPI, xeshlar uv.lock'dan)
ReadyDlUv=uv %1 (GitHub, SHA-256 qat'iy)
ReadyDlVc=Microsoft Visual C++ runtime (Microsoft, imzo tekshiriladi)
ReadyKeyLater=Kalit yoki hisobga kirish Dictator birinchi ochilganda so'raladi.
ReadyNone=yo'q

; Jarayon
StepsCaption=Yuklab olinmoqda va sozlanmoqda
StepsDesc=O'rnatuvchi Dictator uchun kerakli hamma narsani yuklab oladi. Internet tezligiga qarab 5-20 daqiqa davom etadi.
StepVc=Microsoft Visual C++ runtime
StepRuntime=Python 3.12 va kutubxonalar
StepDocker=Docker Desktop
StepUser=Sozlamalar, modellar va agent
StepStarting=boshlanmoqda...
StepDownloading=%1 yuklanmoqda
StepElapsed=%1 daq

; Xatolar va savollar
RuntimeFailed=Python va kutubxonalarni o'rnatib bo'lmadi (internet yo'qmi yoki yuklash bloklanganmi?).%n%nJurnal: %1%n%nQayta urinilsinmi?
UserStepsFailed=Dictator o'rnatildi, lekin ba'zi yuklashlar tugamadi:%n%n%1%n%nDictator ularni birinchi ishga tushganda yakunlaydi. Jurnal: %2
VcFailed=Visual C++ runtime o'rnatilmadi (%1). Uni https://aka.ms/vs/17/release/vc_redist.x64.exe dan o'rnatmaguningizcha Dictator ochilmasligi mumkin.
VcSkipped=Visual C++ runtime tekshiruvi o'tkazib yuborildi (faqat joriy foydalanuvchi uchun o'rnatilmoqda).
DockerFailed=Docker Desktop o'rnatilmadi (%1). Uni https://www.docker.com/products/docker-desktop/ dan o'rnating - Dictator konteynerini keyingi ishga tushishda quradi.
AskRemoveData=Dictator ma'lumotlaringiz ham o'chirilsinmi?%n%nSozlamalar, chatlar, xotira, Telegram sessiyasi, yuklangan modellar va Hermes agenti (AppData\Local\Dictator).%n%nKeyin qayta o'rnatish uchun saqlab qolmoqchi bo'lsangiz, Yo'q tugmasini bosing.

; Update mode (/UPDATE=1, started by Dictator's updater)
UpdateAppStillRunning=Dictator ikki daqiqa ichida yopilmadi, shuning uchun yangilanish o'rnatilmadi. Dictator'ni tray belgisi orqali yoping va qayta yangilang.
UpdateAppReopened=Yangilanish paytida Dictator qayta ochildi, shuning uchun yangilanish o'rnatilmadi. Dictator'ni yoping va qayta yangilang.
