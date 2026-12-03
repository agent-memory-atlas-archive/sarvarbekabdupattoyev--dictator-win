/* Dictator for Windows — site behaviour: language, theme, the scroll-driven tour, download link, copy buttons. */
(() => {
  "use strict";
  const REPO = "sarvarbekabdupattoyev/dictator-win";
  const LANGS = ["en", "ru", "uz"];
  const SLIDES = ["agent", "dictation", "models", "isolated", "windows", "control"];
  const root = document.documentElement;
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode */ } },
  };
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ---------------- language ---------------- */
  const DICT = window.DICTATOR_I18N || {};
  const en = { "m.dic.typed": "Remind me to call the bank at five", "ui.copy": "Copy", "ui.copied": "Copied", "ui.mb": "MB" };
  const textEls = $$("[data-i]");
  for (const el of textEls) {
    const k = el.dataset.i;
    if (!(k in en)) en[k] = el.tagName === "TITLE" ? el.textContent : el.innerHTML;
  }
  const attrEls = $$("[data-i-attr]").map(el => {
    const [attr, key] = el.dataset.iAttr.split(":");
    if (!(key in en)) en[key] = el.getAttribute(attr) || "";
    return { el, attr, key };
  });
  let lang = "en";
  const t = k => (DICT[lang] && DICT[lang][k] != null ? DICT[lang][k] : en[k] != null ? en[k] : k);

  function detectLang() {
    const q = new URLSearchParams(location.search).get("lang");
    if (LANGS.includes(q)) return q;
    const saved = store.get("dictator-lang");
    if (LANGS.includes(saved)) return saved;
    for (const l of navigator.languages || [navigator.language || "en"]) {
      const s = String(l).toLowerCase();
      if (s.startsWith("uz")) return "uz";
      if (/^(ru|be|kk|ky|tg)\b/.test(s)) return "ru";
      if (s.startsWith("en")) return "en";
    }
    return "en";
  }

  function applyLang(next, save) {
    lang = LANGS.includes(next) ? next : "en";
    root.lang = lang;
    for (const el of textEls) {
      const v = t(el.dataset.i);
      if (el.tagName === "TITLE") document.title = v; else if (el.innerHTML !== v) el.innerHTML = v;
    }
    for (const { el, attr, key } of attrEls) el.setAttribute(attr, t(key));
    $("#lang-code").textContent = lang.toUpperCase();
    $$(".lang-menu [data-lang]").forEach(b => b.setAttribute("aria-checked", String(b.dataset.lang === lang)));
    $$(".copy").forEach(b => b.setAttribute("aria-label", t("ui.copy")));
    renderVersion();
    restartTyping();
    if (save) {
      store.set("dictator-lang", lang);
      const u = new URL(location.href);
      if (lang === "en") u.searchParams.delete("lang"); else u.searchParams.set("lang", lang);
      history.replaceState(null, "", u);
    }
  }

  const langBox = $("#lang");
  const langBtn = $("#lang-btn");
  const closeLang = () => { langBox.classList.remove("is-open"); langBtn.setAttribute("aria-expanded", "false"); };
  langBtn.addEventListener("click", e => {
    e.stopPropagation();
    const open = !langBox.classList.contains("is-open");
    langBox.classList.toggle("is-open", open);
    langBtn.setAttribute("aria-expanded", String(open));
    if (open) $(".lang-menu [aria-checked='true']").focus();
  });
  $$(".lang-menu [data-lang]").forEach(b => b.addEventListener("click", () => { applyLang(b.dataset.lang, true); closeLang(); langBtn.focus(); }));
  document.addEventListener("click", e => { if (!langBox.contains(e.target)) closeLang(); });
  document.addEventListener("keydown", e => { if (e.key === "Escape") closeLang(); });

  /* ---------------- theme ---------------- */
  const themeMeta = $('meta[name="theme-color"]');
  const syncThemeMeta = () => { themeMeta.content = root.dataset.theme === "light" ? "#ffffff" : "#262626"; };
  $("#theme-btn").addEventListener("click", () => {
    const next = root.dataset.theme === "light" ? "dark" : "light";
    root.dataset.theme = next;
    store.set("dictator-theme", next);
    syncThemeMeta();
  });
  syncThemeMeta();

  /* ---------------- mock screen scale ---------------- */
  const screen = $("#screen");
  const canvas = $("#canvas");
  const fit = () => canvas.style.setProperty("--k", String(screen.clientWidth / 1000));
  if ("ResizeObserver" in window) new ResizeObserver(fit).observe(screen);
  window.addEventListener("resize", fit);
  fit();

  /* ---------------- the tour ---------------- */
  const tour = $("#tour");
  const sticky = $(".tour-sticky", tour);
  const titles = $$(".tour-title > *");
  const subs = $$(".tour-sub > *");
  const panes = $$(".pane");
  const navis = $$(".navi");
  const dots = $$(".dot");
  const n = SLIDES.length;
  let cur = 0;
  let inTour = true;

  const headerH = () => $(".header").offsetHeight;
  const range = () => Math.max(1, tour.offsetHeight - sticky.offsetHeight);
  const slideTop = i => tour.offsetTop - headerH() + (i === 0 ? 0 : ((i + 0.5) / n) * range());

  function setSlide(i) {
    if (i === cur) return;
    cur = i;
    const mark = (list, idx) => list.forEach((el, j) => el.classList.toggle("is-active", j === idx));
    mark(titles, i); mark(subs, i); mark(panes, i); mark(dots, i);
    dots.forEach((d, j) => d.setAttribute("aria-selected", String(j === i)));
    navis.forEach(el => el.classList.toggle("is-active", el.dataset.pane === String(i)));
    if (inTour) history.replaceState(null, "", location.pathname + location.search + "#" + SLIDES[i]);
    restartTyping();
  }

  function onScroll() {
    const progress = Math.min(1, Math.max(0, (headerH() - tour.getBoundingClientRect().top) / range()));
    inTour = tour.getBoundingClientRect().bottom > window.innerHeight * 0.5;
    setSlide(Math.min(n - 1, Math.floor(progress * n)));
    spy();
  }

  // dots and autoplay
  dots.forEach((d, i) => d.addEventListener("click", () => { stopPlay(); go(i); }));
  const go = (i, smooth = !reduced) => window.scrollTo({ top: slideTop(i), behavior: smooth ? "smooth" : "auto" });
  const play = $("#play");
  let timer = null;
  function stopPlay() { clearInterval(timer); timer = null; play.setAttribute("aria-pressed", "false"); }
  play.addEventListener("click", () => {
    if (timer) return stopPlay();
    play.setAttribute("aria-pressed", "true");
    if (cur === n - 1) go(0); else go(cur + 1);
    timer = setInterval(() => { if (cur >= n - 1) stopPlay(); else go(cur + 1); }, 3600);
  });
  ["wheel", "touchstart"].forEach(ev => window.addEventListener(ev, () => timer && stopPlay(), { passive: true }));
  window.addEventListener("keydown", e => { if (timer && ["ArrowDown", "ArrowUp", "PageDown", "PageUp", " "].includes(e.key)) stopPlay(); });

  // initial state: every slide marks itself from index 0, then follow the hash / scroll position
  navis.forEach(el => el.classList.toggle("is-active", el.dataset.pane === "0"));
  dots.forEach((d, j) => d.setAttribute("aria-selected", String(j === 0)));

  /* ---------------- typing in the dictation slide ---------------- */
  const typed = $("#typed");
  let typeTimer = null;
  function restartTyping() {
    clearTimeout(typeTimer);
    const text = t("m.dic.typed");
    if (cur !== 1 || reduced) { typed.textContent = text; return; }
    let i = 0;
    typed.textContent = "";
    const step = () => {
      i += 1;
      typed.textContent = text.slice(0, i);
      typeTimer = setTimeout(i < text.length ? step : () => restartTyping(), i < text.length ? 55 + Math.random() * 45 : 2600);
    };
    typeTimer = setTimeout(step, 500);
  }

  /* ---------------- header scroll spy ---------------- */
  const navLinks = $$(".nav a");
  const spyTargets = ["#how", "#install", "#faq", "#contact"].map(id => $(id));
  function spy() {
    const y = headerH() + 120;
    let active = 0;
    spyTargets.forEach((sec, j) => { if (sec.getBoundingClientRect().top <= y) active = j + 1; });
    navLinks.forEach((a, j) => a.classList.toggle("is-active", j === active));
  }

  let ticking = false;
  window.addEventListener("scroll", () => {
    if (ticking) return;
    ticking = true;
    requestAnimationFrame(() => { ticking = false; onScroll(); });
  }, { passive: true });

  /* ---------------- download link from the latest release ---------------- */
  let release = null;
  function renderVersion() {
    if (!release) return;
    const mb = (release.size / 1048576).toFixed(1);
    $$(".js-version").forEach(el => { el.textContent = `· ${release.tag} · ${mb} ${t("ui.mb")}`; });
  }
  // The site is rebuilt after every release (pages.yml + scripts/site_release.py), which writes release.json next to
  // this page and bakes the link into the HTML. The GitHub API is only a fallback for a build without release.json.
  async function fromSite() {
    const r = await fetch("release.json", { cache: "no-cache" });
    if (!r.ok) return null;
    const j = await r.json();
    return j && j.url && j.tag ? { tag: j.tag, url: j.url, size: j.size || 0 } : null;
  }
  async function fromApi() {
    const r = await fetch(`https://api.github.com/repos/${REPO}/releases/latest`, { headers: { Accept: "application/vnd.github+json" } });
    if (!r.ok) return null;
    const j = await r.json();
    const a = (j.assets || []).find(x => /^Dictator-Setup-.*\.exe$/i.test(x.name));
    return a ? { tag: j.tag_name, url: a.browser_download_url, size: a.size } : null;
  }
  async function loadRelease() {
    for (const source of [fromSite, fromApi]) {
      try { release = await source(); } catch (e) { release = null; }
      if (release) break;
    }
    if (!release) return;
    $$(".js-download").forEach(el => { el.href = release.url; });
    renderVersion();
  }

  /* ---------------- copy buttons on code blocks ---------------- */
  $$("pre.code").forEach(pre => {
    const b = document.createElement("button");
    b.className = "copy";
    b.type = "button";
    b.innerHTML = '<svg class="icon"><use href="#i-copy"/></svg>';
    b.addEventListener("click", async () => {
      const text = [...pre.childNodes].filter(nd => nd !== b).map(nd => nd.textContent).join("").trim();
      try {
        await navigator.clipboard.writeText(text);
        b.classList.add("done");
        b.innerHTML = '<svg class="icon"><use href="#i-check"/></svg>';
        b.setAttribute("aria-label", t("ui.copied"));
        setTimeout(() => { b.classList.remove("done"); b.innerHTML = '<svg class="icon"><use href="#i-copy"/></svg>'; b.setAttribute("aria-label", t("ui.copy")); }, 1600);
      } catch (e) { /* clipboard blocked */ }
    });
    pre.appendChild(b);
  });

  /* ---------------- start ---------------- */
  applyLang(detectLang(), false);
  const hash = location.hash.slice(1);
  if (SLIDES.includes(hash)) {
    const i = SLIDES.indexOf(hash);
    requestAnimationFrame(() => { go(i, false); onScroll(); });
  } else {
    onScroll();
  }
  loadRelease();
})();
