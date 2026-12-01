const state = {
  lang: "tr",
  activeCompanyId: "",
  profiles: [],
  sites: [],
  pillars: {},
  items: [],
  reports: [],
  llmProvidersStatus: [],
  geminiClientConfigured: false,
  openaiClientConfigured: false,
  pin: localStorage.getItem("macro_agent_pin") || "",
  eventSource: null,
};

const I18N = {
  tr: {
    appTitle: "Finansal İstihbarat & Kurumsal Rapor Ajanı",
    appSub: "BIS · IMF · OECD · World Bank · UNCTAD · WTO + Özel Web Siteleri",
    btnNewCompany: "+ Yeni Şirket",
    btnCloneCompany: "Kopyala",
    btnArchiveCompany: "Arşivle",
    notifCenterTitle: "Bildirim Merkezi",
    btnMarkAllRead: "Tümünü Okundu İşaretle",
    tabDashboard: "1. Kontrol Paneli & Tarayıcı",
    tabTraining: "2. Şirket Öğrenimi & Kurumsal Dil",
    tabSites: "3. Web Siteleri, Tarama & Bildirimler",
    tabReports: "4. Üretilen Raporlar",
    tabBranding: "5. Şablon & Marka",
    tabSecurity: "6. Abonelik (BYOK) & Güvenlik",
    kpiSitesLbl: "Aktif İzlenen Site",
    kpiItemsLbl: "Finansal Keşifler",
    kpiReportsLbl: "Üretilen Word (.docx)",
    kpiDocsLbl: "Şirket Eğitim Dokümanı",
    scannerTitle: "Otomatik Tarayıcı & Anlık Kontrol",
    btnStartDaemon: "Otomatik Taramayı Başlat",
    btnStopDaemon: "Durdur",
    btnScanNow: "🔍 Şimdi Tara",
    discoveredTitle: "Keşfedilen Finansal Yayınlar & 1-Tıkla Kurumsal Word Üretimi",
    thSource: "Kaynak",
    thTitleLink: "Başlık & Bağlantı",
    thPillars: "Finansal Alanlar",
    thStatus: "Durum",
    thAction: "İşlem",
    uploadTrainingTitle: "Şirkete Özel Doküman Yükle (.docx, .pdf, .txt, .md)",
    uploadTrainingDesc: "Her şirket yalnızca kendi profil klasöründeki dokümanlardan öğrenir; veriler asla diğer şirketlerle karışmaz.",
    btnUploadTrain: "Yükle & Dili Eğit",
    btnRetrain: "Yeniden Eğit",
    thFile: "Dosya",
    thSize: "Boyut",
    thDelete: "Sil",
    voiceDnaTitle: "Öğrenilen Kurumsal Dil DNA'sı (voice_dna.json)",
    learnEditTitle: "Analist Düzeltmelerinden Öğren (Learn-from-Edit)",
    learnEditDesc: "Üretilen bir Word raporunu düzenleyip yükleyin; ajan kurumsal tercihlerinizi otomatik öğrensin.",
    lblOrigReport: "Düzenlenen Orijinal Rapor",
    btnLearnEdit: "Düzeltmeyi Öğret",
    glossaryTitle: "Kurum İçi Finansal Terimler Sözlüğü",
    lblSrcTerm: "İngilizce / Kaynak Terim",
    lblTrTerm: "Şirketin Tercih Ettiği Karşılık",
    btnSaveGlossary: "Sözlüğe Ekle / Güncelle",
    addSiteTitle: "Yeni İnternet Sitesi Ekle (Herhangi Bir Finansal Kurum / Web Sitesi)",
    addSiteDesc: "TCMB, Fed, ECB, BDDK, SPK, SEC, ESMA veya herhangi bir finansal yayın linkini yapıştırın; sistem RSS/Sitemap/HTML izleyiciyi otomatik algılar.",
    lblSiteUrl: "Web Sitesi URL",
    lblSitePattern: "İsteğe Bağlı Link Filtresi (Regex)",
    lblSiteName: "Site Adı",
    lblSiteType: "Algılanan Tip",
    lblSiteInterval: "Site Tarama Aralığı (dk)",
    btnDetectSite: "🔎 Test Et & Linkleri Önizle",
    btnAddSite: "+ İzlemeye Ekle",
    watchedSitesTitle: "İzlenen Kurumlar (6 Çekirdek + Özel Web Siteleri)",
    thActive: "Aktif",
    thInstitution: "Kurum / Web Sitesi",
    thType: "Tip",
    thInterval: "Aralık (dk)",
    thLastCheck: "Son Kontrol",
    scanRulesTitle: "Finansal Kapsam Kuralları (\"Her Şey Finansal\") & Sessiz Saatler",
    lblNotifyMode: "Keşif Bildirim Modu",
    lblCompanyInterval: "Şirket Tarama Aralığı (dk)",
    lblQuietStart: "Sessiz Saatler Başlangıç",
    lblQuietEnd: "Sessiz Saatler Bitiş",
    optNotifyFirst: "Önce Bildirim Gönder (1-Tıkla Word Üret)",
    optAutoGen: "Otomatik Word Raporu Üret ve Bildir",
    btnSaveScanRules: "Tarama Kurallarını Kaydet",
    notifChannelsTitle: "Bildirim Kanalları",
    lblChInApp: "Uygulama İçi Canlı Zil",
    lblChDesktop: "Masaüstü OS Bildirimi",
    lblChEmail: "E-posta (SMTP)",
    lblChWebhook: "Teams / Slack / Discord Webhook",
    lblChTelegram: "Telegram Bot",
    lblSmtpUser: "SMTP Kullanıcı",
    lblSmtpPass: "SMTP Şifre (değiştirmek için girin)",
    lblEmailTo: "Alıcı E-posta",
    btnSaveNotif: "Bildirim Ayarlarını Kaydet",
    btnTestNotif: "Test Bildirimi Gönder",
    btnClearWebhook: "Webhook Temizle",
    btnClearTg: "Telegram Token Temizle",
    btnClearSmtp: "SMTP Şifre Temizle",
    reportsTitle: "Üretilen Kurumsal Word (.docx) Raporları",
    btnExportPack: "📦 Şirket Paketini Dışa Aktar (.zip)",
    btnImportPack: "Paket İçe Aktar",
    thDate: "Tarih",
    thReportTitle: "Rapor Başlığı",
    thModel: "Model",
    thVerify: "Doğrulama",
    thDownload: "İndir",
    brandingTitle: "Şirket Kimliği ve Dil Talimatları",
    lblCompanyName: "Şirket Adı",
    lblSector: "Sektör",
    lblPrimaryColor: "Ana Renk",
    lblSecondaryColor: "İkincil Renk",
    lblProfileLang: "Rapor Çıktı Dili",
    lblBrandInstructions: "Kurumsal Yazım & Değerlendirme Talimatları",
    btnSaveBranding: "Marka Ayarlarını Kaydet",
    templateLogoTitle: "Kurumsal Antetli Word Şablonu & Logo",
    lblCustomTpl: "Özel Word Şablonu (.docx)",
    btnUploadTpl: "Şablonu Yükle",
    lblLogo: "Şirket Logosu (.png, .jpg)",
    btnUploadLogo: "Logoyu Yükle",
    byokTitle: "Kişisel Yapay Zeka Aboneliği (BYOK)",
    byokDesc: "Her kullanıcı kendi Gemini, OpenAI, Claude, Azure veya %100 yerel Ollama bağlantısını kullanır. Anahtarlar çalışma klasörü içinde şifrelenir.",
    lblProvider: "Sağlayıcı",
    lblModelName: "Model Adı (boş bırakılırsa varsayılan)",
    lblBaseUrl: "Özel Base URL (Ollama/Azure için)",
    lblTemperature: "Sıcaklık (Temperature 0.0 - 2.0)",
    lblApiKey: "API Anahtarı (güncellemek için girin)",
    btnSaveLlm: "Aboneliği Kaydet",
    btnTestLlm: "Bağlantıyı Test Et",
    btnClearLlmKey: "Seçili Sağlayıcı Anahtarını Sil",
    lockTitle: "Tek Klasör Güvenlik Kilidi (WORKSPACE_ROOT)",
    lockDesc: "Ajan güvenlik gereği yalnızca aşağıdaki klasör içinde okuma/yazma yapabilir. Çalışma anında arayüz veya API üzerinden değiştirilemez.",
    lblLockedPath: "Kilitli Çalışma Klasörü (Salt Okunur)",
    lblGuiPin: "İsteğe Bağlı Arayüz PIN Kodu (Temizlemek için boş bırakın)",
    btnSavePin: "GUI PIN Ayarını Güncelle",
    auditTitle: "Güvenlik Denetim Kaydı (logs/security_audit.log)",
    modalNewCompanyTitle: "Yeni Şirket Profili Oluştur",
    modalEditSiteTitle: "Site Ayarlarını Düzenle",
    oauthPanelTitle: "OAuth 2.0 ile Güvenli AI Girişi (PKCE)",
    btnOpenAiOAuth: "🔐 OpenAI ile OAuth Giriş Yap",
    btnGeminiOAuth: "🔐 Google Gemini ile OAuth Giriş Yap",
    btnImportGoogleJson: "📄 Google OAuth JSON Yükle",
    oauthHelpHint: "Google Gemini OAuth için Google Cloud Desktop Client ID + Client Secret (veya client_secret_*.json) girin; hızlı kurulum için sağlayıcı olarak 'Google Gemini (API Key)' seçip AI Studio anahtarı kullanabilirsiniz. OpenAI OAuth 'invalid_client' veya 400 verirse onaylı oaiapp_... Client ID girin ya da 'OpenAI (ChatGPT API Key)' seçin.",
    btnOAuthDisconnect: "OAuth Bağlantısını Kes",
    obWelcomeTitle: "Hoş Geldiniz — Güvenlik ve AI Kurulumu",
    obStep1Title: "1. Hangi klasörü güvenli klasör yapmak istersiniz?",
    obStep1Desc: "Ajan güvenlik gereği yalnızca seçtiğiniz bu tek klasör içinde okuma/yazma yapabilir. Kilitlendikten sonra değiştirilemez.",
    btnObPickFolder: "📁 Klasör Seç",
    btnObLockWorkspace: "🔒 Klasörü Kilitle",
    obStep2Title: "2. Yapay Zekaya (AI) Güvenilir Şekilde Giriş Yapın",
    obStep2Desc: "Tarayıcı üzerinden OAuth 2.0 PKCE ile güvenli giriş yapabilir veya kendi API anahtarınızı / yerel Ollama'yı seçebilirsiniz.",
    obAltSummary: "Alternatif: API Anahtarı, Yerel Ollama veya Offline Başlangıç",
    btnObSaveAltAi: "Alternatif AI Ayarını Kaydet",
    btnObFinish: "Kurulumu Tamamla ve Başla",
    btnCancel: "İptal",
    btnCreate: "Oluştur",
    btnSave: "Kaydet",
    btnClose: "Kapat",
    lblNoLogo: "Henüz logo yüklenmedi veya çıkarılmadı.",
    modalAiSwitcherTitle: "Aktif Yapay Zeka (AI) Seçimi",
    modalAiSwitcherDesc: "Kayıtlı API anahtarlarınızı veya OAuth oturumlarınızı silmeden istediğiniz sağlayıcıya 1 tıklamayla geçiş yapın.",
  },
  en: {
    appTitle: "Financial Intelligence & Corporate Report Agent",
    appSub: "BIS · IMF · OECD · World Bank · UNCTAD · WTO + Custom Websites",
    btnNewCompany: "+ New Company",
    btnCloneCompany: "Clone",
    btnArchiveCompany: "Archive",
    notifCenterTitle: "Notification Center",
    btnMarkAllRead: "Mark All Read",
    tabDashboard: "1. Dashboard & Scanner",
    tabTraining: "2. Company Voice Trainer",
    tabSites: "3. Websites, Scan & Alerts",
    tabReports: "4. Report Archive",
    tabBranding: "5. Branding & Templates",
    tabSecurity: "6. BYOK Subscription & Security",
    kpiSitesLbl: "Active Watched Sites",
    kpiItemsLbl: "Financial Discoveries",
    kpiReportsLbl: "Generated Word (.docx)",
    kpiDocsLbl: "Training Documents",
    scannerTitle: "Auto-Scanner & Manual Control",
    btnStartDaemon: "Start Auto-Scan",
    btnStopDaemon: "Stop",
    btnScanNow: "🔍 Scan Now",
    discoveredTitle: "Discovered Financial Publications & 1-Click Word Generation",
    thSource: "Source",
    thTitleLink: "Title & Link",
    thPillars: "Financial Pillars",
    thStatus: "Status",
    thAction: "Action",
    uploadTrainingTitle: "Upload Company Training Documents (.docx, .pdf, .txt, .md)",
    uploadTrainingDesc: "Each company learns strictly from documents inside its own profile folder; data never crosses companies.",
    btnUploadTrain: "Upload & Train Voice",
    btnRetrain: "Retrain",
    thFile: "File",
    thSize: "Size",
    thDelete: "Delete",
    voiceDnaTitle: "Learned Corporate Voice DNA (voice_dna.json)",
    learnEditTitle: "Learn from Analyst Edits",
    learnEditDesc: "Upload an edited Word brief so the agent learns your corporate phrasing preferences.",
    lblOrigReport: "Original Generated Report",
    btnLearnEdit: "Learn from Edit",
    glossaryTitle: "Corporate Financial Glossary",
    lblSrcTerm: "Source Term",
    lblTrTerm: "Preferred Corporate Term",
    btnSaveGlossary: "Add / Update Term",
    addSiteTitle: "Add New Website (Any Financial Institution / Website)",
    addSiteDesc: "Paste any financial URL (Fed, ECB, TCMB, BDDK, SEC, ESMA, etc.) to auto-detect RSS/Sitemap/HTML watcher.",
    lblSiteUrl: "Website URL",
    lblSitePattern: "Optional Link Filter (Regex)",
    lblSiteName: "Site Name",
    lblSiteType: "Detected Type",
    lblSiteInterval: "Site Interval (min)",
    btnDetectSite: "🔎 Test & Preview Links",
    btnAddSite: "+ Add to Watchlist",
    watchedSitesTitle: "Watched Institutions (6 Core + Custom Websites)",
    thActive: "Active",
    thInstitution: "Institution / Website",
    thType: "Type",
    thInterval: "Interval (m)",
    thLastCheck: "Last Check",
    scanRulesTitle: "Financial Coverage Rules & Quiet Hours",
    lblNotifyMode: "Discovery Notification Mode",
    lblCompanyInterval: "Company Scan Interval (min)",
    lblQuietStart: "Quiet Hours Start",
    lblQuietEnd: "Quiet Hours End",
    optNotifyFirst: "Notify First (1-Click Word Generation)",
    optAutoGen: "Auto-Generate Word Brief & Notify",
    btnSaveScanRules: "Save Scan Rules",
    notifChannelsTitle: "Notification Channels",
    lblChInApp: "In-App Live Bell",
    lblChDesktop: "Desktop OS Notification",
    lblChEmail: "Email (SMTP)",
    lblChWebhook: "Teams / Slack / Discord Webhook",
    lblChTelegram: "Telegram Bot",
    lblSmtpUser: "SMTP Username",
    lblSmtpPass: "SMTP Password (enter to update)",
    lblEmailTo: "Recipient Email",
    btnSaveNotif: "Save Notification Settings",
    btnTestNotif: "Send Test Notification",
    btnClearWebhook: "Clear Webhook",
    btnClearTg: "Clear Telegram Token",
    btnClearSmtp: "Clear SMTP Password",
    reportsTitle: "Generated Corporate Word (.docx) Reports",
    btnExportPack: "📦 Export Company Pack (.zip)",
    btnImportPack: "Import Pack",
    thDate: "Date",
    thReportTitle: "Report Title",
    thModel: "Model",
    thVerify: "Grounding",
    thDownload: "Download",
    brandingTitle: "Company Identity & Language Rules",
    lblCompanyName: "Company Name",
    lblSector: "Sector",
    lblPrimaryColor: "Primary Color",
    lblSecondaryColor: "Secondary Color",
    lblProfileLang: "Report Output Language",
    lblBrandInstructions: "Corporate Writing & Analysis Instructions",
    btnSaveBranding: "Save Branding Settings",
    templateLogoTitle: "Corporate Word Template & Logo",
    lblCustomTpl: "Custom Word Template (.docx)",
    btnUploadTpl: "Upload Template",
    lblLogo: "Company Logo (.png, .jpg)",
    btnUploadLogo: "Upload Logo",
    byokTitle: "Personal AI Subscription (BYOK)",
    byokDesc: "Each user brings their own Gemini, OpenAI, Claude, Azure, or 100% local Ollama endpoint. Keys are encrypted inside the workspace.",
    lblProvider: "Provider",
    lblModelName: "Model Name (blank for default)",
    lblBaseUrl: "Custom Base URL (Ollama/Azure)",
    lblTemperature: "Temperature (0.0 - 2.0)",
    lblApiKey: "API Key (enter to update)",
    btnSaveLlm: "Save Subscription",
    btnTestLlm: "Test Connection",
    btnClearLlmKey: "Clear Selected Provider Key",
    lockTitle: "Single-Folder Security Lock (WORKSPACE_ROOT)",
    lockDesc: "By security design, the agent can only read/write inside the locked folder below. It cannot be changed at runtime.",
    lblLockedPath: "Locked Workspace Folder (Read-Only)",
    lblGuiPin: "Optional GUI PIN Code (leave blank to clear)",
    btnSavePin: "Update GUI PIN",
    auditTitle: "Security Audit Log (logs/security_audit.log)",
    modalNewCompanyTitle: "Create New Company Profile",
    modalEditSiteTitle: "Edit Site Settings",
    oauthPanelTitle: "Secure AI Sign-In with OAuth 2.0 (PKCE)",
    btnOpenAiOAuth: "🔐 Sign in with OpenAI OAuth",
    btnGeminiOAuth: "🔐 Sign in with Google Gemini OAuth",
    btnImportGoogleJson: "📄 Import Google OAuth JSON",
    oauthHelpHint: "Google Gemini OAuth requires a Google Cloud Desktop Client ID + Client Secret (or upload client_secret_*.json); for quick setup without Cloud Console, select 'Google Gemini (API Key)' with an AI Studio key. If OpenAI OAuth returns invalid_client/400, enter an approved oaiapp_... Client ID or use 'OpenAI (ChatGPT API Key)'.",
    btnOAuthDisconnect: "Disconnect OAuth",
    obWelcomeTitle: "Welcome — Secure Folder & AI Setup",
    obStep1Title: "1. Which folder would you like to make your single secure folder?",
    obStep1Desc: "By security design, the agent can only read/write inside this single locked folder. It cannot be changed once locked.",
    btnObPickFolder: "📁 Browse Folder",
    btnObLockWorkspace: "🔒 Lock Folder",
    obStep2Title: "2. Sign in Securely to Your AI Provider",
    obStep2Desc: "Use OAuth 2.0 PKCE browser sign-in or connect your personal API key / local Ollama.",
    obAltSummary: "Alternative: API Key, Local Ollama, or Offline Preview",
    btnObSaveAltAi: "Save Alternative AI Config",
    btnObFinish: "Finish Setup & Enter",
    btnCancel: "Cancel",
    btnCreate: "Create",
    btnSave: "Save",
    btnClose: "Close",
    lblNoLogo: "No logo uploaded or extracted yet.",
    modalAiSwitcherTitle: "Select Active AI Provider",
    modalAiSwitcherDesc: "Switch between configured AI providers in 1 click without losing saved API keys or OAuth sessions.",
  },
};

