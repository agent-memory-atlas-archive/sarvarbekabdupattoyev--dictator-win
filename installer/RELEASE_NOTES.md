## O'rnatish / Install

1. **Dictator-Setup-*.exe** ni yuklab oling va ishga tushiring (Windows 10 1809+ / Windows 11, 64-bit).
2. O'rnatuvchi avval ruxsat so'raydi (barcha foydalanuvchilar uchun — UAC), keyin: **Ruxsatlar** → **AI model** →
   **Nutq modeli** → **Kerakli qismlar**.
3. Qolganini o'zi rasmiy manbalardan yuklab oladi va tekshiradi: uv, Python 3.12, kutubxonalar (`uv.lock` xeshlari
   bilan), Visual C++ runtime, Hermes agenti, Whisper modeli, kerak bo'lsa Ollama va Docker Desktop.
   Internet tezligiga qarab 5–20 daqiqa.
4. Dictator birinchi ochilganda API kalit yoki ChatGPT'ga kirish so'raladi.

Run the setup, grant the permissions, pick the models; it downloads and verifies everything else from the official
sources by itself (5–20 minutes). The API key or ChatGPT sign-in is asked when Dictator first opens.

**SmartScreen:** if the installer is not code-signed, Windows may say "Windows protected your PC" — choose
*More info → Run anyway*. Check the file against `SHA256SUMS.txt`:

```powershell
Get-FileHash .\Dictator-Setup-*.exe -Algorithm SHA256
```

**Silent install (IT):** `Dictator-Setup-<version>.exe /VERYSILENT /PROVIDER=chatgpt /WHISPER=auto /MODE=native`
— all options are listed at the top of `installer/dictator.iss`.
