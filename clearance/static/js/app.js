// Progressive enhancement only: every page works without JavaScript.
// init() wires up one page's behaviour; it runs on first load and again after
// every soft navigation, which swaps page content without a full browser reload.
(function () {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ======================================================== per-page behaviour */
  function init() {
    // Mobile nav
    $$("[data-menu]").forEach((b) => b.addEventListener("click", () => document.body.classList.toggle("nav-open")));

    // Collapsible sidebar (desktop)
    syncSidebar();
    $$("[data-collapse]").forEach((b) => b.addEventListener("click", toggleSidebar));
    $$(".sidebar [data-tip]").forEach((el) => {
      el.addEventListener("mouseenter", () => showTip(el));
      el.addEventListener("focus", () => showTip(el));
      el.addEventListener("mouseleave", hideTip);
      el.addEventListener("blur", hideTip);
    });

    // Dismiss flash messages
    $$(".alert .close").forEach((b) => b.addEventListener("click", () => b.closest(".alert").remove()));

    // Confirm destructive actions
    $$("form[data-confirm]").forEach((f) =>
      f.addEventListener("submit", (e) => { if (!confirm(f.dataset.confirm)) e.preventDefault(); }));

    // Show / hide password
    $$("[data-reveal]").forEach((b) => b.addEventListener("click", () => {
      const inp = document.getElementById(b.dataset.reveal);
      const show = inp.type === "password";
      inp.type = show ? "text" : "password";
      b.setAttribute("aria-label", show ? "Hide password" : "Show password");
      b.classList.toggle("on", show);
    }));

    // Upload: submit as soon as a file is picked; drag-and-drop on dropzones
    $$("input[type=file][data-autosubmit]").forEach((inp) => {
      inp.addEventListener("change", () => {
        if (!inp.files.length) return;
        const max = Number(inp.dataset.max || 0) * 1024 * 1024;
        if (max && inp.files[0].size > max) { alert("That file is larger than " + inp.dataset.max + " MB."); inp.value = ""; return; }
        const lbl = inp.closest(".upload-btn") && inp.closest(".upload-btn").querySelector(".lbl");
        if (lbl) lbl.textContent = "Uploading…";
        inp.form.requestSubmit ? inp.form.requestSubmit() : inp.form.submit();
      });
    });
    $$(".dropzone").forEach((z) => {
      const inp = $("input[type=file]", z);
      ["dragenter", "dragover"].forEach((ev) => z.addEventListener(ev, (e) => { e.preventDefault(); z.classList.add("over"); }));
      ["dragleave", "drop"].forEach((ev) => z.addEventListener(ev, (e) => { e.preventDefault(); z.classList.remove("over"); }));
      z.addEventListener("drop", (e) => { if (inp && e.dataTransfer.files.length) { inp.files = e.dataTransfer.files; inp.dispatchEvent(new Event("change")); } });
    });

    // Clickable table rows
    $$("tr[data-href]").forEach((tr) => tr.addEventListener("click", (e) => {
      if (e.target.closest("a,button,input,form")) return;
      go(tr.dataset.href);
    }));

    // Officer decision: reject needs a reason, re-upload needs a reason or ticked documents
    const decision = $("#decision");
    if (decision) {
      const comment = $("#comment", decision);
      decision.addEventListener("submit", (e) => {
        const action = e.submitter ? e.submitter.value : "approve";
        const ticked = $$("input[name=missing]:checked", decision).length;
        const text = comment.value.trim();
        let msg = "";
        if (action === "reject" && text.length < 5) msg = "Write the reason the student will see before rejecting.";
        if (action === "reupload" && !ticked && text.length < 5) msg = "Tick the documents to re-upload, or explain what needs replacing.";
        if (msg) {
          e.preventDefault();
          if (action === "reupload") $("#missing").hidden = false;
          comment.focus(); comment.classList.add("invalid");
          $("#decision-error").textContent = msg; $("#decision-error").hidden = false;
        }
      });
      const toggle = $("#show-missing");
      if (toggle) toggle.addEventListener("click", () => { $("#missing").hidden = !$("#missing").hidden; });
    }

    // User form: show role-specific fields
    const role = $("#role");
    if (role) {
      const office = $("#office_id");
      const sync = () => {
        $$("[data-role]").forEach((el) => (el.hidden = el.dataset.role !== role.value));
        const scope = office && office.selectedOptions[0] ? office.selectedOptions[0].dataset.scope : "";
        $$("div[data-scope]").forEach((el) => (el.hidden = role.value !== "officer" || el.dataset.scope !== scope));
      };
      role.addEventListener("change", sync); if (office) office.addEventListener("change", sync); sync();
    }

    // Print buttons
    $$("[data-print]").forEach((b) => b.addEventListener("click", () => window.print()));

    // Landing route diagram + scroll reveals
    $$("[data-route]").forEach(drawRoute);
    pending = $$("[data-reveal], [data-route], .sched-row, .photo-card, [data-count]");
    reveal();
    onScroll();
  }

  /* ======================================================== motion */
  const countUp = (el) => {
    const target = parseFloat(el.dataset.count);
    if (isNaN(target) || reduce) return;
    const start = performance.now(), dur = 1200;
    const tick = (t) => {
      const p = Math.min(1, (t - start) / dur), e = 1 - Math.pow(1 - p, 3);
      el.textContent = Math.round(target * e);
      if (p < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  };

  function drawRoute(route) {
    const svg = $("svg.track", route);
    if (!svg) return;
    const box = route.getBoundingClientRect();
    const mid = (el) => { const r = el.getBoundingClientRect(); return { l: r.left - box.left, r: r.right - box.left, y: r.top - box.top + r.height / 2 }; };
    const stage1 = [0, 1, 2, 3].map((i) => mid($('.rnode[data-step="' + i + '"]', route)));
    const fac = mid($('.rnode[data-step="4"]', route)), reg = mid($('.rnode[data-step="5"]', route)), cert = mid($('.rnode[data-step="6"]', route));
    if (fac.l <= stage1[0].r) { svg.innerHTML = ""; return; } // stacked (mobile) layout: no connectors
    const curve = (x1, y1, x2, y2) => { const mx = (x1 + x2) / 2; return "M" + x1 + " " + y1 + " C" + mx + " " + y1 + " " + mx + " " + y2 + " " + x2 + " " + y2; };
    const paths = stage1.map((n) => curve(n.r, n.y, fac.l, fac.y));
    paths.push(curve(fac.r, fac.y, reg.l, reg.y), curve(reg.r, reg.y, cert.l, cert.y));
    svg.setAttribute("viewBox", "0 0 " + box.width + " " + box.height);
    let html = "";
    paths.forEach((d) => { html += '<path class="rpath" d="' + d + '"/>'; });
    paths.forEach((d, i) => {
      const delay = (i < 4 ? i * 120 : 500 + (i - 4) * 450) + 300;
      html += '<path class="rpath-live" pathLength="1" style="transition-delay:' + delay + 'ms" d="' + d + '"/>';
    });
    svg.innerHTML = html;
  }
  const runRoute = (route) => $$(".rnode", route).forEach((n, i) => setTimeout(() => n.classList.add("ok"), reduce ? 0 : 900 + i * 380));

  // Scroll reveal: a plain position check, so content can never be left hidden.
  let pending = [];
  function reveal() {
    const limit = window.innerHeight * 0.92;
    pending = pending.filter((el) => {
      if (el.getBoundingClientRect().top > limit) return true;
      el.classList.add("in");
      if (el.dataset.count !== undefined) countUp(el);
      if (el.hasAttribute("data-route")) runRoute(el);
      return false;
    });
  }
  // Landing nav frosting + photo parallax
  function onScroll() {
    const lnav = $("#lnav");
    if (lnav) lnav.classList.toggle("scrolled", window.scrollY > 40);
    if (!reduce) $$("[data-parallax]").forEach((img) => {
      const r = img.parentElement.getBoundingClientRect();
      const offset = (r.top + r.height / 2 - window.innerHeight / 2) * -parseFloat(img.dataset.parallax);
      img.style.setProperty("--py", offset.toFixed(1) + "px");
    });
  }
  let ticking = false;
  window.addEventListener("scroll", () => {
    if (ticking) return;
    ticking = true;
    requestAnimationFrame(() => { ticking = false; reveal(); onScroll(); });
  }, { passive: true });
  window.addEventListener("resize", () => { reveal(); $$("[data-route]").forEach(drawRoute); });

  /* ======================================================== collapsible sidebar */
  const root = document.documentElement;
  function syncSidebar() {
    const mini = root.classList.contains("side-mini");
    $$("[data-collapse]").forEach((b) => {
      b.setAttribute("aria-expanded", String(!mini));
      const label = mini ? "Expand sidebar" : "Collapse sidebar";
      b.setAttribute("aria-label", label);
      b.title = label + "  [";
    });
    if (!mini) hideTip();
  }
  function toggleSidebar() {
    const mini = root.classList.toggle("side-mini");
    try { localStorage.setItem("mtu.sidebar", mini ? "mini" : "full"); } catch (e) { /* ignore */ }
    syncSidebar();
  }
  function showTip(el) {
    const tip = $("#side-tip");
    if (!tip || !root.classList.contains("side-mini") || window.innerWidth <= 960) return;
    const r = el.getBoundingClientRect();
    tip.textContent = el.dataset.tip;
    tip.hidden = false;
    tip.style.top = (r.top + r.height / 2) + "px";
    tip.style.left = (r.right + 12) + "px";
  }
  function hideTip() { const tip = $("#side-tip"); if (tip) tip.hidden = true; }

  /* ======================================================== global listeners (bound once) */
  document.addEventListener("click", (e) => {
    $$("details.navdrop[open], details.me-menu[open]").forEach((d) => { if (!d.contains(e.target)) d.removeAttribute("open"); });
  });
  document.addEventListener("keydown", (e) => {
    const s = $(".top-search input");
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName) || document.activeElement.isContentEditable;
    if (s && e.key === "/" && !typing) { e.preventDefault(); s.focus(); }
    if (e.key === "[" && !typing && !e.metaKey && !e.ctrlKey && !e.altKey && $("[data-collapse]") && window.innerWidth > 960) { e.preventDefault(); toggleSidebar(); }
  });

  /* ======================================================== soft navigation
     Links and forms are fetched in the background and the page body is swapped in,
     so the browser doesn't blank and redraw. Anything unusual (another layout,
     a file download, an error) falls back to a normal page load. */
  const bar = document.createElement("div");
  bar.className = "soft-bar";
  document.documentElement.appendChild(bar);
  let barTimer;
  const loading = (on) => {
    clearTimeout(barTimer);
    if (on) { barTimer = setTimeout(() => bar.classList.add("on"), 120); }
    else { bar.classList.remove("on"); bar.classList.add("done"); setTimeout(() => bar.classList.remove("done"), 350); }
  };

  const styles = (doc) => $$('link[rel="stylesheet"]', doc).map((l) => l.getAttribute("href")).sort().join("|");
  const eligibleUrl = (url) => {
    if (url.origin !== location.origin) return false;
    if (/^\/(static|documents|admin\/backups)\//.test(url.pathname)) return false;
    if (url.pathname.endsWith(".csv") || url.searchParams.get("download") === "1") return false;
    return true;
  };

  let busy = false;
  async function go(href, opts = {}) {
    const url = new URL(href, location.href);
    if (!eligibleUrl(url)) { location.href = url.href; return; }
    if (busy) return;
    busy = true;
    loading(true);
    try {
      const res = await fetch(url.href, {
        method: opts.method || "GET", body: opts.body, credentials: "same-origin",
        headers: { "X-Soft-Nav": "1" },
      });
      const type = res.headers.get("Content-Type") || "";
      if (!type.includes("text/html")) { location.href = res.url; return; }
      const doc = new DOMParser().parseFromString(await res.text(), "text/html");
      if (styles(doc) !== styles(document)) { location.href = res.url; return; } // different layout
      const finalUrl = new URL(res.url);
      const samePage = finalUrl.pathname === location.pathname;
      const y = window.scrollY;
      document.title = doc.title;
      document.body.className = doc.body.className;
      document.documentElement.classList.toggle("soft-same", samePage);
      document.body.innerHTML = doc.body.innerHTML;
      if (opts.push !== false) {
        const target = finalUrl.pathname + finalUrl.search + (res.redirected ? "" : url.hash);
        if (target !== location.pathname + location.search + location.hash) history.pushState({ soft: true }, "", target);
        else history.replaceState({ soft: true }, "", target);
      }
      if (opts.restoreY !== undefined) window.scrollTo(0, opts.restoreY);
      else if (samePage && opts.method === "POST") window.scrollTo(0, y);
      else if (url.hash && document.getElementById(url.hash.slice(1))) document.getElementById(url.hash.slice(1)).scrollIntoView();
      else window.scrollTo(0, 0);
      init();
      const main = $("#main");
      if (main && !samePage) { main.setAttribute("tabindex", "-1"); main.focus({ preventScroll: true }); }
      setTimeout(() => document.documentElement.classList.remove("soft-same"), 700);
    } catch (err) {
      location.href = url.href; // network hiccup: let the browser try
    } finally {
      busy = false;
      loading(false);
    }
  }

  document.addEventListener("click", (e) => {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const a = e.target.closest("a[href]");
    if (!a || a.target && a.target !== "_self" || a.hasAttribute("download") || a.dataset.noSoft !== undefined) return;
    const url = new URL(a.href, location.href);
    if (url.protocol !== location.protocol || !eligibleUrl(url)) return;
    if (url.pathname === location.pathname && url.search === location.search && url.hash) return; // in-page anchor
    e.preventDefault();
    go(url.href);
  });

  document.addEventListener("submit", (e) => {
    if (e.defaultPrevented) return;
    const form = e.target;
    if (form.target && form.target !== "_self" || form.dataset.noSoft !== undefined) return;
    const action = new URL(form.getAttribute("action") || location.href, location.href);
    if (!eligibleUrl(action)) return;
    e.preventDefault();
    const submitter = e.submitter;
    const data = submitter ? new FormData(form, submitter) : new FormData(form);
    if (submitter) submitter.disabled = true;
    if ((form.method || "get").toLowerCase() === "get") {
      action.search = new URLSearchParams(data).toString();
      go(action.href);
    } else {
      go(action.href, { method: "POST", body: data });
    }
  });

  window.addEventListener("popstate", () => go(location.href, { push: false }));
  if ("scrollRestoration" in history) history.scrollRestoration = "auto";

  init();
})();
