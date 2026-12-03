; Собственные тексты установщика Dictator (русский). Ключи совпадают с custom-en.isl и custom-uz.isl.
[CustomMessages]
AppDescription=AI-агент для Windows и Telegram с голосовым вводом

; Страница разрешений
PermCaption=Разрешения
PermDesc=Чем Dictator может пользоваться на этом компьютере?
PermIntro=Dictator запускает на вашем ПК AI-агента (Hermes). Агент действует только в рамках этих разрешений; каждое можно изменить позже в Настройках.
PermMic=&Микрофон: голосовой ввод (говорите, и текст печатается в любом приложении)
PermAutostart=Открывать Dictator при запуске &Windows (значок в трее)
PermAwake=Не давать компьютеру &засыпать, пока агент работает
ModeGroup=Как агент управляет компьютером:
ModeNative=&Полный доступ (рекомендуется): терминал, файлы, программы и окна - по вашим правилам (Разрешить / Спросить / Никогда)
ModeDocker=&Изоляция: агент живёт в контейнере Docker и касается ПК только через одобренные инструменты (нужен Docker Desktop, ставится автоматически)

; Страница AI-модели
ModelCaption=AI-модель
ModelDesc=Какая модель будет «мозгом» агента?
ModelIntro=Ключ или вход спрашиваются при первом запуске Dictator: они шифруются средствами Windows (DPAPI) и уходят только провайдеру.
ProvChatgpt=Подписка ChatGPT (Plus / Pro / Business): вход через ChatGPT, без API-ключа
ProvAnthropic=Claude (ключ Anthropic API)
ProvOpenai=Ключ OpenAI API
ProvOpenrouter=OpenRouter: один ключ, сотни моделей
ProvXai=Grok (ключ xAI API)
ProvOllamaCloud=Ollama Cloud (API-ключ)
ProvOllama=Локальная модель (Ollama): работает на этом ПК без интернета (скачиваются Ollama ~1,9 ГБ и модель)
ProvLmstudio=LM Studio (модель, которую вы запускаете в LM Studio)
ProvLater=Выберу позже в Dictator
OllamaQwen4=qwen3:4b (~2,6 ГБ, 8 ГБ ОЗУ)
OllamaQwen8=qwen3:8b (~5,2 ГБ, 16 ГБ ОЗУ) - рекомендуется
OllamaQwen14=qwen3:14b (~9,3 ГБ, 32 ГБ ОЗУ или GPU 12 ГБ)
OllamaGptOss=gpt-oss:20b (~14 ГБ, 32 ГБ ОЗУ или GPU 16 ГБ)

; Страница модели речи
VoiceCaption=Модель распознавания речи
VoiceDesc=Какая модель Whisper будет превращать голос в текст?
VoiceIntro=Модель работает на этом ПК (в интернет ничего не отправляется). Большие модели точнее, но без GPU медленнее.
VoiceGpuFound=Найдена видеокарта NVIDIA: голосовой ввод будет работать на GPU.
VoiceNoGpu=Видеокарта NVIDIA не найдена: голосовой ввод будет работать на процессоре.
WhisperAuto=Автоматически (%1)
WhisperTiny=tiny (~75 МБ): самая быстрая, наименее точная
WhisperBase=base (~145 МБ)
WhisperSmall=small (~480 МБ): хороша на процессоре
WhisperMedium=medium (~1,5 ГБ)
WhisperTurbo=large-v3-turbo (~1,6 ГБ): самая точная, лучше всего с GPU
WhisperNone=Не скачивать сейчас (скачается при первом использовании)

; Страница задач («что ещё нужно»)
NeedsCaption=Необходимые компоненты
NeedsDesc=Установщик сам скачает их из официальных источников.
GroupNeeds=Скачиваются и устанавливаются автоматически:
TaskAgent=Агент Hermes: сам агент (~700 МБ, официальный установщик, фиксированная версия)
TaskGpu=Ускорение голосового ввода на GPU NVIDIA (библиотеки CUDA, ~1,5 ГБ)
TaskMemory=Глубокая память на этом ПК: запоминает переписку и факты (Hindsight + PostgreSQL, ~1 ГБ)
TaskDocker=Docker Desktop для режима изоляции (~600 МБ; может потребоваться перезагрузка)
TaskPath=Добавить команды &dictator и agent-harness в PATH
GroupShortcuts=Ярлыки:

; Страница готовности
ReadyPerms=Разрешения:
ReadyModel=AI-модель:
ReadyVoice=Модель речи:
ReadyDownloads=Установщик скачает (из официальных источников, с проверкой):
ReadyDlRuntime=Python 3.12 и библиотеки (~600 МБ, PyPI, хеши из uv.lock)
ReadyDlUv=uv %1 (GitHub, фиксированный SHA-256)
ReadyDlVc=Среда выполнения Microsoft Visual C++ (Microsoft, подпись проверяется)
ReadyKeyLater=Ключ или вход спрашиваются при первом запуске Dictator.
ReadyNone=нет

; Ход установки
StepsCaption=Загрузка и настройка
StepsDesc=Установщик скачивает всё, что нужно Dictator. В зависимости от интернета это займёт 5-20 минут.
StepVc=Среда выполнения Microsoft Visual C++
StepRuntime=Python 3.12 и библиотеки
StepDocker=Docker Desktop
StepUser=Настройки, модели и агент
StepStarting=запуск...
StepDownloading=скачивается %1
StepElapsed=%1 мин

; Ошибки и вопросы
RuntimeFailed=Не удалось установить Python и библиотеки (нет интернета или загрузка заблокирована?).%n%nЖурнал: %1%n%nПовторить?
UserStepsFailed=Dictator установлен, но часть загрузок не завершилась:%n%n%1%n%nDictator завершит их при первом запуске. Журнал: %2
VcFailed=Не удалось установить среду Visual C++ (%1). Dictator может не запуститься, пока вы не установите её с https://aka.ms/vs/17/release/vc_redist.x64.exe
VcSkipped=Проверка среды Visual C++ пропущена (установка только для текущего пользователя).
DockerFailed=Не удалось установить Docker Desktop (%1). Установите его с https://www.docker.com/products/docker-desktop/ - Dictator соберёт контейнер при следующем запуске.
AskRemoveData=Удалить и ваши данные Dictator?%n%nНастройки, чаты, память, сеанс Telegram, скачанные модели и агент Hermes (AppData\Local\Dictator).%n%nВыберите «Нет», чтобы сохранить их для повторной установки.

; Update mode (/UPDATE=1, started by Dictator's updater)
UpdateAppStillRunning=Dictator не закрылся за две минуты, поэтому обновление не установлено. Закройте Dictator через значок в трее и обновите снова.
UpdateAppReopened=Во время обновления Dictator был открыт снова, поэтому обновление не установлено. Закройте Dictator и обновите снова.
