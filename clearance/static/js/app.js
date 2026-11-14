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

  // Print buttons
  $$("[data-print]").forEach((b) => b.addEventListener("click", () => window.print()));
})();