function toast(msg) {
  const stack = document.getElementById("toastStack");
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  stack.appendChild(el);
  setTimeout(() => el.remove(), 4800);
}

async function unlockWithPin(pin) {
  const res = await fetch("/api/security/unlock", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pin }),
  });
  if (!res.ok) {
    return false;
  }
  state.pin = pin;
  localStorage.setItem("macro_agent_pin", pin);
  return true;
}

async function ensurePinSession() {
  try {
    const res = await fetch("/api/health");
    if (!res.ok) return;
    const h = await res.json();
    if (!h.pin_enabled) return;
    if (state.pin) {
      const ok = await unlockWithPin(state.pin);
      if (ok) return;
      state.pin = "";
      localStorage.removeItem("macro_agent_pin");
    }
    for (let attempt = 0; attempt < 3; attempt++) {
      const entered = prompt("GUI PIN Kodu Giriniz / Enter GUI PIN:");
      if (!entered) {
        throw new Error("GUI PIN gerekli.");
      }
      if (await unlockWithPin(entered)) {
        return;
      }
      toast("Geçersiz PIN kodu, tekrar deneyin.");
    }
    throw new Error("PIN doğrulaması başarısız.");
  } catch (err) {
    throw err;
  }
}

async function api(url, opts = {}, _attempt = 0) {
  const headers = Object.assign({}, opts.headers || {});
  if (state.pin) headers["X-Access-Pin"] = state.pin;
  let res;
  try {
    res = await fetch(url, { ...opts, headers });
  } catch (netErr) {
    throw new Error(
      `Yerel data_agent sunucusuna (${window.location.origin}) ulaşılamıyor. Terminalde 'data_agent' komutunun açık olduğundan emin olun (${netErr.message}).`
    );
  }
  if (res.status === 401) {
    state.pin = "";
    localStorage.removeItem("macro_agent_pin");
    if (_attempt >= 3) {
      throw new Error("GUI PIN doğrulaması başarısız (maksimum deneme aşıldı).");
    }
    const entered = prompt("GUI PIN Kodu Giriniz / Enter GUI PIN:");
    if (!entered) {
      throw new Error("GUI PIN gerekli.");
    }
    const unlocked = await unlockWithPin(entered);
    if (!unlocked) {
      toast("Geçersiz PIN kodu.");
      return api(url, opts, _attempt + 1);
    }
    connectEventStream();
    return api(url, opts, _attempt + 1);
  }
  const ct = res.headers.get("content-type") || "";
  const data = ct.includes("application/json") ? await res.json() : await res.text();
  if (!res.ok) {
    const detail = data && data.detail ? (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)) : `HTTP ${res.status}`;
    throw new Error(detail);
  }
  return data;
}

