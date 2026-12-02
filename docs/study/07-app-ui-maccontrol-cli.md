# 07 — Desktop app (menu bar + window), Mac control, command-line tools

Source studied: `D:\Dev\harness\upstream-dictator` (Swift, macOS 14+, Apple silicon). Product name **Dictator**
(bundle id `org.telegram.agent-harness`, internal names "Agent Harness" / "Teleharness"). The app hosts an AI agent
(Hermes) inside a private Linux VM and exposes it in Telegram for macOS; this file covers the host app shell, its
settings UI, the Mac-side control surfaces the agent gets, and the two CLIs. Paths below are relative to the repo.

Key files: `Sources/AgentHarnessApp/{AgentHarnessApp,HarnessController*,StatusBar,StatusPanel,DesktopView,KeepMacAwake,L10n}.swift`,
`Sources/AgentHarnessApp/Settings/*.swift`, `Sources/HarnessCore/{MacScripts,MacControl,MacAccess,MacFiles,MacRender,MacRuntimes,DesktopPointerGate,Harness+Computer,Harness+Controls,Harness+Google}.swift`,
`Sources/HarnessCore/Updates/*.swift`, `Sources/AgentHarness/main.swift`, `Sources/DictatorSetup/*.swift`,
`Sources/DictatorTool/main.swift`, `App/Info.plist`, `AgentHarness.entitlements`, `plugins/{mac-apps,files}.md`,
`docs/{setup,support}.md`, `Sources/AgentHarnessApp/Resources/en.lproj/Localizable.strings`.

---

## 0. App shell and process model

| Aspect | macOS implementation | Notes for the port |
|---|---|---|
| Binary layout | `Dictator.app/Contents/MacOS/Dictator` (GUI), `Contents/Helpers/dictator` (setup CLI, signed as `org.telegram.agent-harness.setup`), `agent-desktop` + `agent-desktop-macos-helper` next to the main exe; separate `AgentHarnessCLI.app/.../agent-harness` symlinked to `bin/agent-harness` | Same exe doubles as two stdio servers: `Dictator mac-control-mcp` (MacControl.serve) and `MediaWorker.serveArgument`, checked first in `init()` |
| App type | `LSUIElement=true` (agent app, no Dock by default); `AppPresence.applyAtLaunch()` switches to `.regular` unless *menu bar only* is set | SwiftUI `MenuBarExtra(isInserted: false)` is a dummy; the real status item is AppKit (`StatusBar`) |
| Single instance | `InstanceLock.forHarness()` acquired with 8 s wait in `HarnessController.init`. Loser sets `anotherCopyRunning`, activates the other running instance (same bundle id) and terminates | Message: "Another copy of Dictator is already running (pid N). Quit it first." |
| Launch | `applicationDidFinishLaunching`: install status item → apply Dock icon → refresh login-item state → open settings window unless `setupDone && (menuBarOnly || launchedAtLogin)` → prepare dictation HUD/controller → `controller.start()` if paired and `canStart` | `launchedAtLogin` detected from the Apple Event `keyAELaunchedAsLogInItem` |
| URL scheme | `agent-harness://connect` (pair), `://start` (ensureRunning), `://open/<section>` (route), `://preview/<section>`, `://install/<pluginId>` | Registered in Info.plist `CFBundleURLTypes` |
| Reopen | Dock click with no visible windows → `SettingsWindow.show()` | |
| Signals | SIGTERM/SIGINT/SIGHUP ignored and re-routed to `NSApp.terminate`; hard `exit(0)` after 45 s (`forcedQuitDelay`) | |
| Quit | `applicationShouldTerminate` → stop keep-awake, stop dictation, `controller.stopForQuit` (stops VM gracefully) → `.terminateLater` | |
| Refresh loop | `refreshNow()` re-polls the core every 1.5 s when a window is visible/busy, else every 10 s (20% timer tolerance) | Drives every page; pages are rebuilt from state |
| Localization | `L10n.tr(key, args…)` over `Localizable.strings` (1304 keys) in en, ru, uk, es, it, fa (RTL: `L10n.directional`, `directionalText`); falls back to English, numbers formatted with the selected locale | Key prefixes ≈ page names: settingsTips 192, pluginsPage 137, homePage 137, harnessController 135, computerPage 92, dictationPage 86, setupLab 66, modelPage 62, settingsWindow 51, section 51, dictationOnboardingView 51, memoryPage 45, permissionPages 27, desktopView 19, telegramBotSetup 15, telegramActivityPage 15, updatesPage 12, statusPanel 11, settingsAbout 11, statusBar 7 |
| Privacy strings | Apple Events ("runs the approved scripts you allow…"), Microphone, Speech Recognition, Accessibility | Entitlements: `com.apple.security.virtualization`, `com.apple.security.automation.apple-events` |

`HarnessController` (`@Observable`, main-actor singleton) is the single view-model: it owns the `Harness` core,
exposes ~120 observable properties (phase, detail, progress, setup, paired, hasModelKey, provider/model, accounts,
plugins, MCP servers, memories, secrets, update state, Telegram bot, VM stats, console…) and every UI action.
Phases (`HarnessPhase`): `notProvisioned` "Not set up", `stopped` "Stopped", `provisioning` "Getting ready",
`installingPlugin` "Installing a plugin", `starting` "Starting the agent", `ready` "Running", `failed` "Something went wrong".

Core callbacks wired in `init`: `confirmMacScript` (all approval prompts, §2.3), `macMCP.requestAccessibility`,
`onCredentialsChanged` (→ restart agent), `onPluginInstallProgress`, `onAgentBehind` (→ agent update),
`onRestartRequested`, `incidents.onChange`, `onUnresponsive` (→ restart), `onShowWindow(section)` (agent asks the
app to open a page), `onPairingChanged`, `onGoogleChanged`, `vault.onRequest` (agent asks for a secret → opens
Secrets page), plus a control socket (`startControl`) and setup routes (§4.3).

---

## 1. Settings window

### 1.1 Frame
- 980×680 window (min 880×600), transparent title bar, frame autosaved (`Teleharness.main`), opens with a "morph"
  animation from the status-bar icon. One instance (`SettingsWindow.shared`).
- Sidebar groups (`Section.groups`): *(none)* **Home**, **Dictation** · *Agent*: **Model**, **Computer**,
  **Plugins**, **Memory** · *Permissions*: **Telegram**, **Mac**, **Secrets** · *Other*: **Updates** ·
  *Developer* (only if `UserDefaults developerPages`): **Setup Lab**; Debug builds add **HUD Lab**. `activity` is a
  hidden section routed into Computer → Activity.
- Sidebar search (⌘F) over `SettingsSearch.entries`: each entry = title + section + focus row id + keywords
  (e.g. "Open at Login" → `home.openAtLogin`, keywords "launch startup … autostart login item"). Selecting scrolls to
  and highlights the focus row. Open-at-login / menu-bar-only entries are hidden until setup is done.
