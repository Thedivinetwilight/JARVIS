/* JARVIS local dashboard.
 * Vanilla ES2020, no build step, no network beyond this origin. Every control calls a real
 * /v1 endpoint; anything the backend reports as unavailable is rendered as unavailable.
 */
(() => {
  "use strict";

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const TOKEN_KEY = "jarvis.ui.token";
  const THEME_KEY = "jarvis.ui.theme";

  const state = {
    token: sessionStorage.getItem(TOKEN_KEY) || "",
    view: "chat",
    filter: "all",
    chat: [],
    objectives: [],
    diagnostics: null,
    refreshTimer: null,
    busy: new Set(),
  };

  const VIEWS = {
    chat: ["Conversation", "One agent, one memory, one permission layer."],
    objectives: ["Objectives", "Durable goals, their plans, and the evidence they finished."],
    memory: ["Memory", "What JARVIS knows, where it came from, and how to correct it."],
    activity: ["Activity", "Notifications, observed events and what the runtime actually did."],
    system: ["System", "Live health of every subsystem, read from the running process."],
    settings: ["Settings", "Preferences that change behaviour immediately. Nothing here is decorative."],
  };

  // ---------------------------------------------------------------- utilities
  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === undefined || value === null || value === false) continue;
      if (key === "class") node.className = value;
      else if (key === "text") node.textContent = value;
      else if (key === "dataset") Object.assign(node.dataset, value);
      else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, String(value));
    }
    for (const child of children.flat()) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  function fmt(value, fallback = "—") {
    if (value === null || value === undefined || value === "") return fallback;
    if (typeof value === "boolean") return value ? "yes" : "no";
    if (typeof value === "number") return Number.isInteger(value) ? String(value) : value.toFixed(1);
    return String(value);
  }

  function when(value) {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  }

  function bytes(value) {
    const n = Number(value) || 0;
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
    return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  }

  function toast(message, { error = false } = {}) {
    const node = el("div", { class: error ? "toast error" : "toast", role: "status", text: message });
    $("#toasts").append(node);
    setTimeout(() => node.remove(), error ? 6500 : 4200);
  }

  function banner(message, { error = false } = {}) {
    const node = $("#banner");
    if (!message) { node.classList.add("hidden"); node.textContent = ""; return; }
    node.textContent = message;
    node.classList.toggle("error", Boolean(error));
    node.classList.remove("hidden");
  }

  function chip(text, tone) {
    return el("span", { class: `chip ${tone || ""}`.trim(), text });
  }

  // ---------------------------------------------------------------- api
  async function api(path, { method = "GET", body } = {}) {
    const options = { method, headers: { Authorization: `Bearer ${state.token}` } };
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(path, options);
    } catch (error) {
      throw new Error("Cannot reach the local service. Is `jarvis up` still running?");
    }
    if (response.status === 401) {
      lock("The token was rejected. Start the service again or paste the token printed by `jarvis up`.");
      throw new Error("unauthorised");
    }
    let payload = null;
    try { payload = await response.json(); } catch { payload = null; }
    if (!response.ok) {
      const detail = payload && (payload.detail || payload.error) ? (payload.detail || payload.error) : `HTTP ${response.status}`;
      throw new Error(String(detail));
    }
    return payload;
  }

  // ---------------------------------------------------------------- auth / shell
  function lock(message) {
    state.token = "";
    sessionStorage.removeItem(TOKEN_KEY);
    $("#shell").classList.add("hidden");
    $("#login").classList.remove("hidden");
    $("#login-error").hidden = !message;
    $("#login-error").textContent = message || "";
    $("#token-input").value = "";
    $("#token-input").focus();
    if (state.refreshTimer) { clearInterval(state.refreshTimer); state.refreshTimer = null; }
  }

  function adoptToken(raw) {
    const token = String(raw || "").trim();
    if (!token) return false;
    state.token = token;
    sessionStorage.setItem(TOKEN_KEY, token);
    return true;
  }

  function startShell() {
    $("#login").classList.add("hidden");
    $("#shell").classList.remove("hidden");
    banner("");
    route();
    refreshDiagnostics();
    if (!state.refreshTimer) {
      state.refreshTimer = setInterval(() => {
        if (document.hidden) return;
        refreshDiagnostics();
        if (state.view === "activity") loadActivity().catch(() => {});
      }, 15000);
    }
  }

  function setTheme(theme) {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem(THEME_KEY, theme);
    $("#theme-toggle").textContent = theme === "dark" ? "Light theme" : "Dark theme";
  }

  // ---------------------------------------------------------------- routing
  function route() {
    let hash = location.hash || "#/chat";
    if (hash.startsWith("#token=")) {
      // Token in the fragment is never sent to the server; move it to session storage.
      const params = new URLSearchParams(hash.slice(1));
      adoptToken(params.get("token"));
      history.replaceState(null, "", "#/chat");
      hash = "#/chat";
    }
    const view = hash.replace(/^#\/?/, "").split("?")[0] || "chat";
    showView(VIEWS[view] ? view : "chat");
  }

  function showView(view) {
    state.view = view;
    $$(".view").forEach((section) => section.classList.toggle("hidden", section.dataset.view !== view));
    $$(".nav").forEach((button) => {
      if (button.dataset.view === view) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    });
    const [title, subtitle] = VIEWS[view];
    $("#view-title").textContent = title;
    $("#view-subtitle").textContent = subtitle;
    if (view !== "chat") history.replaceState(null, "", `#/${view}`);
    if (view === "objectives") loadObjectives().catch(reportError);
    if (view === "memory") loadMemory().catch(reportError);
    if (view === "activity") loadActivity().catch(reportError);
    if (view === "system") loadSystem().catch(reportError);
    if (view === "settings") loadSettings().catch(reportError);
  }

  function reportError(error) {
    if (error && error.message === "unauthorised") return;
    banner(error && error.message ? error.message : "Something went wrong.", { error: true });
  }

  // ---------------------------------------------------------------- diagnostics
  async function refreshDiagnostics() {
    try {
      const data = await api("/v1/diagnostics");
      state.diagnostics = data;
      banner("");
      const dot = $("#health-dot");
      dot.className = `dot ${data.health.status === "ok" ? "ok" : data.health.status}`;
      const warnings = data.health.issues.filter((i) => i.severity !== "info").length;
      $("#health-text").textContent = data.health.status === "ok"
        ? (warnings ? `${warnings} warning${warnings === 1 ? "" : "s"}` : "All systems healthy")
        : data.health.status === "warning" ? "Attention needed" : "Degraded";
      $("#health-text").title = data.health.issues.map((i) => `${i.severity}: ${i.message}`).join("\n");
      $("#version-label").textContent = `v${data.version} · schema ${data.schema_version}`;
      const runtime = data.runtime || {};
      const runtimeChip = $("#runtime-chip");
      runtimeChip.textContent = runtime.enabled ? "runtime active" : "runtime paused";
      runtimeChip.className = `chip ${runtime.enabled ? "ok" : "warn"}`;
      if (state.view === "system") renderSystem(data);
      if (state.view === "settings") renderInstall(data);
    } catch (error) {
      if (error.message !== "unauthorised") {
        $("#health-dot").className = "dot error";
        $("#health-text").textContent = "Cannot reach runtime";
      }
    }
  }

  // ---------------------------------------------------------------- conversation
  function addMessage(role, text, evidence) {
    const log = $("#chat-log");
    const empty = $("#chat-empty");
    if (empty) empty.remove();
    const bubble = el("article", { class: `msg ${role}` },
      el("div", { class: "who", text: role === "owner" ? "You" : "JARVIS" }),
      el("div", { class: "text", text: text || "…" }));
    if (evidence) bubble.append(evidenceNode(evidence));
    log.append(bubble);
    log.scrollTop = log.scrollHeight;
    return bubble;
  }

  function evidenceNode(evidence) {
    const details = el("details", { class: "evidence" },
      el("summary", { text: evidence.summary }));
    if (evidence.details) details.append(el("pre", { class: "small", text: evidence.details }));
    return details;
  }

  // The API reports verification in two shapes: the pipeline returns {state, evidence},
  // objectives return {met, checks}. Reading only `verified` (the original code) showed
  // "verification n/a" even when every check had passed -- found in Mission 013.
  function verificationLabel(verification) {
    if (!verification || typeof verification !== "object") return null;
    const passed = verification.met !== undefined ? verification.met
      : (verification.evidence && verification.evidence.met !== undefined ? verification.evidence.met
        : verification.verified);
    const state = verification.state;
    if (passed === true || state === "verified") return "verified";
    if (passed === false || state === "failed" || state === "unverified") return "not verified";
    if (state) return `verification ${String(state).replace(/_/g, " ")}`;
    return null;
  }

  async function sendMessage(text) {
    if (!text.trim() || state.busy.has("chat")) return;
    state.busy.add("chat");
    $("#send-button").disabled = true;
    banner("");
    addMessage("owner", text);
    const pending = addMessage("jarvis", "");
    pending.classList.add("pending");
    pending.querySelector(".text").append(el("span", { class: "spinner" }), el("span", { text: "Thinking…" }));
    try {
      const result = await api("/v1/pipeline", { method: "POST", body: { message: text } });
      pending.remove();
      const verification = result.verification || {};
      const verified = verificationLabel(verification);
      const summary = [
        `route ${fmt(result.route, "unknown")}`,
        `status ${fmt(result.status)}`,
        verified === null ? "verification n/a" : verified,
        result.objective_id ? `objective ${result.objective_id}` : null,
      ].filter(Boolean).join(" · ");
      const answer = result.answer || (result.status === "failed"
        ? (result.error && (result.error.message || result.error.type)) || "That request failed."
        : "No answer was produced.");
      const evidence = {
        summary,
        details: JSON.stringify({
          run_id: result.run_id, stages: (result.stages || []).map((s) => s.stage),
          verification: result.verification, notes: result.notes, error: result.error,
        }, null, 2),
      };
      addMessage("jarvis", answer, evidence);
      if (result.objective_id) {
        toast("Objective created. Track it in Objectives.");
        refreshDiagnostics();
      }
    } catch (error) {
      pending.remove();
      if (error.message !== "unauthorised") {
        addMessage("jarvis", `I couldn't complete that: ${error.message}`, null).classList.add("error");
      }
    } finally {
      state.busy.delete("chat");
      $("#send-button").disabled = false;
      $("#chat-input").focus();
    }
  }

  // ---------------------------------------------------------------- objectives
  function objectiveMatches(filter, objective) {
    if (filter === "all") return true;
    if (filter === "active") return ["active", "running", "planning", "pending"].includes(objective.status);
    if (filter === "blocked") return ["blocked", "awaiting_approval", "needs_approval"].includes(objective.status)
      || objective.outcome === "needs_approval";
    return ["completed", "failed", "cancelled", "expired"].includes(objective.status)
      || ["completed", "failed", "cancelled"].includes(objective.outcome);
  }

  function statusTone(status) {
    if (["completed", "succeeded", "ok", "done", "available", "enabled", "active"].includes(status)) return "ok";
    if (["failed", "error", "denied", "cancelled", "unavailable"].includes(status)) return "error";
    if (["blocked", "needs_approval", "awaiting_approval", "paused", "warning"].includes(status)) return "warn";
    return "";
  }

  function renderObjectives() {
    const container = $("#objectives-list");
    container.replaceChildren();
    const items = state.objectives.filter((objective) => objectiveMatches(state.filter, objective));
    if (!items.length) {
      container.append(el("div", { class: "empty" },
        el("h3", { text: state.filter === "all" ? "No objectives yet" : "Nothing in this filter" }),
        el("p", { text: state.filter === "all"
          ? "Ask JARVIS for something that takes more than one step and it becomes an objective here."
          : "Switch filters to see the other objectives." })));
      return;
    }
    for (const objective of items) {
      const finished = objective.finished_at ? `finished ${when(objective.finished_at)}` : null;
      const verification = objective.verification ? verificationLabel(objective.verification) : null;
      const actions = el("div", { class: "row-actions" });
      if (["active", "running", "planning", "blocked", "awaiting_approval", "pending"].includes(objective.status)) {
        actions.append(el("button", {
          class: "ghost small", type: "button", text: "Cancel",
          onclick: () => act(`/v1/objectives/${objective.id}/cancel`, {}, "Objective cancelled"),
        }));
      }
      if (["blocked", "awaiting_approval", "failed", "cancelled"].includes(objective.status)
          || ["failed", "cancelled", "needs_approval"].includes(objective.outcome)) {
        actions.append(el("button", {
          class: "ghost small", type: "button", text: "Resume",
          onclick: () => act(`/v1/objectives/${objective.id}/resume`, {}, "Objective resumed"),
        }));
      }
      container.append(el("article", { class: "item" },
        el("div", { class: "head" },
          el("span", { class: "title", text: objective.request || objective.objective || objective.id }),
          chip(objective.status || "unknown", statusTone(objective.status))),
        el("div", { class: "meta" },
          el("span", { text: `priority ${fmt(objective.priority)}` }),
          objective.outcome ? el("span", { text: `outcome ${objective.outcome}` }) : null,
          objective.deadline ? el("span", { text: `deadline ${fmt(objective.deadline)}` }) : null,
          verification ? el("span", { text: verification }) : null,
          finished ? el("span", { text: finished }) : null),
        objective.outcome_reason ? el("div", { class: "body", text: objective.outcome_reason }) : null,
        actions.childElementCount ? actions : null));
    }
  }

  async function act(path, body, success) {
    try {
      await api(path, { method: "POST", body });
      toast(success);
      await loadObjectives();
      await refreshDiagnostics();
    } catch (error) { reportError(error); }
  }

  async function loadObjectives() {
    state.objectives = await api("/v1/objectives");
    renderObjectives();
  }

  // ---------------------------------------------------------------- memory
  function memoryCard(item, { showActions = true } = {}) {
    const value = item.value || item.text || item.summary || "";
    const provenance = item.source ? `source ${item.source}` : null;
    const confidence = item.confidence ? `confidence ${item.confidence}` : null;
    const actions = el("div", { class: "row-actions" });
    if (showActions && item.id) {
      actions.append(el("button", {
        class: "ghost small", type: "button", text: "Inspect",
        onclick: () => inspectMemory(item.id),
      }));
      actions.append(el("button", {
        class: "ghost small danger", type: "button", text: "Delete…",
        onclick: () => forgetMemory(item),
      }));
    }
    return el("article", { class: "item" },
      el("div", { class: "head" },
        el("span", { class: "title", text: value.slice(0, 220) || "(empty)" }),
        chip(item.kind || "memory", "subtle")),
      el("div", { class: "meta" },
        item.id ? el("span", { text: `#${item.id}` }) : null,
        provenance ? el("span", { text: provenance }) : null,
        confidence ? el("span", { text: confidence }) : null,
        item.epistemic ? el("span", { text: item.epistemic }) : null,
        item.created_at ? el("span", { text: when(item.created_at) }) : null),
      item.kind && item.kind !== "fact" && item.summary ? el("div", { class: "body", text: item.summary }) : null,
      actions.childElementCount ? actions : null);
  }

  async function inspectMemory(id) {
    try {
      const detail = await api(`/v1/memory/items/${id}`);
      const related = await api(`/v1/memory/items/${id}/related`).catch(() => null);
      openDialog(`Memory #${id}`, el("pre", { class: "small", text: JSON.stringify(
        related ? { item: detail, related } : detail, null, 2) }));
    } catch (error) { reportError(error); }
  }

  async function forgetMemory(item) {
    const reason = prompt(`Delete memory #${item.id}? This erases its versions and source text.\n\nReason (recorded in the audit log):`);
    if (!reason || !reason.trim()) return;
    try {
      const report = await api("/v1/memory/forget", { method: "POST", body: { memory_id: item.id, reason: reason.slice(0, 200) } });
      toast(`Deleted #${item.id} (${report.action || "erased"})`);
      await loadMemory();
      await refreshDiagnostics();
    } catch (error) { reportError(error); }
  }

  async function loadMemory() {
    const [stats, items, brief] = await Promise.all([
      api("/v1/memory/stats"), api("/v1/memory/items?limit=50"), api("/v1/memory/brief").catch(() => null),
    ]);
    const list = $("#memory-list");
    list.replaceChildren();
    if (!items.length) {
      list.append(el("div", { class: "empty" },
        el("h3", { text: "Memory is empty" }),
        el("p", { text: "Tell JARVIS something worth keeping — it stores facts, decisions and preferences with provenance." })));
    } else {
      items.forEach((item) => list.append(memoryCard(item)));
    }
    const dl = $("#memory-stats");
    dl.replaceChildren();
    const rows = [
      ["Items by status", Object.entries(stats.by_status || {}).map(([k, v]) => `${k}: ${v}`).join(", ") || "0"],
      ["Kinds", Object.entries(stats.by_kind || {}).map(([k, v]) => `${k}: ${v}`).join(", ") || "none"],
      ["Open conflicts", fmt(stats.conflicts_open, "0")],
      ["Links between items", fmt(stats.links, "0")],
      ["Consolidations", fmt(stats.consolidations, "0")],
      ["Retrieval", stats.embedding_backend ? `embeddings (${stats.embedding_backend})` : "FTS5 lexical + recency"],
    ];
    for (const [term, value] of rows) {
      dl.append(el("div", {}, el("dt", { text: term }), el("dd", { text: String(value) })));
    }
    $("#memory-privacy").textContent = brief && brief.summary
      ? brief.summary
      : "Memory is stored in the local SQLite database, versioned, and erased with a recorded reason. Model providers only see what the current request needs, and never when sensitive data is withheld.";
  }

  // ---------------------------------------------------------------- activity
  async function loadActivity() {
    const [notifications, events, observations] = await Promise.all([
      api("/v1/notifications?limit=30"),
      api("/v1/events?limit=40"),
      api("/v1/events/observations?limit=30"),
    ]);
    const notifList = $("#notifications-list");
    notifList.replaceChildren();
    if (!notifications.length) {
      notifList.append(el("div", { class: "empty" }, el("p", { text: "No notifications yet. Monitoring changes appear here." })));
    }
    notifications.forEach((item) => {
      const actions = el("div", { class: "row-actions" });
      if (item.status !== "acknowledged") {
        actions.append(el("button", {
          class: "ghost small", type: "button", text: "Acknowledge",
          onclick: () => act(`/v1/notifications/${item.id}/ack`, {}, "Notification acknowledged")
            .then(() => loadActivity()),
        }));
      }
      notifList.append(el("article", { class: "item" },
        el("div", { class: "head" },
          el("span", { class: "title", text: item.title || item.summary || item.kind || "Notification" }),
          chip(item.priority || item.status, statusTone(item.status))),
        el("div", { class: "meta" },
          item.status ? el("span", { text: `status ${item.status}` }) : null,
          item.created_at ? el("span", { text: when(item.created_at) }) : null,
          item.delivery && item.delivery.state ? el("span", { text: `delivery ${item.delivery.state}` }) : null),
        item.body || item.summary ? el("div", { class: "body", text: item.body || item.summary }) : null,
        actions));
    });

    const observed = $("#events-list");
    observed.replaceChildren();
    $("#event-count").textContent = String(observations.length);
    if (!observations.length) {
      observed.append(el("div", { class: "empty" }, el("p", { text: "No observed events. Enable a monitoring source in System." })));
    }
    observations.forEach((event) => {
      observed.append(el("article", { class: "item" },
        el("div", { class: "head" },
          el("span", { class: "title", text: event.summary || `${event.entity || event.source} changed` }),
          chip(event.priority || event.status || "event", statusTone(event.status))),
        el("div", { class: "meta" },
          el("span", { text: `${event.source || "source"} · ${event.kind || "event"}` }),
          event.observed_at ? el("span", { text: when(event.observed_at) }) : null)));
    });

    const log = $("#activity-list");
    log.replaceChildren();
    events.forEach((event) => {
      log.append(el("article", { class: "item" },
        el("div", { class: "head" },
          el("span", { class: "title", text: `${event.kind}${event.target ? ` · ${event.target}` : ""}` }),
          chip(event.decision || "event", statusTone(event.decision))),
        el("div", { class: "meta" },
          el("span", { text: when(event.ts) }),
          event.actor ? el("span", { text: `by ${event.actor}` }) : null),
        event.text ? el("div", { class: "body", text: event.text }) : null));
    });
  }

  // ---------------------------------------------------------------- system
  function statCard(label, value, note) {
    return el("div", { class: "card" }, el("h3", { text: label }),
      el("p", { class: "small muted", text: value === null || value === undefined ? "unavailable" : String(value) }),
      note ? el("p", { class: "hint", text: note }) : null);
  }

  function renderSystem(data) {
    const health = $("#health-panel");
    health.replaceChildren(
      el("div", { class: "card-head" },
        el("h3", { text: `Overall health: ${data.health.status}` }),
        chip(`checked ${when(data.generated_at)}`, "subtle")),
      el("div", { class: "list compact" },
        data.health.issues.length
          ? data.health.issues.map((issue) => el("div", { class: "item" },
              el("div", { class: "head" },
                el("span", { class: "title", text: issue.message }),
                chip(issue.severity, issue.severity === "error" ? "error" : issue.severity === "warning" ? "warn" : "subtle"))))
          : el("p", { class: "small muted", text: "No issues reported." })));

    const resources = data.resources || {};
    const runtime = data.runtime || {};
    const objectives = data.objectives || {};
    const memory = data.memory || {};
    const cards = $("#system-cards");
    cards.replaceChildren(
      statCard("Runtime", runtime.enabled ? "active" : "paused",
        `${runtime.ticks ? runtime.ticks.total : 0} ticks · ${runtime.ticks ? runtime.ticks.failed : 0} failed · delivery ${runtime.delivery || "at-least-once"}`),
      statCard("Model", (data.capabilities.provider || {}).status === "configured"
        ? `${data.capabilities.provider.name} / ${data.capabilities.provider.model}` : "not configured",
        (data.capabilities.provider || {}).reason || "configured is not the same as reachable"),
      statCard("Objectives", `${objectives.total || 0} total`,
        `${objectives.needs_approval || 0} need approval`),
      statCard("Memory", `${memory.active || 0} active`,
        `${memory.conflicts || 0} open conflicts · FTS5 ${memory.fts5 ? "on" : "off"}`),
      statCard("Scheduler", `${data.scheduler.total || 0} schedules`,
        `${data.scheduler.due_now || 0} due now`),
      statCard("Resources", `${fmt(resources.rss_mb)} MB RSS`,
        `${fmt(resources.threads)} threads · DB ${bytes((resources.database || {}).total_bytes)}`),
      statCard("Capabilities", `${((data.capabilities.registry || {}).counts || {}).total || 0} registered`,
        `${(((data.capabilities.registry || {}).counts || {}).by_status || {}).unavailable || 0} unavailable on this machine`),
    );

    const monitors = $("#monitors-list");
    monitors.replaceChildren();
    (data.monitors.sources || []).forEach((source) => {
      const button = el("button", {
        class: "ghost small", type: "button",
        text: source.enabled ? "Disable" : "Enable",
        disabled: !source.available,
        title: source.available ? "" : "This source cannot run on this machine",
        onclick: () => toggleMonitor(source),
      });
      monitors.append(el("article", { class: "item" },
        el("div", { class: "head" },
          el("span", { class: "title", text: source.name }),
          chip(source.enabled ? "enabled" : "off", source.enabled ? "ok" : "subtle")),
        el("div", { class: "meta" },
          el("span", { text: `${source.kind} · every ${Math.round(source.interval || 0)}s` }),
          el("span", { text: source.available ? "available" : "unavailable" }),
          source.failures ? el("span", { text: `${source.failures} failure(s)` }) : null),
        source.last_error ? el("div", { class: "body", text: source.last_error }) : null,
        button));
    });

    const runtimePanel = $("#runtime-panel");
    runtimePanel.replaceChildren();
    const rt = data.runtime || {};
    const rtRows = [
      ["State", rt.enabled ? "enabled (kill switch off)" : "paused (kill switch on)"],
      ["Ticks", `${(rt.ticks || {}).total || 0} total · ${(rt.ticks || {}).failed || 0} failed`],
      ["Last tick", rt.last_tick ? `${when(rt.last_tick.at)} · ${rt.last_tick.outcome}` : "never"],
      ["Delivery", rt.delivery || "at-least-once"],
      ["Exactly once", fmt(rt.exactly_once === undefined ? false : rt.exactly_once)],
      ["Model calls on quiet ticks", fmt(rt.tick_calls_model === undefined ? false : rt.tick_calls_model)],
    ];
    rtRows.forEach(([term, value]) => runtimePanel.append(el("div", { class: "item" },
      el("div", { class: "meta" }, el("span", { text: term })), el("div", { class: "body", text: value }))));
    $("#runtime-toggle").textContent = rt.enabled ? "Pause" : "Start";
    $("#runtime-toggle").dataset.enabled = rt.enabled ? "1" : "0";

    const voice = $("#voice-panel");
    voice.replaceChildren();
    const components = (data.voice || {}).components || {};
    Object.entries(components).forEach(([name, component]) => {
      voice.append(el("article", { class: "item" },
        el("div", { class: "head" },
          el("span", { class: "title", text: `Voice ${name}` }),
          chip(component.available ? "available" : "unavailable", component.available ? "ok" : "warn")),
        el("div", { class: "meta" },
          el("span", { text: component.name || component.adapter || "no adapter" }),
          component.reason ? el("span", { text: component.reason }) : null)));
    });
    const provider = data.capabilities.provider || {};
    voice.append(el("article", { class: "item" },
      el("div", { class: "head" },
        el("span", { class: "title", text: "Model provider" }),
        chip(provider.status || "unknown", provider.status === "configured" ? "ok" : "warn")),
      el("div", { class: "meta" },
        el("span", { text: provider.name ? `${provider.name} / ${provider.model}` : (provider.reason || "not configured") }))));
    voice.append(el("p", { class: "hint", text:
      "Voice capture and synthesis are optional. This page never opens the microphone; voice needs a local adapter installed on the machine." }));

    // Diagnostic detail the System view claimed to show but did not render until Mission 013:
    // recent failed operations and what the last start had to recover.
    const failures = data.failures || {};
    const recent = failures.recent || [];
    $("#failure-count").textContent = String(recent.length);
    const failureList = $("#failures-list");
    failureList.replaceChildren();
    if (!recent.length) {
      failureList.append(el("p", { class: "small muted", text: "No failed operations recorded." }));
    } else {
      recent.slice(0, 20).forEach((failure) => failureList.append(el("article", { class: "item" },
        el("div", { class: "head" },
          el("span", { class: "title", text: `${failure.capability || failure.kind || "operation"} · ${failure.error_type || failure.status || "failed"}` }),
          chip(failure.status || "failed", "error")),
        el("div", { class: "meta" },
          el("span", { text: when(failure.at || failure.updated_at) }),
          failure.message ? el("span", { text: String(failure.message).slice(0, 160) }) : null))));
    }
    const recovery = data.recovery || {};
    const recoveryPanel = $("#recovery-panel");
    recoveryPanel.replaceChildren();
    const rows = [
      ["Interrupted operations", (recovery.interrupted_operations || []).length],
      ["Interrupted objectives", (recovery.interrupted_objectives || []).length],
      ["Unfinished objectives", (recovery.unfinished_objectives || []).length],
      ["Expired events purged at start", recovery.purged_expired_events || 0],
      ["Expired memories purged at start", recovery.purged_expired_memories || 0],
      ["Interrupted cycles", recovery.interrupted_cycles || 0],
    ];
    rows.forEach(([term, value]) => recoveryPanel.append(el("div", { class: "item" },
      el("div", { class: "meta" }, el("span", { text: term })), el("div", { class: "body", text: String(value) }))));

    const registry = (data.capabilities && data.capabilities.registry) || { capabilities: [] };
    $("#registry-count").textContent = `${(registry.counts || {}).total || 0} entries`;
    const panel = $("#registry-panel");
    panel.replaceChildren();
    const entries = registry.capabilities || [];
    const ordered = entries.slice().sort((a, b) => (a.status === b.status ? a.name.localeCompare(b.name) : a.status === "available" ? 1 : -1));
    ordered.forEach((entry) => {
      panel.append(el("article", { class: "item" },
        el("div", { class: "head" },
          el("span", { class: "title", text: entry.name }),
          chip(entry.status, statusTone(entry.status))),
        el("div", { class: "meta" },
          el("span", { text: entry.kind }),
          el("span", { text: entry.permissions })),
        el("div", { class: "body", text: entry.description }),
        entry.reason ? el("div", { class: "meta" }, el("span", { text: entry.reason })) : null));
    });
  }

  async function toggleMonitor(source) {
    try {
      await api("/v1/monitors", { method: "POST", body: { name: source.name, enabled: !source.enabled } });
      toast(`${source.name} ${source.enabled ? "disabled" : "enabled"}`);
      await loadSystem();
    } catch (error) { reportError(error); }
  }

  async function loadSystem() {
    const data = state.diagnostics || await api("/v1/diagnostics");
    state.diagnostics = data;
    renderSystem(data);
    $("#runtime-panel").scrollTop = 0;
  }

  async function runtimeAction(action) {
    try {
      if (action === "tick") {
        const result = await api("/v1/runtime/tick", { method: "POST", body: {} });
        toast(`Tick ${result.outcome || "done"}`);
      } else {
        const runtime = (state.diagnostics || {}).runtime || {};
        const enable = !runtime.enabled;
        await api(enable ? "/v1/runtime/start" : "/v1/runtime/stop", { method: "POST", body: {} });
        toast(enable ? "Proactive runtime started" : "Proactive runtime paused (kill switch on)");
      }
      await refreshDiagnostics();
      if (state.view === "system") await loadSystem();
    } catch (error) { reportError(error); }
  }

  // ---------------------------------------------------------------- settings
  async function loadSettings() {
    const [attention, inventory] = await Promise.all([
      api("/v1/attention"), api("/v1/notifications/inventory"),
    ]);
    const prefs = attention.preferences || {};
    $("#quiet-hours").value = Array.isArray(prefs.quiet_hours) ? prefs.quiet_hours.join("-") : "off";
    $("#interrupt-from").value = prefs.interrupt_from || "high";
    $("#hourly-budget").value = prefs.hourly_budget === undefined ? 12 : prefs.hourly_budget;
    $("#voice-channel").checked = Boolean(prefs.voice_channel);
    $("#dry-run").checked = Boolean(prefs.dry_run);

    const channels = $("#channels-panel");
    channels.replaceChildren();
    Object.entries(inventory.channels || {}).forEach(([name, info]) => {
      channels.append(el("article", { class: "item" },
        el("div", { class: "head" },
          el("span", { class: "title", text: name }),
          chip(info.available ? "available" : "unavailable", info.available ? "ok" : "warn")),
        info.reason ? el("div", { class: "body", text: info.reason }) : null));
    });
    renderInstall(state.diagnostics);
  }

  function renderInstall(data) {
    if (!data) return;
    const dl = $("#install-stats");
    dl.replaceChildren();
    const resources = data.resources || {};
    const rows = [
      ["Version", `v${data.version}`],
      ["Schema", String(data.schema_version)],
      ["Data directory", resources.home || "unknown"],
      ["Workspace", resources.workspace || "unknown"],
      ["Database", `${bytes((resources.database || {}).total_bytes)} · ${(resources.database || {}).path || ""}`],
      ["Process", `pid ${fmt(resources.pid)} · ${fmt(resources.rss_mb)} MB RSS`],
      ["Recovery at startup", (data.recovery && data.recovery.note) ? data.recovery.note
        : (data.recovery && data.recovery.interrupted_operations !== undefined
          ? `${data.recovery.interrupted_operations} interrupted operation(s) recovered` : "nothing to recover")],
    ];
    rows.forEach(([term, value]) => dl.append(el("div", {}, el("dt", { text: term }), el("dd", { text: value }))));
  }

  async function savePreferences(event) {
    event.preventDefault();
    const quiet = $("#quiet-hours").value.trim();
    const hourly = Number($("#hourly-budget").value);
    const changes = {
      quiet_hours: quiet === "" || quiet.toLowerCase() === "off" ? null : quiet,
      interrupt_from: $("#interrupt-from").value,
      voice_channel: $("#voice-channel").checked,
      dry_run: $("#dry-run").checked,
    };
    if (Number.isFinite(hourly)) changes.hourly_budget = hourly;
    try {
      await api("/v1/attention", { method: "POST", body: changes });
      toast("Preferences saved");
      await refreshDiagnostics();
    } catch (error) { reportError(error); }
  }

  // ---------------------------------------------------------------- dialog
  function openDialog(title, content) {
    const existing = $("#dialog");
    if (existing) existing.remove();
    const close = () => dialog.remove();
    const dialog = el("div", { id: "dialog", class: "login", role: "dialog", "aria-modal": "true" },
      el("div", { class: "login-card" },
        el("div", { class: "card-head" }, el("h1", { text: title }),
          el("button", { class: "ghost small", type: "button", text: "Close", onclick: close })),
        content));
    dialog.addEventListener("click", (event) => { if (event.target === dialog) close(); });
    document.body.append(dialog);
    const focusable = dialog.querySelector("button");
    if (focusable) focusable.focus();
    document.addEventListener("keydown", function escape(event) {
      if (event.key === "Escape") { close(); document.removeEventListener("keydown", escape); }
    });
  }

  // ---------------------------------------------------------------- wiring
  $("#login-form").addEventListener("submit", (event) => {
    event.preventDefault();
    if (!adoptToken($("#token-input").value)) {
      $("#login-error").hidden = false;
      $("#login-error").textContent = "A token is required.";
      return;
    }
    $("#login-error").hidden = true;
    startShell();
  });

  $$(".nav").forEach((button) => button.addEventListener("click", () => showView(button.dataset.view)));

  $("#chat-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const input = $("#chat-input");
    const text = input.value;
    input.value = "";
    input.style.height = "auto";
    sendMessage(text);
  });

  $("#chat-input").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      $("#chat-form").requestSubmit();
    }
  });
  $("#chat-input").addEventListener("input", (event) => {
    const input = event.target;
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight, 180)}px`;
  });

  $("#chat-log").addEventListener("click", (event) => {
    const suggestion = event.target.closest(".suggestion");
    if (!suggestion) return;
    $("#chat-input").value = suggestion.textContent;
    $("#chat-form").requestSubmit();
  });

  $$(".filter").forEach((button) => button.addEventListener("click", () => {
    state.filter = button.dataset.filter;
    $$(".filter").forEach((other) => other.classList.toggle("active", other === button));
    renderObjectives();
  }));

  $("#objective-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const input = $("#objective-input");
    const request = input.value.trim();
    if (!request) return;
    input.value = "";
    try {
      const view = await api("/v1/objectives", { method: "POST", body: { request } });
      const status = view.objective ? view.objective.status : "created";
      toast(`Objective ${status}`);
      await loadObjectives();
      await refreshDiagnostics();
    } catch (error) { reportError(error); }
  });

  $("#memory-search-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const query = $("#memory-search").value.trim();
    if (!query) return;
    const list = $("#memory-list");
    list.replaceChildren(el("p", { class: "small muted", text: "Searching…" }));
    try {
      const hits = await api(`/v1/memory/search?q=${encodeURIComponent(query)}`);
      list.replaceChildren();
      if (!hits.length) {
        list.append(el("div", { class: "empty" }, el("h3", { text: "No matches" }),
          el("p", { text: "Retrieval is lexical: try a word JARVIS actually stored." })));
        return;
      }
      hits.forEach((hit) => list.append(memoryCard({
        id: hit.item_id || (hit.item && hit.item.id), value: hit.text || hit.value || (hit.item && hit.item.value),
        kind: hit.kind || (hit.item && hit.item.kind), source: hit.source || (hit.item && hit.item.source),
        confidence: hit.confidence, created_at: hit.created_at || (hit.item && hit.item.created_at),
      }, { showActions: true })));
    } catch (error) { reportError(error); }
  });

  $("#memory-consolidate").addEventListener("click", async () => {
    try {
      const report = await api("/v1/memory/consolidate", { method: "POST", body: {} });
      toast(`Consolidation: ${report.merged === undefined ? "done" : `${report.merged} merged`}`);
      await loadMemory();
    } catch (error) { reportError(error); }
  });

  $("#deliver-notifications").addEventListener("click", async () => {
    try {
      const result = await api("/v1/notifications/deliver", { method: "POST", body: { force: false } });
      toast(`Delivery attempt: ${result.delivered === undefined ? "done" : `${result.delivered} delivered`}`);
      await loadActivity();
    } catch (error) { reportError(error); }
  });

  $("#attention-form").addEventListener("submit", savePreferences);
  $("#runtime-tick").addEventListener("click", () => runtimeAction("tick"));
  $("#runtime-toggle").addEventListener("click", () => runtimeAction("toggle"));
  $("#settings-shutdown").addEventListener("click", async () => {
    if (!confirm("Stop the proactive runtime? Monitoring and proactive notifications will pause until you start it again.")) return;
    try {
      await api("/v1/runtime/stop", { method: "POST", body: {} });
      toast("Runtime paused");
      await refreshDiagnostics();
    } catch (error) { reportError(error); }
  });

  $("#refresh-button").addEventListener("click", () => {
    refreshDiagnostics();
    if (state.view === "objectives") loadObjectives().catch(reportError);
    if (state.view === "memory") loadMemory().catch(reportError);
    if (state.view === "activity") loadActivity().catch(reportError);
    if (state.view === "system") loadSystem().catch(reportError);
    if (state.view === "settings") loadSettings().catch(reportError);
    toast("Refreshed");
  });

  $("#theme-toggle").addEventListener("click", () => {
    setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
  });
  $("#lock-button").addEventListener("click", () => lock(""));
  $("#settings-lock").addEventListener("click", () => lock(""));

  window.addEventListener("hashchange", () => { if (state.token) route(); });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && state.token) refreshDiagnostics();
  });

  // ---------------------------------------------------------------- boot
  setTheme(localStorage.getItem(THEME_KEY) || "dark");
  const bootToken = (() => {
    if (state.token) return state.token;
    const match = (location.hash || "").match(/^#token=([^&]+)/);
    if (match) return decodeURIComponent(match[1]);
    return "";
  })();
  if (bootToken && adoptToken(bootToken)) {
    history.replaceState(null, "", "#/chat");
    startShell();
  } else {
    lock("");
  }
})();