function applyLang() {
  const dict = I18N[state.lang] || I18N.tr;
  document.documentElement.lang = state.lang;
  document.querySelectorAll("[data-i18n]").forEach((el) => {
    const key = el.getAttribute("data-i18n");
    if (dict[key]) el.textContent = dict[key];
  });
}

function activeProfile() {
  return state.profiles.find((p) => p.company_id === state.activeCompanyId) || state.profiles[0];
}

async function refreshAll() {
  await loadSecurityStatus();
  await loadProfiles();
  if (!state.activeCompanyId) return;
  await Promise.all([
    loadDashboard(),
    loadTraining(),
    loadSites(),
    loadNotifications(),
    loadReports(),
    loadLlm(),
  ]);
  fillBrandingForm();
}

async function loadSecurityStatus() {
  const sec = await api("/api/security/status");
  const lockPrefix = state.lang === "en" ? "🔒 Locked Folder" : "🔒 Kilitli Klasör";
  document.getElementById("workspaceLockBadge").textContent = `${lockPrefix}: ${sec.workspace_root}`;
  document.getElementById("lockedWorkspacePath").value = sec.workspace_root;
  document.getElementById("auditLogBox").textContent =
    (sec.audit_log_tail || []).join("\n") || (state.lang === "en" ? "No entries yet." : "Henüz kayıt yok.");
}

async function loadProfiles() {
  const data = await api("/api/profiles");
  state.profiles = data.profiles || [];
  state.activeCompanyId = data.active_company_id || (state.profiles[0] && state.profiles[0].company_id) || "";
  const sel = document.getElementById("companySwitcher");
  sel.innerHTML = "";
  for (const p of state.profiles) {
    const opt = document.createElement("option");
    opt.value = p.company_id;
    opt.textContent = `${p.display_name} (${p.company_id})`;
    if (p.company_id === state.activeCompanyId) opt.selected = true;
    sel.appendChild(opt);
  }
}

async function loadDashboard() {
  const cid = state.activeCompanyId;
  const [sitesData, itemsData, histData] = await Promise.all([
    api(`/api/sites/${cid}`),
    api(`/api/items/${cid}?only_financial=true&limit=80`),
    api(`/api/scan/${cid}/history`),
  ]);
  state.sites = sitesData.sites || [];
  state.pillars = sitesData.pillars || {};
  state.items = itemsData.items || [];

  const activeSites = state.sites.filter((s) => s.enabled).length;
  document.getElementById("kpiSites").textContent = String(activeSites);
  document.getElementById("kpiItems").textContent = String(state.items.length);

  const daemon = histData.daemon || {};
  document.getElementById("daemonStatusText").textContent = daemon.running
    ? `Aktif · Aralık: ${daemon.interval_minutes} dk · Sonraki çalışma: ${daemon.next_run_at || "-"}`
    : "Otomatik zamanlayıcı durduruldu (isteğe bağlı başlatabilirsiniz).";

  const tbody = document.getElementById("discoveredTableBody");
  tbody.innerHTML = "";
  if (state.items.length === 0) {
    tbody.innerHTML = `<tr><td colspan="5" class="muted">Henüz taranmış yayın yok. Sağ üstteki "🔍 Şimdi Tara" butonuna basın.</td></tr>`;
    return;
  }
  for (const item of state.items) {
    const tr = document.createElement("tr");
    const langKey = state.lang === "en" ? "en" : "tr";
    const pillarsHtml = (item.financial_pillars || [])
      .map((p) => `<span class="pill">${escapeHtml((state.pillars[p] && state.pillars[p][langKey]) || p)}</span>`)
      .join("");
    const statusBadge =
      item.status === "generated"
        ? `<span class="pill pill-ok">${state.lang === "en" ? "Report Ready" : "Rapor Hazır"}</span>`
        : item.status === "notified"
        ? `<span class="pill pill-warn">${state.lang === "en" ? "Notified" : "Bildirildi"}</span>`
        : `<span class="pill">${state.lang === "en" ? "New" : "Yeni"}</span>`;
    tr.innerHTML = `
      <td><strong>${escapeHtml(item.source_name)}</strong><br/><span class="muted">${escapeHtml((item.published_at || item.detected_at || "").slice(0, 10))}</span></td>
      <td><a href="${escapeAttr(safeHref(item.url))}" target="_blank" rel="noopener noreferrer">${escapeHtml(item.title)}</a><br/><span class="muted">${escapeHtml((item.summary || "").slice(0, 140))}</span></td>
      <td>${pillarsHtml}</td>
      <td>${statusBadge}</td>
      <td class="row-flex"></td>
    `;
    const actionCell = tr.lastElementChild;
    const genBtn = document.createElement("button");
    genBtn.className = "btn btn-primary btn-sm";
    genBtn.textContent = state.lang === "en" ? "📄 Word Brief" : "📄 Word Üret";
    genBtn.addEventListener("click", () => generateWord(item.id));
    const disBtn = document.createElement("button");
    disBtn.className = "btn btn-outline btn-sm";
    disBtn.textContent = state.lang === "en" ? "Dismiss" : "Gizle";
    disBtn.addEventListener("click", () => dismissItem(item.id));
    actionCell.appendChild(genBtn);
    actionCell.appendChild(disBtn);
    tbody.appendChild(tr);
  }
}

async function generateWord(itemId) {
  toast("Kurumsal Word raporu hazırlanıyor...");
  try {
    const res = await api(`/api/items/${state.activeCompanyId}/${itemId}/generate`, { method: "POST" });
    toast(`Word raporu oluşturuldu: ${res.docx_rel_path}`);
    await Promise.all([loadDashboard(), loadReports()]);
  } catch (err) {
    toast(`Hata: ${err.message}`);
  }
}

async function dismissItem(itemId) {
  try {
    await api(`/api/items/${state.activeCompanyId}/${itemId}/dismiss`, { method: "POST" });
    toast("Yayın gizlendi.");
    await loadDashboard();
  } catch (err) {
    toast(`Hata: ${err.message}`);
  }
}