- Keyboard: ↑/↓ step sections (when no query and focus isn't in a field), ⌘[ back (history stack).
- Every page is a declarative list of `SettingsRowSpec(id, key, icon, title, subtitle, accessory, action)` built by a
  static `build(entries, controller, state, invalidate)`; accessories: toggle, button, primary, featured, choice
  (segmented Allow/Ask/Never), menu, stepper, slider, input (fields + buttons, secure fields), chips, meter,
  progress, spinner, text, log, more (… menu), recorder (shortcut). Confirmation sheets via
  `SettingsAlert.confirm(title, text, ok:, destructive:)`. **This row-spec model maps 1:1 to a web UI.**
- Transient `controller.message` is shown as a toast/banner on the page.
- Visual effects (Dust, Grains, NameGag, PressTile, SettingsEffects, Tips "drag the brain") are cosmetic; skip.

### 1.2 Home (`HomePage.swift`, `SetupJourney.swift`, `HomeAISetup.swift`)
Top: hero (animated brain, status line, primary button, … menu).
- **Status line** (`HomeSettingsPage.status`): "Setup needs attention" / "Sign in to ChatGPT again" / "Getting ready"
  / "Not set up yet"; when set up: phase title + detail; during provisioning: phase · percent · "about N min left";
  during agent update: phase · step title. Status color: mint ready, amber busy, rose failed, gray stopped.
- **Primary button** (`primary`): not paired → **Connect to Telegram** (`connect()`); pairing requested → spinner
  "Accept in Telegram" + Cancel (`cancelPairing()`); stopping/updating → spinner + phase; blocked agent → **Start
  anyway** (`startBlockedAgent()`) + repair action; running → **Stop** (`stop()`); not provisioned → **Set Up**
  (`provision(thenStart:true)`); else **Start** (`start()`).
- **Hero … menu**: Rebuild/Set Up the Agent's Computer (`provision(thenStart:true)`, disabled while busy/running);
  Reset Agent Memory (confirm "Reset the agent's memory? … can't be undone" → `resetAgent()`); if paired:
  Disconnect from Telegram (confirm → `disconnect()`).

Conditional blocks in order:
1. **Telegram app problem** (`telegramAppProblem`: notInstalled / wrongBuildRunning / refused): title + detail
   ("Dictator works with Telegram 13.4 or later from macos.telegram.org…", "…isn't signed by Telegram, or it changed
   on disk…"); button **Quit and Open the Dictator Build** (`switchToHarnessTelegram` terminates the wrong build,
   waits ≤15 s, opens the right one) or **Get Telegram for Dictator** (opens download URL). Scanned every 5 s
   visible / 30 s hidden while not connected.
2. **Lockdown Mode is on** (set in Telegram › Privacy and Security) with the list of disabled features.
3. **Setup journey** (if not done) — see 1.3; else **Your agent is ready** card (examples "Summarize my unread
   chats", "Remind me tomorrow at 9 to call Anna", "Find the PDF Max sent me last week"; **Got It** /
   **Open Telegram** → `dismissReadyTip(openTelegram:)`); else a **setup progress** card (title "Setting up the
   agent's computer" / "The agent is ready" / "Setup stopped", elapsed + time left, expandable step rows, progress
   bar, buttons Dismiss / Activity / **Try Again** → `retrySetup()`).
4. **Crash reports** ("Dictator quit unexpectedly (N times)", Dismiss → `dismissCrashReports()`, **Open Telegram** →
   `sendCrashReportsFromTelegram()`; reports read from `~/Library/Logs/DiagnosticReports` by bundle id).
5. **Background installs** (after setup): "X: installing… a of b MB" / "X didn't install" + reason.
6. **Incidents**: "Needs attention"/recovered list (≤5 shown), Activity, Dismiss (`dismissIncident`), Start anyway,
   repair.
7. When done — **Status** tiles (each opens a page/focus): Model (provider · model) → model.model; Requests today
   (meter, "n of limit") → model.dailyLimit; Plugins ("None yet"/count); Memory (count); Secrets (None / saved /
   requested). Footer "The agent runs in its own Linux VM[, without network]. Keys stay in this Mac's Keychain…".
   Live **desktop preview** tile if the Desktop add-on is installed (click → detached desktop window).
8. **Settings** block (`presence`): **Open at Login** toggle (`AppPresence.setOpensAtLogin`), **Keep Mac awake**
   toggle (`setKeepsMacAwake`), **Keep in the menu bar only** toggle (`setMenuBarOnly`). Subtitles: "Dictator starts
   when you log in to this Mac and waits in the background." / "Prevents idle sleep. The display can turn off.
   Closing the lid still puts the Mac to sleep unless it's on power with an external display." / "Dictator leaves
   the Dock and stays as an icon in the menu bar…".
9. **Recommended for you**: profile chips (kinds of work; auto-detected from installed apps), add-on rows (Connect /
   Install / Set Up…), **Install All (n)**, Show more/less, menu "See All in Plugins" / "Hide Recommendations".
10. **Set up with an AI agent** (collapsible, open by default until setup done): copyable snippets —
    `claude mcp add dictator '<path>' mcp`; an `mcpServers` JSON block; `'<path>' doctor`; the full agent guide
    text (`DictatorGuide.text`). Copy button flips to "Copied".

### 1.3 Setup journey (Home, first run)
Caption "Set up your agent" (or "Bring your agent back" when the ChatGPT sign-in ended on a set-up machine).
Three `SetupStep`s, each state ∈ {todo, working, done, failed} with an accessory:

| # | Step | States / accessory / action |
|---|---|---|
| 1 | **Connect Telegram** | done: "Connected" or "Allowed; waiting for Telegram to open" · failed (app problem): **Switch Telegram** / **Get Telegram** · working: "Telegram is asking you to allow Dictator. Accept there." + Cancel · todo: "Telegram will ask you to allow Dictator." (or "The request was declined in Telegram. Connect to ask again.") + **Connect** → `connect()` (sets `pairingRequested`, brings Telegram forward) |
| 2 | **Choose the AI it thinks with** | done: provider · model · todo: "Sign in with ChatGPT, or use an API key or a model on this Mac." + **Choose** → Model page · signed-out: failed + **Sign In** → `useAccount(provider)`; working spinner "Finish the sign-in in your browser…" |
| 3 | **Prepare the agent's computer** | done "Ready" · working: "Getting ready in the background · N min left" + percent · "Checking the network first…" spinner · failed: reason (+ "Dictator tries again on its own in a few minutes.") + **Try Again** · todo: "A private Linux computer just for the agent. It downloads once and takes about N minutes." + **Start** / **Start Anyway** (when `setupBlocked`) → `provision(thenStart:true)` |

- Provisioning starts automatically in the background at first launch (`setUpInBackground`), retried up to 3 times
  (`backgroundRetryLimit`) unless declined; the journey shows an overall progress bar + current activity, expandable
  per-step rows (each with icon state done/active/failed/skipped/pending, duration, pace); the "start" sub-step shows
  "Needs the AI from step 2" without a model.
- Hints: "Do steps 1 and 2 while the computer gets ready." / "The agent starts on its own when its computer is ready.
  You can close this window." / "Almost there…".
- `setupDone = paired && hasModelKey && isProvisioned`. Agent auto-starts when model + VM ready
  (`ensureRunning`). On first `ready`, the "ready" card + celebration show once (`readyTipPending`, `readyTipCelebrated`).

### 1.4 Dictation (`DictationPage.swift`)
Header "Hold a shortcut in any app, speak, and the text appears where you type." Rows: **Dictate anywhere** toggle;
**Set Up Dictation** (tour); "Dictator's shortcut didn't start" → **Reopen Dictator**; *Permissions needed*:
Microphone / Accessibility / Speech Recognition (Allow / Open System Settings / "Still grey? Fix it"); *Shortcut*:
recorder, **Side** (Left/Either/Right), **Shortcut mode** menu (hold/toggle…), **Cancel** recorder + Restore Default;
*Speech*: **Language** (searchable), **Engine** menu (Automatic / Apple on this Mac / Whisper in the agent's VM /
tinyasr…), **Whisper backup** (Install Whisper / Start Agent), **tinyasr** (Install / Update to Latest / Reinstall);
*After you speak*: **Clean up with AI** toggle (routes to fast model); **More Options** → *Microphone*: Device menu,
"Use the Mac's microphone instead of Bluetooth", "Microphone is on" mode; *Feedback*: Sounds, Volume slider, Mute other
sounds, Indicator position (Top/Bottom/Off), Placement (below menu bar / in menu bar / from the notch), Processing look
(Flow/Pulse/Sweep); *Pasting*: Type as you speak, Restore the clipboard after pasting, Copy instead of pasting.
(Dictation internals are another study area.)

### 1.5 Model (`ModelPage.swift`)
*AI accounts*: one row per provider (ChatGPT plan recommended first; local models; OmniRoute gateway; custom
OpenAI-compatible; pay-as-you-go keys). Accessories: **Use**, **Edit/Cancel**, **Remove** (confirm →
`removeAccount`), **Sign In** (`useAccount`), **Add Key / Set Up / Add**. Inline forms: API key field + **Check &
Connect** (`saveCredentials(provider,key,baseURL)`), local address + **Connect**, custom: Name, Address, Model, Key
→ `saveCustom(...)`; "Get a Key" opens provider key page. "Add Another Account / Show Fewer". Note: "Keys and sign-ins
stay in this Mac's Keychain; the VM never sees them."
*Model* (when a key exists): **Model** searchable picker (`chooseModel`; Reload / Use This Address on errors via
`loadModels`, `useModelAddress`), **Automatic speed** toggle (`setSpeed(auto:)`), **Priority speed** (ChatGPT only,
`setPriority`), **Fast model** picker (`setSpeed(fastModel:)`).
*Behavior*: **Internet access** (`setInternet`), **Run commands without asking** (`setAutoApprove`), **Review
background reports** (`setReviewReports`), **Daily AI requests** menu {unlimited,200,500,1000,2000,5000}
(`setDailyLimit`; "n used today · resets at midnight").

### 1.6 Computer (`ComputerPage.swift`, `DesktopView.swift`, `HostedPages.swift`)
Header … menu: Restart VM (`ensureRunning(restart:true)`), Rebuild/Set Up VM (`provision()`), Remove VM… (`removeVM()`).
Tabs **Overview / Desktop / Activity** (`controller.computerTab`).
- *Overview*: Lockdown notice; *Usage* meters CPU ("x load · n cores"), Memory, Disk; "Up … · updates every 5 seconds"
  (`refreshComputer` → `harness.vmStats()` via in-VM `vm_stats` action). *Virtual machine*: CPUs / Memory GB / Disk GB
  steppers (disk only grows), **Storage** (Use This Mac / Change… → `chooseStorage`/`moveStorage`, progress), Revert /
  **Apply & Restart** (`applyResources`). *Saved disks* (copies kept before reset/update; Put Back / Remove).
  **Take over** console: "$ command" input + Run (`runInVM` → `vm_exec`, 120 s, transcript of last 50), suggestion
  chips. **Running now** process list by CPU with **Stop** (`stopProcess` → `vm_kill`), plus Dictator services
  summary. **Software**: apt/pip extras input + Install (`installSoftware`, names validated).
- *Desktop*: if add-on missing → "Give the agent a desktop" offer + **Install Desktop** (XFCE, Chromium; ~400 MB RAM);
  else `DesktopView`: VZ display with pill "Watching"/"You're in control", **Take Over** toggle, Full Screen, Show It,
  Start / Restart VM. Detached window "Agent Desktop" (Exit Full Screen, Close Desktop; ⌃⌥ releases control).
- *Activity*: journal tail (last 400 lines, reloaded every 1.5 s when changed), filter field, Problems only toggle,
  **Copy**, **Show in Finder** (`revealLog`), **Share Diagnostics…** (confirm → `makeDiagnostics` → share picker).

### 1.7 Plugins (`PluginsPage.swift`)
Search field + filter (All Services / Installed / Not Installed). "Rebuild VM once" banner for old images. Tabs:
- **For You**: profile chips + picked add-ons.
- **Apps** (MCP servers on the Mac; `connectApp`, `saveMCP`, `removeMCP`, `setMCPRule`, `setAllRules`,
  `loadMCPTools`, `signOutApp`, `cancelSignIn`): intro "Connect apps in one click"; *Connected* (status "N tools · a
  allowed · b ask first", pill Off / Sign in needed / Accessibility off; expandable: Accessibility row, **Show the
  agent's cursor** toggle (`setAgentCursor` → env `TELEHARNESS_CURSOR`), Set All menu {Allow everything / Allow reading,
  ask before changes / Ask every time}, Sign Out, Turn Off, Remove; per-tool Allow/Ask/Never segmented); *Online apps*
  and *On this Mac* presets with **Connect** (browser sign-in for remote ones); custom server form (paste a command,
  https URL, `claude/codex/gemini mcp add` line, `/mcp add` line or `mcpServers` JSON; live interpretation incl.
  warning "Runs on this Mac as you, outside the VM"; Name; Keychain secrets list; **Connect**). **Claude Code** card:
  status (Not installed / not signed in / plan), Get Claude Code / Sign In… (opens Terminal `claude auth login`),
  enable toggle, Ask before each task, Run builds and commands, Model menu, Allowed folders (+ add via open panel),
  running jobs with Stop.
