// Interface languages: English and Urdu (right to left).
// Works on the finished page: every text, placeholder and tooltip that exactly matches an English phrase below is
// swapped, and new content is translated as it appears. Code, logs, names and addresses stay as they are.
(function () {
  const L = {
    ur: {
      // navigation and pages
      "Overview": "جائزہ", "Apps": "ایپس", "One-click apps": "ایک کلک ایپس", "Servers": "سرورز", "Security": "سیکیورٹی",
      "Activity": "سرگرمی", "Settings": "سیٹنگز", "New app": "نئی ایپ", "Your account": "آپ کا اکاؤنٹ", "Back to apps": "ایپس پر واپس",
      "Deploys": "ڈیپلائے", "Logs": "لاگز", "Usage": "استعمال", "Environment": "ماحول کے متغیرات", "Domains": "ڈومینز", "Backups": "بیک اپ",
      "Recent deploys": "حالیہ ڈیپلائے", "Environment variables": "ماحول کے متغیرات",
      // states
      "Live": "چل رہی ہے", "Failed": "ناکام", "Building": "بن رہی ہے", "Starting": "شروع ہو رہی ہے", "Queued": "قطار میں", "Stopped": "رکی ہوئی",
      "Replaced": "بدل دی گئی", "Cancelled": "منسوخ", "Updating": "اپ ڈیٹ ہو رہی ہے", "Online": "آن لائن", "Not checked": "چیک نہیں ہوا",
      "Not deployed": "ڈیپلائے نہیں ہوئی", "Needs Docker": "Docker چاہیے", "Waiting for key": "کی کا انتظار", "AI on": "AI چالو", "AI off": "AI بند",
      // actions
      "Deploy": "ڈیپلائے کریں", "Redeploy": "دوبارہ ڈیپلائے", "Roll back": "پچھلے ورژن پر جائیں", "Restart": "دوبارہ شروع کریں", "Stop": "روکیں",
      "Start": "شروع کریں", "Save": "محفوظ کریں", "Save changes": "تبدیلیاں محفوظ کریں", "Cancel": "منسوخ کریں", "Confirm": "تصدیق کریں",
      "Continue": "جاری رکھیں", "Add": "شامل کریں", "Remove": "ہٹائیں", "Delete": "حذف کریں", "Install": "انسٹال کریں", "Open": "کھولیں",
      "Done": "ہو گیا", "Verify": "تصدیق", "Revoke": "منسوخ کریں", "Revoked": "منسوخ شدہ", "Turn off": "بند کریں", "Check now": "ابھی چیک کریں",
      "Add server": "سرور شامل کریں", "Install Docker": "Docker انسٹال کریں", "Create and deploy": "بنائیں اور ڈیپلائے کریں",
      "Check the repository": "ریپوزیٹری چیک کریں", "Make a plan": "منصوبہ بنائیں", "Save Dockerfile": "Dockerfile محفوظ کریں",
      "Save schedule": "شیڈول محفوظ کریں", "Save alerts": "الرٹس محفوظ کریں", "Save and test": "محفوظ کریں اور ٹیسٹ کریں", "Create key": "کی بنائیں",
      "Show the secret": "خفیہ کوڈ دکھائیں", "Change password": "پاس ورڈ بدلیں", "Sign in": "سائن اِن", "Sign out": "سائن آؤٹ",
      "Create owner account": "مالک کا اکاؤنٹ بنائیں", "Back up now": "ابھی بیک اپ لیں", "Restore": "بحال کریں", "Connect": "جوڑیں",
      "Apply": "لاگو کریں", "Ask the AI Doctor": "AI ڈاکٹر سے پوچھیں", "Copy": "کاپی کریں", "Download": "ڈاؤن لوڈ",
      // create app
      "Describe it": "بیان کریں", "Git repository": "Git ریپوزیٹری", "Docker image": "Docker امیج", "One-click app": "ایک کلک ایپ",
      "Tell me what to deploy": "بتائیں کیا ڈیپلائے کرنا ہے", "Repository address": "ریپوزیٹری کا پتا", "Branch": "برانچ", "App name": "ایپ کا نام",
      "Folder inside the repo": "ریپو کے اندر فولڈر", "Domain": "ڈومین", "Access token": "رسائی ٹوکن", "Server": "سرور", "Image": "امیج",
      "Port the app listens on": "ایپ کس پورٹ پر سنتی ہے", "(optional)": "(اختیاری)", "(private repos only)": "(صرف نجی ریپوز)",
      "Lowercase letters, numbers and dashes.": "چھوٹے انگریزی حروف، نمبر اور ڈیش۔",
      "Point its DNS A record at your server. HTTPS is automatic.": "اس کا DNS A ریکارڈ اپنے سرور کی طرف کریں۔ HTTPS خود بخود ملے گا۔",
      "Read-only access is enough. Stored encrypted.": "صرف پڑھنے کی اجازت کافی ہے۔ خفیہ طور پر محفوظ ہوتا ہے۔",
      "Web service": "ویب سروس", "Your domain points at this service. The others stay private to the project.": "آپ کا ڈومین اسی سروس پر جاتا ہے۔ باقی سروسز پروجیکٹ کے اندر نجی رہتی ہیں۔",
      "Pick how you want to start. You can change everything later.": "شروع کرنے کا طریقہ چنیں۔ بعد میں سب کچھ بدل سکتے ہیں۔",
      // app settings
      "General": "عمومی", "Port": "پورٹ", "Health check path": "صحت جانچنے کا راستہ", "Memory limit (MB)": "میموری کی حد (MB)", "CPU limit": "CPU کی حد",
      "Folder": "فولڈر", "Build type": "بلڈ کی قسم", "Automatic": "خودکار", "Detect the stack": "اسٹیک پہچانیں", "Docker Compose": "Docker Compose",
      "Compose file": "Compose فائل", "Deploy automatically on every push": "ہر push پر خود بخود ڈیپلائے کریں",
      "Preview site for every pull request": "ہر pull request کے لیے پیش نظارہ سائٹ", "Give previews this app's variables": "پیش نظارہ سائٹس کو اس ایپ کے متغیرات دیں",
      "Push to deploy": "Push پر ڈیپلائے", "Payload URL": "Payload URL", "Private repository": "نجی ریپوزیٹری", "Connect a database": "ڈیٹا بیس جوڑیں",
      "Custom Dockerfile": "اپنی Dockerfile", "Storage": "اسٹوریج", "Delete app": "ایپ حذف کریں", "Move to another server": "دوسرے سرور پر منتقل کریں", "Move": "منتقل کریں", "Pick a server": "سرور چنیں",
      "The port the app listens on inside its container.": "کنٹینر کے اندر ایپ جس پورٹ پر سنتی ہے۔", "0 = no limit.": "0 = کوئی حد نہیں۔",
      "Blank: any answer counts as healthy.": "خالی: کوئی بھی جواب صحت مند سمجھا جائے گا۔",
      // servers
      "System": "سسٹم", "CPU cores": "CPU کورز", "Memory": "میموری", "Disk": "ڈسک", "Load": "لوڈ", "Containers": "کنٹینرز", "Docker": "Docker",
      "Not checked yet.": "ابھی چیک نہیں ہوا۔", "IP address or host": "IP ایڈریس یا ہوسٹ", "SSH user": "SSH یوزر", "SSH port": "SSH پورٹ", "Name": "نام",
      "Can't reach the server": "سرور تک رسائی نہیں ہو رہی",
      // usage, backups
      "CPU average": "اوسط CPU", "Memory now": "ابھی میموری", "Memory peak": "زیادہ سے زیادہ میموری", "Advice": "مشورہ", "A reading every minute": "ہر منٹ ایک ریڈنگ",
      "Back up automatically": "خود بخود بیک اپ", "Keep the last": "آخری رکھیں", "Schedule": "شیڈول", "No backups yet.": "ابھی کوئی بیک اپ نہیں۔",
      "Nothing to back up": "بیک اپ کے لیے کچھ نہیں", "Off-server backups": "سرور سے باہر بیک اپ", "Copy backups off this server": "بیک اپ اس سرور سے باہر کاپی کریں",
      "Storage address": "اسٹوریج کا پتا", "Bucket": "Bucket", "Region": "علاقہ", "Folder in the bucket": "Bucket میں فولڈر", "Access key": "رسائی کی کی", "Secret key": "خفیہ کی",
      // settings, team, alerts, agents
      "Alerts": "الرٹس", "Mail server": "میل سرور", "Send to": "کس کو بھیجیں", "Sign-in user": "سائن اِن یوزر", "From address": "بھیجنے والا پتا", "Team": "ٹیم", "AI agents": "AI ایجنٹس", "Base domain for new apps": "نئی ایپس کا بنیادی ڈومین", "Dashboard domain": "ڈیش بورڈ کا ڈومین",
      "Provider": "فراہم کنندہ", "Model": "ماڈل", "Bot token": "بوٹ ٹوکن", "Chat id": "چیٹ آئی ڈی", "Your number": "آپ کا نمبر", "Instance": "انسٹینس", "API key": "API کی",
      "Evolution API address": "Evolution API کا پتا", "Role": "کردار", "Viewer": "دیکھنے والا", "Developer": "ڈیولپر", "Admin": "ایڈمن", "Owner": "مالک",
      "Access": "رسائی", "Last used": "آخری استعمال", "Never": "کبھی نہیں", "Expires": "میعاد", "No keys yet.": "ابھی کوئی کی نہیں۔",
      "Copy it now. It's shown only once.": "ابھی کاپی کر لیں۔ یہ صرف ایک بار دکھائی جائے گی۔", "Add to your AI tool": "اپنے AI ٹول میں شامل کریں",
      "Who": "کون", "What": "کیا", "When": "کب", "Target": "ہدف", "From": "کہاں سے",
      // account and sign in
      "Email": "ای میل", "Password": "پاس ورڈ", "Your name": "آپ کا نام", "Current password": "موجودہ پاس ورڈ", "New password": "نیا پاس ورڈ",
      "Two-step sign-in": "دو مرحلہ سائن اِن", "Two-step": "دو مرحلہ", "Code": "کوڈ", "Welcome back": "خوش آمدید", "Setup code": "سیٹ اپ کوڈ",
      "Sign in to manage your apps and servers.": "اپنی ایپس اور سرورز سنبھالنے کے لیے سائن اِن کریں۔", "Set up Ship": "Ship سیٹ اپ کریں",
      "Last sign-in": "آخری سائن اِن", "Language": "زبان",
      // empty states and messages
      "No apps yet": "ابھی کوئی ایپ نہیں", "No deploys yet": "ابھی کوئی ڈیپلائے نہیں", "Nothing deployed yet": "ابھی کچھ ڈیپلائے نہیں ہوا",
      "Press Deploy to build and start it.": "بنانے اور چلانے کے لیے Deploy دبائیں۔", "This deploy failed.": "یہ ڈیپلائے ناکام ہوا۔",
      "Suggested changes": "تجویز کردہ تبدیلیاں", "Nothing changes until you press Apply.": "Apply دبانے تک کچھ نہیں بدلے گا۔",
      "Saved": "محفوظ ہو گیا", "Copied": "کاپی ہو گیا", "Deleted": "حذف ہو گیا", "Deploy started": "ڈیپلائے شروع ہو گیا", "Domain added": "ڈومین شامل ہو گیا",
      "Saved. Deploy to apply.": "محفوظ ہو گیا۔ لاگو کرنے کے لیے ڈیپلائے کریں۔", "Saved. Deploy to use it.": "محفوظ ہو گیا۔ استعمال کے لیے ڈیپلائے کریں۔",
      "Backup made": "بیک اپ بن گیا", "Schedule saved": "شیڈول محفوظ ہو گیا", "Alerts saved": "الرٹس محفوظ ہو گئے", "Token saved": "ٹوکن محفوظ ہو گیا",
      "Paste the repository address first.": "پہلے ریپوزیٹری کا پتا پیسٹ کریں۔", "Describe what you want to deploy.": "بتائیں آپ کیا ڈیپلائے کرنا چاہتے ہیں۔",
      "Switch light or dark": "روشن یا تاریک", "Menu": "مینو", "Add a DeepSeek key": "DeepSeek کی شامل کریں",
      "Preview with sample data": "نمونہ ڈیٹا کے ساتھ پیش نظارہ", "Deploy latest": "تازہ ترین ڈیپلائے کریں", "Ask": "پوچھیں",
      "Deploys this week": "اس ہفتے کے ڈیپلائے", "Failing": "ناکام ہو رہی ہیں", "Security score": "سیکیورٹی اسکور", "See what to fix": "دیکھیں کیا ٹھیک کرنا ہے",
      "Open one to ask the AI": "AI سے پوچھنے کے لیے کھولیں", "All good": "سب ٹھیک ہے", "Strong": "مضبوط", "All apps": "تمام ایپس", "Manage": "سنبھالیں",
      "This server": "یہی سرور", "The server Ship runs on": "وہ سرور جس پر Ship چلتا ہے", "Private": "نجی", "never": "کبھی نہیں",
    },
  };
  const NAMES = { en: "English", ur: "اردو" };
  const store = { get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }, set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* preview */ } } };
  let lang = store.get("rd-lang") || "en";
  if (!NAMES[lang]) lang = "en";
  const SKIP = new Set(["SCRIPT", "STYLE", "TEXTAREA", "CODE", "PRE"]);

  function tr(s) {
    const d = L[lang];
    if (!d || !s) return null;
    const t = s.trim();
    if (d[t] === undefined) return null;
    return s.replace(t, d[t]);
  }
  function walk(root) {
    if (lang === "en" || !root) return;
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
    for (let n = root; n; n = w.nextNode()) {
      if (n.nodeType === 3) {
        const p = n.parentElement;
        if (p && (SKIP.has(p.tagName) || p.closest(".term, .mono, .copybox, [data-no-i18n]"))) continue;
        const v = tr(n.nodeValue);
        if (v !== null) n.nodeValue = v;
      } else if (n.nodeType === 1) {
        for (const a of ["placeholder", "title", "aria-label"]) {
          const v = n.getAttribute && n.getAttribute(a) && tr(n.getAttribute(a));
          if (v) n.setAttribute(a, v);
        }
      }
    }
  }
  function apply() {
    document.documentElement.lang = lang;
    document.documentElement.dir = lang === "ur" ? "rtl" : "ltr";
    walk(document.body);
  }
  let busy = false;
  new MutationObserver((muts) => {
    if (busy || lang === "en") return;
    busy = true;
    try {
      muts.forEach((m) => {
        if (m.type === "characterData") walk(m.target.parentElement);
        m.addedNodes.forEach((n) => walk(n.nodeType === 1 ? n : n.parentElement));
      });
    } finally { busy = false; }
  }).observe(document.documentElement, { childList: true, subtree: true });

  window.RDI18N = {
    get lang() { return lang; }, names: NAMES, t: (s) => tr(s) ?? s,
    set(l) { if (!NAMES[l]) return; const was = lang; lang = l; store.set("rd-lang", l); if (was !== "en" && l !== was) location.reload(); else apply(); },
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", apply); else apply();
})();