async function loadTraining() {
  const cid = state.activeCompanyId;
  const data = await api(`/api/training/${cid}`);
  const docs = data.documents || [];
  document.getElementById("kpiDocs").textContent = String(docs.length);

  const tbody = document.getElementById("trainingDocsBody");
  tbody.innerHTML = "";
  for (const d of docs) {
    const tr = document.createElement("tr");
    const tdName = document.createElement("td");
    tdName.textContent = d.filename;
    const tdSize = document.createElement("td");
    tdSize.textContent = `${Math.round((d.size_bytes || 0) / 1024)} KB`;
    const tdAction = document.createElement("td");
    const delBtn = document.createElement("button");
    delBtn.className = "btn btn-danger btn-sm";
    delBtn.textContent = state.lang === "en" ? "Delete" : "Sil";
    delBtn.addEventListener("click", () => deleteTrainingDoc(d.filename));
    tdAction.appendChild(delBtn);
    tr.appendChild(tdName);
    tr.appendChild(tdSize);
    tr.appendChild(tdAction);
    tbody.appendChild(tr);
  }

  const dna = data.voice_dna || {};
  const layoutDna = dna.layout_dna || {};
  const colors = layoutDna.colors || {};
  const variantsList = (layoutDna.variants || []).map((v) => v.variant_id).filter(Boolean);
  const paletteHtml = (colors.chart_palette || [])
    .map((c) => `<span class="color-swatch" title="${escapeAttr(c)}" style="background:${escapeAttr(c)}"></span>`)
    .join("");
  const isEn = state.lang === "en";
  document.getElementById("voiceDnaSummary").innerHTML = `
    <p><strong>${isEn ? "Detected Tone" : "Algılanan Ton"}:</strong> ${escapeHtml(dna.tone || "-")}</p>
    <p><strong>${isEn ? "Trained Docs" : "Eğitilen Doküman"}:</strong> ${escapeHtml(String(dna.document_count || 0))} · <strong>${isEn ? "Avg. Sentence" : "Ort. Cümle Uzunluğu"}:</strong> ${escapeHtml(String(dna.avg_sentence_length || 0))} ${isEn ? "words" : "kelime"}</p>
    <p><strong>${isEn ? "Target Depth" : "Hedef Derinlik"}:</strong> ${escapeHtml(String(layoutDna.target_pages || 1))} ${isEn ? "page(s)" : "sayfa"} · ~${escapeHtml(String(layoutDna.target_word_count || 0))} ${isEn ? "words" : "kelime"}${variantsList.length ? ` · <strong>${isEn ? "Variants" : "Varyantlar"}:</strong> ${variantsList.map((v) => `<span class="pill">${escapeHtml(v)}</span>`).join("")}` : ""}</p>
    <p><strong>${isEn ? "Number Format" : "Sayısal Format"}:</strong> ${escapeHtml(dna.number_format || "-")}</p>
    <p><strong>${isEn ? "Brand & Chart Colors" : "Marka & Grafik Renkleri"}:</strong> <span class="color-swatch" style="background:${escapeAttr(colors.primary || "#1B365D")}"></span>${escapeHtml(colors.primary || "#1B365D")} &nbsp; <span class="color-swatch" style="background:${escapeAttr(colors.secondary || "#2B6CB0")}"></span>${escapeHtml(colors.secondary || "#2B6CB0")} &nbsp; ${paletteHtml}</p>
    <p><strong>${isEn ? "Recurring Phrases" : "Sık İfadeler"}:</strong> ${(dna.recurring_phrases || []).map((x) => `<span class="pill">${escapeHtml(x)}</span>`).join("") || "-"}</p>
    <p><strong>${isEn ? "Preferred Endings" : "Tercih Edilen Ekler"}:</strong> ${escapeHtml((dna.preferred_endings || []).join(", "))}</p>
  `;

  updateLogoPreview(!!data.has_logo, data.logo_source || "");

  const edits = data.learned_edits || [];
  document.getElementById("learnedEditsList").textContent = edits.length
    ? `Öğrenilen analist düzeltmesi sayısı: ${edits.length}`
    : "Henüz analist düzeltmesi yüklenmedi.";

  const glossary = data.glossary || {};
  const lines = [];
  for (const [pillar, terms] of Object.entries(glossary)) {
    for (const [k, v] of Object.entries(terms || {})) {
      lines.push(`• <strong>${escapeHtml(k)}</strong> → ${escapeHtml(v)} <span class="muted">(${escapeHtml(pillar)})</span>`);
    }
  }
  document.getElementById("glossaryPreview").innerHTML = lines.join("<br/>");
}

async function deleteTrainingDoc(filename) {
  try {
    await api(`/api/training/${state.activeCompanyId}/documents/${encodeURIComponent(filename)}`, { method: "DELETE" });
    toast("Doküman silindi ve şirket dili güncellendi.");
    await Promise.all([loadTraining(), loadProfiles()]);
    fillBrandingForm();
  } catch (err) {
    toast(`Hata: ${err.message}`);
  }
}

async function loadSites() {
  const cid = state.activeCompanyId;
  const data = await api(`/api/sites/${cid}`);
  state.sites = data.sites || [];
  state.pillars = data.pillars || {};

  const tbody = document.getElementById("sitesTableBody");
  tbody.innerHTML = "";
  for (const s of state.sites) {
    const tr = document.createElement("tr");
    const statusCls = s.last_status === "error" ? "pill-err" : s.last_status === "ok" || s.last_status === "not_modified" ? "pill-ok" : "pill";
    tr.innerHTML = `
      <td></td>
      <td><strong>${escapeHtml(s.name)}</strong><br/><span class="muted">${escapeHtml(s.url)}</span></td>
      <td><span class="pill">${escapeHtml(s.watcher_type)}</span></td>
      <td>${escapeHtml(String(s.interval_minutes || 60))}</td>
      <td class="muted">${escapeHtml((s.last_checked_at || "-").slice(0, 19).replace("T", " "))}</td>
      <td><span class="pill ${statusCls}">${escapeHtml(s.last_status || "pending")}</span>${s.last_error ? `<br/><span class="muted">${escapeHtml(s.last_error)}</span>` : ""}</td>
      <td class="row-flex"></td>
    `;
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = !!s.enabled;
    cb.addEventListener("change", () => toggleSite(s.id, cb.checked));
    tr.children[0].appendChild(cb);

    const actTd = tr.lastElementChild;
    const editBtn = document.createElement("button");
    editBtn.className = "btn btn-outline btn-sm";
    editBtn.textContent = state.lang === "en" ? "Edit" : "Düzenle";
    editBtn.addEventListener("click", () => openEditSiteModal(s));
    actTd.appendChild(editBtn);

    if (s.is_builtin) {
      const tag = document.createElement("span");
      tag.className = "muted";
      tag.textContent = state.lang === "en" ? "Core" : "Çekirdek";
      actTd.appendChild(tag);
    } else {
      const delBtn = document.createElement("button");
      delBtn.className = "btn btn-danger btn-sm";
      delBtn.textContent = state.lang === "en" ? "Delete" : "Sil";
      delBtn.addEventListener("click", () => deleteSite(s.id));
      actTd.appendChild(delBtn);
    }
    tbody.appendChild(tr);
  }

  const prof = activeProfile();
  if (prof) {
    const grid = document.getElementById("pillarsCheckGrid");
    grid.innerHTML = "";
    const langKey = state.lang === "en" ? "en" : "tr";
    for (const [pid, labels] of Object.entries(state.pillars)) {
      const checked = (prof.enabled_pillars || []).includes(pid);
      const lbl = document.createElement("label");
      lbl.className = "check-item";
      lbl.innerHTML = `<input type="checkbox" value="${escapeAttr(pid)}" class="pillar-cb" ${checked ? "checked" : ""}/> ${escapeHtml(labels[langKey] || labels.tr)}`;
      grid.appendChild(lbl);
    }
    document.getElementById("profNotifyMode").value = prof.notification_mode || "notify_first";
    document.getElementById("profScanInterval").value = String(prof.scan_interval_minutes || 60);
    document.getElementById("profQuietStart").value = prof.quiet_hours_start || "22:00";
    document.getElementById("profQuietEnd").value = prof.quiet_hours_end || "07:00";
  }
}

function openEditSiteModal(site) {
  document.getElementById("editSiteId").value = String(site.id);
  document.getElementById("editSiteName").value = site.name || "";
  document.getElementById("editSitePattern").value = site.link_pattern || "";
  document.getElementById("editSiteInterval").value = String(site.interval_minutes || 60);
  document.getElementById("editSiteModal").classList.add("open");
}

