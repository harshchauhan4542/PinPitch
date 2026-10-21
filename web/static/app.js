/* Outreach Engine dashboard. Vanilla JS, no build step. */
(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const CSRF = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const num = (n) => Number(n || 0).toLocaleString("en-IN");
  const inr = (n) => `₹${Number(n || 0).toLocaleString("en-IN")}`;

  const TYPES = { none: "No website", social: "Social page only", broken: "Broken site", weak: "Weak site", ok: "Site is fine" };
  const STATUS = { new: "Not contacted", sent: "Sent", followed_up: "Followed up", replied: "Replied", won: "Won", no: "Not interested", skipped: "Skipped" };
  const IDEAS = ["real estate agents", "dentists", "clinics", "salons", "gyms", "restaurants", "cafes", "bakeries", "coaching classes",
    "boutiques", "interior designers", "CA firms", "photographers", "hotels", "pet shops", "opticians", "yoga studios", "car repair"];
  const VIEWS = ["overview", "welcome", "find", "campaigns", "leads", "send", "settings", "team", "billing", "account"];

  const state = {
    me: null, status: null, settings: null,
    filters: { type: "", status: "", q: "", sort: "priority", search: "" },
    leads: [], queue: [], followups: [], qIndex: 0, awaitingSent: null, drawerLead: null,
    pollTimer: null, view: "overview", historyFilter: "", historyQ: "",
    mode: "city", center: null, radius: 2, placeLabel: "", map: null, circle: null, marker: null,
    billingInterval: "monthly",
  };

  // ---------- helpers ----------

  async function api(path, opts = {}) {
    const init = { method: opts.method || "GET", headers: { "X-CSRF-Token": CSRF }, credentials: "same-origin" };
    if (opts.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }
    let res;
    try {
      res = await fetch(path, init);
    } catch {
      throw new Error("Can't reach the server. Check your internet connection.");
    }
    const data = await res.json().catch(() => ({}));
    if (data.auth && (res.status === 401 || res.status === 403)) {
      location.href = `/login?next=${encodeURIComponent("/app" + location.hash)}`;
      throw new Error("Please sign in again.");
    }
    if (!res.ok) {
      const err = new Error(data.error || `Request failed (${res.status})`);
      err.data = data;
      err.status = res.status;
      throw err;
    }
    return data;
  }

  let toastTimer;
  function toast(msg, isError = false, link = null) {
    const t = $("#toast");
    t.innerHTML = esc(msg) + (link ? ` <a href="${esc(link.href)}">${esc(link.text)}</a>` : "");
    t.classList.toggle("error", isError);
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (t.hidden = true), isError || link ? 7000 : 3200);
  }
  function fail(e) {
    if (e?.data?.upgrade) return toast(e.message, true, { href: "#billing", text: "See plans" });
    if (e?.data?.verify) return toast(e.message, true, { href: "#account", text: "Resend link" });
    toast(e.message || String(e), true);
  }

  function autoGrow(el) {
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight + 4}px`;
  }
  function debounce(fn, ms) {
    let id;
    return (...args) => { clearTimeout(id); id = setTimeout(() => fn(...args), ms); };
  }
  const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : "");

  function waLink(digits, text) {
    if (!digits) return "";
    const t = encodeURIComponent(text || "");
    return state.settings?.link_style === "app" ? `whatsapp://send?phone=${digits}&text=${t}` : `https://wa.me/${digits}?text=${t}`;
  }
  function openWhatsApp(link) {
    if (!link) return toast("This lead has no phone number.", true);
    if (link.startsWith("whatsapp:")) window.location.href = link;
    else window.open(link, "_blank", "noopener");
  }
  function daysAgo(iso) {
    if (!iso) return "";
    const d = Math.floor((Date.now() - new Date(iso).getTime()) / 86400000);
    return d <= 0 ? "today" : d === 1 ? "yesterday" : `${d} days ago`;
  }
  function shortDate(iso) {
    if (!iso) return "";
    return new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
  }
  function longDate(iso) {
    return iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" }) : "";
  }
  function area(address) {
    if (!address) return "";
    const parts = address.split(",").map((p) => p.trim()).filter(Boolean);
    return parts.length > 3 ? parts.slice(-4, -2).join(", ") : parts.slice(0, 2).join(", ");
  }
  const stamp = (type) => (type ? `<span class="stamp stamp-${esc(type)}">${esc(TYPES[type] || type)}</span>` : "");
  function sourceLabel(src) {
    if (!src) return "";
    if (src.startsWith("gemini:") || src.startsWith("ai:")) return "Written by AI";
    if (src === "template") return "Template message (AI was busy)";
    if (src === "edited") return "Edited by you";
    return src;
  }
  const isOwner = () => state.me?.workspace.role === "owner";

  // ---------- shell: sidebar, usage, banner ----------

  function renderShell() {
    const me = state.me;
    $("#acct-name").textContent = me.user.name || me.user.email;
    const ws = $("#ws-switch");
    if (me.workspaces.length > 1) {
      ws.innerHTML = `<label class="sr-only" for="ws-select">Workspace</label><select id="ws-select">${me.workspaces.map((w) =>
        `<option value="${w.id}" ${w.id === me.workspace.id ? "selected" : ""}>${esc(w.name)}</option>`).join("")}</select>`;
      $("#ws-select").addEventListener("change", async (e) => {
        try { await api("/api/workspaces/switch", { method: "POST", body: { id: Number(e.target.value) } }); location.hash = "#overview"; location.reload(); }
        catch (err) { fail(err); }
      });
    } else {
      ws.innerHTML = `<span class="ws-name" title="Workspace">${esc(me.workspace.name)}</span>`;
    }
    renderUsage(me.usage, me.plan);
    renderBanner();
  }

  function renderUsage(u, plan) {
    if (!u || !plan) return;
    $("#uc-plan").textContent = `${plan.name} plan`;
    $("#uc-num").textContent = `${num(u.leads_used)} / ${num(u.leads_limit)}`;
    const pct = Math.min(100, (u.leads_used / Math.max(1, u.leads_limit)) * 100);
    $("#uc-meter").style.width = `${pct}%`;
    $("#uc-meter").parentElement.classList.toggle("warn", pct >= 85);
    $("#uc-sub").textContent = pct >= 100 ? `New leads reset on ${u.resets_on}` : "new leads this month";
  }

  function renderBanner() {
    const b = $("#banner");
    if (state.me?.needs_verification) {
      b.className = "banner";
      b.innerHTML = `<p>Confirm your email to start searching. We sent a link to <b>${esc(state.me.user.email)}</b>.</p>
        <button class="btn btn-small btn-line" type="button" id="resend-verify">Resend link</button>`;
      b.hidden = false;
      $("#resend-verify").addEventListener("click", resendVerification);
    } else {
      b.hidden = true;
    }
  }

  async function resendVerification() {
    try {
      const r = await api("/verify/resend", { method: "POST" });
      if (r.verified) { state.me.needs_verification = false; renderBanner(); return toast("Your email is already confirmed."); }
      toast("Sent. Check your inbox and spam folder.");
    } catch (e) { fail(e); }
  }

  async function refreshStatus() {
    try {
      state.status = await api("/api/status");
    } catch (e) {
      return fail(e);
    }
    const s = state.status;
    $("#today-num").textContent = s.sent_today;
    $("#today-target").textContent = s.limits.daily_send_target;
    $("#today").classList.toggle("over", s.sent_today > s.limits.daily_send_target);
    $("#nav-leads").textContent = s.counts.total || "";
    $("#nav-send").textContent = (s.queue_size + s.followups_due) || "";
    renderUsage(s.usage, s.plan);
    if (state.me) { state.me.usage = s.usage; state.me.plan = s.plan; }
  }

  function closeMenu() {
    $("#side").classList.remove("open");
    $("#menu-btn").setAttribute("aria-expanded", "false");
  }

  // ---------- router ----------

  function parseHash() {
    let [name, qs] = location.hash.replace(/^#/, "").split("?");
    if (name === "history") name = "campaigns";
    return { name: VIEWS.includes(name) ? name : "overview", params: new URLSearchParams(qs || "") };
  }

  async function route() {
    const { name, params } = parseHash();
    state.view = name;
    $$(".view").forEach((v) => (v.hidden = v.id !== `view-${name}`));
    $$(".side-nav a").forEach((a) => {
      const on = a.dataset.tab === name;
      a.classList.toggle("active", on);
      if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
    closeDrawer();
    closeMenu();
    window.scrollTo(0, 0);
    await refreshStatus();
    if (name !== "welcome" && name !== "settings" && !state.settings) {
      try { state.settings = (await api("/api/settings")).settings; } catch { /* shown elsewhere */ }
    }
    if (name === "overview") loadOverview();
    if (name === "welcome") loadWelcome();
    if (name === "find") loadFind();
    if (name === "leads") {
      state.filters.search = params.get("search") || "";
      if (params.get("status") !== null) state.filters.status = params.get("status") || "";
      $("#l-status").value = state.filters.status;
      await loadLeads();
      if (params.get("lead")) openDrawer(Number(params.get("lead")));
    }
    if (name === "campaigns") loadHistory(Number(params.get("id")) || 0);
    if (name === "send") loadSend();
    if (name === "settings") loadSettings();
    if (name === "team") loadTeam();
    if (name === "billing") loadBilling(params);
    if (name === "account") loadAccount();
  }

  // ---------- overview ----------

  function greeting() {
    const h = new Date().getHours();
    return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
  }

  async function loadOverview() {
    const s = state.status;
    const me = state.me;
    let searches = [];
    try { searches = (await api("/api/searches")).searches.slice(0, 5); } catch (e) { fail(e); }
    const t = s.totals;
    const steps = [
      { done: !me.needs_verification, html: `<span class="st-text">Confirm your email address</span>${me.needs_verification ? `<button class="btn btn-small btn-line" type="button" data-ov="resend">Resend link</button>` : ""}` },
      { done: s.profile_ready && me.workspace.onboarded, html: `<span class="st-text">Set up your name, city and free offer</span><a class="btn btn-small btn-line" href="#welcome">Set up</a>` },
      { done: s.searches > 0, html: `<span class="st-text">Run your first search</span><a class="btn btn-small btn-line" href="#find">Find businesses</a>` },
      { done: t.contacted > 0, html: `<span class="st-text">Send your first message</span><a class="btn btn-small btn-line" href="#send">Start sending</a>` },
    ];
    const allDone = steps.every((x) => x.done);
    const days = [];
    for (let i = 13; i >= 0; i--) {
      const d = new Date(Date.now() - i * 86400000);
      const key = d.toLocaleDateString("en-CA");
      const h = s.history[key] || {};
      days.push({ label: d.getDate(), n: (h.sent || 0) + (h.followed_up || 0) });
    }
    const maxN = Math.max(1, ...days.map((d) => d.n));
    const total14 = days.reduce((a, d) => a + d.n, 0);
    const u = s.usage;
    const name = (me.user.name || "").split(" ")[0];

    $("#view-overview").innerHTML = `
      <div class="ov-head">
        <div><h1 class="display view-title">${esc(greeting())}${name ? `, ${esc(name)}` : ""}.</h1>
          <p>${s.queue_size ? `${num(s.queue_size)} message${s.queue_size === 1 ? " is" : "s are"} ready to send${s.followups_due ? ` and ${num(s.followups_due)} follow-up${s.followups_due === 1 ? " is" : "s are"} due` : ""}.` : "Find a fresh batch of businesses to contact."}</p></div>
        <div class="row-actions">${s.queue_size ? `<a class="btn btn-wa" href="#send">Start sending</a>` : ""}<a class="btn btn-ink" href="#find">Find businesses</a></div>
      </div>
      ${allDone ? "" : `<section class="card checklist" aria-label="Get started"><h2>Get started</h2><p>Four steps to your first reply.</p>
        <ol class="steps">${steps.map((x) => `<li class="${x.done ? "done" : ""}">${x.html}</li>`).join("")}</ol></section>`}
      <div class="tiles">
        <a class="card tile" href="#send"><div class="tile-label">Ready to send</div><div class="tile-num">${num(s.queue_size)}</div><div class="tile-sub">${num(s.followups_due)} follow-up${s.followups_due === 1 ? "" : "s"} due</div></a>
        <a class="card tile" href="#leads?status=sent"><div class="tile-label">Contacted</div><div class="tile-num">${num(t.contacted)}</div><div class="tile-sub">of ${num(t.leads)} leads</div></a>
        <a class="card tile" href="#leads?status=replied"><div class="tile-label">Replied</div><div class="tile-num good">${num(t.replied)}</div><div class="tile-sub">${t.reply_rate}% reply rate</div></a>
        <a class="card tile" href="#leads?status=won"><div class="tile-label">Won</div><div class="tile-num good">${num(t.won)}</div><div class="tile-sub">clients</div></a>
        <a class="card tile" href="#billing"><div class="tile-label">New leads left</div><div class="tile-num">${num(Math.max(0, u.leads_limit - u.leads_used))}</div><div class="tile-sub">resets ${esc(u.resets_on)}</div></a>
      </div>
      <div class="ov-grid">
        <section class="card panel"><h2 class="panel-title">Messages sent, last 14 days <span class="muted">${num(total14)} total</span></h2>
          <div class="bars" role="img" aria-label="${total14} messages sent in the last 14 days">${days.map((d) =>
            `<div title="${d.n} sent"><span class="${d.n ? "" : "zero"}" style="height:${d.n ? Math.max(6, (d.n / maxN) * 100) : 2}%"></span><small>${d.label}</small></div>`).join("")}</div>
          <div class="bars-legend"><span>Daily target: ${s.limits.daily_send_target}</span><span>Today: ${s.sent_today}</span></div></section>
        <section class="card panel"><h2 class="panel-title">Recent campaigns <a href="#campaigns">See all</a></h2>
          ${searches.length ? searches.map((x) => `<a class="h-row" style="grid-template-columns:1fr auto;padding:10px 0" href="#campaigns?id=${x.id}">
            <span><span class="h-what" style="font-size:15px">${esc(x.category)}</span><span class="h-where">${esc(searchWhere(x).trim() || "Anywhere")} · ${esc(shortDate(x.created_at))}</span></span>
            <span class="reg-stat">${x.new_leads} new</span></a>`).join("") : `<p class="muted" style="margin:0">No searches yet. <a href="#find">Run your first one</a>.</p>`}
        </section>
      </div>`;
    $("#view-overview").querySelector('[data-ov="resend"]')?.addEventListener("click", resendVerification);
  }

  // ---------- welcome / onboarding ----------

  function languageOptions(select, current) {
    const allowed = state.me.plan.languages;
    select.innerHTML = ["English", "Hinglish", "Hindi"].map((l) =>
      `<option value="${l}" ${l === current ? "selected" : ""} ${allowed.includes(l) ? "" : "disabled"}>${l}${allowed.includes(l) ? "" : " (paid plans)"}</option>`).join("");
  }

  async function loadWelcome() {
    let data;
    try { data = await api("/api/settings"); } catch (e) { return fail(e); }
    const s = data.settings;
    for (const f of ["my_name", "my_city", "my_services", "offer", "portfolio_link"]) $(`#w-${f}`).value = s[f] || "";
    languageOptions($("#w-language"), s.language);
  }

  async function saveWelcome(e) {
    e.preventDefault();
    const body = {};
    for (const f of ["my_name", "my_city", "my_services", "offer", "portfolio_link", "language"]) body[f] = $(`#w-${f}`).value;
    if (!body.my_name.trim()) return toast("Add your name. It goes into every message.", true);
    try {
      state.settings = (await api("/api/settings", { method: "POST", body })).settings;
      await api("/api/onboarding/done", { method: "POST" });
      state.me.workspace.onboarded = true;
      location.hash = "#find";
      toast("Saved. Now pick a business type and a place.");
    } catch (err) { fail(err); }
  }

  // ---------- find ----------

  function renderIdeas() {
    $("#ideas").innerHTML = IDEAS.map((i) => `<button type="button" class="idea">${esc(i)}</button>`).join("");
    $("#category-ideas").innerHTML = IDEAS.map((i) => `<option value="${esc(i)}">`).join("");
    $("#ideas").addEventListener("click", (e) => {
      const b = e.target.closest(".idea");
      if (!b) return;
      $("#f-category").value = b.textContent;
      fitSlot($("#f-category"));
      updateFindHint();
      if (!$("#f-location").value) $("#f-location").focus();
    });
  }

  const measure = document.createElement("canvas").getContext("2d");
  function fitSlot(input) {
    const cs = getComputedStyle(input);
    measure.font = `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
    const w = measure.measureText(input.value || input.placeholder || "").width;
    input.parentElement.style.setProperty("--w", `${Math.ceil(w + parseFloat(cs.fontSize) * 0.7)}px`);
  }
  const fitAllSlots = () => $$(".slot input").forEach(fitSlot);

  function updateFindHint() {
    const s = state.status;
    if (!s) return;
    const plan = s.plan;
    const left = Math.max(0, s.usage.leads_limit - s.usage.leads_used);
    const wanted = Math.max(1, parseInt($("#f-wanted").value || "20", 10));
    const capped = Math.min(wanted, plan.max_per_search, left);
    $("#f-wanted").max = String(Math.min(plan.max_per_search, Math.max(1, left)));
    let html;
    if (state.me.needs_verification) html = `<span class="warn">Confirm your email to start searching.</span>`;
    else if (left <= 0) html = `<span class="warn">You've used this month's ${num(s.usage.leads_limit)} new leads.</span> They reset on ${esc(s.usage.resets_on)}. <a href="#billing">Upgrade</a> to keep going.`;
    else {
      const place = state.mode === "exact" ? (state.placeLabel || "the chosen spot") : ($("#f-location").value.trim() || "the location");
      html = `Looks for up to <b>${capped}</b> new businesses in ${esc(place)}. You have <b>${num(left)}</b> new leads left this month. Businesses already in your list are skipped and never counted.`;
      if (wanted > plan.max_per_search) html += ` The ${esc(plan.name)} plan allows ${plan.max_per_search} per search.`;
    }
    $("#find-hint").innerHTML = html;
  }

  async function loadFind() {
    if (!$("#f-location").value && state.settings?.my_city && state.mode === "city") {
      $("#f-location").value = state.settings.my_city;
      fitSlot($("#f-location"));
    }
    updateFindHint();
    let data;
    try { data = await api("/api/searches"); } catch (e) { return fail(e); }
    renderSearches(data.searches.slice(0, 5));
    const wanted = Number(parseHash().params.get("search")) || 0;
    if (data.active) watchSearch(data.active);
    else if (!wanted && !state.pollTimer && data.searches[0] && Date.now() - new Date(data.searches[0].created_at).getTime() < 15 * 60000) {
      renderJob(data.searches[0]);
    }
    const show = wanted || data.active || (data.searches.find((x) => x.new_leads) || {}).id;
    if (show) loadResults(show, data.searches.find((x) => x.id === show));
    else $("#results").hidden = true;
    if (state.mode === "exact") setTimeout(() => state.map?.invalidateSize(), 50);
  }

  // exact area: map, radius, pincode, place lookup
  function setMode(mode) {
    state.mode = mode;
    $$(".seg").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mode === mode)));
    $("#area-exact").hidden = mode !== "exact";
    $("#f-in-word").textContent = mode === "exact" ? "near" : "in";
    $("#f-location").placeholder = mode === "exact" ? "Hansi Gate, Bhiwani" : "Kolkata";
    if (mode === "exact") ensureMap();
    updateFindHint();
  }

  function ensureMap() {
    if (!window.L) return;
    if (state.map) { setTimeout(() => state.map.invalidateSize(), 30); return; }
    state.map = L.map("find-map", { scrollWheelZoom: false }).setView([22.6, 79.0], 5);
    L.tileLayer(state.me.map.tiles, { maxZoom: 19, attribution: state.me.map.attribution }).addTo(state.map);
    state.map.on("click", async (e) => {
      setCenter(e.latlng.lat, e.latlng.lng, "");
      try {
        const r = await api(`/api/reverse?lat=${e.latlng.lat}&lng=${e.latlng.lng}`);
        setCenter(e.latlng.lat, e.latlng.lng, r.label, r.postcode);
      } catch { /* label stays as coordinates */ }
    });
  }

  function setCenter(lat, lng, label, postcode) {
    state.center = { lat, lng };
    state.placeLabel = label || `${lat.toFixed(4)}, ${lng.toFixed(4)}`;
    if (label) { $("#f-location").value = label.split(",").slice(0, 2).join(","); fitSlot($("#f-location")); }
    const ll = [lat, lng];
    if (!state.marker) {
      state.marker = L.circleMarker(ll, { radius: 6, color: "#fff", weight: 2, fillColor: "#D9431E", fillOpacity: 1 }).addTo(state.map);
      state.circle = L.circle(ll, { radius: state.radius * 1000, color: "#D9431E", weight: 1.5, fillColor: "#D9431E", fillOpacity: 0.07 }).addTo(state.map);
    } else {
      state.marker.setLatLng(ll);
      state.circle.setLatLng(ll);
    }
    state.map.fitBounds(state.circle.getBounds(), { padding: [20, 20] });
    $("#area-place").textContent = `Centre: ${state.placeLabel}${postcode ? ` (pincode ${postcode})` : ""}`;
    updateFindHint();
  }

  function setRadius(r) {
    state.radius = r;
    $("#f-radius-out").textContent = `${r} km`;
    if (state.circle) { state.circle.setRadius(r * 1000); state.map.fitBounds(state.circle.getBounds(), { padding: [20, 20] }); }
  }

  let placeResults = [];
  const lookupPlace = debounce(async (q) => {
    const list = $("#place-list");
    if (state.mode !== "exact" || q.length < 3) { list.hidden = true; return; }
    try {
      const near = state.center ? `&lat=${state.center.lat}&lng=${state.center.lng}` : "";
      placeResults = (await api(`/api/geocode?q=${encodeURIComponent(q)}${near}`)).results;
    } catch { placeResults = []; }
    list.innerHTML = placeResults.length
      ? placeResults.map((p, i) => `<li role="option" data-i="${i}" aria-selected="false">${esc(p.label.split(",")[0])}<small>${esc(p.label)}</small></li>`).join("")
      : `<li class="empty-row">No places found. Try a nearby landmark or click the map.</li>`;
    list.hidden = false;
  }, 300);

  function pickPlace(i) {
    const p = placeResults[i];
    if (!p) return;
    $("#place-list").hidden = true;
    ensureMap();
    setCenter(p.lat, p.lng, p.label, p.postcode);
  }

  // results table
  async function loadResults(searchId, search) {
    let leads;
    try {
      leads = (await api(`/api/leads?search=${searchId}&sort=newest`)).leads.reverse();
      search = search || (await api(`/api/searches/${searchId}`));
    } catch (e) { return fail(e); }
    state.resultsSearch = searchId;
    renderResults(leads, search);
  }

  const placeText = (l) => (l.address || "").replace(/,?\s*India$/i, "").trim() || "No address listed";

  function renderResults(leads, search) {
    const box = $("#results");
    if (!search) return;
    const running = search.status === "running" || search.status === "queued";
    if (!leads.length && !running) { box.hidden = true; return; }
    box.hidden = false;
    $("#results-title").textContent = `${search.category}${searchWhere(search)}`;
    const sentCount = leads.filter((l) => l.status !== "new").length;
    $("#results-sub").textContent = running
      ? `${leads.length} ready so far. More appear as each website is checked.`
      : `${leads.length} businesses, ${sentCount} contacted. Tap "Open chat" to send in WhatsApp, then mark it sent.`;
    $("#results-export").href = `/api/export?search=${search.id}&sort=newest`;
    const rows = leads.map((l) => {
      const sent = l.status !== "new";
      return `<tr data-id="${l.id}" class="${sent ? "is-sent" : ""}">
        <td class="r-biz"><div class="biz-name">${esc(l.short_name || l.name)}</div>
          ${l.rating ? `<div class="r-rating">${esc(l.rating)} ★ from ${esc(l.reviews)} reviews</div>` : ""}${stamp(l.site_type)}</td>
        <td class="r-loc" data-label="Location">${esc(placeText(l))}${l.distance_km != null ? ` <span class="when">${esc(l.distance_km)} km away</span>` : ""}</td>
        <td class="r-phone" data-label="Phone">${esc(l.phone || "")}${l.likely_mobile === 0 ? "<small>Landline, may not have WhatsApp</small>" : ""}</td>
        <td data-label="Outreach message"><div class="r-msg">${esc(l.message || "No message (website looks fine)")}</div>
          <div class="r-msg-tools"><button class="btn-text" type="button" data-r="copy">Copy</button>
            <button class="btn-text" type="button" data-r="expand">Show all</button><button class="btn-text" type="button" data-r="edit">Edit</button></div></td>
        <td><div class="r-wa">${l.wa_link ? `<a class="btn btn-wa btn-small" href="${esc(l.wa_link)}" target="_blank" rel="noopener" data-r="open">Open chat</a>
          ${sent ? `<span class="r-sent">${esc(STATUS[l.status] || "Sent")}</span>` : `<button class="btn btn-line btn-small" type="button" data-r="sent">Mark sent</button>`}` : "No phone"}</div></td>
      </tr>`;
    }).join("");
    const pending = running ? `<tr class="r-pending"><td colspan="5">Checking the next website and writing its message…</td></tr>` : "";
    $("#results-body").innerHTML = rows + pending;
    $$("#results-body .r-msg").forEach((m) => {
      if (m.scrollHeight <= m.clientHeight + 2) m.parentElement.querySelector('[data-r="expand"]').hidden = true;
    });
  }

  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); toast("Message copied."); }
    catch { toast("Couldn't copy. Select the text and copy it by hand.", true); }
  }

  async function onResultsClick(e) {
    const b = e.target.closest("[data-r]");
    if (!b) return;
    const tr = b.closest("tr");
    const id = Number(tr.dataset.id);
    const msg = tr.querySelector(".r-msg");
    const action = b.dataset.r;
    if (action === "copy") copyText(msg.textContent);
    else if (action === "expand") { const open = msg.classList.toggle("open"); b.textContent = open ? "Show less" : "Show all"; }
    else if (action === "edit") openDrawer(id);
    else if (action === "open") { const btn = tr.querySelector('[data-r="sent"]'); if (btn) btn.classList.replace("btn-line", "btn-ink"); }
    else if (action === "sent") { if (await markLead(id, "sent")) loadResults(state.resultsSearch); }
  }

  const STATUS_LABEL = { done: "Done", running: "Running", queued: "Starting", failed: "Failed", stopped: "Stopped" };

  function renderSearches(list) {
    const box = $("#searches");
    if (!list.length) { box.innerHTML = `<p class="empty-line">No searches yet. Your first one will be listed here.</p>`; return; }
    box.innerHTML = list.map((s) => `<div class="reg-row">
        <span class="reg-date">${esc(shortDate(s.created_at))}</span>
        <span class="reg-query">${esc(s.category)}${esc(searchWhere(s))}<small>${esc(STATUS_LABEL[s.status] || s.status)}${s.error ? ": " + esc(s.error) : ""}</small></span>
        <span class="reg-stat">${s.new_leads} new</span>
        ${s.new_leads ? `<a class="btn btn-line btn-small" href="#campaigns?id=${s.id}">Open</a>` : "<span></span>"}
      </div>`).join("");
  }

  function renderJob(s) {
    $("#job").hidden = false;
    const running = s.status === "running" || s.status === "queued";
    $("#job-title").textContent = running ? `Finding ${s.category}${searchWhere(s)}` : `${s.category}${searchWhere(s)}`;
    $("#job-stage").textContent = s.stage || "Starting";
    const bar = $("#job-bar");
    const pct = s.total ? Math.round((s.done / s.total) * 100) : 0;
    bar.classList.toggle("indeterminate", running && !s.total);
    $("#job-fill").style.width = running && !s.total ? "" : `${s.status === "done" ? 100 : pct}%`;
    bar.setAttribute("aria-valuenow", String(pct));
    $("#job-log").innerHTML = (s.log || []).slice().reverse().map((l) =>
      `<li><time>${esc(new Date(l.t).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" }))}</time><span>${esc(l.msg)}</span></li>`).join("");
    $("#job-stop").hidden = !running;
    $("#job-stop").dataset.id = s.id;
    $("#find-btn").disabled = running;
  }

  function watchSearch(id) {
    clearInterval(state.pollTimer);
    const tick = async () => {
      let s;
      try { s = await api(`/api/searches/${id}`); } catch { return; }
      if (state.view === "find") {
        renderJob(s);
        if (s.new_leads !== state.lastResultCount || s.status !== "running") {
          state.lastResultCount = s.new_leads;
          loadResults(id, s);
        }
      }
      if (s.status !== "running" && s.status !== "queued") {
        clearInterval(state.pollTimer);
        state.pollTimer = null;
        $("#find-btn").disabled = false;
        await refreshStatus();
        if (state.view === "find") {
          renderSearches((await api("/api/searches")).searches.slice(0, 5));
          updateFindHint();
        }
        if (s.status === "done") toast(`${s.new_leads} new leads ready.`, false, s.new_leads ? { href: "#send", text: "Start sending" } : null);
        if (s.status === "failed") toast(s.error || "The search failed.", true);
      }
    };
    tick();
    state.pollTimer = setInterval(tick, 2000);
  }

  async function submitFind(e) {
    e.preventDefault();
    const body = { category: $("#f-category").value.trim(), wanted: parseInt($("#f-wanted").value || "20", 10) };
    if (state.mode === "exact") {
      if (!state.center) return toast("Choose a spot: search a place or click the map.", true);
      Object.assign(body, { lat: state.center.lat, lng: state.center.lng, radius_km: state.radius,
        pincode: $("#f-pincode").value.trim(), place_label: state.placeLabel });
    } else {
      body.areas = $("#f-location").value.trim();
    }
    $("#find-btn").disabled = true;
    try {
      const r = await api("/api/searches", { method: "POST", body });
      if (r.note) toast(r.note);
      $("#job-log").innerHTML = "";
      state.lastResultCount = -1;
      $("#results-body").innerHTML = "";
      watchSearch(r.id);
    } catch (err) {
      $("#find-btn").disabled = false;
      fail(err);
    }
  }

  function searchWhere(s) {
    if (s.radius_km && (s.place_label || (s.areas || []).length)) {
      const pin = s.pincode ? `, pincode ${s.pincode}` : "";
      return ` within ${s.radius_km} km of ${(s.place_label || s.areas[0]).split(",").slice(0, 2).join(",")}${pin}`;
    }
    return (s.areas || []).length ? ` in ${s.areas.join(", ")}` : "";
  }

  const PIN_COLORS = { new: "#17171A", sent: "#128C4A", followed_up: "#128C4A", replied: "#128C4A", won: "#128C4A", no: "#9A9BA3", skipped: "#9A9BA3" };

  function showPins(map, leads, layer) {
    const pts = [];
    leads.filter((l) => l.lat != null).forEach((l) => {
      const m = L.circleMarker([l.lat, l.lng], { radius: 7, color: "#fff", weight: 2, fillColor: PIN_COLORS[l.status] || "#17171A", fillOpacity: l.status === "new" ? 0.9 : 1 });
      const chat = safeUrl(l.wa_link) ? `<a class="pop-link" href="${esc(l.wa_link)}" target="_blank" rel="noopener">Open chat</a>` : "";
      m.bindPopup(`<span class="pop-name">${esc(l.short_name || l.name)}</span>${esc(STATUS[l.status] || "")}<br>${chat}`);
      m.addTo(layer);
      pts.push([l.lat, l.lng]);
    });
    if (pts.length) map.fitBounds(pts, { padding: [24, 24], maxZoom: 15 });
  }

  // ---------- campaigns (history) ----------

  async function loadHistory(id) {
    $("#history-list-view").hidden = Boolean(id);
    $("#history-detail").hidden = !id;
    if (id) return loadHistoryDetail(id);
    let data;
    try { data = await api("/api/history"); } catch (e) { return fail(e); }
    state.historyAll = data.searches;
    renderHistoryList();
  }

  function renderHistoryList() {
    const q = state.historyQ.toLowerCase();
    const list = (state.historyAll || []).filter((s) => !q || `${s.category} ${s.place_label} ${s.areas.join(" ")} ${s.pincode}`.toLowerCase().includes(q));
    const box = $("#history-list");
    if (!list.length) {
      box.innerHTML = state.historyAll?.length
        ? `<div class="empty"><h2>No campaign matches "${esc(state.historyQ)}"</h2><p>Try a business type or a place name.</p></div>`
        : `<div class="empty"><h2>No campaigns yet</h2><p>Every search you run is saved here with its businesses, messages and replies.</p><a class="btn btn-ink" href="#find">Find businesses</a></div>`;
      return;
    }
    box.innerHTML = list.map((s) => `
      <a class="h-row" href="#campaigns?id=${s.id}">
        <span class="h-date">${esc(shortDate(s.created_at))}</span>
        <span><span class="h-what">${esc(s.category)}</span><span class="h-where">${esc(searchWhere(s).trim() || "Anywhere")}</span></span>
        <span class="tallies">
          <span class="tally"><b>${s.total}</b><span>found</span></span><span class="tally"><b>${s.contacted}</b><span>contacted</span></span>
          <span class="tally ${s.replied ? "good" : ""}"><b>${s.replied}</b><span>replied</span></span><span class="tally ${s.won ? "good" : ""}"><b>${s.won}</b><span>won</span></span>
        </span></a>`).join("");
  }

  async function loadHistoryDetail(id) {
    let search, leads, stats;
    try {
      [search, leads, stats] = await Promise.all([
        api(`/api/searches/${id}`),
        api(`/api/leads?search=${id}&sort=newest`).then((d) => d.leads.reverse()),
        api("/api/history").then((d) => d.searches.find((x) => x.id === id) || {}),
      ]);
    } catch (e) {
      $("#history-detail").innerHTML = `<div class="empty card"><h2>This campaign isn't available</h2><p>${esc(e.message)}</p><a class="btn btn-ink" href="#campaigns">Back to campaigns</a></div>`;
      return;
    }
    state.historySearch = search;
    state.historyLeads = leads;
    const f = state.historyFilter;
    const shown = f ? leads.filter((l) => (f === "contacted" ? !["new", "skipped"].includes(l.status) : l.status === f)) : leads;
    const chips = [["", "All", leads.length], ["new", "Not contacted", leads.filter((l) => l.status === "new").length],
      ["sent", "Sent, no reply", leads.filter((l) => ["sent", "followed_up"].includes(l.status)).length],
      ["replied", "Replied", leads.filter((l) => l.status === "replied").length], ["won", "Won", stats.won || 0], ["no", "Not interested", stats.declined || 0]];
    $("#history-detail").innerHTML = `
      <a class="btn-text hd-back" href="#campaigns">All campaigns</a>
      <div class="hd-head">
        <div><h1 class="hd-title">${esc(search.category)}${esc(searchWhere(search))}</h1>
          <p class="hd-sub">Searched ${esc(shortDate(search.created_at))}.</p></div>
        <div class="hd-actions">
          <a class="btn btn-line" href="/api/export?search=${id}&sort=newest">Download Excel</a>
          <button class="btn btn-line" type="button" data-h="again">Search again for more</button>
          <button class="btn btn-danger" type="button" data-h="delete">Delete</button>
        </div>
      </div>
      <div class="hd-stats card">
        <span class="tally"><b>${stats.total || 0}</b><span>found</span></span>
        <span class="tally"><b>${stats.no_site || 0}</b><span>without a proper website</span></span>
        <span class="tally"><b>${stats.contacted || 0}</b><span>contacted</span></span>
        <span class="tally good"><b>${stats.replied || 0}</b><span>replied</span></span>
        <span class="tally good"><b>${stats.won || 0}</b><span>won</span></span>
        <span class="tally"><b>${stats.declined || 0}</b><span>not interested</span></span>
      </div>
      ${window.L && leads.some((l) => l.lat != null) ? `<div id="hd-map" class="map hd-map" aria-label="Map of these businesses"></div>` : ""}
      <div class="chips type-row" role="group" aria-label="Filter by outcome">
        ${chips.map(([k, label, n]) => `<button type="button" class="chip" data-hf="${k}" aria-pressed="${f === k}">${esc(label)}<span class="n">${n}</span></button>`).join("")}
      </div>
      <div class="ledger-wrap">
        <table class="ledger history-table cards-table">
          <thead><tr><th scope="col" style="width:18%">Business</th><th scope="col" style="width:11%">Phone</th><th scope="col">Outreach message</th>
            <th scope="col" style="width:14%">Status</th><th scope="col" style="width:20%">Their reply</th><th scope="col" style="width:11%">WhatsApp</th></tr></thead>
          <tbody id="history-body">${shown.map(historyRow).join("") || `<tr><td colspan="6" class="empty">No businesses with this outcome yet.</td></tr>`}</tbody>
        </table>
      </div>`;
    $$("#history-body .r-msg").forEach((m) => {
      if (m.scrollHeight <= m.clientHeight + 2) m.parentElement.querySelector('[data-r="expand"]').hidden = true;
    });
    if ($("#hd-map")) {
      const map = L.map("hd-map", { scrollWheelZoom: false });
      L.tileLayer(state.me.map.tiles, { maxZoom: 19, attribution: state.me.map.attribution }).addTo(map);
      if (search.center_lat != null) {
        L.circle([search.center_lat, search.center_lng], { radius: (search.radius_km || 1) * 1000, color: "#D9431E", weight: 1.5, fillColor: "#D9431E", fillOpacity: 0.06 }).addTo(map);
      }
      showPins(map, leads, L.layerGroup().addTo(map));
    }
  }

  function historyRow(l) {
    const when = l.replied_at ? `Replied ${shortDate(l.replied_at)}` : l.sent_at ? `Sent ${shortDate(l.sent_at)}` : "";
    const opts = Object.keys(STATUS).map((k) => `<option value="${k}" ${l.status === k ? "selected" : ""}>${esc(STATUS[k])}</option>`).join("");
    return `<tr data-id="${l.id}" class="${l.status !== "new" ? "is-sent" : ""}">
      <td class="r-biz"><div class="biz-name">${esc(l.short_name || l.name)}</div><div class="r-rating">${esc(placeText(l))}</div>${stamp(l.site_type)}</td>
      <td class="r-phone" data-label="Phone">${esc(l.phone || "")}</td>
      <td data-label="Outreach message"><div class="r-msg">${esc(l.message || "")}</div>
        <div class="r-msg-tools"><button class="btn-text" type="button" data-r="copy">Copy</button><button class="btn-text" type="button" data-r="expand">Show all</button>
          <button class="btn-text" type="button" data-r="edit">Details</button></div></td>
      <td data-label="Status"><label class="sr-only" for="st-${l.id}">Status</label>
        <select class="status-select" id="st-${l.id}" data-v="${esc(l.status)}">${opts}</select>${when ? `<span class="when">${esc(when)}</span>` : ""}</td>
      <td data-label="Their reply"><label class="sr-only" for="rp-${l.id}">What they replied</label>
        <textarea class="reply-box" id="rp-${l.id}" placeholder="Paste or note what they said">${esc(l.reply_text || "")}</textarea></td>
      <td><div class="r-wa">${l.wa_link ? `<a class="btn btn-wa btn-small" href="${esc(l.wa_link)}" target="_blank" rel="noopener">Open chat</a>` : "No phone"}</div></td>
    </tr>`;
  }

  const fieldTimers = {};
  function saveField(id, field, value, ms = 600) {
    const key = `${id}:${field}`;
    clearTimeout(fieldTimers[key]);
    fieldTimers[key] = setTimeout(async () => {
      try { await api(`/api/leads/${id}`, { method: "PATCH", body: { [field]: value } }); } catch (e) { fail(e); }
    }, ms);
  }

  async function onHistoryClick(e) {
    const chip = e.target.closest("[data-hf]");
    if (chip) { state.historyFilter = chip.dataset.hf; return loadHistoryDetail(state.historySearch.id); }
    const h = e.target.closest("[data-h]");
    if (h && h.dataset.h === "again") return searchAgain(state.historySearch);
    if (h && h.dataset.h === "delete") {
      const n = state.historyLeads.length;
      if (!confirm(`Delete this campaign and its ${n} businesses? Their numbers can then come up again in new searches. This can't be undone.`)) return;
      try { await api(`/api/searches/${state.historySearch.id}?leads=1`, { method: "DELETE" }); } catch (err) { return fail(err); }
      toast("Campaign deleted.");
      location.hash = "#campaigns";
      return;
    }
    const r = e.target.closest("[data-r]");
    if (!r) return;
    const tr = r.closest("tr");
    const msg = tr.querySelector(".r-msg");
    if (r.dataset.r === "copy") copyText(msg.textContent);
    else if (r.dataset.r === "expand") { const open = msg.classList.toggle("open"); r.textContent = open ? "Show less" : "Show all"; }
    else if (r.dataset.r === "edit") openDrawer(Number(tr.dataset.id));
  }

  async function onHistoryChange(e) {
    const tr = e.target.closest("tr[data-id]");
    if (!tr) return;
    const id = Number(tr.dataset.id);
    if (e.target.matches(".status-select")) {
      e.target.dataset.v = e.target.value;
      if (await markLead(id, e.target.value)) loadHistoryDetail(state.historySearch.id);
    }
    if (e.target.matches(".reply-box")) {
      clearTimeout(fieldTimers[`${id}:reply_text`]);
      await api(`/api/leads/${id}`, { method: "PATCH", body: { reply_text: e.target.value } }).catch(fail);
      const sel = tr.querySelector(".status-select");
      if (e.target.value.trim() && ["new", "sent", "followed_up"].includes(sel.value)) {
        if (await markLead(id, "replied")) loadHistoryDetail(state.historySearch.id);
      } else toast("Reply saved.");
    }
  }

  function searchAgain(s) {
    $("#f-category").value = s.category;
    if (s.center_lat != null) {
      setMode("exact");
      setRadius(s.radius_km || 2);
      $("#f-radius").value = s.radius_km || 2;
      $("#f-pincode").value = s.pincode || "";
      setTimeout(() => setCenter(s.center_lat, s.center_lng, s.place_label), 120);
    } else {
      setMode("city");
      $("#f-location").value = s.areas.join("; ");
    }
    location.hash = "#find";
    setTimeout(() => { fitAllSlots(); updateFindHint(); toast("Details filled in. Businesses you already have are skipped automatically."); }, 200);
  }

  // ---------- leads ----------

  function renderTypeChips() {
    const counts = state.status?.counts.type || {};
    const total = state.status?.counts.total || 0;
    const chips = [["", "All", total], ...Object.entries(TYPES).map(([k, v]) => [k, v, counts[k] || 0])];
    $("#l-types").innerHTML = chips.map(([k, label, n]) =>
      `<button type="button" class="chip" data-type="${k}" aria-pressed="${state.filters.type === k}">${esc(label)}<span class="n">${n}</span></button>`).join("");
  }

  function leadsQuery() {
    const f = state.filters;
    const p = new URLSearchParams();
    if (f.type) p.set("type", f.type);
    if (f.status) p.set("status", f.status);
    if (f.q) p.set("q", f.q);
    if (f.search) p.set("search", f.search);
    p.set("sort", f.sort);
    return p.toString();
  }

  async function loadLeads() {
    renderTypeChips();
    const qs = leadsQuery();
    $("#l-export").href = `/api/export?${qs}`;
    const note = $("#l-search-note");
    note.hidden = !state.filters.search;
    note.innerHTML = state.filters.search ? `Showing leads from one campaign. <button class="btn-text" id="l-clear-search" type="button">Show all leads</button>` : "";
    try { state.leads = (await api(`/api/leads?${qs}`)).leads; } catch (e) { return fail(e); }
    renderLedger();
  }

  function renderLedger() {
    const body = $("#ledger-body");
    const empty = $("#ledger-empty");
    if (!state.leads.length) {
      body.innerHTML = "";
      $("#ledger").hidden = true;
      empty.hidden = false;
      const anyFilter = state.filters.type || state.filters.status || state.filters.q || state.filters.search;
      empty.innerHTML = anyFilter
        ? `<h2>Nothing matches these filters</h2><p>Try a different website status or clear the search box.</p>`
        : `<h2>No leads yet</h2><p>Run a search and the businesses it finds will be listed here, best first.</p><a class="btn btn-ink" href="#find">Find businesses</a>`;
      return;
    }
    $("#ledger").hidden = false;
    $("#ledger").classList.add("cards-table");
    empty.hidden = true;
    body.innerHTML = state.leads.map((l) => {
      const pri = l.priority_label.toLowerCase();
      const firstIssue = (l.issues || [])[0];
      const due = l.followup_due ? `<span class="due">Follow-up due</span>` : "";
      const when = l.status === "sent" && l.sent_at ? `<span class="biz-sub">${esc(daysAgo(l.sent_at))}</span>` : "";
      return `<tr data-id="${l.id}" tabindex="0" class="${state.drawerLead?.id === l.id ? "selected" : ""}">
        <td data-label="Priority"><div class="pri ${pri}"><span class="pri-bar"><span style="width:${l.priority}%"></span></span>${esc(l.priority_label)}</div></td>
        <td><div class="biz-name">${esc(l.name)}</div><div class="biz-sub">${esc([l.category, area(l.address)].filter(Boolean).join(", "))}</div></td>
        <td data-label="Website">${stamp(l.site_type)}${firstIssue && l.site_type !== "none" ? `<div class="issue-mini">${esc(firstIssue)}</div>` : ""}</td>
        <td class="c-num" data-label="Google">${l.rating ? `<span class="rating">${esc(l.rating)} ★<small>${esc(l.reviews)} reviews</small></span>` : `<span class="biz-sub">No rating</span>`}</td>
        <td data-label="Status"><span class="status status-${esc(l.status)}">${esc(STATUS[l.status] || l.status)}</span>${due}${when}</td>
      </tr>`;
    }).join("");
  }

  // ---------- drawer ----------

  async function openDrawer(id) {
    let lead;
    try { lead = await api(`/api/leads/${id}`); } catch (e) { return fail(e); }
    state.drawerLead = lead;
    renderDrawer();
    $("#drawer").hidden = false;
    $("#scrim").hidden = false;
    $$("#ledger-body tr").forEach((tr) => tr.classList.toggle("selected", Number(tr.dataset.id) === id));
    $(".d-close")?.focus();
  }

  function closeDrawer() {
    $("#drawer").hidden = true;
    $("#scrim").hidden = true;
    state.drawerLead = null;
    $$("#ledger-body tr.selected").forEach((tr) => tr.classList.remove("selected"));
  }

  function renderDrawer() {
    const l = state.drawerLead;
    if (!l) return;
    const landline = l.likely_mobile === 0 ? `<p class="warn-line">This looks like a landline, which usually isn't on WhatsApp. Try calling instead.</p>` : "";
    const check = (l.tech_notes || []).some((n) => n.includes("by hand"))
      ? `<p class="warn-line">Open the website yourself before mentioning this. Some sites block automated checks.</p>` : "";
    const followup = ["sent", "followed_up"].includes(l.status) ? `
      <section class="d-section">
        <h3>Follow-up ${l.followup_due ? `<span class="due">Due now</span>` : l.sent_at ? `<span class="biz-sub">First message sent ${esc(daysAgo(l.sent_at))}</span>` : ""}</h3>
        <textarea class="msg-box" id="d-followup" aria-label="Follow-up message" style="min-height:110px">${esc(l.followup_message)}</textarea>
        <div class="actions"><button class="btn btn-wa-line" type="button" id="d-open-fu">Open follow-up in WhatsApp</button>
          <button class="btn btn-line" type="button" data-mark="followed_up">Mark followed up</button></div>
      </section>` : "";
    $("#drawer-inner").innerHTML = `
      <div class="d-top">
        <div><h2 class="d-name">${esc(l.name)}</h2><p class="d-sub">${esc(l.category || "Business")}${l.rating ? `, ${esc(l.rating)} ★ from ${esc(l.reviews)} reviews` : ""}</p></div>
        <button class="d-close" type="button" aria-label="Close details">&times;</button>
      </div>
      <dl class="d-facts">
        <dt>Phone</dt><dd>${esc(l.phone || "None")}</dd>
        <dt>Address</dt><dd>${esc(l.address || "None")}</dd>
        <dt>Website</dt><dd>${safeUrl(l.website) ? `<a href="${esc(safeUrl(l.website))}" target="_blank" rel="noopener nofollow">${esc(l.website)}</a>` : esc(l.website || "None on Google Maps")}</dd>
        <dt>Google Maps</dt><dd>${safeUrl(l.maps_url) ? `<a href="${esc(safeUrl(l.maps_url))}" target="_blank" rel="noopener">Open listing</a>` : "None"}</dd>
        <dt>Priority</dt><dd>${esc(l.priority_label)} (${esc(l.priority)} of 100)</dd>
      </dl>
      ${landline}
      <section class="d-section">
        <h3>Website check ${stamp(l.site_type)}</h3>
        ${(l.issues || []).length ? `<ul class="issues">${l.issues.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>` : `<p class="biz-sub">${l.site_type === "none" ? "No website listed on Google Maps." : "No problems found."}</p>`}
        ${(l.tech_notes || []).length ? `<ul class="notes-for-you" aria-label="Notes for you">${l.tech_notes.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>` : ""}
        ${l.speed_score != null ? `<p class="biz-sub">Google mobile speed score: ${esc(l.speed_score)} of 100</p>` : ""}
        ${check}
        ${l.website ? `<div class="actions"><button class="btn btn-line btn-small" type="button" id="d-reaudit">Check the website again</button></div>` : ""}
      </section>
      <section class="d-section">
        <h3>First message</h3>
        <textarea class="msg-box" id="d-message" aria-label="Outreach message">${esc(l.message)}</textarea>
        <div class="msg-meta"><span id="d-source">${esc(sourceLabel(l.message_source))}</span><span id="d-saved"></span></div>
        <div class="actions"><button class="btn btn-wa" type="button" id="d-open">Open in WhatsApp</button>
          <button class="btn btn-line" type="button" id="d-redraft">Rewrite with AI</button></div>
        <div class="sent-confirm" id="d-confirm" hidden><p>Did you send it in WhatsApp?</p>
          <button class="btn btn-ink btn-small" type="button" data-mark="sent">Yes, mark as sent</button></div>
      </section>
      ${followup}
      <section class="d-section">
        <h3>Status</h3>
        <div class="status-row">${["new", "sent", "replied", "won", "no", "skipped"].map((k) =>
          `<button class="btn btn-line btn-small" type="button" data-mark="${k}" aria-pressed="${l.status === k}">${esc(STATUS[k])}</button>`).join("")}</div>
        <p class="field-help" style="margin-top:8px">"Not interested" also adds the number to your do-not-contact list, so future searches skip it.</p>
      </section>
      <section class="d-section"><h3><label for="d-reply">Their reply</label></h3>
        <textarea class="d-notes" id="d-reply" placeholder="Paste or note what they said on WhatsApp">${esc(l.reply_text || "")}</textarea></section>
      <section class="d-section"><h3><label for="d-notes">Notes</label></h3>
        <textarea class="d-notes" id="d-notes" placeholder="Owner's name, what they said, price discussed">${esc(l.notes)}</textarea></section>
      <section class="d-section"><button class="btn btn-danger" type="button" id="d-delete">Delete this lead</button></section>`;
    $$("#drawer .msg-box").forEach(autoGrow);
  }

  const saveMessage = debounce(async (id, field, value) => {
    try {
      const updated = await api(`/api/leads/${id}`, { method: "PATCH", body: { [field]: value } });
      if (state.drawerLead?.id === id) {
        state.drawerLead = updated;
        if (field === "message" && $("#d-source")) $("#d-source").textContent = sourceLabel(updated.message_source);
        if ($("#d-saved")) $("#d-saved").textContent = "Saved";
      }
      const inQueue = state.queue.find((q) => q.id === id);
      if (inQueue) Object.assign(inQueue, updated);
    } catch (e) { fail(e); }
  }, 600);

  async function markLead(id, action) {
    try {
      const updated = await api(`/api/leads/${id}/mark`, { method: "POST", body: { action } });
      const msgs = { sent: "Marked as sent.", followed_up: "Marked as followed up.", replied: "Marked as replied.", won: "Marked as won. Nice work.",
        no: "Marked as not interested. This number won't come up again.", skipped: "Skipped.", new: "Moved back to not contacted." };
      toast(msgs[action] || "Updated.");
      await refreshStatus();
      return updated;
    } catch (e) { fail(e); return null; }
  }

  async function onDrawerClick(e) {
    const l = state.drawerLead;
    if (!l) return;
    const t = e.target;
    if (t.closest(".d-close")) return closeDrawer();
    if (t.id === "d-open") { openWhatsApp(waLink(l.phone_digits, $("#d-message").value)); $("#d-confirm").hidden = false; return; }
    if (t.id === "d-open-fu") return openWhatsApp(waLink(l.phone_digits, $("#d-followup").value));
    if (t.id === "d-redraft") {
      t.disabled = true; t.textContent = "Writing…";
      try {
        const updated = await api(`/api/leads/${l.id}/redraft`, { method: "POST" });
        state.drawerLead = updated;
        renderDrawer();
        toast(updated.warning ? updated.warning : "New message written.", Boolean(updated.warning));
      } catch (err) { fail(err); t.disabled = false; t.textContent = "Rewrite with AI"; }
      return;
    }
    if (t.id === "d-reaudit") {
      t.disabled = true; t.textContent = "Checking…";
      try {
        state.drawerLead = await api(`/api/leads/${l.id}/reaudit`, { method: "POST" });
        renderDrawer();
        toast("Website checked again.");
        if (state.view === "leads") loadLeads();
      } catch (err) { fail(err); t.disabled = false; t.textContent = "Check the website again"; }
      return;
    }
    if (t.id === "d-delete") {
      if (!confirm(`Delete ${l.name}? This can't be undone.`)) return;
      try { await api(`/api/leads/${l.id}`, { method: "DELETE" }); } catch (err) { return fail(err); }
      closeDrawer();
      toast("Lead deleted.");
      await refreshStatus();
      if (state.view === "leads") loadLeads();
      return;
    }
    const mark = t.closest("[data-mark]");
    if (mark) {
      const updated = await markLead(l.id, mark.dataset.mark);
      if (updated) {
        state.drawerLead = updated;
        renderDrawer();
        if (state.view === "leads") loadLeads();
        if (state.view === "send") loadSend();
        if (state.view === "find" && state.resultsSearch) loadResults(state.resultsSearch);
      }
    }
  }

  function onDrawerInput(e) {
    const l = state.drawerLead;
    if (!l) return;
    if (e.target.classList.contains("msg-box")) autoGrow(e.target);
    if (e.target.id === "d-message") { if ($("#d-saved")) $("#d-saved").textContent = "Saving…"; saveMessage(l.id, "message", e.target.value); }
    if (e.target.id === "d-followup") saveMessage(l.id, "followup_message", e.target.value);
    if (e.target.id === "d-notes") saveMessage(l.id, "notes", e.target.value);
    if (e.target.id === "d-reply") saveField(l.id, "reply_text", e.target.value);
  }

  // ---------- send ----------

  async function loadSend() {
    let data;
    try { data = await api("/api/queue"); } catch (e) { return fail(e); }
    state.queue = data.queue;
    state.followups = data.followups;
    if (state.qIndex >= state.queue.length) state.qIndex = 0;
    state.awaitingSent = null;
    renderSendSide(data.sent_today, data.target);
    renderSendMain();
  }

  function renderSendSide(sent, target) {
    $("#s-today").textContent = sent;
    $("#s-target").textContent = target;
    const meter = $("#s-meter");
    meter.style.width = `${Math.min(100, (sent / Math.max(1, target)) * 100)}%`;
    meter.parentElement.classList.toggle("over", sent > target);
    const hours = state.status?.business_hours;
    const note = $("#s-hours");
    if (sent >= target) { note.textContent = "You've reached today's target. Sending much more from a new number raises the risk of a ban."; note.className = "side-note warn"; }
    else if (hours && !hours.open) { note.textContent = `Outside business hours (${hours.start}:00 to ${hours.end}:00). Messages sent now are more likely to be ignored or reported.`; note.className = "side-note warn"; }
    else { note.textContent = `${target - sent} more to reach today's target.`; note.className = "side-note"; }
    const box = $("#s-followups");
    if (!state.followups.length) {
      box.innerHTML = `<p class="side-note">None due. Leads you message show up here ${state.settings?.followup_after_days ?? 4} days later if they haven't replied.</p>`;
      return;
    }
    box.innerHTML = state.followups.map((l) => `
      <div class="fu" data-id="${l.id}"><div class="fu-name">${esc(l.name)}</div><div class="fu-sub">First message ${esc(daysAgo(l.sent_at))}</div>
        <div class="fu-actions"><button class="btn btn-wa-line btn-small" type="button" data-fu="open">Open follow-up</button>
          <button class="btn btn-line btn-small" type="button" data-fu="followed_up">Done</button>
          <button class="btn btn-line btn-small" type="button" data-fu="replied">They replied</button></div></div>`).join("");
  }

  function renderSendMain() {
    const main = $("#send-main");
    const l = state.queue[state.qIndex];
    if (!l) {
      main.innerHTML = `<div class="send-done"><h1>No one left to message</h1>
        <p>Every lead with a ready message has been sent, skipped or marked. Find more businesses, or work through follow-ups.</p>
        <a class="btn btn-ink btn-big" href="#find">Find businesses</a></div>`;
      return;
    }
    const landline = l.likely_mobile === 0 ? `<p class="warn-line">This looks like a landline, which usually isn't on WhatsApp.</p>` : "";
    const check = (l.tech_notes || []).some((n) => n.includes("by hand")) ? `<p class="warn-line">Open their website yourself first. The automatic check may be wrong if the site blocks scripts.</p>` : "";
    main.innerHTML = `
      <p class="send-pos">${state.qIndex + 1} of ${state.queue.length} ready to send</p>
      <h1 class="send-name">${esc(l.short_name || l.name)}</h1>
      ${l.short_name && l.short_name !== l.name ? `<p class="send-full">Listed on Google as "${esc(l.name)}"</p>` : ""}
      <p class="send-sub">${stamp(l.site_type)}<span>${esc([l.category, area(l.address)].filter(Boolean).join(", "))}</span>
        ${l.rating ? `<span>${esc(l.rating)} ★ (${esc(l.reviews)})</span>` : ""}<button class="btn-text" type="button" id="q-details">Details</button></p>
      ${(l.issues || []).length ? `<ul class="issues" style="margin:0 0 14px">${l.issues.slice(0, 3).map((i) => `<li>${esc(i)}</li>`).join("")}</ul>` : ""}
      ${landline}${check}
      <label class="sr-only" for="q-message">Message</label>
      <textarea class="msg-box" id="q-message">${esc(l.message)}</textarea>
      <div class="msg-meta"><span>${esc(sourceLabel(l.message_source))}</span><span>Edit freely. Changes are saved.</span></div>
      <div class="send-actions">
        <button class="btn btn-wa btn-big" type="button" id="q-open">Open in WhatsApp <kbd>O</kbd></button>
        <button class="btn btn-line" type="button" id="q-redraft">Rewrite</button>
        <span class="spacer"></span>
        <button class="btn btn-line" type="button" id="q-next">Later <kbd>N</kbd></button>
        <button class="btn btn-line" type="button" id="q-skip">Not a fit <kbd>X</kbd></button>
      </div>
      <div class="sent-confirm" id="q-confirm" ${state.awaitingSent === l.id ? "" : "hidden"}>
        <p>Pressed send in WhatsApp?</p>
        <button class="btn btn-ink" type="button" id="q-sent">Yes, mark as sent <kbd>S</kbd></button>
        <button class="btn-text" type="button" id="q-notsent">No, I didn't send it</button>
      </div>`;
    autoGrow($("#q-message"));
  }

  async function sendAction(kind) {
    const l = state.queue[state.qIndex];
    if (!l) return;
    if (kind === "open") { openWhatsApp(waLink(l.phone_digits, $("#q-message").value)); state.awaitingSent = l.id; $("#q-confirm").hidden = false; return; }
    if (kind === "sent" || kind === "skip") {
      const updated = await markLead(l.id, kind === "sent" ? "sent" : "skipped");
      if (!updated) return;
      state.queue.splice(state.qIndex, 1);
      if (state.qIndex >= state.queue.length) state.qIndex = 0;
      state.awaitingSent = null;
      renderSendSide(state.status.sent_today, state.status.limits.daily_send_target);
      renderSendMain();
      return;
    }
    if (kind === "next") { state.qIndex = (state.qIndex + 1) % Math.max(1, state.queue.length); state.awaitingSent = null; renderSendMain(); return; }
    if (kind === "redraft") {
      const b = $("#q-redraft");
      b.disabled = true; b.textContent = "Writing…";
      try {
        const updated = await api(`/api/leads/${l.id}/redraft`, { method: "POST" });
        Object.assign(l, updated);
        if (updated.warning) toast(updated.warning, true);
      } catch (e) { fail(e); }
      renderSendMain();
    }
  }

  function onSendClick(e) {
    const t = e.target.closest("button");
    if (!t) return;
    const map = { "q-open": "open", "q-sent": "sent", "q-skip": "skip", "q-next": "next", "q-redraft": "redraft" };
    if (map[t.id]) return sendAction(map[t.id]);
    if (t.id === "q-notsent") { state.awaitingSent = null; $("#q-confirm").hidden = true; }
    if (t.id === "q-details") openDrawer(state.queue[state.qIndex].id);
  }

  async function onFollowupClick(e) {
    const b = e.target.closest("[data-fu]");
    if (!b) return;
    const id = Number(b.closest(".fu").dataset.id);
    const lead = state.followups.find((f) => f.id === id);
    if (b.dataset.fu === "open") return openWhatsApp(waLink(lead.phone_digits, lead.followup_message));
    if (await markLead(id, b.dataset.fu)) loadSend();
  }

  function onKey(e) {
    if (e.key === "Escape") { if (!$("#drawer").hidden) return closeDrawer(); if (!$("#place-list").hidden) $("#place-list").hidden = true; }
    if (state.view !== "send" || !$("#drawer").hidden) return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.target.matches("input, textarea, select")) return;
    const k = e.key.toLowerCase();
    if (k === "o") sendAction("open");
    else if (k === "s" && state.awaitingSent) sendAction("sent");
    else if (k === "n") sendAction("next");
    else if (k === "x") sendAction("skip");
  }

  // ---------- message settings ----------

  const SETTING_FIELDS = ["my_name", "my_business", "my_services", "offer", "my_city", "portfolio_link", "language",
    "daily_send_target", "followup_after_days", "link_style", "country_code", "region_code", "skip_ok_sites"];

  async function loadSettings() {
    let data;
    try { data = await api("/api/settings"); } catch (e) { return fail(e); }
    state.settings = data.settings;
    const s = data.settings;
    languageOptions($("#s-language"), s.language);
    $("#lang-help").innerHTML = state.me.plan.languages.length < 3 ? `Hindi and Hinglish are on paid plans. <a href="#billing">See plans</a>` : "";
    for (const f of SETTING_FIELDS) {
      const el = $(`#s-${f}`);
      if (!el || f === "language") continue;
      if (el.type === "checkbox") el.checked = Boolean(s[f]); else el.value = s[f] ?? "";
    }
    $("#s-hours-start").value = s.business_hours[0];
    $("#s-hours-end").value = s.business_hours[1];
  }

  async function saveSettings(e) {
    e.preventDefault();
    const body = {};
    for (const f of SETTING_FIELDS) {
      const el = $(`#s-${f}`);
      if (el) body[f] = el.type === "checkbox" ? el.checked : el.value;
    }
    body.business_hours = [parseInt($("#s-hours-start").value || "10", 10), parseInt($("#s-hours-end").value || "19", 10)];
    try {
      state.settings = (await api("/api/settings", { method: "POST", body })).settings;
      toast("Settings saved.");
      refreshStatus();
    } catch (err) { fail(err); }
  }

  // ---------- team ----------

  async function loadTeam() {
    let t;
    try { t = await api("/api/team"); } catch (e) { return fail(e); }
    const me = state.me.user;
    const canAdd = t.can_manage && t.seats_used < t.seats;
    $("#view-team").innerHTML = `
      <h1 class="display view-title">Team</h1>
      <p class="view-sub">People in <b>${esc(t.workspace.name)}</b> share its leads, campaigns and message settings.</p>
      <div class="narrow stack">
        <section class="card set-group" style="padding-bottom:20px">
          <h2>Members <span class="pill">${t.seats_used} of ${t.seats} seat${t.seats === 1 ? "" : "s"} used</span></h2>
          ${t.members.map((m) => `<div class="member"><span class="avatar">${esc((m.name || m.email).slice(0, 1).toUpperCase())}</span>
            <span class="member-main"><b>${esc(m.name || m.email)}${m.id === me.id ? " (you)" : ""}</b><span>${esc(m.email)}</span></span>
            <span class="role">${m.role === "owner" ? "Owner" : "Member"}</span>
            ${m.role !== "owner" && (t.can_manage || m.id === me.id) ? `<button class="btn btn-small btn-line" type="button" data-remove="${m.id}">${m.id === me.id ? "Leave" : "Remove"}</button>` : ""}</div>`).join("")}
          ${t.invites.map((i) => `<div class="member"><span class="avatar">@</span><span class="member-main"><b>${esc(i.email)}</b><span>Invite sent, waiting to join</span></span>
            <button class="btn btn-small btn-line" type="button" data-revoke="${i.id}">Cancel invite</button></div>`).join("")}
          ${t.can_manage ? (canAdd ? `<form class="inline-form" id="invite-form"><label class="sr-only" for="invite-email">Email</label>
              <input class="input" id="invite-email" type="email" placeholder="teammate@example.com" required><button class="btn btn-ink" type="submit">Send invite</button></form>`
            : `<p class="field-help" style="margin-top:14px">Your plan has ${t.seats} seat${t.seats === 1 ? "" : "s"}. <a href="#billing">Upgrade to Pro or Agency</a> to add teammates.</p>`) : ""}
        </section>
        ${t.can_manage ? `<section class="card set-group" style="padding-bottom:20px"><h2>Workspace name</h2>
          <form class="inline-form" id="rename-form" style="margin-top:0"><label class="sr-only" for="ws-name">Workspace name</label>
            <input class="input" id="ws-name" value="${esc(t.workspace.name)}" maxlength="80" required><button class="btn btn-line" type="submit">Rename</button></form></section>` : ""}
      </div>`;
    $("#invite-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try { await api("/api/team/invite", { method: "POST", body: { email: $("#invite-email").value } }); toast("Invite sent."); loadTeam(); } catch (err) { fail(err); }
    });
    $("#rename-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try { const r = await api("/api/team/rename", { method: "POST", body: { name: $("#ws-name").value } }); state.me.workspace.name = r.name; renderShell(); toast("Renamed."); } catch (err) { fail(err); }
    });
  }

  async function onTeamClick(e) {
    const rm = e.target.closest("[data-remove]");
    const rv = e.target.closest("[data-revoke]");
    if (!rm && !rv) return;
    try {
      if (rm) {
        const self = Number(rm.dataset.remove) === state.me.user.id;
        if (!confirm(self ? "Leave this workspace? You'll lose access to its leads." : "Remove this teammate? They'll lose access straight away.")) return;
        await api(`/api/team/members/${rm.dataset.remove}`, { method: "DELETE" });
        if (self) { location.hash = "#overview"; return location.reload(); }
        toast("Removed.");
      } else {
        await api(`/api/team/invites/${rv.dataset.revoke}`, { method: "DELETE" });
        toast("Invite cancelled.");
      }
    } catch (err) { fail(err); }
    loadTeam();
  }

  // ---------- billing ----------

  async function loadBilling(params) {
    let b;
    try { b = await api("/api/billing"); } catch (e) { return fail(e); }
    state.billing = b;
    const want = params?.get("plan");
    if (params?.get("interval")) state.billingInterval = params.get("interval") === "yearly" ? "yearly" : "monthly";
    else state.billingInterval = b.interval || "monthly";
    renderBilling(want);
  }

  function meterBlock(label, used, limit, sub) {
    const pct = Math.min(100, (used / Math.max(1, limit)) * 100);
    return `<div class="meter-block"><div class="num">${esc(label)}: ${num(used)} of ${num(limit)}</div>
      <span class="meter ${pct >= 85 ? "warn" : ""}"><span style="width:${pct}%"></span></span><div class="sub">${esc(sub)}</div></div>`;
  }

  function renderBilling(wantPlan) {
    const b = state.billing;
    const sub = b.subscription;
    const cur = b.plan;
    const iv = state.billingInterval;
    const status = !sub ? "" : sub.cancel_at_period_end ? `<span class="pill pill-warn">Ends ${esc(longDate(sub.current_end))}</span>`
      : sub.status === "pending" ? `<span class="pill pill-warn">Payment retrying</span>`
      : `<span class="pill pill-ok">Active</span>`;
    const renew = sub && sub.current_end && !sub.cancel_at_period_end ? `Renews on ${longDate(sub.current_end)}.` : "";
    const pending = sub?.pending_plan ? ` Changes to ${esc(sub.pending_plan)} at the end of this period.` : "";
    const u = b.usage;
    const card = (p) => {
      const isCur = p.id === cur.id && (p.id === "free" || b.interval === iv);
      const price = p.price_monthly === 0 ? "₹0" : iv === "yearly" ? inr(Math.round(p.price_yearly / 12)) : inr(p.price_monthly);
      const billed = p.price_monthly === 0 ? "forever" : iv === "yearly" ? `/ month, billed ${inr(p.price_yearly)} yearly` : "/ month";
      let btn;
      if (isCur) btn = `<button class="btn btn-line btn-block" type="button" disabled>Current plan</button>`;
      else if (p.id === "free") btn = sub && !sub.cancel_at_period_end && b.can_manage ? `<button class="btn btn-line btn-block" type="button" data-cancel>Move to Free</button>` : `<button class="btn btn-line btn-block" type="button" disabled>Free</button>`;
      else if (!b.can_manage) btn = `<button class="btn btn-line btn-block" type="button" disabled>Ask the owner</button>`;
      else {
        const up = ["free", "solo", "pro", "agency"].indexOf(p.id) > ["free", "solo", "pro", "agency"].indexOf(cur.id);
        btn = `<button class="btn ${up ? "btn-ink" : "btn-line"} btn-block" type="button" data-choose="${p.id}">${up ? "Upgrade" : "Switch"} to ${esc(p.name)}</button>`;
      }
      return `<article class="card app-plan ${isCur ? "current" : ""} ${wantPlan === p.id ? "current" : ""}">
        <h3>${esc(p.name)}</h3><p class="muted" style="margin:0;font-size:13.5px">${esc(p.tagline)}</p>
        <p class="price">${price} <small>${esc(billed)}</small></p>
        <ul>${p.highlights.slice(0, 4).map((h) => `<li>${esc(h)}</li>`).join("")}</ul>${btn}</article>`;
    };
    $("#view-billing").innerHTML = `
      <h1 class="display view-title">Plan and billing</h1>
      <p class="view-sub">Usage resets on ${esc(u.resets_on)}. Repeat searches and duplicates are never counted.</p>
      ${wantPlan && wantPlan !== cur.id && b.can_manage ? `<div class="banner info" style="margin:0 0 16px"><p>You picked the <b>${esc(wantPlan)}</b> plan (${esc(iv)}). Continue to payment when you're ready.</p>
        <button class="btn btn-ink btn-small" type="button" data-choose="${esc(wantPlan)}">Continue to payment</button></div>` : ""}
      <div class="stack">
        <section class="card set-group" style="padding-bottom:22px">
          <div class="plan-now"><div><h2>${esc(cur.name)} plan ${status}</h2><p>${cur.price_monthly ? `${esc(b.interval === "yearly" ? "Billed yearly" : "Billed monthly")}. ${esc(renew)}${pending}` : "Free forever. Upgrade any time."}</p></div>
            ${sub && !sub.cancel_at_period_end && b.can_manage ? `<button class="btn btn-line" type="button" data-cancel>Cancel plan</button>` : ""}</div>
          <div class="meters">
            ${meterBlock("New leads", u.leads_used, u.leads_limit, "Businesses saved with a check and a message")}
            ${meterBlock("AI rewrites", u.rewrites_used, u.rewrites_limit, "Editing by hand is always free")}
            ${meterBlock("Google lookups", u.lookups_used, u.lookups_limit, "Repeat searches use saved results")}
          </div>
        </section>
        <section>
          <div class="interval-toggle" role="group" aria-label="Billing period">
            <button type="button" class="seg" data-iv="monthly" aria-pressed="${iv === "monthly"}">Monthly</button>
            <button type="button" class="seg" data-iv="yearly" aria-pressed="${iv === "yearly"}">Yearly, 2 months free</button>
          </div>
          <div class="app-plans">${b.plans.map(card).join("")}</div>
          <p class="field-help" style="margin-top:12px">Payments by UPI Autopay, card or net banking through Razorpay. Prices in INR, GST extra where applicable. <a href="/refunds" target="_blank">Refund policy</a></p>
        </section>
      </div>`;
  }

  async function onBillingClick(e) {
    const ivBtn = e.target.closest("[data-iv]");
    if (ivBtn) { state.billingInterval = ivBtn.dataset.iv; return renderBilling(); }
    if (e.target.closest("[data-cancel]")) {
      const end = state.billing.subscription?.current_end;
      if (!confirm(`Cancel your plan? You keep it until ${longDate(end) || "the end of this period"}, then move to Free. Your leads stay.`)) return;
      try { const r = await api("/api/billing/cancel", { method: "POST" }); state.billing = { ...state.billing, ...r.billing }; renderBilling(); toast("Your plan will end at the end of this period."); }
      catch (err) { fail(err); }
      return;
    }
    const choose = e.target.closest("[data-choose]");
    if (!choose) return;
    const plan = choose.dataset.choose;
    choose.disabled = true;
    try {
      const r = await api("/api/billing/checkout", { method: "POST", body: { plan, interval: state.billingInterval } });
      if (r.changed) {
        state.billing = { ...state.billing, ...r.billing };
        await refreshStatus();
        state.me.plan = state.status.plan;
        renderBilling();
        return toast(r.scheduled ? "Your plan will change at the end of this billing period." : "Plan upgraded. Enjoy the extra leads.");
      }
      await openCheckout(r);
    } catch (err) { fail(err); }
    choose.disabled = false;
  }

  function loadScript(src) {
    return new Promise((resolve, reject) => {
      if ([...document.scripts].some((s) => s.src === src)) return resolve();
      const s = document.createElement("script");
      s.src = src; s.onload = resolve; s.onerror = () => reject(new Error("Couldn't load the payment window. Check your connection."));
      document.head.appendChild(s);
    });
  }

  async function openCheckout(r) {
    await loadScript("https://checkout.razorpay.com/v1/checkout.js");
    const rzp = new window.Razorpay({
      key: r.key_id, subscription_id: r.subscription_id, name: r.brand, description: r.description,
      prefill: r.prefill, theme: { color: "#17171A" },
      handler: async (resp) => {
        try {
          const v = await api("/api/billing/verify", { method: "POST", body: resp });
          state.billing = { ...state.billing, ...v.billing };
          await refreshStatus();
          state.me.plan = state.status.plan;
          location.hash = "#billing";
          renderBilling();
          toast("Payment done. Your new plan is active.");
        } catch (err) { fail(err); }
      },
      modal: { ondismiss: () => toast("Payment window closed. You haven't been charged.") },
    });
    rzp.open();
  }

  // ---------- account ----------

  function loadAccount() {
    const u = state.me.user;
    $("#view-account").innerHTML = `
      <h1 class="display view-title">Account</h1>
      <p class="view-sub">Signed in as ${esc(u.email)}.</p>
      <div class="narrow stack">
        <section class="card set-group" style="padding-bottom:20px"><h2>Profile</h2>
          <form class="inline-form" id="acct-form" style="margin-top:0"><label class="sr-only" for="acct-name-in">Your name</label>
            <input class="input" id="acct-name-in" value="${esc(u.name)}" maxlength="120" placeholder="Your name"><button class="btn btn-line" type="submit">Save name</button></form>
          <p class="field-help" style="margin-top:12px">Email: ${esc(u.email)} ${u.verified ? `<span class="pill pill-ok">Confirmed</span>` : `<span class="pill pill-warn">Not confirmed</span> <button class="btn-text" type="button" id="acct-resend">Resend link</button>`}</p>
        </section>
        <section class="card set-group" style="padding-bottom:20px"><h2>Password</h2>
          <form id="pw-form" class="field-grid">
            <div class="field"><label for="pw-current">Current password</label><input id="pw-current" type="password" autocomplete="current-password" required></div>
            <div class="field"><label for="pw-new">New password</label><input id="pw-new" type="password" autocomplete="new-password" minlength="8" required></div>
            <div><button class="btn btn-line" type="submit">Change password</button></div>
          </form>
        </section>
        <section class="card set-group" style="padding-bottom:20px"><h2>Sessions</h2>
          <div class="row-actions">
            <form method="post" action="/logout"><input type="hidden" name="csrf_token" value="${esc(CSRF)}"><button class="btn btn-line" type="submit">Sign out</button></form>
            <button class="btn btn-line" type="button" id="logout-all">Sign out everywhere</button>
          </div>
        </section>
        <section class="card set-group danger-zone" style="padding-bottom:20px"><h2>Delete account</h2>
          <p class="set-help" style="margin-top:-6px">Deletes your account${isOwner() ? ", this workspace, its leads, campaigns and team access, and cancels any paid plan" : ""}. This can't be undone. Download your leads first if you want to keep them.</p>
          <form class="inline-form" id="delete-form" style="margin-top:0"><label class="sr-only" for="del-pw">Password</label>
            <input class="input" id="del-pw" type="password" placeholder="Your password to confirm" autocomplete="current-password" required>
            <button class="btn btn-danger-solid" type="submit">Delete my account</button></form>
        </section>
      </div>`;
    $("#acct-resend")?.addEventListener("click", resendVerification);
    $("#acct-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try { const r = await api("/api/account", { method: "POST", body: { name: $("#acct-name-in").value } }); state.me.user.name = r.name; renderShell(); toast("Saved."); } catch (err) { fail(err); }
    });
    $("#pw-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("/api/account/password", { method: "POST", body: { current: $("#pw-current").value, new: $("#pw-new").value } });
        toast("Password changed. Other devices were signed out.");
        location.reload();
      } catch (err) { fail(err); }
    });
    $("#logout-all").addEventListener("click", async () => {
      if (!confirm("Sign out on every device, including this one?")) return;
      try { await api("/api/account/logout-all", { method: "POST" }); location.href = "/login"; } catch (err) { fail(err); }
    });
    $("#delete-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!confirm("Really delete your account? This can't be undone.")) return;
      try { await api("/api/account/delete", { method: "POST", body: { password: $("#del-pw").value } }); location.href = "/"; } catch (err) { fail(err); }
    });
  }

  // ---------- wiring ----------

  function wire() {
    renderIdeas();
    $("#find-form").addEventListener("submit", submitFind);
    ["#f-category", "#f-wanted"].forEach((s) => $(s).addEventListener("input", (e) => { fitSlot(e.target); updateFindHint(); }));
    $("#f-location").addEventListener("input", (e) => { fitSlot(e.target); updateFindHint(); lookupPlace(e.target.value.trim()); });
    $("#place-list").addEventListener("mousedown", (e) => { const li = e.target.closest("li[data-i]"); if (li) { e.preventDefault(); pickPlace(Number(li.dataset.i)); } });
    $("#f-location").addEventListener("keydown", (e) => {
      const list = $("#place-list");
      if (list.hidden) return;
      const items = $$("li[data-i]", list);
      let i = items.findIndex((li) => li.getAttribute("aria-selected") === "true");
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        i = e.key === "ArrowDown" ? Math.min(items.length - 1, i + 1) : Math.max(0, i - 1);
        items.forEach((li, n) => li.setAttribute("aria-selected", String(n === i)));
      } else if (e.key === "Enter" && i >= 0) { e.preventDefault(); pickPlace(Number(items[i].dataset.i)); }
    });
    $("#f-location").addEventListener("blur", () => setTimeout(() => ($("#place-list").hidden = true), 150));
    $$(".seg[data-mode]").forEach((b) => b.addEventListener("click", () => setMode(b.dataset.mode)));
    $("#f-radius").addEventListener("input", (e) => setRadius(Number(e.target.value)));
    $("#f-pincode").addEventListener("input", (e) => { e.target.value = e.target.value.replace(/\D/g, "").slice(0, 6); });

    $("#history-detail").addEventListener("click", onHistoryClick);
    $("#history-detail").addEventListener("change", onHistoryChange);
    $("#history-detail").addEventListener("input", (e) => {
      if (!e.target.matches(".reply-box")) return;
      saveField(Number(e.target.closest("tr[data-id]").dataset.id), "reply_text", e.target.value, 900);
    });
    $("#h-q").addEventListener("input", debounce((e) => { state.historyQ = e.target.value.trim(); renderHistoryList(); }, 200));

    fitAllSlots();
    document.fonts?.ready.then(fitAllSlots);
    window.addEventListener("resize", debounce(fitAllSlots, 150));
    $("#job-stop").addEventListener("click", async (e) => {
      try { await api("/api/searches/cancel", { method: "POST", body: { id: Number(e.target.dataset.id) || null } }); toast("Stopping after the current businesses…"); } catch (err) { fail(err); }
    });

    $("#l-types").addEventListener("click", (e) => { const c = e.target.closest(".chip"); if (!c) return; state.filters.type = c.dataset.type; loadLeads(); });
    $("#l-status").addEventListener("change", (e) => { state.filters.status = e.target.value; loadLeads(); });
    $("#l-sort").addEventListener("change", (e) => { state.filters.sort = e.target.value; loadLeads(); });
    $("#l-q").addEventListener("input", debounce((e) => { state.filters.q = e.target.value.trim(); loadLeads(); }, 250));
    $("#l-search-note").addEventListener("click", (e) => { if (e.target.id === "l-clear-search") location.hash = "#leads"; });
    $("#ledger-body").addEventListener("click", (e) => { const tr = e.target.closest("tr[data-id]"); if (tr) openDrawer(Number(tr.dataset.id)); });
    $("#ledger-body").addEventListener("keydown", (e) => {
      const tr = e.target.closest("tr[data-id]");
      if (tr && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); openDrawer(Number(tr.dataset.id)); }
    });

    $("#drawer").addEventListener("click", onDrawerClick);
    $("#drawer").addEventListener("input", onDrawerInput);
    $("#scrim").addEventListener("click", closeDrawer);
    $("#results-body").addEventListener("click", onResultsClick);
    $("#send-main").addEventListener("click", onSendClick);
    $("#send-main").addEventListener("input", (e) => {
      if (e.target.id !== "q-message") return;
      autoGrow(e.target);
      const l = state.queue[state.qIndex];
      if (!l) return;
      l.message = e.target.value;
      saveMessage(l.id, "message", e.target.value);
    });
    $("#s-followups").addEventListener("click", onFollowupClick);
    $("#view-billing").addEventListener("click", onBillingClick);
    $("#view-team").addEventListener("click", onTeamClick);
    document.addEventListener("keydown", onKey);
    $("#settings-form").addEventListener("submit", saveSettings);
    $("#welcome-form").addEventListener("submit", saveWelcome);
    $("#welcome-skip").addEventListener("click", () => api("/api/onboarding/done", { method: "POST" }).catch(() => {}));

    $("#menu-btn").addEventListener("click", () => { $("#side").classList.add("open"); $("#menu-btn").setAttribute("aria-expanded", "true"); });
    $("#side-close").addEventListener("click", closeMenu);
    window.addEventListener("hashchange", route);
    setInterval(() => { if (!document.hidden) refreshStatus(); }, 30000);
  }

  async function boot() {
    wire();
    try {
      state.me = await api("/api/me");
    } catch (e) {
      document.querySelector("main#app").innerHTML = `<div class="empty card"><h2>Couldn't load your workspace</h2><p>${esc(e.message)}</p><a class="btn btn-ink" href="/app">Try again</a></div>`;
      return;
    }
    renderShell();
    try {
      JSON.parse($("#flash").textContent || "[]").forEach(([cat, msg]) => toast(msg, cat === "error"));
    } catch { /* no flash */ }
    const target = !location.hash && !state.me.workspace.onboarded ? "#welcome" : (location.hash || "#overview");
    if (target !== location.hash) location.hash = target; // hashchange runs route()
    else route();
  }

  boot();
})();
