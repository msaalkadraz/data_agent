# Macro Data Agent — Windows Kurulum & Kullanım Kılavuzu

Bu klasör (`/gemini-free/data_agent_windows`) doğrudan **Windows 10 / 11** bilgisayarlara kurulup çalıştırılmak üzere hazırlanmıştır.

## Kurulum (1 Tıkla `.exe` Yükleyici)
1. **Python 3.11+** kurulu olduğundan emin olun (`Add python.exe to PATH` seçili olmalıdır).
2. **`DataAgentSetup-x64.exe`** dosyasına çift tıklayın (alternatif olarak doğrudan `install_windows.bat` çalıştırabilirsiniz).
3. Yükleyici otomatik olarak:
   - Uygulamayı `%LOCALAPPDATA%\DataAgentApp\` içine açar ve sanal Python ortamını (`.venv`) kurar,
   - Masaüstüne ve Başlat Menüsüne **`Data Agent`** kısayolunu ekler,
   - Kullanıcı `PATH`'inize **`data_agent`** komutunu ekler.

## Çalıştırma
- Yeni bir CMD veya PowerShell penceresinde doğrudan **`data_agent`** yazın, **veya** masaüstündeki **`Data Agent`** kısayoluna çift tıklayın.
- **İlk Açılış Ekranında (En Girişte):**
  1. **Hangi klasörü güvenli klasör yapmak istersiniz?** — Klasör seçme butonuyla tek bir kilitli klasör belirlersiniz (örn. `C:\DataAgentWorkspace`). Ajan yalnızca bu klasör içinde okuyup yazabilir.
  2. **AI Sağlayıcısına OAuth ile Güvenli Giriş:** Tarayıcı üzerinden **OpenAI OAuth 2.0 (PKCE)** veya **Google Gemini OAuth 2.0 (PKCE)** ile güvenli giriş yapabilir ya da API Anahtarı / Yerel Ollama seçebilirsiniz.