async function toggleSite(siteId, enabled) {
  try {
    await api(`/api/sites/${state.activeCompanyId}/${siteId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }),
    });
    await loadDashboard();
  } catch (err) {
    toast(`Hata: ${err.message}`);
  }
}

async function deleteSite(siteId) {
  try {
    await api(`/api/sites/${state.activeCompanyId}/${siteId}`, { method: "DELETE" });
    toast("Özel web sitesi kaldırıldı.");
    await Promise.all([loadSites(), loadDashboard()]);
  } catch (err) {
    toast(`Hata: ${err.message}`);
  }
}

async function loadNotifications() {
  const cid = state.activeCompanyId;
  const data = await api(`/api/notifications/${cid}`);
  const notifs = data.notifications || [];
  const unread = notifs.filter((n) => !n.read_at).length;
  document.getElementById("bellBadge").textContent = String(unread);

  const list = document.getElementById("notifList");
  list.innerHTML = "";
  if (!notifs.length) {
    list.innerHTML = `<p class="muted">Henüz bildirim yok.</p>`;
  } else {
    for (const n of notifs.slice(0, 25)) {
      const div = document.createElement("div");
      div.style.cssText = "border-bottom:1px solid #e2e8f0; padding:8px 0;";
      div.innerHTML = `<strong>${escapeHtml(n.title)}</strong> <span class="pill">${escapeHtml(n.channel)}</span> <span class="muted">${escapeHtml(n.status || "")}</span><br/><span class="muted">${escapeHtml(n.message)}</span>`;
      list.appendChild(div);
    }
  }

  const cfg = data.config || {};
  document.getElementById("chInApp").checked = !!cfg.in_app;
  document.getElementById("chDesktop").checked = !!cfg.desktop;
  document.getElementById("chEmail").checked = !!cfg.email_enabled;
  document.getElementById("chWebhook").checked = !!cfg.webhook_enabled;
  document.getElementById("chTelegram").checked = !!cfg.telegram_enabled;
  document.getElementById("smtpHost").value = cfg.smtp_host || "";
  document.getElementById("smtpPort").value = cfg.smtp_port || 587;
  document.getElementById("smtpUser").value = cfg.smtp_user || "";
  document.getElementById("emailTo").value = cfg.email_to || "";
  document.getElementById("tgChatId").value = cfg.telegram_chat_id || "";

  const secSt = data.secret_status || {};
  const badges = Object.entries(secSt).map(([k, v]) =>
    v.configured ? `${k}: ✓ (${v.masked})` : `${k}: —`
  );
  const secPrefix = state.lang === "en" ? "Secret Status" : "Gizli Anahtar Durumu";
  document.getElementById("notifSecretStatusBox").textContent = `${secPrefix}: ${badges.join(" · ")}`;
}

async function loadReports() {
  const cid = state.activeCompanyId;
  const data = await api(`/api/reports/${cid}`);
  state.reports = data.db_reports || [];
  document.getElementById("kpiReports").textContent = String((data.files || []).length);

  const tbody = document.getElementById("reportsTableBody");
  tbody.innerHTML = "";
  const editSel = document.getElementById("editOrigReportSelect");
  editSel.innerHTML = "";

  for (const r of state.reports) {
    const tr = document.createElement("tr");
    const dlUrl = `/api/reports/download?rel_path=${encodeURIComponent(r.docx_rel_path)}&company_id=${encodeURIComponent(cid)}`;
    const verifiedLbl = state.lang === "en" ? "Verified" : "Teyitli";
    const reviewLbl = state.lang === "en" ? "Review" : "İnceleyin";
    const dlLbl = state.lang === "en" ? "⬇ Download (.docx)" : "⬇ İndir (.docx)";
    tr.innerHTML = `
      <td class="muted">${escapeHtml((r.created_at || "").slice(0, 16).replace("T", " "))}</td>
      <td><strong>${escapeHtml(r.title)}</strong></td>
      <td>${escapeHtml(r.source_name)}</td>
      <td><span class="pill">${escapeHtml(r.provider)}/${escapeHtml(r.model)}</span></td>
      <td>${r.grounding_ok ? `<span class="pill pill-ok">${verifiedLbl}</span>` : `<span class="pill pill-warn">${reviewLbl}</span>`}</td>
      <td><a class="btn btn-outline btn-sm" href="${escapeAttr(safeHref(dlUrl))}">${dlLbl}</a></td>
    `;
    tbody.appendChild(tr);

    const opt = document.createElement("option");
    opt.value = r.docx_rel_path;
    opt.textContent = r.title;
    editSel.appendChild(opt);
  }
}

function updateLogoPreview(hasLogo, logoSource = "") {
  const img = document.getElementById("brandLogoPreviewImg");
  const statusEl = document.getElementById("brandLogoPreviewStatus");
  if (!img || !statusEl) return;
  const isEn = state.lang === "en";
  if (!hasLogo) {
    img.style.display = "none";
    img.removeAttribute("src");
    statusEl.textContent = isEn ? "No logo uploaded or extracted yet." : "Henüz logo yüklenmedi veya çıkarılmadı.";
    return;
  }
  img.src = `/api/branding/${encodeURIComponent(state.activeCompanyId)}/logo?v=${Date.now()}`;
  img.style.display = "block";
  if (logoSource === "manual") {
    statusEl.textContent = isEn ? "Active logo: Manually uploaded" : "Aktif logo: Manuel yüklendi";
  } else if (logoSource === "extracted") {
    statusEl.textContent = isEn
      ? "Active logo: Auto-extracted from company documents"
      : "Aktif logo: Şirket dokümanlarından otomatik çıkarıldı";
  } else {
    statusEl.textContent = isEn ? "Active company logo" : "Aktif şirket logosu";
  }
}

function fillBrandingForm() {
  const prof = activeProfile();
  if (!prof) return;
  document.getElementById("brandName").value = prof.display_name || "";
  document.getElementById("brandSector").value = prof.sector || "";
  document.getElementById("brandColor1").value = prof.brand_color || "#1B365D";
  document.getElementById("brandColor2").value = prof.secondary_color || "#2B6CB0";
  document.getElementById("brandLanguage").value = prof.language || "tr";
  document.getElementById("brandInstructions").value = prof.custom_instructions || "";
}

function shortProviderName(provider) {
  const map = {
    openai_oauth: "OpenAI OAuth",
    gemini_oauth: "Gemini OAuth",
    gemini: "Gemini",
    openai: "OpenAI",
    anthropic: "Claude",
    azure: "Azure",
    ollama: "Ollama",
    offline: "Offline",
  };
  return map[provider] || provider;
}

function renderAiSwitcherUI(data) {
  const cfg = data.config || {};
  const activeProv = cfg.provider || "offline";
  const providers = data.providers_status || [];
  const activeMeta = providers.find((p) => p.provider === activeProv);
  const activeModel = cfg.model || (activeMeta ? activeMeta.saved_model || activeMeta.default_model : "");
  const isEn = state.lang === "en";

  const topBtn = document.getElementById("btnOpenAiSwitcher");
  const dashBtn = document.getElementById("btnDashAiSwitcher");
  const modelTag = activeModel && activeProv !== "offline" ? ` (${activeModel})` : "";
  const warnTag = data.active_provider_has_key === false ? " ⚠️" : "";
  if (topBtn) {
    topBtn.textContent = `🤖 ${isEn ? "Active AI" : "Aktif AI"}: ${shortProviderName(activeProv)}${modelTag}${warnTag}`;
  }
  if (dashBtn) {
    dashBtn.textContent = `🤖 AI: ${shortProviderName(activeProv)}${modelTag}${warnTag}`;
  }

  const listEl = document.getElementById("aiSwitcherList");
  if (!listEl) return;
  listEl.innerHTML = "";
  for (const p of providers) {
    const row = document.createElement("div");
    row.className = `ai-provider-row${p.active ? " active" : ""}`;

    let statusPill = "";
    if (p.auth_method === "oauth") {
      statusPill = p.has_auth
        ? `<span class="pill pill-ok">${isEn ? "🔐 OAuth Connected" : "🔐 OAuth Bağlı"}</span>`
        : `<span class="pill pill-warn">${isEn ? "⚙️ OAuth Required" : "⚙️ OAuth Gerekli"}</span>`;
    } else if (p.auth_method === "local") {
      statusPill = `<span class="pill pill-ok">${isEn ? "🖥 Local" : "🖥 Yerel"}</span>`;
    } else if (p.auth_method === "offline") {
      statusPill = `<span class="pill">${isEn ? "📦 Offline" : "📦 Offline"}</span>`;
    } else {
      statusPill = p.has_auth
        ? `<span class="pill pill-ok">${isEn ? "✅ API Key Saved" : "✅ API Key Kayıtlı"}</span>`
        : `<span class="pill pill-warn">${isEn ? "⚙️ Key Required" : "⚙️ API Gerekli"}</span>`;
    }

    const activeBadge = p.active
      ? `<span class="pill pill-ok">${isEn ? "Active" : "Aktif"}</span>`
      : "";

    row.innerHTML = `
      <div class="row-flex" style="justify-content:space-between;">
        <div><strong>${escapeHtml(p.label)}</strong> ${activeBadge}</div>
        <div>${statusPill}</div>
      </div>
      <div class="row-flex">
        <input type="text" class="ai-model-inp" data-provider="${escapeAttr(p.provider)}" value="${escapeAttr(p.saved_model || p.default_model || "")}" placeholder="${escapeAttr(p.default_model || "")}" style="flex:1; min-width:190px;" />
        <button type="button" class="btn ${p.active ? "btn-primary" : "btn-accent"} btn-sm btn-ai-activate">${p.active ? (isEn ? "Update / Active" : "Güncelle / Aktif") : (isEn ? "Activate" : "Aktif Yap")}</button>
        <button type="button" class="btn btn-outline btn-sm btn-ai-test">${isEn ? "Test" : "Test Et"}</button>
        ${!p.has_auth ? `<button type="button" class="btn btn-outline btn-sm btn-ai-config">${isEn ? "Configure" : "Kimlik Ayarla"}</button>` : ""}
      </div>
    `;

    const modelInp = row.querySelector(".ai-model-inp");
    row.querySelector(".btn-ai-activate").addEventListener("click", async () => {
      await activateAiProvider(p.provider, modelInp.value.trim());
    });
    row.querySelector(".btn-ai-test").addEventListener("click", async () => {
      await activateAiProvider(p.provider, modelInp.value.trim(), true);
    });
    const cfgBtn = row.querySelector(".btn-ai-config");
    if (cfgBtn) {
      cfgBtn.addEventListener("click", () => {
        document.getElementById("aiSwitcherModal").classList.remove("open");
        document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
        document.querySelectorAll(".tab-panel").forEach((panel) => panel.classList.remove("active"));
        const secTab = document.querySelector('.tab-btn[data-tab="security"]');
        if (secTab) secTab.classList.add("active");
        const secPanel = document.getElementById("tab-security");
        if (secPanel) secPanel.classList.add("active");
        const provSel = document.getElementById("llmProvider");
        if (provSel) provSel.value = p.provider;
        syncLlmFormToProvider(p.provider);
        const keyInp = document.getElementById("llmApiKey");
        if (keyInp) keyInp.focus();
      });
    }
    listEl.appendChild(row);
  }
}

function syncLlmFormToProvider(provider) {
  const meta = (state.llmProvidersStatus || []).find((x) => x.provider === provider);
  const modelInp = document.getElementById("llmModel");
  const baseUrlInp = document.getElementById("llmBaseUrl");
  if (modelInp) modelInp.value = meta ? meta.saved_model || "" : "";
  if (baseUrlInp) baseUrlInp.value = meta ? meta.saved_base_url || "" : "";
}

async function activateAiProvider(provider, model = "", runTest = false) {
  try {
    const cid = state.activeCompanyId;
    await api(`/api/llm/${cid}/activate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ provider, model }),
    });
    await loadLlm();
    if (runTest) {
      const res = await api(`/api/llm/${cid}/test`, { method: "POST" });
      toast(res.message || (res.ok ? "Bağlantı başarılı" : "Bağlantı hatası"));
    } else {
      toast(
        state.lang === "en"
          ? `Active AI switched to ${shortProviderName(provider)}.`
          : `Aktif AI değiştirildi: ${shortProviderName(provider)}.`
      );
    }
  } catch (err) {
    toast(`Hata: ${err.message}`);
  }
}