- **Services** (integrations inside the VM with API keys): rows with Install / Set Up / Paste a Token / **Sign in with
  Browser** (`browserSignIn` → CLI sign-in session in VM, device code shown with Copy, "Open Again"), Keys…,
  Disconnect, Uninstall/Delete. **Gmail**: Sign in with Google (needs `google-oauth.json`) or App Password.
  **Phone Calls**: provider key, caller ID, Get a Number, Ask before each call, Calls a day, At once, test call.
- **VM Add-ons** (baked into the base image; install restarts the VM when idle): Install / progress (bar, step,
  elapsed, Cancel) / failed (Retry, Show Log) / Open Desktop.

### 1.8 Memory (`MemoryPage.swift`)
**Deep Memory** (Install → `setDeepMemory(true)` / toggle; status "Learning … facts · patterns · waiting"), **Learn from
how I use Telegram** (`setLearnUsage`), **Daily review** (Review Now → `reviewMemoryNow`). Tabs Saved/Learned. Saved:
grouped by kind (Profile, Preference, Person, Project, Routine, Fact) with Forget (confirm → `forgetMemory`), Show
All, Add (Kind menu + text → `addMemory`). Learned: Ask your memory (`askMemory`), patterns list. **Forget
everything** (confirm → `clearMemory`).

### 1.9 Telegram (`SettingsWindow.swift` `TelegramSettingsPage`, `TelegramActivityPage.swift`)
Tabs Permissions / Activity Log. *Agent in Telegram*: **Let the agent use Telegram** (`changeTelegram{enabled}`),
**Full access** (confirm), *Actions*: per-action Allow/Ask/Never, **Messages per read** stepper 5–100, *Blocked chats*
(Remove / "@username or chat id" + Block). *Remote control bot*: "Reach Dictator from your phone" toggle, bot token
(Keychain; Save/Remove), pairing (`/pair <code>` with Copy / Copy Link / Cancel; Unpair), Guest Mode, Inline mode,
Group commands (/ask, /tldr, /draft), Open BotFather. Activity Log: entries with outcome (done/declined/blocked/failed),
agent name, source; Export… / Clear.

### 1.10 Mac (`PermissionPages.swift` `MacSettingsPage`)
Header "Safe, fixed AppleScripts the agent may run on this Mac. MCP servers for Mac apps are under Plugins → Mac Apps."
- **Let the agent run approved Mac scripts** toggle → `changeMac { enabled }`. Note: "Only these scripts exist; the
  agent fills in their values and can't run anything else. macOS asks once before Dictator controls each app."
- *Apps*: **See and use apps** (Accessibility status; button opens Settings via `MacAccess.prompt()` + settings URL);
  **Show the agent's cursor** toggle (if the mac-apps server exists).
- *Scripts*: one row per `MacScripts.all` with Allow/Ask/Never (`allow|confirm|deny`) → `changeMac { scripts[name] }`.
- *Remembered answers*: title, "Always allowed / Never allowed · relative date", **Forget** →
  `forgetRememberedAnswer`. "In Lockdown Mode a remembered allow is set aside and Dictator asks."

### 1.11 Secrets (`SecretsSettingsPage`)
"API keys and tokens the agent needs, without sending them through the chat or the AI model." Values in Keychain,
delivered to VM as env vars in `~/.harness/secrets.env`, redacted as `[secret NAME]` in model traffic. *The agent is
asking for*: per request a secure Value field + Save (`saveSecret`) / Decline (`dismissSecretRequest`). *Stored*: names
with •••••••• and Remove (confirm → `removeSecret`). Add row: NAME + Value + Add.

### 1.12 Updates (`UpdatesPage.swift`)
Badge = agent update available + app update ready. *Agent* card: "Hermes · version · x available (not tested with
Dictator yet)"; Release Notes; **Update…** (`updateAgent`); **Update the agent automatically when idle**
(`setAutoUpdateAgent`; "Updates make a restore point of the VM first and roll back if any check fails."). *App* card:
"Dictator 1.0 (build)" + `appUpdateDetail` + release notes; **Install & Restart** (`installAppUpdate`), **Check for
Updates** (`checkForAppUpdates`); **Install Dictator updates automatically** (`setAppAutoInstall`).

### 1.13 Other windows
About (`SettingsAbout`: version, commit, local changes, build date, Copy Version Info), Dictation onboarding window,
Setup Lab (scripted `SetupRehearsal` replaying the journey with a fake controller — QA tool), HUD Lab (debug).

---

## 2. Menu bar, status panel, prompts, presence

### 2.1 Status item (`StatusBar.swift`)
- Square `NSStatusItem` (autosave "Teleharness") with a template glyph (`AppGlyph`, 18×18 vector petals+drop).
  Look = {recording, dimmed (phase ≠ ready and not busy), badge dot (attention), working (agent answering), update}:
  recording → animated 4-bar waveform (or mic.fill when Reduce Motion); working → 3 dots orbiting (1.3 s); a new ready
  update → icon "hop" bounce. Tooltip/AX label "Dictator: <phase title>".
- **Attention** (badge + first panel row), first match wins: agent asked for secret(s) → Secrets; Telegram app
  problem → Home; ChatGPT sign-in ended → Model; phase failed or unresolved incident → Home ("See What Went Wrong…").
- Click handling: left or right click toggles the panel; ⌘-click closes it (lets the user drag the icon); uses the
  private macOS 26 "expanded interface session" delegate when present, falls back to classic target/action.
  Press-and-hold-drag-release on a row fires it.

### 2.2 Status panel (`StatusPanel.swift`)
Custom popover window under the icon (`StatusPanelModel.make`):
- Header: status text (`HomeSettingsPage.status`), detail "Telegram connected|not connected|<problem> · <model>",
  status color, busy/working animation.
- Stat tiles (click → page/focus): **Requests today** "n of limit" → Model/dailyLimit; **Plugins** count → Plugins;
  **Memories** count → Memory/list.
- Agent group: attention row (amber) → its section; **Finish Setting Up** (if not done) → Home; else **Stop Agent**
  (`stop()`, stays open) or **Start Agent** (`start()`, enabled when `canStart`); **Open Dictator** → window.
- App group: **Restart to Update to <version>** (if ready → `installAppUpdate()`), **Check for Updates** (→
  `checkForAppUpdates()` + open Updates), **Quit Dictator** (⌘Q).
- Keys: Esc closes, arrows move selection, Tab cycles, Return/Enter/Space fire; closes on resign-key/outside click.

### 2.3 Approval prompts (`ConfirmationPrompt`, `HarnessController.ask`)
Every agent action that needs consent becomes a `MacConfirmation{script, title, text, subject?, remembers}`; the core
calls `confirmMacScript`, which:
1. Returns a **remembered answer** if one exists (`RememberedAnswers`, key = `script␟(subject ?? title)`); in
   Lockdown a remembered *allow* is ignored (asks again).
