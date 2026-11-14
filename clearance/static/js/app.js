// Progressive enhancement only — every page works without JavaScript.
(function () {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

  // Mobile nav
  $$("[data-menu]").forEach((b) => b.addEventListener("click", () => document.body.classList.toggle("nav-open")));

  // Close open dropdowns when clicking elsewhere
  document.addEventListener("click", (e) => {
    $$("details.navdrop[open], details.me-menu[open]").forEach((d) => { if (!d.contains(e.target)) d.removeAttribute("open"); });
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
      inp.form.submit();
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
    window.location = tr.dataset.href;
  }));

  // Demo credentials helper on the login page
  $$("[data-fill]").forEach((b) => b.addEventListener("click", () => {
    $("#identifier").value = b.dataset.fill; $("#password").value = b.dataset.pw; $("#password").focus();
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

  // "/" focuses the top-bar search
  const topSearch = $(".top-search input");
  if (topSearch) document.addEventListener("keydown", (e) => {
    if (e.key === "/" && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) { e.preventDefault(); topSearch.focus(); }
  });

  // Print buttons
  $$("[data-print]").forEach((b) => b.addEventListener("click", () => window.print()));

  /* ======================================================== motion */
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Count numbers up from zero when they scroll into view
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

  // Route diagram: draw curved connectors between the real card positions
  const drawRoute = (route) => {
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
  };
  $$("[data-route]").forEach((r) => { drawRoute(r); window.addEventListener("resize", () => drawRoute(r)); });

  // Route diagram: offices tick off one after another
  const runRoute = (route) => {
    $$(".rnode", route).forEach((n, i) => setTimeout(() => n.classList.add("ok"), reduce ? 0 : 900 + i * 380));
  };

  // Scroll reveal: anything whose top has entered the viewport (or was scrolled past) is shown.
  // A plain position check, so content can never be left hidden by a throttled observer.
  let pending = $$("[data-reveal], [data-route], .sched-row, .photo-card, [data-count]");
  const reveal = () => {
    const limit = window.innerHeight * 0.92;
    pending = pending.filter((el) => {
      if (el.getBoundingClientRect().top > limit) return true;
      el.classList.add("in");
      if (el.dataset.count !== undefined) countUp(el);
      if (el.hasAttribute("data-route")) runRoute(el);
      return false;
    });
  };
  let revealQueued = false;
  window.addEventListener("scroll", () => { if (!revealQueued) { revealQueued = true; requestAnimationFrame(() => { revealQueued = false; reveal(); }); } }, { passive: true });
  window.addEventListener("resize", reveal);
  reveal();

  // Landing nav: frosted once you leave the hero
  const lnav = $("#lnav");
  // Parallax on hero / band photos
  const para = $$("[data-parallax]");
  if (lnav || para.length) {
    let ticking = false;
    const onScroll = () => {
      if (lnav) lnav.classList.toggle("scrolled", window.scrollY > 40);
      if (!reduce) para.forEach((img) => {
        const r = img.parentElement.getBoundingClientRect();
        const offset = (r.top + r.height / 2 - window.innerHeight / 2) * -parseFloat(img.dataset.parallax);
        img.style.setProperty("--py", offset.toFixed(1) + "px");
      });
      ticking = false;
    };
    window.addEventListener("scroll", () => { if (!ticking) { ticking = true; requestAnimationFrame(onScroll); } }, { passive: true });
    onScroll();
  }

  // Hero demo: a clearance that "runs" on loop
  const demo = $("#hero-demo");
  if (demo) {
    const rows = $$(".f-row", demo), pct = $("#hero-pct"), bar = $("#hero-bar");
    const toast = $("#hero-toast"), tTitle = $("#hero-toast-title"), tSub = $("#hero-toast-sub");
    const officers = ["Mr. T. Bakare", "Mrs. N. Eze", "Dr. S. Okon", "Mr. I. Musa", "Mr. P. Etim"];
    const setPct = (v) => { pct.textContent = v; bar.style.width = v + "%"; };
    const reset = () => { rows.forEach((r) => { r.classList.remove("done"); $(".st", r).textContent = "Pending"; }); setPct(0); };
    let i = 0;
    const step = () => {
      if (i < rows.length) {
        const r = rows[i];
        r.classList.add("done"); $(".st", r).textContent = "Cleared";
        setPct(Math.round(((i + 1) / rows.length) * 100));
        tTitle.textContent = (i === rows.length - 1 ? "Fully cleared · certificate ready" : r.dataset.office + " cleared you");
        tSub.textContent = officers[i] + " · just now";
        toast.classList.remove("show"); void toast.offsetWidth; toast.classList.add("show");
        i++;
        setTimeout(step, i === rows.length ? 3200 : 1500);
      } else {
        toast.classList.remove("show"); reset(); i = 0; setTimeout(step, 900);
      }
    };
    if (reduce) { rows.forEach((r) => { r.classList.add("done"); $(".st", r).textContent = "Cleared"; }); setPct(100); }
    else setTimeout(step, 1400);
  }
})();