async function loadLlm() {
  const cid = state.activeCompanyId;
  const data = await api(`/api/llm/${cid}`);
  const cfg = data.config || {};
  state.llmProvidersStatus = data.providers_status || [];
  document.getElementById("llmProvider").value = cfg.provider || "offline";
  document.getElementById("llmModel").value = cfg.model || "";
  document.getElementById("llmBaseUrl").value = cfg.base_url || "";
  document.getElementById("llmTemperature").value = cfg.temperature !== undefined ? String(cfg.temperature) : "0.2";
  renderAiSwitcherUI(data);
  const st = data.key_status || {};
  const activeTxt = Object.entries(st)
    .filter(([, v]) => v.configured)
    .map(([k, v]) => `${k.replace("llm_api_key_", "")}: ${v.masked}`)
    .join(" · ");
  document.getElementById("llmKeyStatusBox").textContent = activeTxt
    ? `${state.lang === "en" ? "Stored Keys" : "Kayıtlı Anahtarlar"}: ${activeTxt}`
    : state.lang === "en"
    ? "No external API keys stored (OAuth/Offline/Ollama ready)."
    : "Kayıtlı harici API anahtarı yok (OAuth/Offline/Ollama kullanılabilir).";

  const oauthConns = data.oauth_connections || {};
  const openAiInfo = oauthConns.openai_oauth || {};
  const geminiInfo = oauthConns.gemini_oauth || {};
  state.openaiClientConfigured = Boolean(openAiInfo.configured_client_id);
  state.geminiClientConfigured = Boolean(geminiInfo.configured_client_id);

  for (const fieldId of ["tabOpenAiClientId", "obOpenAiClientId"]) {
    const el = document.getElementById(fieldId);
    if (el && !el.value.trim() && openAiInfo.configured_client_id) {
      el.value = openAiInfo.configured_client_id;
    }
  }
  for (const fieldId of ["tabGeminiClientId", "obGeminiClientId"]) {
    const el = document.getElementById(fieldId);
    if (el && !el.value.trim() && geminiInfo.configured_client_id) {
      el.value = geminiInfo.configured_client_id;
    }
  }
  for (const fieldId of ["tabGeminiClientSecret", "obGeminiClientSecret"]) {
    const el = document.getElementById(fieldId);
    if (el && geminiInfo.has_client_secret) {
      el.placeholder = "•••• (Kayıtlı — gerekirse yenisini girin)";
    }
  }

  const oauthLines = Object.entries(oauthConns).map(([prov, info]) => {
    const label = prov === "openai_oauth" ? "OpenAI OAuth" : "Gemini OAuth";
    if (info && info.connected) {
      return `✅ ${label}: ${info.account_email || "Bağlı / Connected"}`;
    }
    if (prov === "gemini_oauth" && info && info.configured_client_id) {
      return `⚪ ${label}: İstemci hazır (giriş bekleniyor)`;
    }
    return `⚪ ${label}: Bağlı değil`;
  });
  const oauthHtml = oauthLines.join(" &nbsp;|&nbsp; ");
  const oauthBox = document.getElementById("oauthStatusBox");
  if (oauthBox) oauthBox.innerHTML = oauthHtml;
  const obOauthBox = document.getElementById("obOAuthStateBox");
  if (obOauthBox) obOauthBox.innerHTML = oauthHtml;
}

async function startOAuthPopup(provider, clientId = "", clientSecret = "") {
  if (!state.activeCompanyId) {
    await loadProfiles();
  }
  const cid = state.activeCompanyId || "varsayilan-sirket";
  const res = await api(`/api/oauth/${cid}/start`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ provider, client_id: clientId, client_secret: clientSecret }),
  });
  const popup = window.open(res.auth_url, "macro_oauth_popup", "width=540,height=700");
  if (!popup) {
    toast("Tarayıcı açılır pencereyi engelledi; lütfen izin verin.");
  }
  return res;
}

async function triggerGeminiOAuth(clientIdFieldId, clientSecretFieldId, statusBoxId) {
  const cidInput = document.getElementById(clientIdFieldId);
  const secInput = document.getElementById(clientSecretFieldId);
  const clientId = (cidInput?.value || "").trim();
  const clientSecret = (secInput?.value || "").trim();

  if (!clientId && !state.geminiClientConfigured) {
    if (cidInput) {
      cidInput.style.borderColor = "#dc2626";
      cidInput.focus();
      setTimeout(() => {
        cidInput.style.borderColor = "";
      }, 3000);
    }
    const statusEl = document.getElementById(statusBoxId);
    if (statusEl) {
      statusEl.innerHTML =
        "⚠️ <b>Gemini OAuth için Client ID gerekli:</b> " +
        "<a href='https://console.cloud.google.com/apis/credentials' target='_blank' rel='noopener'>Google Cloud Console</a> → " +
        "<b>Desktop app</b> OAuth JSON dosyasını <b>📄 Google OAuth JSON Yükle</b> ile seçin veya Client ID girin. " +
        "Cloud Console istemiyorsanız sağlayıcıyı <b>Google Gemini (API Key)</b> yapıp " +
        "<a href='https://aistudio.google.com/apikey' target='_blank' rel='noopener'>AI Studio</a> anahtarı girin.";
    }
    toast("Google Desktop Client ID girin, JSON yükleyin veya Google Gemini (API Key) kullanın.");
    return;
  }
  await startOAuthPopup("gemini_oauth", clientId, clientSecret);
}

async function handleGoogleJsonImport(fileInput, clientIdFieldId, clientSecretFieldId) {
  if (!fileInput.files || !fileInput.files.length) return;
  const fd = new FormData();
  fd.append("file", fileInput.files[0]);
  const res = await api(`/api/oauth/${state.activeCompanyId}/import-google-json`, { method: "POST", body: fd });
  document.getElementById(clientIdFieldId).value = res.client_id || "";
  document.getElementById(clientSecretFieldId).value = res.client_secret || "";
  fileInput.value = "";
  await loadLlm();
  if (res.warning) {
    toast(`Uyarı: ${res.warning}`);
  } else {
    toast(`Google OAuth JSON yüklendi (${res.client_type}). Şimdi giriş butonuna tıklayabilirsiniz.`);
  }
}

async function checkOnboardingModal() {
  try {
    const st = await api("/api/onboarding/status");
    const wsInp = document.getElementById("obWorkspacePath");
    const lockMsg = document.getElementById("obLockStatus");
    if (wsInp) {
      wsInp.value = st.workspace_root || "";
      wsInp.readOnly = !!st.workspace_locked;
    }
    const pickBtn = document.getElementById("btnObPickFolder");
    const lockBtn = document.getElementById("btnObLockWorkspace");
    if (pickBtn) pickBtn.disabled = !!st.workspace_locked;
    if (lockBtn) lockBtn.disabled = !!st.workspace_locked;
    if (lockMsg) {
      lockMsg.textContent = st.workspace_locked
        ? `🔒 Kilitli klasör onaylandı: ${st.workspace_root}`
        : "Henüz kilitlenmedi; seçip 'Klasörü Kilitle' butonuna tıklayın.";
    }
    if (!st.onboarding_completed) {
      document.getElementById("onboardingModal").classList.add("open");
    }
  } catch (_) {}
}

function connectEventStream() {
  if (state.eventSource) {
    state.eventSource.close();
    state.eventSource = null;
  }
  const es = new EventSource("/api/events");
  es.onmessage = (ev) => {
    try {
      const payload = JSON.parse(ev.data);
      if (payload.type === "new_alert" && payload.notification) {
        toast(`🔔 ${payload.notification.title}`);
        loadNotifications().catch(() => {});
      } else if (payload.type === "scan_finished") {
        loadDashboard().catch(() => {});
      }
    } catch (_) {}
  };
  state.eventSource = es;
}