2. Shows an `NSAlert` (warning style, floating level, centered, app activated; several can be open at once):
   message "The agent wants to: <title>" (raw title for `claude-code` and `accessibility`), informative text = details
   (for Mac scripts: script description + `param: value` lines). Buttons **Allow** and **Don't Allow** (Esc). For the
   accessibility request: **Open Settings** / **Not Now**.
3. **"Always" checkbox** (suppression button) only when `memoryKey != nil` (i.e. `remembers` and not accessibility).
   Allow+Always → `.always`, Don't Allow+Always → `.never`.
4. In parallel, when the Telegram remote-control bot is configured and Lockdown is off, the same question is sent to
   the bot with an **Allow once** button; first answer (Mac or phone) wins, the other is dismissed/updated. Timeout
   170 s (`TelegramBotConfirm.timeout`) → deny. Must not be called on the main thread (blocks on a semaphore).
5. Persisting "Always": for `mcp:<server>.<tool>` and `claude-code`, the tool's rule is set to `allow` in the MCP
   server config (`macMCP.alwaysAllow`); everything else goes to `RememberedAnswers` (allowed/never), listed and
   forgettable on the Mac page.
Script ids seen: Mac script names, `accessibility`, `macfile`, `macrender`, `mcp:<id>.<tool>`, `claude-code`,
`harness` (setup plugin install), `vm-internet`, `guard-programs`.
Accessibility request (`requestAccessibility`): if not trusted and not declined in the last 60 s → prompt; on Allow
calls `AXIsProcessTrustedWithOptions(prompt)` + opens System Settings › Accessibility and polls up to 180 s.

### 2.4 Notifications
The app posts **no** system notifications of its own (no UNUserNotificationCenter use). User-facing alerts are:
in-window `message` banners, the status-item badge, NSAlert approval prompts, Telegram messages (the agent's chat,
crash-report offers, remote bot). The agent can show a macOS notification only through the `show_notification` Mac
script (AppleScript `display notification`) and can read/dismiss notifications through agent-desktop.

### 2.5 Launch at login, menu-bar-only, keep awake
- **Open at Login**: `SMAppService.mainApp.register()/unregister()`; state = `status == .enabled`, refreshed at launch
  and on activation. If the change didn't stick, message "Allow Dictator in System Settings › General › Login Items"
  + `openSystemSettingsLoginItems()`. A login launch keeps the window closed once setup is done.
- **Menu bar only** (`UserDefaults menuBarOnly`): activation policy `.accessory` (no Dock icon) only once setup is
  done; otherwise `.regular`. `AppPresence.sync` re-applies on every refresh and re-fronts the key window.
- **Keep Mac awake** (`KeepMacAwake`, `UserDefaults keepMacAwake`, default off): IOKit
  `kIOPMAssertionTypePreventUserIdleSystemSleep` named "Dictator: keeping the agent reachable"; re-validated every
  10 s (recreated if lost); released on quit (`stop()`); journal logs on/off/failures. Display may still sleep.

### 2.6 App updates (`Updates/AppUpdates.swift`, `HarnessController+AppUpdate.swift`, `ClientServer+Updates.swift`)
- Enabled only in release builds signed by team `6N38VWS5BX` with build > 1 (`AppUpdates.forMainBundle`); else
  "This build doesn't update itself".
- **Telegram is the transport**: Dictator never fetches the feed itself. `requestCheck()` raises event
  `harness_update_check` to Telegram; Telegram downloads the Sparkle **appcast** and POSTs it to
  `/v1/update/appcast {xml}`; the app parses `<item>`/`<enclosure sparkle:version, sparkle:shortVersionString,
  sparkle:dsaSignature, sparkle:edSignature, length, url, forbidden>`, `sparkle:minimumSystemVersion`, description,
  critical; picks the newest build > current that supports this OS (items without an Ed signature are dropped when an
  Ed key is bundled). Telegram then downloads the zip, reports `/v1/update/progress {build,current,total}` or
  `/v1/update/failed`, and finally `/v1/update/archive {path, build}`. `/v1/update/status`, `/v1/update/settings
  {autoInstall}` also exist.
- Verification (`archive(at:)`): copy → **DSA** (`openssl dgst -sha1 -verify dsa_pub.pem`) → **Ed25519**
  (CryptoKit, `ed25519_pub.txt`, 64-byte sig) → `ditto -x -k` unzip → must contain one `.app` whose
  `CFBundleIdentifier` and `CFBundleVersion` equal the announced ones → **code signature** check
  `anchor apple generic and identifier "<id>" and certificate leaf[subject.OU] = "6N38VWS5BX"` (strict, nested,
  all architectures). Any failure → `.failed` with a message, folder deleted.
- States: idle → available(item) → verifying → ready(item, stagedApp) → installing / failed(item?, message). Max 2
  install attempts per build, then blocked. Rechecks: every 6 h; every 5 min while waiting for a download; 15 min after
  failure; tick every 15 s.
- **Auto install** (default on, `settings.json`): when ready, the agent isn't answering, nothing busy, no agent update,
  not recording dictation, and (harness idle or 10 min since ready) → `installAppUpdate()`: resolves App Translocation,
  requires the parent folder writable, spawns `/bin/sh` swap script (wait for pid exit → strip quarantine xattr →
  move current to `.previous` → move staged in → rollback on failure → `open` new app), then terminates.
- Agent (Hermes) updates are separate: restore point of VM disk, auto when idle/night, rollback on failed checks.

---

## 3. Mac control surfaces for the agent

### 3.1 Fixed Mac scripts (`MacScripts.swift`)
Rule: the source of every script is a constant in the app; the agent only supplies parameter values, which are
validated and passed as **argv** to `osascript -e <source> arg1 arg2…` (never interpolated). Timeout 60 s; stdout
trimmed and capped at 8000 chars; stderr first 400 chars on failure. Exposed as MCP tools (`MacScripts.tools`, JSON
schema from parameters) to the VM via `mcp__mac__*`.

| name | params (validation) | default rule | effect |
|---|---|---|---|
| `show_notification` | `title` text ≤80 req, `text` text ≤300 req | allow | `display notification text with title title` → "shown" |
| `set_volume` | `level` integer 0…100 req (int or numeric string) | allow | `set volume output volume level` → "volume N" |
| `add_reminder` | `title` ≤200 req, `notes` ≤1000 opt | confirm | Reminders: new reminder {name, body} in default list → "added" |
| `create_note` | `title` ≤200 req, `text` ≤8000 req | confirm | Notes: new note {name, body} → "created" |
| `today_events` | none | confirm | Calendar: every calendar, events with start in [00:00, +24h) → "HH:MM:SS  summary" lines or "no events today" |
| `open_link` | `url` https only, ≤2048, has host | confirm | `open location url` in default browser → "opened" |

Validation errors: "`x` is required", "must be text", "is longer than N characters", "must be a whole number from a to
b", "must be an https:// link". Empty string for required = missing.
Broker (`MacScriptBroker.perform`): unknown → error; params must be JSON object; permissions missing/disabled →
"Mac scripts are turned off in Dictator"; rule `deny` → "the user does not allow X"; validate; rule `confirm` →
`confirm(MacConfirmation(script:name, title, text: description + param lines))` → declined error; run; journal every
step (`mac` channel).
Permissions file (`MacPermissions`, JSON `{enabled, scripts:{name:rule}}`, chmod 600, integrity-sealed via
`StateSeal`/Keychain so file edits can't loosen it): `rule(for:)` returns deny when disabled or unknown. CLI ops:
`set <script> <allow|confirm|deny>`, `enable`, `disable`, `reset`, summary text.

### 3.2 Mac apps via agent-desktop (`MacControl.swift`, `plugins/mac-apps.md`)
- Built-in MCP server `mac-apps` (on by default; command `teleharness mac-control-mcp` = the app exe re-launched with
  `mac-control-mcp`), wrapping Vercel Labs' **agent-desktop** (Apache-2.0, Rust, bundled with its
  `agent-desktop-macos-helper`) which drives apps through the macOS Accessibility (AX) tree.
- Line-delimited JSON-RPC over stdio: `initialize`, `ping`, `tools/list`, `tools/call`. Three tools:
  - `get_mac_guide {topic}` (readOnly): `agent-desktop skills get desktop [topic]` / `skills get platform`; topic must
    match `^[a-z-]{1,40}$`.
  - `inspect_mac_apps {command, args[]}` (readOnly). Allowed: `snapshot, find, get, is, list-surfaces, list-windows,
    list-apps, list-displays, status, permissions, version, wait`. Typical: `snapshot --app Notes -i --compact`;
    refs look like `@s8f3k2p9:e12`, valid for one snapshot; menus via `--surface menubar|menu`.
  - `operate_mac_apps {command, args[], stdin?}` (destructive). Allowed: `click, type, set-value, clear, focus,
    select, toggle, check, uncheck, expand, collapse, scroll, scroll-to, press, right-click, launch, close-app,
    focus-window, resize-window, move-window, minimize, maximize, restore, clipboard-get, clipboard-set,
    clipboard-clear, list-notifications, dismiss-notification, dismiss-all-notifications, notification-action,
    open-system-surface` (`--surface dock|menu-bar-extras`).
