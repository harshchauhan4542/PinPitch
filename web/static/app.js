/* Outreach Engine dashboard. Vanilla JS, no build step. */
(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const TYPES = {
    none: "No website",
    social: "Social page only",
    broken: "Broken site",
    weak: "Weak site",
    ok: "Site is fine",
  };
  const STATUS = {
    new: "Not contacted",
    sent: "Sent",
    followed_up: "Followed up",
    replied: "Replied",
    won: "Won",
    no: "Not interested",
    skipped: "Skipped",
  };
  const IDEAS = [
    "real estate agents", "dentists", "clinics", "salons", "gyms", "restaurants", "cafes", "bakeries", "coaching classes",
    "boutiques", "interior designers", "CA firms", "photographers", "hotels",
    "pet shops", "opticians", "yoga studios", "car repair",
  ];

  const state = {
    status: null,
    settings: null,
    filters: { type: "", status: "", q: "", sort: "priority", search: "" },
    leads: [],
    queue: [],
    followups: [],
    qIndex: 0,
    awaitingSent: null,
    drawerLead: null,
    pollTimer: null,
    view: "find",
    center: null,        // {lat, lng}
    radius: 2,
    placeLabel: "",
    map: null,
    historyFilter: "",
    historyQ: "",
  };

  // ---------- helpers ----------

  async function api(path, opts = {}) {
    const init = { method: opts.method || "GET", headers: {} };
    if (opts.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }
    let res;
    try {
      res = await fetch(path, init);
    } catch {
      throw new Error("Can't reach the engine. Is python run.py still running?");
    }
    const data = await res.json().catch(() => ({}));
    if (res.status === 401 && data.locked) showLock();
    if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
    return data;
  }

  function showLock() {
    $("#lock").hidden = false;
    setTimeout(() => $("#lock-pass").focus(), 50);
  }

  async function unlock(e) {
    e.preventDefault();
    try {
      await api("/api/auth/login", { method: "POST", body: { password: $("#lock-pass").value } });
      $("#lock").hidden = true;
      $("#lock-pass").value = "";
      $("#lock-error").textContent = "";
      route();
    } catch (err) {
      $("#lock-error").textContent = err.message;
    }
  }

  let toastTimer;
  function toast(msg, isError = false) {
    const t = $("#toast");
    t.textContent = msg;
    t.classList.toggle("error", isError);
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (t.hidden = true), isError ? 6000 : 3000);
  }

  function autoGrow(el) {
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight + 4}px`;
  }

  function debounce(fn, ms) {
    let id;
    return (...args) => {
      clearTimeout(id);
      id = setTimeout(() => fn(...args), ms);
    };
  }

  const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : "");

  function waLink(digits, text) {
    if (!digits) return "";
    const t = encodeURIComponent(text || "");
    return state.settings?.link_style === "app"
      ? `whatsapp://send?phone=${digits}&text=${t}`
      : `https://wa.me/${digits}?text=${t}`;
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

  function area(address) {
    if (!address) return "";
    const parts = address.split(",").map((p) => p.trim()).filter(Boolean);
    return parts.length > 3 ? parts.slice(-4, -2).join(", ") : parts.slice(0, 2).join(", ");
  }

  function stamp(type) {
    return type ? `<span class="stamp stamp-${esc(type)}">${esc(TYPES[type] || type)}</span>` : "";
  }

  function sourceLabel(src) {
    if (!src) return "";
    if (src.startsWith("gemini:") || src.startsWith("ai:")) return `Written by AI (${src.split(":")[1]})`;
    if (src === "template") return "Template message (Gemini unavailable)";
    if (src === "edited") return "Edited by you";
    return src;
  }

  // ---------- status / header ----------

  async function refreshStatus() {
    try {
      state.status = await api("/api/status");
    } catch (e) {
      toast(e.message, true);
      return;
    }
    const s = state.status;
    $("#today-num").textContent = s.sent_today;
    $("#today-target").textContent = s.limits.daily_send_target;
    $("#today").classList.toggle("over", s.sent_today > s.limits.daily_send_target);
    $("#nav-leads").textContent = s.counts.total || "";
    const sendCount = s.queue_size + s.followups_due;
    $("#nav-send").textContent = sendCount || "";

    const missing = [];
    if (!s.keys.GOOGLE_PLACES_KEY.set) missing.push("Google Places key");
    if (!s.keys.GEMINI_KEY.set) missing.push("Gemini key");
    let text = "";
    if (missing.length === 2) text = "Add your Google Places key and Gemini key in Settings to start finding businesses.";
    else if (!s.keys.GOOGLE_PLACES_KEY.set) text = "Add your Google Places key in Settings to start finding businesses.";
    else if (!s.keys.GEMINI_KEY.set) text = "No Gemini key yet, so messages will use templates. Add it in Settings for personalised ones.";
    else if (!s.profile_ready) text = "Add your name and portfolio link in Settings so messages say who you are.";
    $("#setup-strip").hidden = !text || state.view === "settings";
    $("#setup-text").textContent = text;
  }

  // ---------- router ----------

  function parseHash() {
    const [name, qs] = location.hash.replace(/^#/, "").split("?");
    return { name: ["find", "history", "leads", "send", "settings"].includes(name) ? name : "find", params: new URLSearchParams(qs || "") };
  }

  async function route() {
    const { name, params } = parseHash();
    state.view = name;
    $$(".view").forEach((v) => (v.hidden = v.id !== `view-${name}`));
    $$(".tabs a").forEach((a) => {
      const on = a.dataset.tab === name;
      a.classList.toggle("active", on);
      if (on) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    });
    closeDrawer();
    await refreshStatus();
    if (name === "find") loadFind();
    if (name === "leads") {
      state.filters.search = params.get("search") || "";
      if (params.get("status") !== null) state.filters.status = params.get("status") || "";
      $("#l-status").value = state.filters.status;
      await loadLeads();
      if (params.get("lead")) openDrawer(Number(params.get("lead")));
    }
    if (name === "history") loadHistory(Number(params.get("id")) || 0);
    if (name === "send") loadSend();
    if (name === "settings") loadSettings();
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
    measure.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
    const w = measure.measureText(input.value || input.placeholder || "").width;
    input.parentElement.style.setProperty("--w", `${Math.ceil(w + parseFloat(cs.fontSize) * 0.6)}px`);
  }
  const fitAllSlots = () => $$(".slot input").forEach(fitSlot);

  function tilesFor(radius, wanted) {
    let n = 1;
    if (radius >= 1.5 && wanted > 40) n = 2;
    if (radius >= 4 && wanted > 120) n = 3;
    return n * n;
  }

  function updateFindHint() {
    const s = state.status;
    if (!s) return;
    const wanted = Math.max(1, parseInt($("#f-wanted").value || "20", 10));
    const place = $("#f-location").value.trim() || "the location";
    const budget = state.settings?.max_places_calls_per_search ?? 9;
    const parts = wanted > 50 ? (wanted <= 120 ? 4 : 9) : 1;
    const est = Math.min(budget, Math.max(parts + (parts > 1 ? 1 : 0), Math.ceil(wanted / 14)));
    let html = parts > 1
      ? `Big search: all of ${esc(place)} is split into ${parts} parts, because Google returns at most 60 places per search. `
      : `Searches all of ${esc(place)}. `;
    html += `Uses about <b>${est}</b> Google call${est === 1 ? "" : "s"}. You've used <b>${s.usage.places_month}</b> of ${s.limits.monthly_places_cap} this month. Repeat searches are free.`;
    if (!s.keys.GOOGLE_PLACES_KEY.set) html = `<span class="warn">Add your Google Places key in Settings first.</span>`;
    $("#find-hint").innerHTML = html;
  }

  async function loadFind() {
    if (!state.settings) {
      try { state.settings = (await api("/api/settings")).settings; } catch { /* shown elsewhere */ }
    }
    renderChecklist();
    if (!$("#f-location").value && state.settings?.my_city) {
      $("#f-location").value = state.settings.my_city;
      fitSlot($("#f-location"));
    }
    updateFindHint();
    let data;
    try {
      data = await api("/api/searches");
    } catch (e) {
      return toast(e.message, true);
    }
    renderSearches(data.searches.slice(0, 5));
    const wanted = Number(parseHash().params.get("search")) || 0;
    if (data.active) watchSearch(data.active);
    else if (!wanted && !state.pollTimer && data.searches[0] && Date.now() - new Date(data.searches[0].created_at).getTime() < 15 * 60000) {
      renderJob(data.searches[0]);
    }
    const show = wanted || data.active || (data.searches.find((x) => x.new_leads) || {}).id;
    if (show) loadResults(show, data.searches.find((x) => x.id === show));
    else $("#results").hidden = true;
  }

  // ---------- find: results table ----------

  async function loadResults(searchId, search) {
    let leads;
    try {
      leads = (await api(`/api/leads?search=${searchId}&sort=newest`)).leads.reverse();
      search = search || (await api(`/api/searches/${searchId}`));
    } catch (e) {
      return toast(e.message, true);
    }
    state.resultsSearch = searchId;
    renderResults(leads, search);
  }

  function placeText(l) {
    return (l.address || "").replace(/,?\s*India$/i, "").trim() || "No address listed";
  }

  function renderResults(leads, search) {
    const box = $("#results");
    if (!search) return;
    const running = search.status === "running" || search.status === "queued";
    if (!leads.length && !running) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    $("#results-title").textContent = `${search.category}${searchWhere(search)}`;
    const sentCount = leads.filter((l) => l.status !== "new").length;
    $("#results-sub").textContent = running
      ? `${leads.length} ready so far. More appear as each website is checked.`
      : `${leads.length} businesses, ${sentCount} contacted. Click "Open chat" to send in WhatsApp, then mark it sent.`;
    $("#results-export").href = `/api/export?search=${search.id}&sort=newest`;
    const rows = leads.map((l) => {
      const sent = l.status !== "new";
      const display = l.wa_link ? l.wa_link.replace(/^https:\/\//, "").split("?")[0] : "";
      return `<tr data-id="${l.id}" class="${sent ? "is-sent" : ""}">
        <td class="r-biz"><div class="biz-name">${esc(l.short_name || l.name)}</div>
          ${l.rating ? `<div class="r-rating">${esc(l.rating)} ★ from ${esc(l.reviews)} reviews</div>` : ""}
          ${stamp(l.site_type)}</td>
        <td class="r-loc" data-label="Location">${esc(placeText(l))}${l.distance_km != null ? ` <span class="when">${esc(l.distance_km)} km away</span>` : ""}</td>
        <td class="r-phone" data-label="Phone">${esc(l.phone || "")}${l.likely_mobile === 0 ? "<small>Landline, may not have WhatsApp</small>" : ""}</td>
        <td data-label="Outreach message"><div class="r-msg">${esc(l.message || "No message (website looks fine)")}</div>
          <div class="r-msg-tools">
            <button class="btn-text" type="button" data-r="copy">Copy message</button>
            <button class="btn-text" type="button" data-r="expand">Show all</button>
            <button class="btn-text" type="button" data-r="edit">Edit</button>
          </div></td>
        <td><div class="r-wa">${l.wa_link ? `
          <a class="btn btn-wa" href="${esc(l.wa_link)}" target="_blank" rel="noopener" data-r="open">Open chat</a>
          <a class="r-link" href="${esc(l.wa_link)}" target="_blank" rel="noopener">${esc(display)}</a>
          ${sent ? `<span class="r-sent">${esc(STATUS[l.status] || "Sent")}</span>`
                 : `<button class="btn btn-line btn-small" type="button" data-r="sent">Mark sent</button>`}` : "No phone"}</div></td>
      </tr>`;
    }).join("");
    const pending = running ? `<tr class="r-pending"><td colspan="5">Checking the next website and writing its message…</td></tr>` : "";
    $("#results-body").innerHTML = rows + pending;
    $$("#results-body .r-msg").forEach((m) => {
      if (m.scrollHeight <= m.clientHeight + 2) m.parentElement.querySelector('[data-r="expand"]').hidden = true;
    });
  }

  async function onResultsClick(e) {
    const b = e.target.closest("[data-r]");
    if (!b) return;
    const tr = b.closest("tr");
    const id = Number(tr.dataset.id);
    const msg = tr.querySelector(".r-msg");
    const action = b.dataset.r;
    if (action === "copy") {
      try {
        await navigator.clipboard.writeText(msg.textContent);
        toast("Message copied.");
      } catch {
        toast("Couldn't copy. Select the text and press Ctrl+C.", true);
      }
    } else if (action === "expand") {
      const open = msg.classList.toggle("open");
      b.textContent = open ? "Show less" : "Show all";
    } else if (action === "edit") {
      openDrawer(id);
    } else if (action === "open") {
      const btn = tr.querySelector('[data-r="sent"]');
      if (btn) btn.classList.replace("btn-line", "btn-ink");
    } else if (action === "sent") {
      if (await markLead(id, "sent")) loadResults(state.resultsSearch);
    }
  }

  function renderSearches(list) {
    const box = $("#searches");
    if (!list.length) {
      box.innerHTML = `<p class="find-hint">No searches yet. Your first one will be listed here.</p>`;
      return;
    }
    box.innerHTML = list.map((s) => {
      const areas = searchWhere(s);
      const label = { done: "Done", running: "Running", queued: "Starting", failed: "Failed", stopped: "Stopped" }[s.status] || s.status;
      return `<div class="reg-row">
        <span class="reg-date">${esc(shortDate(s.created_at))}</span>
        <span class="reg-query">${esc(s.category)}${esc(areas)}
          <small>${esc(label)}${s.error ? ": " + esc(s.error) : ""}</small></span>
        <span class="reg-stat">${s.new_leads} new · ${s.places_calls} Google call${s.places_calls === 1 ? "" : "s"}</span>
        ${s.new_leads ? `<a class="btn btn-line btn-small" href="#history?id=${s.id}">Open</a>` : "<span></span>"}
      </div>`;
    }).join("");
  }

  function renderJob(s) {
    $("#job").hidden = false;
    const running = s.status === "running" || s.status === "queued";
    const areas = s.areas.length ? ` in ${s.areas.join(", ")}` : "";
    $("#job-title").textContent = running ? `Finding ${s.category}${areas}` : `${s.category}${areas}`;
    $("#job-stage").textContent = s.stage || "Starting";
    const bar = $("#job-bar");
    const pct = s.total ? Math.round((s.done / s.total) * 100) : 0;
    bar.classList.toggle("indeterminate", running && !s.total);
    $("#job-fill").style.width = running && !s.total ? "" : `${s.status === "done" ? 100 : pct}%`;
    bar.setAttribute("aria-valuenow", String(pct));
    $("#job-log").innerHTML = s.log.slice().reverse().map((l) => `<li><time>${esc(l.t)}</time><span>${esc(l.msg)}</span></li>`).join("");
    $("#job-stop").hidden = !running;
    $("#job-done").hidden = true;
    $("#job-view").href = `#leads?search=${s.id}`;
    $("#find-btn").disabled = running;
  }

  function watchSearch(id) {
    clearInterval(state.pollTimer);
    const tick = async () => {
      let s;
      try {
        s = await api(`/api/searches/${id}`);
      } catch {
        return;
      }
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
        if (s.status === "done") toast(`${s.new_leads} new leads ready.`);
        if (s.status === "failed") toast(s.error || "The search failed.", true);
      }
    };
    tick();
    state.pollTimer = setInterval(tick, 1500);
  }

  async function submitFind(e) {
    e.preventDefault();
    const body = {
      category: $("#f-category").value.trim(),
      areas: $("#f-location").value.trim(),
      wanted: parseInt($("#f-wanted").value || "20", 10),
    };
    $("#find-btn").disabled = true;
    try {
      const { id } = await api("/api/searches", { method: "POST", body });
      $("#job-log").innerHTML = "";
      state.lastResultCount = -1;
      $("#results-body").innerHTML = "";
      watchSearch(id);
    } catch (err) {
      $("#find-btn").disabled = false;
      toast(err.message, true);
    }
  }

  function searchWhere(s) {
    if (s.radius_km && (s.place_label || s.areas.length)) {
      const pin = s.pincode ? `, pincode ${s.pincode}` : "";
      return ` around ${s.place_label || s.areas[0]}${pin}`;
    }
    return s.areas.length ? ` in ${s.areas.join(", ")}` : "";
  }

  const PIN_COLORS = { new: "#1E2A5E", sent: "#13804A", followed_up: "#13804A", replied: "#13804A", won: "#13804A", no: "#8C94B8", skipped: "#8C94B8" };

  function showPins(map, leads, search, layer) {
    if (!map) return;
    const group = layer || state.pins;
    if (!group) return;
    group.clearLayers();
    const pts = [];
    leads.filter((l) => l.lat != null).forEach((l) => {
      const color = PIN_COLORS[l.status] || "#1E2A5E";
      const m = L.circleMarker([l.lat, l.lng], {
        radius: 7, color: "#fff", weight: 2, fillColor: color, fillOpacity: l.status === "new" ? 0.9 : 1,
      });
      const chat = safeUrl(l.wa_link) ? `<a class="pop-link" href="${esc(l.wa_link)}" target="_blank" rel="noopener">Open chat</a>` : "";
      m.bindPopup(`<span class="pop-name">${esc(l.short_name || l.name)}</span>${esc(STATUS[l.status] || "")}<br>${chat}`);
      m.addTo(group);
      pts.push([l.lat, l.lng]);
    });
    if (layer && pts.length) map.fitBounds(pts, { padding: [24, 24], maxZoom: 15 });
  }

  // ---------- get started ----------

  function renderChecklist() {
    const s = state.status;
    if (!s) return;
    const keys = s.keys.GOOGLE_PLACES_KEY.set && s.keys.GEMINI_KEY.set;
    const steps = [
      { done: keys, html: `<span>Add your Google Places and Gemini keys.</span> <a href="#settings">Open Settings</a>` },
      { done: s.profile_ready, html: `<span>Add your name, city and portfolio link, so messages say who you are.</span> <a href="#settings">Open Settings</a>` },
      { done: s.searches > 0, html: `<span>Run your first search below.</span>` },
    ];
    const box = $("#checklist");
    box.hidden = steps.every((x) => x.done);
    $("#steps").innerHTML = steps.map((x) => `<li class="${x.done ? "done" : ""}">${x.html}</li>`).join("");
  }

  // ---------- history ----------

  async function loadHistory(id) {
    $("#history-list-view").hidden = Boolean(id);
    $("#history-detail").hidden = !id;
    if (id) return loadHistoryDetail(id);
    let data;
    try {
      data = await api("/api/history");
    } catch (e) {
      return toast(e.message, true);
    }
    state.historyAll = data.searches;
    renderHistoryList();
  }

  function renderHistoryList() {
    const q = state.historyQ.toLowerCase();
    const list = (state.historyAll || []).filter((s) =>
      !q || `${s.category} ${s.place_label} ${s.areas.join(" ")} ${s.pincode}`.toLowerCase().includes(q));
    const box = $("#history-list");
    if (!list.length) {
      box.innerHTML = state.historyAll?.length
        ? `<div class="empty"><h2>No search matches "${esc(state.historyQ)}"</h2><p>Try a business type or a place name.</p></div>`
        : `<div class="empty"><h2>No searches yet</h2><p>Every search you run is saved here with its businesses, messages and replies.</p><a class="btn btn-ink" href="#find">Find businesses</a></div>`;
      return;
    }
    box.innerHTML = list.map((s) => `
      <a class="h-row" href="#history?id=${s.id}">
        <span class="h-date">${esc(shortDate(s.created_at))}</span>
        <span>
          <span class="h-what">${esc(s.category)}</span>
          <span class="h-where" style="display:block">${esc(searchWhere(s).trim() || "Anywhere")}</span>
        </span>
        <span class="tallies">
          <span class="tally"><b>${s.total}</b><span>found</span></span>
          <span class="tally"><b>${s.contacted}</b><span>contacted</span></span>
          <span class="tally ${s.replied ? "good" : ""}"><b>${s.replied}</b><span>replied</span></span>
          <span class="tally ${s.won ? "good" : ""}"><b>${s.won}</b><span>won</span></span>
        </span>
      </a>`).join("");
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
      $("#history-detail").innerHTML = `<div class="empty"><h2>This search isn't available</h2><p>${esc(e.message)}</p><a class="btn btn-ink" href="#history">Back to history</a></div>`;
      return;
    }
    state.historySearch = search;
    state.historyLeads = leads;
    const f = state.historyFilter;
    const shown = f ? leads.filter((l) => (f === "contacted" ? !["new", "skipped"].includes(l.status) : l.status === f)) : leads;
    const chips = [["", "All", leads.length], ["new", "Not contacted", stats.total - stats.contacted],
      ["sent", "Sent, no reply", leads.filter((l) => ["sent", "followed_up"].includes(l.status)).length],
      ["replied", "Replied", leads.filter((l) => l.status === "replied").length], ["won", "Won", stats.won || 0],
      ["no", "Not interested", stats.declined || 0]];
    $("#history-detail").innerHTML = `
      <a class="btn-text hd-back" href="#history">All searches</a>
      <div class="hd-head">
        <div>
          <h1 class="hd-title">${esc(search.category)}${esc(searchWhere(search))}</h1>
          <p class="hd-sub">Searched ${esc(shortDate(search.created_at))}. ${search.places_calls} Google call${search.places_calls === 1 ? "" : "s"} used.</p>
        </div>
        <div class="hd-actions">
          <a class="btn btn-line" href="/api/export?search=${id}&sort=newest">Download Excel</a>
          <button class="btn btn-line" type="button" data-h="again">Search again for more</button>
          <button class="btn btn-danger" type="button" data-h="delete">Delete</button>
        </div>
      </div>
      <div class="hd-stats">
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
          <thead><tr>
            <th scope="col" style="width:18%">Business</th>
            <th scope="col" style="width:11%">Phone</th>
            <th scope="col">Outreach message</th>
            <th scope="col" style="width:14%">Status</th>
            <th scope="col" style="width:20%">Their reply</th>
            <th scope="col" style="width:11%">WhatsApp</th>
          </tr></thead>
          <tbody id="history-body">${shown.map(historyRow).join("") || `<tr><td colspan="6" class="empty">No businesses with this outcome yet.</td></tr>`}</tbody>
        </table>
      </div>`;
    $$("#history-body .r-msg").forEach((m) => {
      if (m.scrollHeight <= m.clientHeight + 2) m.parentElement.querySelector('[data-r="expand"]').hidden = true;
    });
    if ($("#hd-map")) {
      const map = L.map("hd-map", { scrollWheelZoom: false });
      L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
      }).addTo(map);
      if (search.center_lat != null) {
        L.circle([search.center_lat, search.center_lng], {
          radius: (search.radius_km || 1) * 1000, color: "#B3261E", weight: 1.5, fillColor: "#F2B807", fillOpacity: 0.08,
        }).addTo(map);
      }
      showPins(map, leads, search, L.layerGroup().addTo(map));
    }
  }

  function historyRow(l) {
    const when = l.replied_at ? `Replied ${shortDate(l.replied_at)}` : l.sent_at ? `Sent ${shortDate(l.sent_at)}` : "";
    const opts = ["new", "sent", "followed_up", "replied", "won", "no", "skipped"]
      .map((k) => `<option value="${k}" ${l.status === k ? "selected" : ""}>${esc(k === "new" ? "Not contacted" : STATUS[k])}</option>`).join("");
    return `<tr data-id="${l.id}" class="${l.status !== "new" ? "is-sent" : ""}">
      <td class="r-biz"><div class="biz-name">${esc(l.short_name || l.name)}</div>
        <div class="r-rating">${esc(placeText(l))}</div>${stamp(l.site_type)}</td>
      <td class="r-phone" data-label="Phone">${esc(l.phone || "")}</td>
      <td data-label="Outreach message"><div class="r-msg">${esc(l.message || "")}</div>
        <div class="r-msg-tools">
          <button class="btn-text" type="button" data-r="copy">Copy</button>
          <button class="btn-text" type="button" data-r="expand">Show all</button>
          <button class="btn-text" type="button" data-r="edit">Details</button>
        </div></td>
      <td data-label="Status"><label class="sr-only" for="st-${l.id}">Status</label>
        <select class="status-select" id="st-${l.id}" data-v="${esc(l.status)}">${opts}</select>
        ${when ? `<span class="when">${esc(when)}</span>` : ""}</td>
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
      try {
        await api(`/api/leads/${id}`, { method: "PATCH", body: { [field]: value } });
      } catch (e) {
        toast(e.message, true);
      }
    }, ms);
  }

  async function onHistoryClick(e) {
    const chip = e.target.closest("[data-hf]");
    if (chip) {
      state.historyFilter = chip.dataset.hf;
      return loadHistoryDetail(state.historySearch.id);
    }
    const h = e.target.closest("[data-h]");
    if (h && h.dataset.h === "again") return searchAgain(state.historySearch);
    if (h && h.dataset.h === "delete") {
      const n = state.historyLeads.length;
      if (!confirm(`Delete this search and its ${n} businesses? Their numbers can then come up again in new searches. This can't be undone.`)) return;
      await api(`/api/searches/${state.historySearch.id}?leads=1`, { method: "DELETE" });
      toast("Search deleted.");
      location.hash = "#history";
      return;
    }
    const r = e.target.closest("[data-r]");
    if (!r) return;
    const tr = r.closest("tr");
    const msg = tr.querySelector(".r-msg");
    if (r.dataset.r === "copy") {
      try { await navigator.clipboard.writeText(msg.textContent); toast("Message copied."); }
      catch { toast("Couldn't copy. Select the text and press Ctrl+C.", true); }
    } else if (r.dataset.r === "expand") {
      const open = msg.classList.toggle("open");
      r.textContent = open ? "Show less" : "Show all";
    } else if (r.dataset.r === "edit") {
      openDrawer(Number(tr.dataset.id));
    }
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
      await api(`/api/leads/${id}`, { method: "PATCH", body: { reply_text: e.target.value } }).catch((err) => toast(err.message, true));
      const sel = tr.querySelector(".status-select");
      if (e.target.value.trim() && ["new", "sent", "followed_up"].includes(sel.value)) {
        if (await markLead(id, "replied")) loadHistoryDetail(state.historySearch.id);
      } else {
        toast("Reply saved.");
      }
    }
  }

  function searchAgain(s) {
    $("#f-category").value = s.category;
    $("#f-location").value = s.place_label || s.areas.join("; ");
    location.hash = "#find";
    setTimeout(() => {
      fitAllSlots();
      updateFindHint();
      toast("Search details filled in. Businesses you already have are skipped automatically.");
    }, 200);
  }


  // ---------- leads ----------

  function renderTypeChips() {
    const counts = state.status?.counts.type || {};
    const total = state.status?.counts.total || 0;
    const chips = [["", "All", total], ...Object.entries(TYPES).map(([k, v]) => [k, v, counts[k] || 0])];
    $("#l-types").innerHTML = chips.map(([k, label, n]) =>
      `<button type="button" class="chip" data-type="${k}" aria-pressed="${state.filters.type === k}">${esc(label)}<span class="n">${n}</span></button>`
    ).join("");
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
    note.innerHTML = state.filters.search ? `Showing leads from one search. <button class="btn-text" id="l-clear-search" type="button">Show all leads</button>` : "";
    try {
      state.leads = (await api(`/api/leads?${qs}`)).leads;
    } catch (e) {
      return toast(e.message, true);
    }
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
    empty.hidden = true;
    body.innerHTML = state.leads.map((l) => {
      const pri = l.priority_label.toLowerCase();
      const firstIssue = (l.issues || [])[0];
      const due = l.followup_due ? `<span class="due">Follow-up due</span>` : "";
      const when = l.status === "sent" && l.sent_at ? `<span class="biz-sub">${esc(daysAgo(l.sent_at))}</span>` : "";
      return `<tr data-id="${l.id}" tabindex="0" class="${state.drawerLead?.id === l.id ? "selected" : ""}">
        <td><div class="pri ${pri}"><span class="pri-bar"><span style="width:${l.priority}%"></span></span>${esc(l.priority_label)}</div></td>
        <td><div class="biz-name">${esc(l.name)}</div><div class="biz-sub">${esc([l.category, area(l.address)].filter(Boolean).join(", "))}</div></td>
        <td>${stamp(l.site_type)}${firstIssue && l.site_type !== "none" ? `<div class="issue-mini">${esc(firstIssue)}</div>` : ""}</td>
        <td class="c-num">${l.rating ? `<span class="rating">${esc(l.rating)} ★<small>${esc(l.reviews)} reviews</small></span>` : `<span class="biz-sub">No rating</span>`}</td>
        <td><span class="status status-${esc(l.status)}">${esc(STATUS[l.status] || l.status)}</span>${due}${when}</td>
      </tr>`;
    }).join("");
  }

  // ---------- drawer ----------

  async function openDrawer(id) {
    let lead;
    try {
      lead = await api(`/api/leads/${id}`);
    } catch (e) {
      return toast(e.message, true);
    }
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
    const landline = l.likely_mobile === 0
      ? `<p class="warn-line">This looks like a landline, which usually isn't on WhatsApp. Try calling instead.</p>` : "";
    const check = (l.tech_notes || []).some((n) => n.includes("by hand"))
      ? `<p class="warn-line">Open the website yourself before mentioning this. Some sites block automated checks.</p>` : "";
    const followup = ["sent", "followed_up"].includes(l.status) ? `
      <section class="d-section">
        <h3>Follow-up ${l.followup_due ? `<span class="due">Due now</span>` : l.sent_at ? `<span class="biz-sub">First message sent ${esc(daysAgo(l.sent_at))}</span>` : ""}</h3>
        <textarea class="msg-box" id="d-followup" aria-label="Follow-up message" style="min-height:110px">${esc(l.followup_message)}</textarea>
        <div class="actions">
          <button class="btn btn-wa-line" type="button" id="d-open-fu">Open follow-up in WhatsApp</button>
          <button class="btn btn-line" type="button" data-mark="followed_up">Mark followed up</button>
        </div>
      </section>` : "";

    $("#drawer-inner").innerHTML = `
      <div class="d-top">
        <div>
          <h2 class="d-name">${esc(l.name)}</h2>
          <p class="d-sub">${esc(l.category || "Business")}${l.rating ? `, ${esc(l.rating)} ★ from ${esc(l.reviews)} reviews` : ""}</p>
        </div>
        <button class="d-close" type="button" aria-label="Close details">×</button>
      </div>
      <dl class="d-facts">
        <dt>Phone</dt><dd>${esc(l.phone || "None")}</dd>
        <dt>Address</dt><dd>${esc(l.address || "None")}</dd>
        <dt>Website</dt><dd>${safeUrl(l.website) ? `<a href="${esc(safeUrl(l.website))}" target="_blank" rel="noopener">${esc(l.website)}</a>` : esc(l.website || "None on Google Maps")}</dd>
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
        <div class="actions">
          <button class="btn btn-wa" type="button" id="d-open">Open in WhatsApp</button>
          <button class="btn btn-line" type="button" id="d-redraft">Rewrite with Gemini</button>
        </div>
        <div class="sent-confirm" id="d-confirm" hidden>
          <p>Did you send it in WhatsApp?</p>
          <button class="btn btn-ink btn-small" type="button" data-mark="sent">Yes, mark as sent</button>
        </div>
      </section>
      ${followup}
      <section class="d-section">
        <h3>Status</h3>
        <div class="status-row">
          ${["new", "sent", "replied", "won", "no", "skipped"].map((k) =>
            `<button class="btn btn-line btn-small" type="button" data-mark="${k}" aria-pressed="${l.status === k}">${esc(k === "new" ? "Not contacted" : STATUS[k])}</button>`).join("")}
        </div>
        <p class="field-help" style="margin-top:8px">"Not interested" also adds the number to your do-not-contact list, so future searches skip it.</p>
      </section>
      <section class="d-section">
        <h3><label for="d-reply">Their reply</label></h3>
        <textarea class="d-notes" id="d-reply" placeholder="Paste or note what they said on WhatsApp">${esc(l.reply_text || "")}</textarea>
      </section>
      <section class="d-section">
        <h3><label for="d-notes">Notes</label></h3>
        <textarea class="d-notes" id="d-notes" placeholder="Anything to remember: owner's name, what they said, price discussed">${esc(l.notes)}</textarea>
      </section>
      <section class="d-section">
        <button class="btn btn-danger" type="button" id="d-delete">Delete this lead</button>
      </section>`;
    $$("#drawer .msg-box").forEach(autoGrow);
  }

  const saveMessage = debounce(async (id, field, value) => {
    try {
      const updated = await api(`/api/leads/${id}`, { method: "PATCH", body: { [field]: value } });
      if (state.drawerLead?.id === id) {
        state.drawerLead = updated;
        const src = $("#d-source");
        if (src && field === "message") src.textContent = sourceLabel(updated.message_source);
        const saved = $("#d-saved");
        if (saved) saved.textContent = "Saved";
      }
      const inQueue = state.queue.find((q) => q.id === id);
      if (inQueue) Object.assign(inQueue, updated);
    } catch (e) {
      toast(e.message, true);
    }
  }, 600);

  async function markLead(id, action) {
    try {
      const updated = await api(`/api/leads/${id}/mark`, { method: "POST", body: { action } });
      const msgs = {
        sent: "Marked as sent.", followed_up: "Marked as followed up.", replied: "Marked as replied.",
        won: "Marked as won.", no: "Marked as not interested. This number won't come up again.",
        skipped: "Skipped.", new: "Moved back to not contacted.",
      };
      toast(msgs[action] || "Updated.");
      await refreshStatus();
      return updated;
    } catch (e) {
      toast(e.message, true);
      return null;
    }
  }

  async function onDrawerClick(e) {
    const l = state.drawerLead;
    if (!l) return;
    const t = e.target;
    if (t.closest(".d-close")) return closeDrawer();
    if (t.id === "d-open") {
      openWhatsApp(waLink(l.phone_digits, $("#d-message").value));
      $("#d-confirm").hidden = false;
      return;
    }
    if (t.id === "d-open-fu") {
      openWhatsApp(waLink(l.phone_digits, $("#d-followup").value));
      return;
    }
    if (t.id === "d-redraft") {
      t.disabled = true;
      t.textContent = "Writing…";
      try {
        const updated = await api(`/api/leads/${l.id}/redraft`, { method: "POST" });
        state.drawerLead = updated;
        renderDrawer();
        toast(updated.warning ? updated.warning : "New message written.", Boolean(updated.warning));
      } catch (err) {
        toast(err.message, true);
        t.disabled = false;
        t.textContent = "Rewrite with Gemini";
      }
      return;
    }
    if (t.id === "d-reaudit") {
      t.disabled = true;
      t.textContent = "Checking…";
      try {
        state.drawerLead = await api(`/api/leads/${l.id}/reaudit`, { method: "POST" });
        renderDrawer();
        toast("Website checked again.");
        if (state.view === "leads") loadLeads();
      } catch (err) {
        toast(err.message, true);
      }
      return;
    }
    if (t.id === "d-delete") {
      if (!confirm(`Delete ${l.name}? This can't be undone.`)) return;
      await api(`/api/leads/${l.id}`, { method: "DELETE" });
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
    const saved = $("#d-saved");
    if (e.target.id === "d-message") {
      if (saved) saved.textContent = "Saving…";
      saveMessage(l.id, "message", e.target.value);
    }
    if (e.target.id === "d-followup") saveMessage(l.id, "followup_message", e.target.value);
    if (e.target.id === "d-notes") saveMessage(l.id, "notes", e.target.value);
    if (e.target.id === "d-reply") saveField(l.id, "reply_text", e.target.value);
  }

  // ---------- send ----------

  async function loadSend() {
    let data;
    try {
      data = await api("/api/queue");
      if (!state.settings) state.settings = (await api("/api/settings")).settings;
    } catch (e) {
      return toast(e.message, true);
    }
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
    if (sent >= target) {
      note.textContent = "You've reached today's target. Sending more from a new number raises the risk of a ban.";
      note.className = "side-note warn";
    } else if (hours && !hours.open) {
      note.textContent = `Outside business hours (${hours.start}:00 to ${hours.end}:00). Messages sent now are more likely to be ignored or reported.`;
      note.className = "side-note warn";
    } else {
      note.textContent = `${target - sent} more to reach today's target.`;
      note.className = "side-note";
    }
    const box = $("#s-followups");
    if (!state.followups.length) {
      box.innerHTML = `<p class="side-note">None due. Leads you message show up here ${state.settings?.followup_after_days ?? 4} days later if they haven't replied.</p>`;
      return;
    }
    box.innerHTML = state.followups.map((l) => `
      <div class="fu" data-id="${l.id}">
        <div class="fu-name">${esc(l.name)}</div>
        <div class="fu-sub">First message ${esc(daysAgo(l.sent_at))}</div>
        <div class="fu-actions">
          <button class="btn btn-wa-line btn-small" type="button" data-fu="open">Open follow-up</button>
          <button class="btn btn-line btn-small" type="button" data-fu="followed_up">Done</button>
          <button class="btn btn-line btn-small" type="button" data-fu="replied">They replied</button>
        </div>
      </div>`).join("");
  }

  function renderSendMain() {
    const main = $("#send-main");
    const l = state.queue[state.qIndex];
    if (!l) {
      main.innerHTML = `<div class="send-done">
        <h1>No one left to message</h1>
        <p>Every lead with a ready message has been sent, skipped or marked. Find more businesses, or work through follow-ups on the right.</p>
        <a class="btn btn-ink btn-big" href="#find">Find businesses</a>
      </div>`;
      return;
    }
    const landline = l.likely_mobile === 0 ? `<p class="warn-line">This looks like a landline, which usually isn't on WhatsApp.</p>` : "";
    const check = (l.tech_notes || []).some((n) => n.includes("by hand"))
      ? `<p class="warn-line">Open their website yourself first. The automatic check may be wrong if the site blocks scripts.</p>` : "";
    main.innerHTML = `
      <p class="send-pos">${state.qIndex + 1} of ${state.queue.length} ready to send</p>
      <h1 class="send-name">${esc(l.short_name || l.name)}</h1>
      ${l.short_name && l.short_name !== l.name ? `<p class="send-full">Listed on Google as "${esc(l.name)}"</p>` : ""}
      <p class="send-sub">${stamp(l.site_type)}<span>${esc([l.category, area(l.address)].filter(Boolean).join(", "))}</span>
        ${l.rating ? `<span>${esc(l.rating)} ★ (${esc(l.reviews)})</span>` : ""}
        <button class="btn-text" type="button" id="q-details">Details</button></p>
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
    if (kind === "open") {
      const text = $("#q-message").value;
      openWhatsApp(waLink(l.phone_digits, text));
      state.awaitingSent = l.id;
      $("#q-confirm").hidden = false;
      return;
    }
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
    if (kind === "next") {
      state.qIndex = (state.qIndex + 1) % Math.max(1, state.queue.length);
      state.awaitingSent = null;
      renderSendMain();
      return;
    }
    if (kind === "redraft") {
      const b = $("#q-redraft");
      b.disabled = true;
      b.textContent = "Writing…";
      try {
        const updated = await api(`/api/leads/${l.id}/redraft`, { method: "POST" });
        Object.assign(l, updated);
        if (updated.warning) toast(updated.warning, true);
      } catch (e) {
        toast(e.message, true);
      }
      renderSendMain();
    }
  }

  function onSendClick(e) {
    const t = e.target.closest("button");
    if (!t) return;
    const map = { "q-open": "open", "q-sent": "sent", "q-skip": "skip", "q-next": "next", "q-redraft": "redraft" };
    if (map[t.id]) return sendAction(map[t.id]);
    if (t.id === "q-notsent") {
      state.awaitingSent = null;
      $("#q-confirm").hidden = true;
    }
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
    if (e.key === "Escape" && !$("#drawer").hidden) return closeDrawer();
    if (state.view !== "send" || !$("#drawer").hidden) return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.target.matches("input, textarea, select")) return;
    const k = e.key.toLowerCase();
    if (k === "o") sendAction("open");
    else if (k === "s" && state.awaitingSent) sendAction("sent");
    else if (k === "n") sendAction("next");
    else if (k === "x") sendAction("skip");
  }

  // ---------- settings ----------

  const SETTING_FIELDS = [
    "my_name", "my_business", "my_services", "offer", "my_city", "portfolio_link", "language",
    "gemini_model", "gemini_fallback_models", "gemini_delay_seconds",
    "max_places_calls_per_search", "monthly_places_cap", "daily_send_target", "followup_after_days",
    "link_style", "country_code", "region_code", "use_pagespeed", "skip_ok_sites",
  ];

  function renderKeyState(keys) {
    const set = (id, k, label) => {
      const el = $(id);
      el.textContent = k.set ? `Saved (${k.hint || "hidden"})` : `Missing. Paste your ${label} above.`;
      el.className = `key-state ${k.set ? "ok" : "missing"}`;
    };
    set("#k-places-state", keys.GOOGLE_PLACES_KEY, "Google Places key");
    set("#k-gemini-state", keys.GEMINI_KEY, "Gemini key");
  }

  async function loadSettings() {
    let data;
    try {
      data = await api("/api/settings");
    } catch (e) {
      return toast(e.message, true);
    }
    state.settings = data.settings;
    const s = data.settings;
    for (const f of SETTING_FIELDS) {
      const el = $(`#s-${f}`);
      if (!el) continue;
      if (el.type === "checkbox") el.checked = Boolean(s[f]);
      else el.value = Array.isArray(s[f]) ? s[f].join(", ") : s[f] ?? "";
    }
    $("#s-hours-start").value = s.business_hours[0];
    $("#s-hours-end").value = s.business_hours[1];
    renderKeyState(data.keys);
    renderPasswordSection();
    const u = state.status?.usage || {};
    const cap = s.monthly_places_cap;
    $("#usage").innerHTML = `
      <dt>Google Places calls this month</dt><dd>${u.places_month ?? 0} of ${cap} (free up to 1,000)</dd>
      <dt>Gemini messages today</dt><dd>${u.gemini_today ?? 0}</dd>
      <dt>Gemini messages this month</dt><dd>${u.gemini_month ?? 0}</dd>
      <dt>PageSpeed checks today</dt><dd>${u.pagespeed_today ?? 0}</dd>`;
  }

  async function renderPasswordSection() {
    let st;
    try { st = await api("/api/auth/state"); } catch { return; }
    $("#pw-current-field").hidden = !st.enabled;
    $("#pw-save").textContent = st.enabled ? "Change password" : "Set password";
    $("#pw-remove").hidden = !st.enabled;
    $("#pw-lock").hidden = !st.enabled;
    $("#pw-help").textContent = st.enabled
      ? "The dashboard is locked with a password. To use it on your phone, start it with: python run.py --phone"
      : "Lock the dashboard with a password. You need one before opening it on your phone.";
  }

  async function savePassword(remove = false) {
    const body = { current: $("#pw-current").value, new: remove ? "" : $("#pw-new").value };
    if (!remove && body.new.length < 6) return toast("Use at least 6 characters.", true);
    if (remove && !confirm("Remove the password? Anyone who can open the dashboard will be able to use it.")) return;
    try {
      await api("/api/auth/password", { method: "POST", body });
      $("#pw-current").value = "";
      $("#pw-new").value = "";
      toast(remove ? "Password removed." : "Password saved.");
      renderPasswordSection();
    } catch (e) {
      toast(e.message, true);
    }
  }

  async function restoreBackup(e) {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    if (!confirm(`Restore "${file.name}"? This replaces your current searches and businesses.`)) return;
    const form = new FormData();
    form.append("file", file);
    try {
      const res = await fetch("/api/restore", { method: "POST", body: form });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || "Restore failed.");
      toast(`Backup restored: ${data.counts.total} businesses.`);
      refreshStatus();
    } catch (err) {
      toast(err.message, true);
    }
  }

  async function saveSettings(e) {
    e.preventDefault();
    const body = {};
    for (const f of SETTING_FIELDS) {
      const el = $(`#s-${f}`);
      if (!el) continue;
      body[f] = el.type === "checkbox" ? el.checked : el.value;
    }
    body.business_hours = [parseInt($("#s-hours-start").value || "10", 10), parseInt($("#s-hours-end").value || "19", 10)];
    try {
      const data = await api("/api/settings", { method: "POST", body });
      state.settings = data.settings;
      toast("Settings saved.");
      refreshStatus();
    } catch (err) {
      toast(err.message, true);
    }
  }

  async function saveKeys() {
    const body = { GOOGLE_PLACES_KEY: $("#k-places").value.trim(), GEMINI_KEY: $("#k-gemini").value.trim() };
    if (!body.GOOGLE_PLACES_KEY && !body.GEMINI_KEY) return toast("Paste a key first.", true);
    try {
      const data = await api("/api/keys", { method: "POST", body });
      $("#k-places").value = "";
      $("#k-gemini").value = "";
      renderKeyState(data.keys);
      toast("Keys saved to .env.");
      refreshStatus();
    } catch (e) {
      toast(e.message, true);
    }
  }

  async function testGemini() {
    const b = $("#test-gemini");
    b.disabled = true;
    b.textContent = "Checking…";
    try {
      const data = await api("/api/test/gemini", { method: "POST" });
      $("#model-list").innerHTML = data.models.map((m) => `<option value="${esc(m)}">`).join("");
      toast(`Gemini key works. ${data.models.length} models available; pick one in the Main model box.`);
    } catch (e) {
      toast(e.message, true);
    } finally {
      b.disabled = false;
      b.textContent = "Check Gemini key";
    }
  }

  // ---------- wiring ----------

  function wire() {
    renderIdeas();
    $("#find-form").addEventListener("submit", submitFind);
    ["#f-category", "#f-wanted"].forEach((s) => $(s).addEventListener("input", (e) => {
      fitSlot(e.target);
      updateFindHint();
    }));
    $("#f-location").addEventListener("input", (e) => {
      fitSlot(e.target);
      updateFindHint();
    });

    $("#history-detail").addEventListener("click", onHistoryClick);
    $("#history-detail").addEventListener("change", onHistoryChange);
    $("#history-detail").addEventListener("input", (e) => {
      if (!e.target.matches(".reply-box")) return;
      const tr = e.target.closest("tr[data-id]");
      saveField(Number(tr.dataset.id), "reply_text", e.target.value, 900);
    });
    $("#h-q").addEventListener("input", debounce((e) => { state.historyQ = e.target.value.trim(); renderHistoryList(); }, 200));

    $("#lock-form").addEventListener("submit", unlock);
    $("#pw-save").addEventListener("click", () => savePassword(false));
    $("#pw-remove").addEventListener("click", () => savePassword(true));
    $("#pw-lock").addEventListener("click", async () => {
      await api("/api/auth/logout", { method: "POST" });
      showLock();
    });
    $("#restore-file").addEventListener("change", restoreBackup);
    fitAllSlots();
    document.fonts?.ready.then(fitAllSlots);
    window.addEventListener("resize", debounce(fitAllSlots, 150));
    $("#job-stop").addEventListener("click", async () => {
      await api("/api/searches/cancel", { method: "POST" });
      toast("Stopping after the current business…");
    });

    $("#l-types").addEventListener("click", (e) => {
      const c = e.target.closest(".chip");
      if (!c) return;
      state.filters.type = c.dataset.type;
      loadLeads();
    });
    $("#l-status").addEventListener("change", (e) => { state.filters.status = e.target.value; loadLeads(); });
    $("#l-sort").addEventListener("change", (e) => { state.filters.sort = e.target.value; loadLeads(); });
    $("#l-q").addEventListener("input", debounce((e) => { state.filters.q = e.target.value.trim(); loadLeads(); }, 250));
    $("#l-search-note").addEventListener("click", (e) => {
      if (e.target.id === "l-clear-search") location.hash = "#leads";
    });
    $("#ledger-body").addEventListener("click", (e) => {
      const tr = e.target.closest("tr[data-id]");
      if (tr) openDrawer(Number(tr.dataset.id));
    });
    $("#ledger-body").addEventListener("keydown", (e) => {
      const tr = e.target.closest("tr[data-id]");
      if (tr && (e.key === "Enter" || e.key === " ")) {
        e.preventDefault();
        openDrawer(Number(tr.dataset.id));
      }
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
    document.addEventListener("keydown", onKey);

    $("#settings-form").addEventListener("submit", saveSettings);
    $("#save-keys").addEventListener("click", saveKeys);
    $("#test-gemini").addEventListener("click", testGemini);

    window.addEventListener("hashchange", route);
    setInterval(() => { if (!document.hidden) refreshStatus(); }, 30000);
  }

  const theme = new URLSearchParams(location.search).get("theme");
  if (theme === "light" || theme === "dark") document.documentElement.dataset.theme = theme;

  async function boot() {
    wire();
    try {
      const st = await api("/api/auth/state");
      if (st.enabled && !st.unlocked) return showLock();
    } catch { /* route() will show the connection error */ }
    route();
  }

  boot();
})();
