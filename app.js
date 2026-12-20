/* Fiercy · сайт. Без фреймворков и сборки: открывается и с GitHub Pages, и с диска. */
(function () {
  "use strict";
  var CFG = window.FIERCY_CONFIG || {};
  var REPO = CFG.repo || "MENDI213/FiercyLauncher";
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* безопасное создание элементов (никакого innerHTML с чужими данными) */
  function el(tag, attrs, kids) {
    var n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "class") n.className = attrs[k];
      else if (k === "text") n.textContent = attrs[k];
      else if (k === "style") n.setAttribute("style", attrs[k]);
      else n.setAttribute(k, attrs[k]);
    });
    (kids || []).forEach(function (c) { if (c) n.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return n;
  }
  function safeUrl(u) { return /^https:\/\//i.test(String(u || "")) ? u : ""; }
  var nf = new Intl.NumberFormat("ru-RU", { notation: "compact", maximumFractionDigits: 1 });

  /* ───── шапка и меню ───── */
  var nav = $(".nav"), burger = $("#burger"), links = $("#navLinks");
  function onScroll() { nav.classList.toggle("scrolled", window.scrollY > 12); }
  window.addEventListener("scroll", onScroll, { passive: true }); onScroll();
  function closeMenu() { links.classList.remove("open"); nav.classList.remove("open"); burger.setAttribute("aria-expanded", "false"); }
  burger.addEventListener("click", function () {
    var open = links.classList.toggle("open");
    nav.classList.toggle("open", open);
    burger.setAttribute("aria-expanded", String(open));
  });
  $$("a", links).forEach(function (a) { a.addEventListener("click", closeMenu); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") closeMenu(); });

  /* подсветка пункта меню по прокрутке */
  if ("IntersectionObserver" in window) {
    var map = {};
    $$("a", links).forEach(function (a) { map[a.getAttribute("href").slice(1)] = a; });
    var spy = new IntersectionObserver(function (es) {
      es.forEach(function (e) {
        if (e.isIntersecting && map[e.target.id]) {
          Object.keys(map).forEach(function (k) { map[k].classList.toggle("on", k === e.target.id); });
        }
      });
    }, { rootMargin: "-45% 0px -50% 0px" });
    Object.keys(map).forEach(function (id) { var s = document.getElementById(id); if (s) spy.observe(s); });
  }

  /* ───── плавное появление ───── */
  var rev = $$(".reveal");
  if ("IntersectionObserver" in window && !reduceMotion) {
    var io = new IntersectionObserver(function (es) {
      es.forEach(function (e) { if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); } });
    }, { threshold: 0.12, rootMargin: "0px 0px -40px 0px" });
    $$("#featureCards .reveal, .dl-grid .reveal").forEach(function (n, i) { n.style.setProperty("--d", (i % 3) * 0.08 + "s"); });
    rev.forEach(function (n) { io.observe(n); });
  } else { rev.forEach(function (n) { n.classList.add("in"); }); }

  /* подсветка карточек за курсором */
  $$(".card").forEach(function (c) {
    c.addEventListener("pointermove", function (e) {
      var r = c.getBoundingClientRect();
      c.style.setProperty("--mx", (e.clientX - r.left) + "px");
      c.style.setProperty("--my", (e.clientY - r.top) + "px");
    });
  });

  /* наклон макета за курсором */
  var tilt = $("#tilt");
  if (tilt && !reduceMotion && window.matchMedia("(hover:hover)").matches) {
    var host = tilt.parentElement;
    host.addEventListener("pointermove", function (e) {
      var r = host.getBoundingClientRect();
      var x = (e.clientX - r.left) / r.width - 0.5, y = (e.clientY - r.top) / r.height - 0.5;
      tilt.style.transform = "rotateY(" + (x * 9).toFixed(2) + "deg) rotateX(" + (-y * 7).toFixed(2) + "deg)";
    });
    host.addEventListener("pointerleave", function () { tilt.style.transform = ""; });
  }

  /* ───── вкладки «Внутри» ───── */
  var tabs = $$("#insideTabs .tab");
  function selectTab(t, focus) {
    tabs.forEach(function (b) {
      var on = b === t;
      b.classList.toggle("on", on); b.setAttribute("aria-selected", String(on)); b.tabIndex = on ? 0 : -1;
      var p = document.getElementById(b.getAttribute("aria-controls"));
      p.classList.toggle("on", on); p.hidden = !on;
    });
    if (focus) t.focus();
  }
  tabs.forEach(function (t, i) {
    t.addEventListener("click", function () { selectTab(t); });
    t.addEventListener("keydown", function (e) {
      var j = e.key === "ArrowRight" ? i + 1 : e.key === "ArrowLeft" ? i - 1 : null;
      if (j === null) return;
      e.preventDefault(); selectTab(tabs[(j + tabs.length) % tabs.length], true);
    });
  });
  /* смена темы макета */
  var showApp = $("#showApp");
  $$("#swatches .sw").forEach(function (b) {
    b.addEventListener("click", function () {
      $$("#swatches .sw").forEach(function (x) { var on = x === b; x.classList.toggle("on", on); x.setAttribute("aria-checked", String(on)); });
      showApp.setAttribute("data-theme", b.getAttribute("data-t"));
    });
  });

  /* ───── последний релиз с GitHub ───── */
  var RKEY = "fiercy-release-v1";
  function fmtSize(n) { return n ? (n / 1048576).toFixed(n > 1e8 ? 0 : 1).replace(".", ",") + " МБ" : ""; }
  function applyRelease(rel) {
    var ver = String(rel.tag_name || "").replace(/^v\.?/i, "") || CFG.fallbackVersion;
    $$("[data-version]").forEach(function (n) { n.textContent = ver; });
    if (rel.published_at) {
      var d = new Date(rel.published_at);
      if (!isNaN(d)) $("#relDate").textContent = "· обновлено " + d.toLocaleDateString("ru-RU", { day: "numeric", month: "long", year: "numeric" });
    }
    (rel.assets || []).forEach(function (a) {
      $$('[data-size="' + a.name + '"]').forEach(function (n) { n.textContent = fmtSize(a.size); });
      var h = String(a.digest || "").replace(/^sha256:/, "");
      if (/^[0-9a-f]{64}$/i.test(h)) $$('[data-hash="' + a.name + '"]').forEach(function (n) { n.textContent = h; });
      var url = safeUrl(a.browser_download_url);
      if (!url) return;
      if (a.name === "FiercySetup.exe") $$('[data-dl="setup"]').forEach(function (n) { n.href = url; });
      if (a.name === "FiercyLauncher-win64.zip") $$('[data-dl="zip"]').forEach(function (n) { n.href = url; });
    });
  }
  (function loadRelease() {
    $$("[data-version]").forEach(function (n) { n.textContent = CFG.fallbackVersion || n.textContent; });
    try {
      var c = JSON.parse(sessionStorage.getItem(RKEY) || "null");
      if (c && Date.now() - c.t < 600000) { applyRelease(c.d); return; }
    } catch (e) { /* кэш недоступен */ }
    fetch("https://api.github.com/repos/" + REPO + "/releases/latest", { headers: { Accept: "application/vnd.github+json" } })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (d) {
        applyRelease(d);
        try { sessionStorage.setItem(RKEY, JSON.stringify({ t: Date.now(), d: { tag_name: d.tag_name, published_at: d.published_at, assets: (d.assets || []).map(function (a) { return { name: a.name, size: a.size, digest: a.digest, browser_download_url: a.browser_download_url }; }) } })); } catch (e) { /* ок */ }
      })
      .catch(function () { /* остаются прямые ссылки releases/latest/download/… */ });
  })();

  /* ───── каталог ───── */
  var grid = $("#catGrid"), note = $("#catNote"), search = $("#catSearch");
  var srcTabs = $$("#srcTabs .tab");
  var state = { src: "fiercy", q: "" };
  var ctl = null, timer = null, officialCache = null;
  var FALLBACK_OFFICIAL = { builds: [{ id: "fiercyzombi", name: "FiercyZombi", description: "Зомби-выживание с TACZ. Отдельная игровая папка, управляемые файлы и обновления сборки.", minecraft: "Minecraft 1.21.1", loader: "NeoForge 21.1.268", capabilities: { mods: true, resourcepacks: true, servers: true, configs: true } }] };

  function skeleton(n) { grid.replaceChildren.apply(grid, Array.apply(null, Array(n)).map(function () { return el("div", { class: "sk" }); })); }
  function showEmpty(title, text, retry) {
    var box = el("div", { class: "empty" }, [el("b", { text: title }), el("span", { text: text })]);
    if (retry) { var b = el("button", { class: "btn btn-secondary btn-sm", type: "button", text: "Повторить" }); b.addEventListener("click", retry); box.appendChild(b); }
    grid.replaceChildren(box);
  }

  function officialCard(b) {
    var caps = [];
    var c = b.capabilities || {};
    if (c.mods) caps.push("Моды"); if (c.resourcepacks) caps.push("Ресурспаки"); if (c.servers) caps.push("Серверы"); if (c.configs) caps.push("Конфиги");
    return el("article", { class: "proj fiercy" }, [
      el("div", { class: "proj-top" }, [
        el("div", { class: "proj-ico", text: "FZ" }),
        el("div", {}, [el("h3", { text: b.name || "Сборка" }), el("small", { text: "Официальная сборка Fiercy" })])
      ]),
      el("p", { text: b.description || "" }),
      el("div", { class: "pills" }, [b.minecraft && el("span", { class: "pill acc", text: b.minecraft }), b.loader && el("span", { class: "pill", text: b.loader })].concat(caps.map(function (x) { return el("span", { class: "pill", text: x }); }))),
      el("div", { class: "proj-foot" }, [
        el("span", { class: "stats", text: "Обновляется через лаунчер" }),
        el("a", { class: "btn btn-primary btn-sm", href: "#download", text: "Установить" })
      ])
    ]);
  }

  function modrinthCard(h) {
    var url = "https://modrinth.com/" + encodeURIComponent(h.project_type) + "/" + encodeURIComponent(h.slug);
    var ico = el("div", { class: "proj-ico", text: (h.title || "?").trim().slice(0, 2).toUpperCase() });
    var icon = safeUrl(h.icon_url);
    if (icon) { ico.textContent = ""; ico.style.backgroundImage = "url('" + icon.replace(/['"()\\]/g, "") + "')"; }
    var cats = (h.display_categories || h.categories || []).slice(0, 3);
    return el("article", { class: "proj" }, [
      el("div", { class: "proj-top" }, [ico, el("div", { style: "min-width:0" }, [el("h3", { text: h.title || h.slug }), el("small", { text: (h.author || "") + " · Modrinth" })])]),
      el("p", { text: h.description || "" }),
      el("div", { class: "pills" }, cats.map(function (x) { return el("span", { class: "pill", text: x }); })),
      el("div", { class: "proj-foot" }, [
        el("span", { class: "stats" }, [el("span", { text: "↓ " + nf.format(h.downloads || 0) }), el("span", { text: "♥ " + nf.format(h.follows || 0) })]),
        el("a", { class: "btn btn-secondary btn-sm", href: url, target: "_blank", rel: "noopener", text: "Открыть" })
      ])
    ]);
  }

  function loadOfficial() {
    var done = function (data) {
      var q = state.q.toLowerCase();
      var words = q.split(/\s+/).filter(Boolean);
      var list = (data.builds || []).filter(function (b) {
        var hay = (b.name + " " + b.description + " " + b.loader + " " + b.minecraft).toLowerCase();
        return words.every(function (w) { return hay.indexOf(w) !== -1 || (w.length > 4 && hay.indexOf(w.slice(0, -1)) !== -1); });
      });
      if (!list.length) return showEmpty("Ничего не найдено", "Попробуй другой запрос или открой каталог Modrinth.");
      grid.replaceChildren.apply(grid, list.map(officialCard));
      note.textContent = "Больше контента — во вкладках «Сборки», «Моды», «Ресурспаки» и «Шейдеры».";
    };
    if (officialCache) return done(officialCache);
    skeleton(1);
    fetch(CFG.catalogUrl || "content/fiercycity/catalog.json", { cache: "no-cache" })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (d) { officialCache = d; done(d); })
      .catch(function () { officialCache = FALLBACK_OFFICIAL; done(FALLBACK_OFFICIAL); });
  }

  function loadModrinth() {
    if (ctl) ctl.abort();
    ctl = ("AbortController" in window) ? new AbortController() : null;
    skeleton(6);
    var facets = encodeURIComponent(JSON.stringify([["project_type:" + state.src]]));
    var url = "https://api.modrinth.com/v2/search?limit=18&index=" + (state.q ? "relevance" : "downloads") + "&facets=" + facets + "&query=" + encodeURIComponent(state.q);
    fetch(url, ctl ? { signal: ctl.signal } : {})
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (d) {
        var hits = d.hits || [];
        if (!hits.length) return showEmpty("Ничего не найдено", "Измени запрос — например, «optimized» или «create».");
        grid.replaceChildren.apply(grid, hits.map(modrinthCard));
        note.textContent = "Показано " + hits.length + " из " + nf.format(d.total_hits || hits.length) + " проектов. Данные: Modrinth.";
      })
      .catch(function (e) {
        if (e && e.name === "AbortError") return;
        showEmpty("Не удалось загрузить каталог", "Modrinth сейчас недоступен или нет соединения.", loadModrinth);
        note.textContent = "";
      });
  }

  function refreshCatalog() { note.textContent = ""; if (state.src === "fiercy") loadOfficial(); else loadModrinth(); }
  srcTabs.forEach(function (t) {
    t.addEventListener("click", function () {
      state.src = t.getAttribute("data-src");
      srcTabs.forEach(function (x) { var on = x === t; x.classList.toggle("on", on); x.setAttribute("aria-selected", String(on)); });
      refreshCatalog();
    });
  });
  search.addEventListener("input", function () {
    clearTimeout(timer);
    timer = setTimeout(function () { state.q = search.value.trim(); refreshCatalog(); }, 380);
  });

  /* каталог грузим, когда секция подъезжает к экрану */
  var catSec = $("#catalog"), started = false;
  function startCatalog() { if (started) return; started = true; refreshCatalog(); }
  if ("IntersectionObserver" in window) {
    new IntersectionObserver(function (es, o) { if (es[0].isIntersecting) { startCatalog(); o.disconnect(); } }, { rootMargin: "300px" }).observe(catSec);
  } else { startCatalog(); }

  var y = $("#year"); if (y) y.textContent = new Date().getFullYear();
})();