- Argument policy: refused flags `--headed` (physical input), `--screenshot`, `--debug`, `--trace`,
  `--trace-strict`; owned flags `--session`, `--agent-id`, `--multi-agent` refused. `stdin` only for `type`,
  `set-value`, `clipboard-set`; the app inserts `--stdin` itself and refuses a manual one (keeps secrets out of argv
  and out of results). Output capped at 60 000 chars with a hint to narrow (`--root, -i, --compact, --max-depth`);
  timeout 90 s; error = envelope `ok:false` or non-zero exit.
- Session: one agent-desktop session `teleharness` started with `--no-trace --cursor --multi-agent`; stale sessions
  with that name ended first; retry no sooner than 60 s; ended on SIGTERM/EOF. Each calling Dictator agent gets
  `AGENT_DESKTOP_AGENT_ID` + a labelled **cursor overlay** (`cursor-overlay enable`), unless
  `TELEHARNESS_CURSOR=0` (UI toggle "Show the agent's cursor"). Physical mouse never moves.
- Permissions: rules per tool (allow/confirm/deny) in the MCP server config; plugin doc: looking runs freely, every
  click/typing/launch/clipboard/notification action asks unless set to Allow. Before any non-guide tool the store
  checks Accessibility and triggers `requestAccessibility()` (§2.3). Results are scanned for file paths (§3.4).

### 3.3 MacAccess (`MacAccess.swift`)
`isTrusted = AXIsProcessTrusted()`, `prompt()` = `AXIsProcessTrustedWithOptions([prompt:true])`, settings URL
`x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility`, `wait(timeout, interval 0.5)` polls.
Used by dictation (paste/shortcut) and by mac-apps.

### 3.4 Mac files (`MacFiles.swift` `MacFileGate`, `MacMCP.fetchFile`)
Tool lets the agent copy one file from the Mac into the VM (base64, ≤40 MB). Gate:
- Path must be absolute after `~/` expansion; symlinks resolved; allowed roots: home, `/tmp`, `/private/tmp`,
  `/Volumes`. Blocked under home: `Library, .ssh, .gnupg, .aws, .config, .kube, .docker, .netrc, .git-credentials,
  .password-store, .local/share/keyrings, Keychains`. Must exist and be a regular file.
- **Mention-based grant**: paths that appear in MCP tool results (e.g. agent-desktop snapshot of Finder) or summaries
  are remembered for 6 h (`remember`), excluding too-broad ones (`/`, home, `/Users`, `/tmp`, `/Volumes`,
  `/Users/<x>`, `/Volumes/<x>`); a remembered folder covers its subtree. A fetch of a non-mentioned path asks
  "Give the agent a file from your Mac" (script `macfile`, text = path). Returns `{name, mac_path, mime_type, bytes, data}`.
- The **Files** plugin (`plugins/files.md`) is separate: `npx -y @modelcontextprotocol/server-filesystem
  ~/Documents/Agent` — shares exactly one folder read/write; needs Node (private Node/uv auto-installed, §3.6).

### 3.5 Desktop pointer gate (`DesktopPointerGate.swift`, `DesktopView.swift`)
For the VM's own desktop viewer (`VZVirtualMachineView`): events pass to the VM only while `controlling` (Take Over)
and the pointer is inside; transitions emit `.enter`/`.exit` exactly once (`forwarded` tracks state); `detach()` drops
both. Release chord: exactly Control+Option held (`DesktopReleaseKeys.releases`), shift/command must be up.
Double-click or Take Over to start controlling; Esc leaves full screen.

### 3.6 Other Mac-side helpers
- **MacRender** (`render_on_mac`, `mac_render_status`): runs Blender (`/Applications/Blender.app` or `~/Applications`)
  headless on a `.blend` (with `--disable-autoexec`) or a `.py` bpy script (`--factory-startup`); `.py` needs
  approval once per SHA-256 (`macrender`, shows first 500 chars); options engine cycles|eevee|workbench, format
  png|jpg|exr, samples 1–8192, width/height 16–8192, frame ±100000, camera ≤64 chars; one job at a time; wait 270 s
  per poll; 3 h max; Metal GPU for Cycles; output ≤40 MB returned.
- **MacRuntimes**: when an MCP command needs `node/npm/npx/corepack` or `uv/uvx` that isn't on PATH, downloads a
  private copy into `~/Library/Application Support/AgentHarness/runtimes/{node,uv}` (Node latest v22 with
  SHASUMS256 check; uv latest from GitHub with `.sha256`), unpacks atomically.
