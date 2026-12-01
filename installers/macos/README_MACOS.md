# Macro Data Agent — macOS Kurulum & Kullanım Kılavuzu

Bu klasör (`/gemini-free/data_agent_macos`) doğrudan **macOS (Apple Silicon & Intel)** bilgisayarlara kurulup çalıştırılmak üzere hazırlanmıştır.

## Kurulum (1 Tıkla `.pkg` Yükleyici)
1. **Python 3.11+** kurulu olmalıdır (eksikse Terminal'de `brew install python@3.13`).
2. **`DataAgentSetup-macOS.pkg`** dosyasına çift tıklayın (imzasız yerel paket uyarısı çıkarsa sağ tıklayıp **Aç / Open** deyin; alternatif olarak `install_macos.command` çalıştırabilirsiniz).
3. Kurulum paketi otomatik olarak:
   - Uygulamayı `/Applications/MacroDataAgent` (veya kullanıcı klasörü) altına yükler ve `.venv` ortamını kurar,
   - **`Data Agent.app`** uygulamasını oluşturur,
   - `/usr/local/bin/data_agent` ve `~/.local/bin/data_agent` Terminal komutunu ayarlar.

## Çalıştırma
- Yeni bir macOS Terminal penceresinde doğrudan **`data_agent`** yazın **veya** **`Data Agent.app`** uygulamasını açın.
- **İlk Açılış Ekranında (En Girişte):**
  1. **Hangi klasörü güvenli klasör yapmak istersiniz?** — Tek bir kilitli güvenli klasör seçersiniz (örn. `~/DataAgentWorkspace`).
  2. **AI Sağlayıcısına OAuth ile Güvenli Giriş:** Tarayıcı üzerinden **OpenAI OAuth 2.0 (PKCE)** veya **Google Gemini OAuth 2.0 (PKCE)** ile güvenli giriş yapabilir ya da API Anahtarı / Yerel Ollama kullanabilirsiniz.