function setupListeners() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
    });
  });

  document.getElementById("btnToggleLang").addEventListener("click", () => {
    state.lang = state.lang === "tr" ? "en" : "tr";
    applyLang();
    loadSecurityStatus().catch(() => {});
    loadDashboard().catch(() => {});
    loadSites().catch(() => {});
    loadTraining().catch(() => {});
    loadNotifications().catch(() => {});
    loadReports().catch(() => {});
    loadLlm().catch(() => {});
  });

  document.getElementById("btnBell").addEventListener("click", () => {
    document.getElementById("notifDrawer").classList.toggle("open");
  });

  document.getElementById("btnMarkAllRead").addEventListener("click", async () => {
    try {
      await api(`/api/notifications/${state.activeCompanyId}/read-all`, { method: "POST" });
      await loadNotifications();
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  document.getElementById("companySwitcher").addEventListener("change", async (e) => {
    try {
      await api(`/api/profiles/${e.target.value}/activate`, { method: "POST" });
      await refreshAll();
      toast("Aktif şirket profili değiştirildi.");
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  document.getElementById("btnOpenNewCompany").addEventListener("click", () => {
    document.getElementById("newCompanyModal").classList.add("open");
  });
  document.getElementById("btnCancelCompanyModal").addEventListener("click", () => {
    document.getElementById("newCompanyModal").classList.remove("open");
  });
  document.getElementById("btnCreateCompanyConfirm").addEventListener("click", async () => {
    const display_name = document.getElementById("modalCompanyName").value.trim();
    if (!display_name) return;
    try {
      await api("/api/profiles", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          display_name,
          sector: document.getElementById("modalCompanySector").value,
          brand_color: document.getElementById("modalCompanyColor").value,
        }),
      });
      document.getElementById("newCompanyModal").classList.remove("open");
      document.getElementById("modalCompanyName").value = "";
      await refreshAll();
      toast("Yeni izole şirket profili oluşturuldu.");
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  document.getElementById("btnCloneCompany").addEventListener("click", async () => {
    const prof = activeProfile();
    if (!prof) return;
    const newName = prompt("Kopyalanacak yeni şirket adı:", `${prof.display_name} Kopya`);
    if (!newName || !newName.trim()) return;
    try {
      const res = await api(`/api/profiles/${prof.company_id}/clone`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ display_name: newName.trim() }),
      });
      await api(`/api/profiles/${res.profile.company_id}/activate`, { method: "POST" });
      await refreshAll();
      toast(`Profil kopyalandı: ${res.profile.display_name}`);
    } catch (err) {
      toast(`Kopyalama hatası: ${err.message}`);
    }
  });

  document.getElementById("btnArchiveCompany").addEventListener("click", async () => {
    const prof = activeProfile();
    if (!prof) return;
    if (state.profiles.length <= 1) {
      toast("Son aktif profil arşivlenemez.");
      return;
    }
    try {
      await api(`/api/profiles/${prof.company_id}/archive`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ archived: true }),
      });
      await refreshAll();
      toast(`Profil arşivlendi: ${prof.display_name}`);
    } catch (err) {
      toast(`Arşivleme hatası: ${err.message}`);
    }
  });

  document.getElementById("btnCancelEditSite").addEventListener("click", () => {
    document.getElementById("editSiteModal").classList.remove("open");
  });
  document.getElementById("btnSaveEditSite").addEventListener("click", async () => {
    const siteId = document.getElementById("editSiteId").value;
    try {
      await api(`/api/sites/${state.activeCompanyId}/${siteId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: document.getElementById("editSiteName").value.trim(),
          link_pattern: document.getElementById("editSitePattern").value.trim(),
          interval_minutes: parseInt(document.getElementById("editSiteInterval").value, 10) || 60,
        }),
      });
      document.getElementById("editSiteModal").classList.remove("open");
      await Promise.all([loadSites(), loadDashboard()]);
      toast("Site ayarları güncellendi.");
    } catch (err) {
      toast(`Site güncelleme hatası: ${err.message}`);
    }
  });

  document.getElementById("btnScanNow").addEventListener("click", async () => {
    toast("Seçili siteler taranıyor...");
    try {
      const res = await api(`/api/scan/${state.activeCompanyId}/run`, { method: "POST" });
      const s = res.summary || {};
      toast(`Tarama bitti: ${s.sites_checked} site, ${s.financial_items} yeni finansal yayın, ${s.notifications_sent} bildirim.`);
      await Promise.all([loadDashboard(), loadSites(), loadNotifications(), loadReports()]);
    } catch (e) {
      toast(`Tarama hatası: ${e.message}`);
    }
  });

  document.getElementById("btnStartDaemon").addEventListener("click", async () => {
    const interval = parseInt(document.getElementById("daemonInterval").value, 10) || 60;
    try {
      await api("/api/scan/daemon", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "start", interval_minutes: interval }),
      });
      await loadDashboard();
      toast(`Otomatik tarama ${interval} dk aralıkla başlatıldı.`);
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  document.getElementById("btnStopDaemon").addEventListener("click", async () => {
    try {
      await api("/api/scan/daemon", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "stop" }),
      });
      await loadDashboard();
      toast("Otomatik tarama durduruldu.");
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  document.getElementById("btnUploadTrainingDoc").addEventListener("click", async () => {
    const inp = document.getElementById("trainingFileInput");
    if (!inp.files.length) return;
    try {
      const fd = new FormData();
      fd.append("file", inp.files[0]);
      await api(`/api/training/${state.activeCompanyId}/upload`, { method: "POST", body: fd });
      inp.value = "";
      await Promise.all([loadTraining(), loadProfiles()]);
      fillBrandingForm();
      toast("Şirket dokümanı yüklendi ve dil profili güncellendi.");
    } catch (err) {
      toast(`Yükleme hatası: ${err.message}`);
    }
  });

  document.getElementById("btnRetrain").addEventListener("click", async () => {
    try {
      await api(`/api/training/${state.activeCompanyId}/retrain`, { method: "POST" });
      await Promise.all([loadTraining(), loadProfiles()]);
      fillBrandingForm();
      toast("Kurumsal dil DNA'sı yeniden eğitildi.");
    } catch (err) {
      toast(`Eğitim hatası: ${err.message}`);
    }
  });

  document.getElementById("btnSaveGlossaryTerm").addEventListener("click", async () => {
    const src = document.getElementById("glossarySrcInput").value.trim();
    const tr = document.getElementById("glossaryTrInput").value.trim();
    if (!src || !tr) return;
    try {
      await api(`/api/training/${state.activeCompanyId}/glossary`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pillar: "custom_company_terms", source_term: src, target_tr: tr }),
      });
      document.getElementById("glossarySrcInput").value = "";
      document.getElementById("glossaryTrInput").value = "";
      await loadTraining();
      toast("Terim şirket sözlüğüne eklendi.");
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  document.getElementById("btnLearnFromEdit").addEventListener("click", async () => {
    const orig = document.getElementById("editOrigReportSelect").value;
    const inp = document.getElementById("editedDocxInput");
    if (!orig || !inp.files.length) return;
    try {
      const fd = new FormData();
      fd.append("original_rel_path", orig);
      fd.append("edited_file", inp.files[0]);
      const res = await api(`/api/training/${state.activeCompanyId}/learn-from-edit`, { method: "POST", body: fd });
      inp.value = "";
      await loadTraining();
      toast(`${res.changes_detected} düzeltme öğrenildi ve şirket diline işlendi.`);
    } catch (err) {
      toast(`Öğrenme hatası: ${err.message}`);
    }
  });

  document.getElementById("btnDetectSite").addEventListener("click", async () => {
    const url = document.getElementById("newSiteUrl").value.trim();
    if (!url) return;
    const box = document.getElementById("siteDetectPreview");
    box.textContent = "Site inceleniyor...";
    try {
      const res = await api(`/api/sites/${state.activeCompanyId}/detect`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url, link_pattern: document.getElementById("newSitePattern").value }),
      });
      document.getElementById("newSiteName").value = res.suggested_name || "";
      document.getElementById("newSiteType").value = res.watcher_type || "custom_html";
      document.getElementById("newSiteFeedUrl").value = res.feed_url || "";
      const itemsHtml = (res.sample_items || [])
        .map((x) => `<li><a href="${escapeAttr(safeHref(x.url))}" target="_blank" rel="noopener noreferrer">${escapeHtml(x.title)}</a></li>`)
        .join("");
      box.innerHTML = `<strong>${escapeHtml(res.detection_note)}</strong><ul>${itemsHtml}</ul>`;
    } catch (e) {
      box.textContent = `Hata: ${e.message}`;
    }
  });

  document.getElementById("btnAddSite").addEventListener("click", async () => {
    try {
      await api(`/api/sites/${state.activeCompanyId}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: document.getElementById("newSiteName").value || document.getElementById("newSiteUrl").value,
          url: document.getElementById("newSiteUrl").value,
          watcher_type: document.getElementById("newSiteType").value,
          feed_url: document.getElementById("newSiteFeedUrl").value,
          link_pattern: document.getElementById("newSitePattern").value,
          interval_minutes: parseInt(document.getElementById("newSiteInterval").value, 10) || 60,
        }),
      });
      toast("Yeni web sitesi şirket izleme listesine eklendi.");
      await Promise.all([loadSites(), loadDashboard()]);
    } catch (e) {
      toast(`Site eklenemedi: ${e.message}`);
    }
  });

  document.getElementById("btnSaveScanRules").addEventListener("click", async () => {
    try {
      const pillars = Array.from(document.querySelectorAll(".pillar-cb:checked")).map((cb) => cb.value);
      await api(`/api/profiles/${state.activeCompanyId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          enabled_pillars: pillars,
          notification_mode: document.getElementById("profNotifyMode").value,
          scan_interval_minutes: parseInt(document.getElementById("profScanInterval").value, 10) || 60,
          quiet_hours_start: document.getElementById("profQuietStart").value,
          quiet_hours_end: document.getElementById("profQuietEnd").value,
        }),
      });
      await refreshAll();
      toast("Tarama ve finansal kapsam kuralları kaydedildi.");
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  document.getElementById("btnSaveNotifCfg").addEventListener("click", async () => {
    try {
      await api(`/api/notifications/${state.activeCompanyId}/config`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          in_app: document.getElementById("chInApp").checked,
          desktop: document.getElementById("chDesktop").checked,
          email_enabled: document.getElementById("chEmail").checked,
          smtp_host: document.getElementById("smtpHost").value,
          smtp_port: parseInt(document.getElementById("smtpPort").value, 10) || 587,
          smtp_user: document.getElementById("smtpUser").value,
          smtp_password: document.getElementById("smtpPass").value || null,
          email_to: document.getElementById("emailTo").value,
          webhook_enabled: document.getElementById("chWebhook").checked,
          webhook_url: document.getElementById("webhookUrl").value || null,
          telegram_enabled: document.getElementById("chTelegram").checked,
          telegram_chat_id: document.getElementById("tgChatId").value,
          telegram_bot_token: document.getElementById("tgToken").value || null,
        }),
      });
      document.getElementById("smtpPass").value = "";
      document.getElementById("webhookUrl").value = "";
      document.getElementById("tgToken").value = "";
      toast("Bildirim ayarları kaydedildi.");
      await loadNotifications();
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  document.getElementById("btnClearWebhookSecret").addEventListener("click", async () => {
    try {
      await api(`/api/secrets/${state.activeCompanyId}/notify_webhook_url`, { method: "DELETE" });
      toast("Webhook URL gizli anahtarı temizlendi.");
      await loadNotifications();
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  document.getElementById("btnClearTgSecret").addEventListener("click", async () => {
    try {
      await api(`/api/secrets/${state.activeCompanyId}/notify_telegram_token`, { method: "DELETE" });
      toast("Telegram Bot Token temizlendi.");
      await loadNotifications();
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  document.getElementById("btnClearSmtpSecret").addEventListener("click", async () => {
    try {
      await api(`/api/secrets/${state.activeCompanyId}/notify_smtp_password`, { method: "DELETE" });
      toast("SMTP şifresi temizlendi.");
      await loadNotifications();
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  document.getElementById("btnTestNotif").addEventListener("click", async () => {
    try {
      await api(`/api/notifications/${state.activeCompanyId}/test`, { method: "POST" });
      toast("Test bildirimi tetiklendi.");
      await loadNotifications();
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  document.getElementById("btnExportPack").addEventListener("click", () => {
    window.location.href = `/api/profiles/${encodeURIComponent(state.activeCompanyId)}/export`;
  });

  document.getElementById("btnImportPack").addEventListener("click", async () => {
    const inp = document.getElementById("importPackInput");
    if (!inp.files.length) return;
    try {
      const fd = new FormData();
      fd.append("file", inp.files[0]);
      await api("/api/profiles/import", { method: "POST", body: fd });
      inp.value = "";
      await refreshAll();
      toast("Şirket paketi güvenle içe aktarıldı.");
    } catch (err) {
      toast(`İçe aktarma hatası: ${err.message}`);
    }
  });

  document.getElementById("btnSaveBranding").addEventListener("click", async () => {
    try {
      await api(`/api/profiles/${state.activeCompanyId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          display_name: document.getElementById("brandName").value,
          sector: document.getElementById("brandSector").value,
          brand_color: document.getElementById("brandColor1").value,
          secondary_color: document.getElementById("brandColor2").value,
          language: document.getElementById("brandLanguage").value,
          custom_instructions: document.getElementById("brandInstructions").value,
        }),
      });
      await refreshAll();
      toast("Şirket marka ayarları kaydedildi.");
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  document.getElementById("btnUploadTemplate").addEventListener("click", async () => {
    const inp = document.getElementById("tplUploadInput");
    if (!inp.files.length) return;
    try {
      const fd = new FormData();
      fd.append("file", inp.files[0]);
      await api(`/api/branding/${state.activeCompanyId}/template`, { method: "POST", body: fd });
      inp.value = "";
      toast("Özel Word şablonu yüklendi.");
    } catch (err) {
      toast(`Şablon hatası: ${err.message}`);
    }
  });

  document.getElementById("btnUploadLogo").addEventListener("click", async () => {
    const inp = document.getElementById("logoUploadInput");
    if (!inp.files.length) return;
    try {
      const fd = new FormData();
      fd.append("file", inp.files[0]);
      await api(`/api/branding/${state.activeCompanyId}/logo`, { method: "POST", body: fd });
      inp.value = "";
      updateLogoPreview(true, "manual");
      toast("Şirket logosu yüklendi.");
    } catch (err) {
      toast(`Logo hatası: ${err.message}`);
    }
  });

  const openAiModal = () => {
    loadLlm().catch(() => {});
    document.getElementById("aiSwitcherModal").classList.add("open");
  };
  document.getElementById("btnOpenAiSwitcher").addEventListener("click", openAiModal);
  document.getElementById("btnDashAiSwitcher").addEventListener("click", openAiModal);
  document.getElementById("btnCloseAiSwitcher").addEventListener("click", () => {
    document.getElementById("aiSwitcherModal").classList.remove("open");
  });
  document.getElementById("llmProvider").addEventListener("change", (e) => {
    syncLlmFormToProvider(e.target.value);
  });

  document.getElementById("btnSaveLlm").addEventListener("click", async () => {
    try {
      const parsedTemp = parseFloat(document.getElementById("llmTemperature").value);
      await api(`/api/llm/${state.activeCompanyId}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          provider: document.getElementById("llmProvider").value,
          model: document.getElementById("llmModel").value,
          base_url: document.getElementById("llmBaseUrl").value,
          temperature: Number.isFinite(parsedTemp) ? parsedTemp : 0.2,
          api_key: document.getElementById("llmApiKey").value || null,
        }),
      });
      document.getElementById("llmApiKey").value = "";
      await loadLlm();
      toast("Yapay zeka abonelik ayarları şifrelenerek kaydedildi.");
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  document.getElementById("btnClearLlmKey").addEventListener("click", async () => {
    const provider = document.getElementById("llmProvider").value;
    if (provider === "offline" || provider === "ollama") {
      toast("Offline/Ollama için silinecek API anahtarı yok.");
      return;
    }
    try {
      await api(`/api/secrets/${state.activeCompanyId}/llm_api_key_${provider}`, { method: "DELETE" });
      await loadLlm();
      toast(`${provider} API anahtarı temizlendi.`);
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  document.getElementById("btnTestLlm").addEventListener("click", async () => {
    try {
      const res = await api(`/api/llm/${state.activeCompanyId}/test`, { method: "POST" });
      toast(res.message || (res.ok ? "Bağlantı başarılı" : "Bağlantı hatası"));
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  document.getElementById("btnSavePin").addEventListener("click", async () => {
    const pin = document.getElementById("guiPinInput").value;
    try {
      await api("/api/security/pin", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pin }),
      });
      if (pin.trim()) {
        await unlockWithPin(pin.trim());
        connectEventStream();
      } else {
        state.pin = "";
        localStorage.removeItem("macro_agent_pin");
      }
      document.getElementById("guiPinInput").value = "";
      await loadSecurityStatus();
      toast("GUI PIN güvenlik ayarı güncellendi.");
    } catch (err) {
      toast(`PIN güncelleme hatası: ${err.message}`);
    }
  });

  // OAuth buttons in Tab 6 + Onboarding Wizard
  document.getElementById("btnTabOpenAiOAuth").addEventListener("click", async () => {
    try {
      await startOAuthPopup(
        "openai_oauth",
        document.getElementById("tabOpenAiClientId")?.value.trim() || ""
      );
    } catch (err) {
      toast(`OpenAI OAuth hatası: ${err.message}`);
    }
  });
  document.getElementById("btnTabGeminiOAuth").addEventListener("click", async () => {
    try {
      await triggerGeminiOAuth("tabGeminiClientId", "tabGeminiClientSecret", "oauthStatusBox");
    } catch (err) {
      toast(`Gemini OAuth hatası: ${err.message}`);
    }
  });
  document.getElementById("tabGoogleJsonInput").addEventListener("change", (e) => {
    handleGoogleJsonImport(e.target, "tabGeminiClientId", "tabGeminiClientSecret").catch((err) => toast(err.message));
  });
  document.getElementById("obGoogleJsonInput").addEventListener("change", (e) => {
    handleGoogleJsonImport(e.target, "obGeminiClientId", "obGeminiClientSecret").catch((err) => toast(err.message));
  });
  document.getElementById("btnTabDisconnectOAuth").addEventListener("click", async () => {
    try {
      await api(`/api/oauth/${state.activeCompanyId}/disconnect`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider: "openai_oauth" }),
      });
      await api(`/api/oauth/${state.activeCompanyId}/disconnect`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider: "gemini_oauth" }),
      });
      await loadLlm();
      toast("OAuth bağlantıları kaldırıldı.");
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  document.getElementById("btnObPickFolder").addEventListener("click", async () => {
    try {
      const res = await api("/api/onboarding/pick-folder", { method: "POST" });
      if (res.ok && res.path) {
        document.getElementById("obWorkspacePath").value = res.path;
      } else if (res.detail) {
        toast(res.detail);
      }
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  document.getElementById("btnObLockWorkspace").addEventListener("click", async () => {
    const reqPath = document.getElementById("obWorkspacePath").value.trim();
    try {
      const res = await api("/api/onboarding/lock-workspace", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ workspace_root: reqPath }),
      });
      await refreshAll();
      await checkOnboardingModal();
      toast(`Güvenli klasör kilitlendi: ${res.workspace_root}`);
    } catch (err) {
      toast(`Klasör kilitleme hatası: ${err.message}`);
    }
  });

  document.getElementById("btnObOpenAiOAuth").addEventListener("click", async () => {
    try {
      await startOAuthPopup(
        "openai_oauth",
        document.getElementById("obOpenAiClientId")?.value.trim() || ""
      );
    } catch (err) {
      toast(`OpenAI OAuth hatası: ${err.message}`);
    }
  });

  document.getElementById("btnObGeminiOAuth").addEventListener("click", async () => {
    try {
      await triggerGeminiOAuth("obGeminiClientId", "obGeminiClientSecret", "obOAuthStateBox");
    } catch (err) {
      toast(`Gemini OAuth hatası: ${err.message}`);
    }
  });

  document.getElementById("btnObSaveAltAi").addEventListener("click", async () => {
    try {
      const prov = document.getElementById("obAltProvider").value;
      const key = document.getElementById("obAltApiKey").value.trim();
      await api(`/api/llm/${state.activeCompanyId}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider: prov, api_key: key || null }),
      });
      await loadLlm();
      toast(`AI sağlayıcısı kaydedildi (${prov}).`);
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  document.getElementById("btnObFinish").addEventListener("click", async () => {
    try {
      const st = await api("/api/onboarding/status");
      if (!st.onboarding_completed) {
        const reqPath = document.getElementById("obWorkspacePath").value.trim();
        await api("/api/onboarding/lock-workspace", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ workspace_root: reqPath }),
        });
      }
      document.getElementById("onboardingModal").classList.remove("open");
      await refreshAll();
      toast("Kurulum tamamlandı!");
    } catch (err) {
      toast(`Hata: ${err.message}`);
    }
  });

  window.addEventListener("message", (ev) => {
    const isLoopback = /^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/i.test(ev.origin);
    if ((ev.origin !== window.location.origin && !isLoopback) || !ev.data) return;
    if (ev.data.type === "macro_oauth_done") {
      loadLlm().catch(() => {});
      toast("OAuth güvenli girişi tamamlandı!");
    } else if (ev.data.type === "macro_oauth_error") {
      toast(`OAuth hatası: ${ev.data.error || "bilinmeyen"}`);
    }
  });
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}
function escapeAttr(str) {
  return escapeHtml(str).replace(/'/g, "&#39;");
}
function safeHref(url) {
  const s = String(url || "").trim();
  if (/^https?:\/\//i.test(s) || s.startsWith("/api/")) {
    return s;
  }
  return "#";
}

document.addEventListener("DOMContentLoaded", async () => {
  setupListeners();
  applyLang();
  try {
    await ensurePinSession();
    connectEventStream();
    await refreshAll();
    await checkOnboardingModal();
  } catch (err) {
    toast(`Başlatma hatası: ${err.message}`);
  }
});