- **Harness+Computer**: `vmStats()` (`vm_stats`), `vmRun(command, timeout 120)` (`vm_exec`, journaled "you ran in
  the VM", wrapped by integrity watch), `vmStop(pid)` (`vm_kill`), `displayMachine` (only with Desktop add-on),
  `isIdle`, `isAnswering`, remembered-answer lookup, integrity prompts (`guard-programs`).
- **Harness+Controls** (`controls()`): status JSON (effort, requests_today, daily_limit, vm, telegram_connected,
  integrations, mac_servers, agents, automations), set model/effort/priority/daily limit/resources/internet/
  auto-approve, install packages, VM servers, mini-app bot hooks, `showWindow(section)`. `changeVM(cpus,memoryGB,
  internet)` asks on the Mac before turning internet on (`vm-internet`); resource changes restart when idle.
- **Harness+Google**: `signInGmail()` (browser OAuth, blocking), `signInGmailInBackground`, `cancelGmailSignIn`,
  `signOutGmail` (notify `onGoogleChanged`).

---

## 4. Command-line tools

### 4.1 `agent-harness` (`Sources/AgentHarness/main.swift`, signed `org.telegram.agent-harness`, full scope)
Talks to the same core in-process or over the agent socket (`~/Library/Application Support/AgentHarness/agent.sock`,
HTTP over AF_UNIX). Errors print `error: …` and exit 1. First arg `mac-control-mcp` / media-worker serve as in the app.

| command | behaviour / output |
|---|---|
| `provision [--force]` | download Debian, install Hermes in the VM, save a clean snapshot (blocks until done) |
| `run [--fresh] [--connect]` | boot VM, serve proxy + client socket until Ctrl-C; `--connect` requests pairing; confirm-rule Mac scripts are declined (no UI). Single instance (5 s lock wait) |
| `plugins [list]` / `plugins install <id>` | list "id installed|available summary"; install needs agent stopped |
| `ask [--temporary] <chat id> <text>` | POST `/v1/message` stream; prints deltas live, then newline; `--temporary` keeps it out of memory/learning/session |
| `command "/<cmd> …"` | POST `/v1/command`; prints `reply` if handled |
| `model-probe [--repeat n] [--model id] [--text t] [--idle n] [--big] [--pings]` | POST `/v1/model-probe`; prints JSON timings (HTTP vs one WebSocket) |
| `eval [--suite default|quick|team|work|cases|tools|tools-again] [--case id] [--json]` | read-only regression tasks in eval chats; appends `evals.jsonl`; table vs previous run, or JSON |
| `memory [list]` / `memory forget <id>` | GET `/v1/memory` → `#id kind text`; POST `/v1/memory/forget` |
| `telegram` | lists Telegram tool catalog (name, rule, title) |
| `telegram <action> [json]` | POST `/v1/telegram/<action>`; prints pretty JSON result |
| `telegram selftest [--reads|--all] [--contact @u] [--call @u]` | runs actions against the connected app; prints `ok/FAIL action secs detail`, "x/y passed"; exit 1 on failures |
| `telegram route [--chats "A|B"] [--chat id] [--model id] <text>` | POST `/v1/telegram-route`; how a message would be answered |
| `reset` | wipe agent disk + chat sessions |
| `status` | provisioning, secrets, config |
| `secret set|remove llm` (kinds from `SecretKind`, e.g. chatgpt) | read from stdin / getpass into Keychain |
| `secret env list|set NAME|remove NAME` | agent env secrets (vault) |
| `permissions [show]`, `permissions set <action> <allow|confirm|deny>`, `block|unblock <chat>`, `enable|disable|reset|max-messages <n>|full-access on|off` | Telegram rules |
| `mac [show]`, `mac set <script> <rule>`, `mac enable|disable|reset` | Mac script rules |
| `config show` / `config set <key> <value>` | keys model, allowedModels, dailyRequestLimit, maxTokens, toolsets, llmBaseURL, cpus, memoryMB, diskGB, hermesChannel, internet on|off, autoApprove on|off |

Loosening rule: `permissions`/`mac` changes are POSTed to `/v1/permissions/apply` on the running app, which asks the
user on the Mac; if the app isn't running, tightening changes apply to the files directly and loosening ones are
refused ("Open Dictator and run this again so you can approve it on the Mac"). `config set` refuses to turn on
anything that loosens (internet, autoApprove, …) from the CLI.

### 4.2 `dictator` (setup tool; `Sources/DictatorSetup`, `Sources/DictatorTool/main.swift`)
Located at `Dictator.app/Contents/Helpers/dictator`; signed `org.telegram.agent-harness.setup`; the socket server
gives this signature the **setup scope** only (GET `/v1/status`, GET `/v1/setup`, POST `/v1/setup/*`); anything else
→ 403 "The Dictator setup tool can only read the setup report and run setup steps…". Socket path fixed in release
(`DICTATOR_SOCKET` / `AGENT_HARNESS_HOME` overrides only in Debug). Exit codes: 0 done, 1 failed, 2 usage, 3 not
running, 4 refused (HTTP 403).

| command | request | output |
|---|---|---|
| `status [--json]` | GET `/v1/status` | "Dictator: phase …; detail; connected to Telegram|not…; model: <provider> <model>|no model yet; Lockdown on; agent ready|not ready" or JSON |
| `doctor [--json]` | GET `/v1/setup` | "Dictator <ver>: ready|not ready yet", then `[state] Title: detail`, plus "the user: <humanAction>", "open: url" / "next: dictator setup open X" / "wait about N s" / "next: …", "Next step: …" |
| `launch [--timeout 1–600]` (default 60) | `open -g <app>` then poll `/v1/status` every 0.5 s | "Dictator is running." or exit 3 |
| `guide` | — | the agent playbook (`DictatorGuide.text`) incl. registration snippets |
| `mcp` | — | MCP server on stdio |
| `setup provision` | POST `/v1/setup/provision` | 200 in_progress/running/starting/waiting_for_model, 202 started/retrying/starting (+`poll` hint) |
| `setup provider --provider <id> [--model] [--base-url] [--api-key-stdin|--api-key-env NAME]` | POST `/v1/setup/provider` | providers openrouter, anthropic, openai, xai, ollama-cloud, ollama, lmstudio; 403 for custom/OmniRoute, non-local base URL, base URL on cloud; 409 if a provider was already set; ChatGPT → use `setup chatgpt` |
| `setup chatgpt [--model]` | POST `/v1/setup/chatgpt/start` | opens browser sign-in; user signs in |
| `setup connect` | POST `/v1/setup/connect` | `waiting_for_user` + humanAction "Click Allow in Telegram"; 429 cooldown after declines; 409 if Telegram not ready |
| `setup open <target>` | POST `/v1/setup/open` | sections overview, dictation, plugins, model, computer, telegram, mac, memory, updates; panes accessibility, microphone, speech, automation, screen_recording, login_items (pane prompts rate-limited, 429 + `retryAfter`) |
| `setup plugins install <id>` | POST `/v1/setup/plugins/install` | only built-in plugins; **asks on the Mac first** (`harness` confirmation); 202 installing + poll |
| `setup preferences --launch-at-login on|off --menu-bar-only … --keep-awake … --auto-update-agent … --auto-install-updates …` | POST `/v1/setup/preferences` | turning updates **off** is refused 403; reply echoes all five values; humanAction for Login Items when needed |

Cooldown (`SetupCooldown`): 60 s × 2^(n-1) capped at 3600 s. Doctor steps (`SetupReport`): `telegram_app, vm,
network, model, pairing, agent, plugins, dictation, login_item, agent_updates, app_updates, lockdown, incidents`,
each `{id,title,state ∈ done|in_progress|needs_action|needs_human|failed|blocked|not_applicable, detail, required,
needsHuman, humanAction?, progress?, nextAction{kind setup_command|open_url|open_settings|wait, value}}` and report
`{ready, appVersion, steps, next}`. The app fills Mac-only fields (`fillSetup`): telegram problem, permissions
(accessibility/microphone/speech with purpose), dictationReady/detail, opensAtLogin, menuBarOnly, keepsMacAwake,
autoUpdateAgent, agent update available/running, appUpdateReady, appAutoInstall. All setup handlers hop to the main
thread with a 5 s budget, else 503 "Dictator is busy; try again in a few seconds".

### 4.3 `dictator mcp` tools (`DictatorMCPServer.swift`)
Protocol versions 2024-11-05 / 2025-03-26 / 2025-06-18; also `prompts/list|get` (`dictator_setup_guide`) and
`resources/list|read` (`dictator://guide`, text/markdown). Results are the raw JSON body as text; 403 → "Dictator
refused this … don't work around it"; not running → "Call dictator_launch".

| tool | args | maps to |
|---|---|---|
| `dictator_doctor` | — | GET /v1/setup |
| `dictator_status` | — | GET /v1/status |
| `dictator_launch` | — | open + wait 60 s |
| `dictator_start_setup` | — | POST /v1/setup/provision |
| `dictator_set_provider` | provider (enum 7), api_key, model, base_url | POST /v1/setup/provider |
| `dictator_start_chatgpt_sign_in` | model | POST /v1/setup/chatgpt/start |
| `dictator_request_pairing` | — | POST /v1/setup/connect |
| `dictator_open` | target (enum, 15 values) | POST /v1/setup/open |
| `dictator_install_plugin` | id | POST /v1/setup/plugins/install |
| `dictator_set_preferences` | launch_at_login, menu_bar_only, keep_awake, auto_update_agent, auto_install_updates (bool) | POST /v1/setup/preferences |
| `dictator_guide` | — | guide text |

`additionalProperties:false` on every schema. Human-only steps are explicit in descriptions (Telegram Allow sheet,
OS permission prompts, ChatGPT sign-in, Lockdown).

---

## 5. Windows 11 mapping

### 5.1 UI technology — recommendation
**Python core + pywebview (Edge WebView2) settings window + pystray tray icon**, with ctypes/pywin32 for the few
native pieces (TaskDialog prompts, power requests, registry, named pipes, WinVerifyTrust).
Why: (a) the agent side (Hermes) and most new Windows glue are Python, so one runtime and one process model;
(b) the Mac UI is already a declarative row-spec renderer (`SettingsRowSpec` + accessories) — the same schema becomes
a JSON document rendered by one small HTML/JS component library, and the pages' `build()` functions port as pure
Python that emit rows; (c) WebView2 ships with Windows 11 (evergreen), handles RTL (fa) and high-DPI for free;
(d) pywebview's `js_api` gives a direct Python↔JS bridge for actions (`controller.start()` etc.).
Threading: `webview.start()` must own the main thread; run pystray with `icon.run_detached()` (Win32 backend works
off the main thread) and the core in worker threads; push state to the page by `window.evaluate_js` on change
(replace the 1.5 s/10 s poll with change events, keep the poll as fallback).
Alternatives: **Tauri 2** (Rust + WebView2; built-in tray, single-instance, autostart, and an updater that already
verifies Ed25519/minisign signatures — best if the host is rewritten in Rust and Python stays only in the VM);
**WinUI 3 / Windows App SDK (C#)** (most native look, AppNotification, StartupTask, MSIX; heavier, second language);
PySide6 (native widgets, ~100 MB, no web reuse). Not recommended: Electron (size), tkinter (no modern controls).

Window/tray specifics:
- Settings window = pywebview window 980×680 (min 880×600), sidebar groups and sections as on Mac; Mac/Telegram-only
  sections renamed (Mac → **Windows**; Telegram stays if the Telegram integration is ported). Search (Ctrl+F),
  Ctrl+[ / Alt+← back, ↑/↓ sections.
- Status item → **notification-area icon** (pystray). Icon states: normal/dimmed/badge dot/working (swap 8–12 frames
  ~100 ms)/recording; tooltip "Dictator: <phase>". Windows 11 hides new tray icons in the overflow: Home should tell
  the user to pin it (Settings › Personalization › Taskbar › Other system tray icons); don't edit
  `HKCU\Control Panel\NotifyIconSettings` behind the user's back.
- Status panel → left-click opens a frameless, topmost, always-on-current-monitor pywebview window anchored to the
  icon rect (`Shell_NotifyIconGetRect`), closes on deactivate/Esc; right-click shows a native menu with the same
  commands (Open Dictator, Start/Stop Agent, Restart to Update, Check for Updates, Quit). Same keyboard model.
- "Keep in the menu bar only" → **"Keep in the system tray only"**: when on and setup done, closing the window hides
  it (no taskbar button) and launch-at-login starts hidden; when off, the window is shown at launch. Same rule:
  `opensWindowAtLaunch = !(setupDone && (trayOnly || launchedAtLogin))`.
- Single instance: named mutex `Local\Dictator.<user SID>` + lock file with pid (8 s wait); second instance forwards
  its argv/URL to the first over the control pipe and exits (mirrors `anotherCopyRunning` + activate).
- URL scheme: register `HKCU\Software\Classes\agent-harness` (`URL Protocol` value, `shell\open\command` =
  `"…\Dictator.exe" "%1"`); same hosts connect/start/open/preview/install.
- Shutdown: handle `WM_QUERYENDSESSION`/`WM_ENDSESSION` (logoff/restart/update) and Ctrl+C/console events like the
  SIGTERM path; graceful VM stop, forced exit after 45 s.
- DesktopView/pointer gate: the VM desktop on Windows is a VNC/RDP stream (e.g. noVNC in the WebView); keep
  `DesktopPointerGate` logic verbatim (forward only when inside && controlling; enter/exit once). Release chord
  Ctrl+Alt (avoid Ctrl+Alt+Del); Esc leaves full screen.

### 5.2 Approval dialogs
Use **`TaskDialogIndirect`** (comctl32 v6, via ctypes) — it has a native **verification checkbox** = the "Always"
suppression button: main instruction "The agent wants to: <title>", content = details, buttons **Allow** /
**Don't Allow** (Esc = Don't Allow, default = Don't Allow for risky ones), `TDF_ALLOW_DIALOG_CANCELLATION`,
`TDF_POSITION_RELATIVE_TO_WINDOW` off, topmost via a hidden owner window with `WS_EX_TOPMOST` and
`AllowSetForegroundWindow`/`SetForegroundWindow` (foreground lock: flash the taskbar if refused). Run each prompt
on its own thread (TaskDialog blocks that thread), so the caller blocks exactly like `HarnessController.ask` and
races the Telegram bot answer; `TDM_CLICK_BUTTON` closes it when the phone answers first; 170 s timeout → deny.
Keep `MacConfirmation` → rename `HostConfirmation`, the memory key, Lockdown rule and "Always" persistence unchanged.

### 5.3 Toast notifications
Needed for `show_notification` and optionally for "agent asked for a secret", "update ready", "approval waiting".
- Unpackaged app needs an **AppUserModelID**: set `SetCurrentProcessExplicitAppUserModelID("Telegram.Dictator")` and
  create a Start-menu shortcut carrying that AUMID (installer does it). Without it toasts are dropped.
- Library: **windows-toasts** (WinRT, supports activation callbacks, buttons, scheduled toasts) or `winotify` (simple,
  no callbacks; fine for `show_notification` only). In C#/WinUI: `AppNotificationManager` (Windows App SDK).
- Approval toasts must not replace the TaskDialog (toasts can be missed / Focus Assist suppresses them); use them only
  as a nudge with "Open Dictator".

### 5.4 Launch at login
Primary: `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` value `Dictator` =
`"%LOCALAPPDATA%\Programs\Dictator\Dictator.exe" --login` (per-user, no admin). Detect login launch by `--login`
(replaces `keyAELaunchedAsLogInItem`). Read effective state from
`HKCU\…\Explorer\StartupApproved\Run\Dictator` (binary; first byte `02`/`06` enabled, `03` disabled by the user in
Task Manager / Settings › Apps › Startup): if disabled, show "Allow Dictator in Settings › Apps › Startup" and open
`ms-settings:startupapps` — the analogue of SMAppService "requires approval". MSIX build: `windows.startupTask`
extension (`StartupTask.RequestEnableAsync`). Task Scheduler (logon trigger) only if delayed start or elevation is
needed — not needed here. Startup folder shortcut is the fallback if Run is policy-blocked.

### 5.5 Keep awake
Prefer **`PowerCreateRequest` + `PowerSetRequest(PowerRequestSystemRequired)`** with the reason string "Dictator:
keeping the agent reachable" (visible in `powercfg /requests`, like the named IOPM assertion); clear with
`PowerClearRequest`, `CloseHandle` on quit. Equivalent simpler path: `SetThreadExecutionState(ES_CONTINUOUS |
ES_SYSTEM_REQUIRED)` on a dedicated long-lived thread (state is per thread; reset with `ES_CONTINUOUS` alone).
Do not add `ES_DISPLAY_REQUIRED` (display may sleep, as on Mac). Re-assert every 10 s, log failures; note that lid
close / Modern Standby policy still wins (Settings text must say so). On Modern Standby devices
`ES_AWAYMODE_REQUIRED` is ignored — don't rely on it.

### 5.6 Fixed host scripts (Mac scripts → Windows)
Same contract: script bodies are constants in the app; the agent supplies only validated values (same schema,
lengths, ranges, https rule); rules allow/confirm/deny with the same defaults; 60 s timeout, 8000-char output cap,
400-char error cap; journal every step. Prefer in-process Python (COM/WinRT/Win32) over PowerShell. When PowerShell
is used: `powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand <constant script>`, values
passed as **JSON on stdin** (`$a = [Console]::In.ReadToEnd() | ConvertFrom-Json`), never via `-Command` string
building, never `cmd /c`. Each target app gets a one-time "Dictator wants to control <app>" confirmation stored as a
remembered answer (Windows has no Apple-Events consent prompt).

| Mac script | Windows implementation |
|---|---|
| `show_notification(title≤80, text≤300)` | In-process toast with the app AUMID (windows-toasts); returns "shown". Fails clearly if notifications are off for the app |
| `set_volume(level 0–100)` | Core Audio `IMMDeviceEnumerator.GetDefaultAudioEndpoint(eRender)` → `IAudioEndpointVolume.SetMasterVolumeLevelScalar(level/100)` (pycaw/comtypes); unmute when level>0; "volume N" |
| `add_reminder(title≤200, notes≤1000)` | Classic Outlook present: COM `Outlook.Application.CreateItem(3 olTaskItem)` Subject/Body `.Save()`; else Microsoft To Do via Graph (`POST /me/todo/lists/{default}/tasks`, needs the Microsoft sign-in plugin); else refuse with "no reminders app" (don't invent a local store silently) |
| `create_note(title≤200, text≤8000)` | Default: write `<Documents>\Dictator Notes\<sanitized title>.md` (reserved names CON/PRN/AUX/NUL/COM1…, `<>:"/\|?*`, trailing dot/space removed, unique suffix), never outside that folder; optional OneNote via Graph. Sticky Notes has no API |
| `today_events()` | Outlook COM: `GetNamespace("MAPI").GetDefaultFolder(9)` + all calendar folders, `Items.IncludeRecurrences=True`, `Sort("[Start]")`, `Restrict("[Start] >= '<today 00:00>' AND [Start] < '<tomorrow>'")` → "HH:MM  Subject"; or Graph `calendarView`; WinRT `AppointmentManager` needs package identity + appointments capability |
| `open_link(url https)` | Validate (scheme https, host present, ≤2048, no control chars) then `ShellExecuteW(None,"open",url,…)` / `os.startfile(url)`; "opened" |

### 5.7 agent-desktop → Windows UI Automation
Keep the three MCP tools (`get_windows_guide`, `inspect_windows_apps`, `operate_windows_apps`), the command
allow-lists, refused flags, stdin rule, 60 000-char cap, 90 s timeout, per-agent cursor overlay and session idea.
Check first whether upstream agent-desktop gained a Windows platform crate (it splits `agent-desktop` core from
`agent-desktop-macos`); if so bundle it. Otherwise implement the same CLI/JSON envelope (`{ok, data, error,
disposition.retry}`) in Python on **UI Automation** via the `uiautomation` package (thin comtypes wrapper over
`UIAutomationCore`, fast tree walks with `CacheRequest`) — or `pywinauto` with `backend="uia"` for higher-level
helpers. No Windows permission gate exists, but **UIPI** blocks automating elevated windows from a normal process:
report "this app runs as administrator; Dictator can't control it" instead of elevating. Physical input stays off:
everything goes through UIA patterns; `SendInput` is used only where no pattern exists (marked below) and only with
the target in the foreground and the user's cursor untouched.

| agent-desktop | UIA / Win32 |
|---|---|
| `snapshot --app X -i --compact --max-depth --root` | top-level windows of X's processes (`EnumWindows` + pid→exe) → ControlView walk with CacheRequest (Name, ControlType, AutomationId, ClassName, BoundingRectangle, IsEnabled, IsOffscreen, HasKeyboardFocus, patterns); refs `@<snapshot>:e<n>` → stored RuntimeId; `-i` keeps elements with Invoke/Toggle/Value/SelectionItem/ExpandCollapse or focusable |
| `find`, `get`, `is` | `FindAll` with PropertyConditions; property/pattern reads (Value, ToggleState, ExpandCollapseState, SelectionItem.IsSelected, RangeValue) |
| `list-apps`, `list-windows`, `list-displays` | visible top-level windows grouped by process (title, pid, rect, minimized); `EnumDisplayMonitors`/`GetMonitorInfo` + DPI |
| `list-surfaces --surface menubar|menu` | MenuBar element of the window; open popup menus (ControlType Menu, class `#32768`); context menus |
| `status`, `permissions`, `version`, `wait` | report UIPI/elevation and session; `wait` = poll condition or UIA event with timeout |
| `click` | `InvokePattern.Invoke` → fallback `LegacyIAccessiblePattern.DoDefaultAction` → (last resort) SelectionItem.Select / Toggle |
| `type` (stdin) | focus element; `TextPattern`/`ValuePattern`: insert at caret = read value + `SetValue`; Win32 edits: `EM_REPLACESEL`; fallback `SendInput` Unicode (foreground only, marked) |
| `set-value`, `clear` | `ValuePattern.SetValue(text|"")`, `RangeValuePattern.SetValue` |
| `focus` | `SetFocus()` |
| `select` | `SelectionItemPattern.Select`; combo: ExpandCollapse.Expand → item Select |
| `toggle`, `check`, `uncheck` | `TogglePattern.Toggle` until target state |
| `expand`, `collapse` | `ExpandCollapsePattern` |
| `scroll`, `scroll-to` | `ScrollPattern.Scroll/SetScrollPercent`; `ScrollItemPattern.ScrollIntoView` |
| `press <keys>` | no per-process key injection on Windows: accelerators via Invoke on the matching menu item when possible; else `SetForegroundWindow` + `SendInput` (marked, confirm by default) |
| `right-click` | focus + `WM_CONTEXTMENU`/Shift+F10 (SendInput, marked) then snapshot the popup |
| `launch`, `close-app` | `ShellExecute` exe / `explorer shell:AppsFolder\<AUMID>` for Store apps; `WM_CLOSE` to the process's top-level windows (graceful), never TerminateProcess |
| `focus-window`, `resize-window`, `move-window`, `minimize`, `maximize`, `restore` | `SetForegroundWindow` (+`AllowSetForegroundWindow`), `TransformPattern.Move/Resize` or `SetWindowPos`, `WindowPattern.SetWindowVisualState` |
| `clipboard-get/set/clear` | `OpenClipboard` / `GetClipboardData(CF_UNICODETEXT)` / `SetClipboardData` / `EmptyClipboard` (pywin32) |
| `list-notifications`, `dismiss-notification(s)` | WinRT `UserNotificationListener` (needs package identity + user consent) → list/remove; `notification-action` not supported by the API → UIA on the Notification Center flyout (fragile; report unsupported if not found) |
| `open-system-surface --surface dock|menu-bar-extras` | taskbar (`Shell_TrayWnd`) / notification-area overflow (`NotifyIconOverflowWindow`, Win11 "Show hidden icons") via UIA |
| cursor overlay | layered, click-through, no-activate topmost window (`WS_EX_LAYERED|WS_EX_TRANSPARENT|WS_EX_TOOLWINDOW|WS_EX_NOACTIVATE`) drawing a blue pointer + agent label at the target's BoundingRectangle; per agent id; toggle "Show the agent's cursor" |

Mac `MacAccess` (Accessibility trust) becomes an in-app consent: "Let the agent see and use apps on this PC" toggle
on the Windows page (default ask on first use via the §5.2 prompt, no OS settings page to open).

### 5.8 Host files and folder grants (MacFiles → Windows)
- `fetch_file` gate: normalize with `os.path.abspath` + `GetFinalPathNameByHandleW` (resolves symlinks, junctions,
  8.3 names), compare **case-insensitively**. Allowed roots: `%USERPROFILE%`, `%TEMP%`, removable drives
  (`GetDriveTypeW == DRIVE_REMOVABLE`) and other non-system fixed data drives if the user enables it. Blocked under the
  profile: `AppData`, `.ssh`, `.gnupg`, `.aws`, `.config`, `.kube`, `.docker`, `.netrc`, `.git-credentials`,
  `.password-store`, `NTUSER.DAT*`, `ntuser.*`; always blocked: `C:\Windows`, `Program Files*`, `ProgramData`,
  `$Recycle.Bin`, `System Volume Information`. Reject alternate data streams (`file:stream`), device/NT paths
  (`\\.\`, `\\?\`), UNC (`\\server\share`) unless explicitly granted, reparse points leaving the allowed root.
  Too-broad for mention grants: drive roots, `C:\Users`, the profile root, `C:\Users\<x>`. Same 40 MB limit, 6 h
  mention memory, "Give the agent a file from your PC" prompt otherwise.
- Shared-folder grants (Files plugin): the agent runs in a VM/container (WSL2/Hyper-V/Docker), so a grant = bind-mount
  of exactly that folder (rw or ro) into the guest; the host ACL is the second fence. If any host-side helper runs as
  a separate low-privilege identity (dedicated local user or AppContainer SID), grant only on the shared folder:
  `icacls "<dir>" /grant "<SID>:(OI)(CI)M"` (or `(OI)(CI)RX` for read-only) via `SetNamedSecurityInfoW`; revoke by
  removing that ACE; never grant on profile root. Store grants in the sealed permissions file (same anti-tamper as
  `MacPermissions`, Keychain → DPAPI/Credential Manager).

### 5.9 App updates on Windows
Keep the state machine (idle/available/verifying/ready/installing/failed, 2 attempts per build, 6 h / 5 min / 15 min
rechecks, auto-install when idle or after 10 min, never while answering/recording/agent-updating).
- Feed: GitHub Releases (`/repos/<org>/<repo>/releases/latest`) or a signed `appcast.json`/Sparkle-style XML on a CDN;
  if the Telegram-transport design is kept, keep the same `/v1/update/{appcast,progress,failed,archive,status,settings}`
  routes so a Telegram Desktop build can feed them.
- Verify: **Ed25519** signature over the downloaded zip/installer with the public key compiled into the app (PyNaCl /
  `cryptography`; minisign format if using Tauri) → unzip to a staging folder → check `version.json`/PE VERSIONINFO
  product name + version equal the announced ones → **Authenticode** `WinVerifyTrust(WINTRUST_ACTION_GENERIC_VERIFY_V2)`
  on every PE + pin the signer certificate (subject/organisation or thumbprint/public-key hash) — the analogue of the
  Developer ID team check. Drop items lacking a signature.
- Install (per-user `%LOCALAPPDATA%\Programs\Dictator\`, no UAC): spawn a small `updater.exe` from the staged copy:
  wait for the app pid to exit → rename `app\` → `app.previous\` → move staged in → rollback on failure → remove the
  `Zone.Identifier` ADS (Mark-of-the-Web, the quarantine analogue) → relaunch → delete `.previous` after the new
  version answers. Files in use: retry with backoff; never `MoveFileEx(DELAY_UNTIL_REBOOT)` silently. MSIX path:
  `.appinstaller` with `OnLaunch`/`AutomaticBackgroundTask` instead.

### 5.10 CLIs on Windows
- Ship `dictator.exe` (setup scope) and `agent-harness.exe` (full) next to `Dictator.exe`; optionally add the folder to
  the user PATH. Same subcommands, flags, outputs and exit codes (0/1/2/3/4). `launch` uses `CreateProcess` with
  `--hidden` instead of `open -g`. Secrets from stdin use `getpass` / `msvcrt` (no echo) when a console is attached.
- Transport: replace the AF_UNIX socket with a **named pipe** `\\.\pipe\dictator-agent-<user SID>` created with a DACL
  granting only the current user (+SYSTEM), `PIPE_REJECT_REMOTE_CLIENTS`; keep HTTP/1.1 framing and the same
  `/v1/...` paths and JSON so the MCP server and docs stay identical. (Win10+ also supports AF_UNIX sockets, but
  CPython on Windows doesn't expose `socket.AF_UNIX` reliably — named pipes via pywin32/asyncio are the safe choice.)
- Peer verdict (replaces code-signing identity of the connecting process): `GetNamedPipeClientProcessId` →
  `QueryFullProcessImageNameW` → must live in the install folder and pass Authenticode with the pinned signer; map
  `Dictator.exe`/`agent-harness.exe` → trusted, `dictator.exe` → **setup scope** (only GET /v1/status, GET /v1/setup,
  POST /v1/setup/*), anything else → 403 "only Dictator's own tools may use this pipe". Optionally pin file hashes
  from the install manifest. `DICTATOR_SOCKET`-style overrides only in debug builds.
- `setup open <target>` panes map to `ms-settings:` URIs: microphone → `ms-settings:privacy-microphone`, speech →
  `ms-settings:privacy-speech`, login_items → `ms-settings:startupapps`, notifications →
  `ms-settings:notifications`, screen_recording → `ms-settings:privacy-graphicsCaptureProgrammatic` (Win11 24H2+);
  accessibility/automation have no Windows pane → return `not_applicable`.
- Registration snippets on Home: `claude mcp add dictator "%LOCALAPPDATA%\Programs\Dictator\dictator.exe" mcp`;
  Claude Desktop config at `%APPDATA%\Claude\claude_desktop_config.json` (`mcpServers.dictator.command` with escaped
  backslashes); Codex `%USERPROFILE%\.codex\config.toml`.
- `agent-harness mac …` becomes `agent-harness host show|set <script> <rule>|enable|disable|reset`; loosening still
  goes through the running app for on-screen approval.

### 5.11 Port checklist (UI/CLI area)
1. Core view-model (port `HarnessController` state + actions) with change events; 2. row-spec renderer in WebView2;
3. pages in order Home (journey) → Model → Computer → Plugins → Windows → Secrets → Memory → Updates → Telegram;
4. tray + status panel; 5. TaskDialog approvals + remembered answers + bot race; 6. presence (Run key, tray-only,
power request); 7. host scripts; 8. UIA control server + cursor overlay; 9. file gate; 10. named-pipe server with peer
verdicts; 11. `dictator` / `agent-harness` CLIs + MCP; 12. updater with Ed25519 + Authenticode; 13. localization
(same keys, 6 languages incl. RTL Persian).
