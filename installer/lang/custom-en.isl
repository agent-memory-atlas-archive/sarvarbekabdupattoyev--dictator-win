; Dictator Setup's own texts (English). Keys must match custom-uz.isl and custom-ru.isl.
[CustomMessages]
AppDescription=AI agent for Windows and Telegram, with voice dictation

; Permissions page
PermCaption=Permissions
PermDesc=What may Dictator use on this computer?
PermIntro=Dictator runs an AI agent (Hermes) on your PC. It acts only within the permissions below; you can change every one later in Settings.
PermMic=&Microphone: voice dictation (talk, and the text is typed into any app)
PermAutostart=Open Dictator when &Windows starts (tray icon)
PermAwake=Keep the PC &awake while the agent is working
ModeGroup=How the agent controls the computer:
ModeNative=&Full control (recommended): terminal, files, apps and windows, under your rules (Allow / Ask / Never)
ModeDocker=&Isolated: the agent lives in a Docker container and reaches the PC only through approved tools (needs Docker Desktop, installed automatically)

; AI model page
ModelCaption=AI model
ModelDesc=Which model should be the agent's brain?
ModelIntro=Keys and sign-in are asked when Dictator opens for the first time: they are encrypted with Windows (DPAPI) and never leave your PC except to the provider.
ProvChatgpt=ChatGPT plan (Plus / Pro / Business): sign in with ChatGPT, no API key
ProvAnthropic=Claude (Anthropic API key)
ProvOpenai=OpenAI API key
ProvOpenrouter=OpenRouter: one key, hundreds of models
ProvXai=Grok (xAI API key)
ProvOllamaCloud=Ollama Cloud (API key)
ProvOllama=Local model with Ollama: runs on this PC, works offline (downloads Ollama ~1.9 GB + the model)
ProvLmstudio=LM Studio (a model you already run in LM Studio)
ProvLater=Decide later in Dictator
OllamaQwen4=qwen3:4b (~2.6 GB, 8 GB RAM)
OllamaQwen8=qwen3:8b (~5.2 GB, 16 GB RAM) - recommended
OllamaQwen14=qwen3:14b (~9.3 GB, 32 GB RAM or 12 GB GPU)
OllamaGptOss=gpt-oss:20b (~14 GB, 32 GB RAM or 16 GB GPU)

; Voice model page
VoiceCaption=Speech model
VoiceDesc=Which Whisper model should turn your voice into text?
VoiceIntro=The model runs on this PC (nothing is sent to the internet). Larger models are more accurate but slower without a GPU.
VoiceGpuFound=An NVIDIA graphics card was found: dictation will run on the GPU.
VoiceNoGpu=No NVIDIA graphics card was found: dictation will run on the processor.
WhisperAuto=Automatic (%1)
WhisperTiny=tiny (~75 MB): fastest, least accurate
WhisperBase=base (~145 MB)
WhisperSmall=small (~480 MB): good on a processor
WhisperMedium=medium (~1.5 GB)
WhisperTurbo=large-v3-turbo (~1.6 GB): most accurate, best with a GPU
WhisperNone=Don't download now (dictation downloads it when first used)

; Tasks page ("what else is needed")
NeedsCaption=Required components
NeedsDesc=Setup downloads these by itself from their official sources.
GroupNeeds=Downloaded and installed automatically:
TaskAgent=Hermes agent: the agent itself (~700 MB, official installer, pinned version)
TaskGpu=NVIDIA GPU acceleration for dictation (CUDA libraries, ~1.5 GB)
TaskMemory=Deep memory on this PC: remembers your chats and facts (Hindsight + PostgreSQL, ~1 GB)
TaskDocker=Docker Desktop for the isolated mode (~600 MB; a restart may be needed)
TaskPath=Add the &dictator and agent-harness commands to PATH
GroupShortcuts=Shortcuts:

; Ready page
ReadyPerms=Permissions:
ReadyModel=AI model:
ReadyVoice=Speech model:
ReadyDownloads=Setup will download (from official sources, verified):
ReadyDlRuntime=Python 3.12 and libraries (~600 MB, PyPI, hashes from uv.lock)
ReadyDlUv=uv %1 (GitHub, SHA-256 pinned)
ReadyDlVc=Microsoft Visual C++ runtime (Microsoft, signature checked)
ReadyKeyLater=The key or sign-in is asked when Dictator first opens.
ReadyNone=none

; Progress
StepsCaption=Downloading and setting up
StepsDesc=Setup downloads everything Dictator needs. This takes 5-20 minutes depending on your internet.
StepVc=Microsoft Visual C++ runtime
StepRuntime=Python 3.12 and libraries
StepDocker=Docker Desktop
StepUser=Settings, models and the agent
StepStarting=starting...
StepDownloading=downloading %1
StepElapsed=%1 min

; Errors and questions
RuntimeFailed=Python and the libraries could not be installed (no internet or a blocked download?).%n%nLog: %1%n%nTry again?
UserStepsFailed=Dictator is installed, but some downloads did not finish:%n%n%1%n%nDictator will finish them on its first start. Log: %2
VcFailed=The Visual C++ runtime could not be installed (%1). Dictator may not start until it is installed from https://aka.ms/vs/17/release/vc_redist.x64.exe
VcSkipped=Visual C++ runtime check skipped (installing for the current user only).
DockerFailed=Docker Desktop could not be installed (%1). Install it from https://www.docker.com/products/docker-desktop/ and Dictator will build its container on the next start.
AskRemoveData=Also delete your Dictator data?%n%nSettings, chats, memory, the Telegram session, downloaded models and the Hermes agent (AppData\Local\Dictator).%n%nChoose No to keep them for a later reinstall.

; Update mode (/UPDATE=1, started by Dictator's updater)
UpdateAppStillRunning=Dictator didn't close within two minutes, so the update was not installed. Quit Dictator from its tray icon and update again.
UpdateAppReopened=Dictator was opened again while it was being updated, so the update was not installed. Quit Dictator and update again.
