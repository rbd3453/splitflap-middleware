(() => {
  "use strict";

  const THEME_KEY = "splitflap_theme";
  const TOKEN_KEY = "splitflap_api_token";
  const SECRET_MASK = "********";
  const DOW_NAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

  const state = {
    board: null,
    catalog: [],
    recipes: [],
    schedules: [],
    updateStatus: null,
    activeTab: "channels",
    pollTimerId: null,
    inFlightActions: 0,
    restarting: false,
    editingRecipe: null,
    editingChannel: null,
    maskedSecretKeys: new Set(),
    editingSchedule: null,
    previewTimerId: null,
  };

  const ICONS = {
    wb_sunny: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/></svg>',
    schedule: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
    sports_score: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 9H4a2 2 0 0 1-2-2V5h4M18 9h2a2 2 0 0 0 2-2V5h-4M6 4h12v6a6 6 0 0 1-12 0V4zM12 16v4M8 20h8"/></svg>',
    flight: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 16v-2l-8-5V3.5a1.5 1.5 0 0 0-3 0V9l-8 5v2l8-2.5V19l-2 1.5V22l3.5-1 3.5 1v-1.5L13 19v-5.5l8 2.5z"/></svg>',
    format_quote: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10 11H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h4v6zm0 0v3a3 3 0 0 1-3 3H6M20 11h-4a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h4v6zm0 0v3a3 3 0 0 1-3 3h-1"/></svg>',
    trending_up: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 7l-8.5 8.5-5-5L2 17M16 7h6v6"/></svg>',
    music_note: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>',
    default: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 12h18M9 4v16M15 4v16"/></svg>',
  };

  function iconSvg(name) {
    return ICONS[name] || ICONS.default;
  }

  function $(id) {
    return document.getElementById(id);
  }

  function getDimensions() {
    const dims = state.board && state.board.dimensions ? state.board.dimensions : {};
    const rows = Math.max(1, Number(dims.rows) || 1);
    const cols = Math.max(1, Number(dims.cols) || 3);
    const total = Math.max(rows * cols, Number(dims.total_characters) || rows * cols);
    return { rows, cols, total };
  }

  function getToken() {
    return sessionStorage.getItem(TOKEN_KEY) || "";
  }

  function setToken(token) {
    if (token) {
      sessionStorage.setItem(TOKEN_KEY, token);
    } else {
      sessionStorage.removeItem(TOKEN_KEY);
    }
  }

  function showAuthBanner(show) {
    $("auth-banner").classList.toggle("hidden", !show);
  }

  function showToast(message, kind = "info") {
    const container = $("toast-container");
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => {
      el.remove();
    }, 3600);
  }

  async function apiFetch(path, options = {}) {
    const cleanPath = String(path || "").replace(/^\/+/, "");
    const headers = new Headers(options.headers || {});
    const token = getToken();
    if (token) {
      headers.set("Authorization", `Bearer ${token}`);
    }
    if (options.body && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }

    const resp = await fetch(cleanPath, {
      ...options,
      headers,
    });

    if (resp.status === 401) {
      showAuthBanner(true);
      throw new Error("Authentication required");
    }

    const contentType = resp.headers.get("content-type") || "";
    const isJson = contentType.includes("application/json");
    const data = isJson ? await resp.json() : await resp.text();

    if (!resp.ok) {
      const detail =
        data && typeof data === "object" && data.detail
          ? String(data.detail)
          : `Request failed (${resp.status})`;
      const err = new Error(detail);
      err.status = resp.status;
      throw err;
    }

    showAuthBanner(false);
    return data;
  }

  async function withAction(fn) {
    state.inFlightActions += 1;
    try {
      return await fn();
    } finally {
      state.inFlightActions = Math.max(0, state.inFlightActions - 1);
    }
  }

  function formatFlapGrid(text, rows, cols) {
    const clean = String(text || "")
      .replace(/\r\n/g, "\n")
      .replace(/\r/g, "\n")
      .toUpperCase();
    const total = rows * cols;
    if (rows === 1) {
      return clean.replace(/\n/g, " ").slice(0, cols).padEnd(cols, " ");
    }
    if (!clean.includes("\n") && clean.length === total) {
      return clean;
    }
    const lines = clean.split("\n");
    const out = [];
    for (const line of lines) {
      if (out.length >= rows) break;
      out.push(line.slice(0, cols).padEnd(cols, " "));
    }
    while (out.length < rows) {
      out.push(" ".repeat(cols));
    }
    return out.join("");
  }

  function renderFlapGrid(container, text, rows, cols) {
    const padded = formatFlapGrid(text, rows, cols);
    container.style.setProperty("--cols", String(cols));
    container.innerHTML = "";
    for (let i = 0; i < rows * cols; i += 1) {
      const ch = padded[i] || " ";
      const tile = document.createElement("div");
      tile.className = "flap-tile";
      tile.textContent = ch === " " ? "\u00A0" : ch;
      container.appendChild(tile);
    }
  }

  function applyTheme(choice) {
    const root = document.documentElement;
    if (choice === "light" || choice === "dark") {
      root.setAttribute("data-theme", choice);
    } else {
      root.removeAttribute("data-theme");
    }
    localStorage.setItem(THEME_KEY, choice);
    document.querySelectorAll("[data-theme-choice]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.themeChoice === choice);
    });
  }

  function renderHeaderAndBoard() {
    const board = state.board;
    const pill = $("status-pill");
    const statusText = $("status-text");
    const meta = $("board-meta");
    const { rows, cols, total } = getDimensions();

    if (!board) {
      pill.className = "status-pill";
      statusText.textContent = "Connecting...";
      renderFlapGrid($("live-flap-grid"), "", rows, cols);
      return;
    }

    if (board.reachable) {
      pill.className = "status-pill online";
      const ver = board.version && board.version !== "unknown" ? ` • v${board.version}` : "";
      statusText.textContent = `Online • ${rows}×${cols}${ver}`;
      meta.textContent = `Device ${board.device_id} • ${total} characters`;
    } else {
      pill.className = "status-pill offline";
      statusText.textContent = "Board Unreachable";
      meta.textContent = `Last known layout ${rows}×${cols} (${total} characters)`;
    }

    renderFlapGrid($("live-flap-grid"), board.current_text || "", rows, cols);
    $("live-flap-caption").textContent = board.current_text
      ? `ACTIVE: "${board.current_text}"`
      : "ACTIVE: (blank)";

    renderRotors();
    renderLayoutOptions();
  }

  function renderLayoutOptions() {
    const select = $("layout-select");
    const { rows, cols, total } = getDimensions();
    const pairs = [];
    for (let r = 1; r <= total; r += 1) {
      if (total % r === 0) {
        pairs.push([r, total / r]);
      }
    }
    select.innerHTML = "";
    for (const [r, c] of pairs) {
      const opt = document.createElement("option");
      opt.value = `${r}x${c}`;
      opt.textContent = `Layout ${r} × ${c}`;
      if (r === rows && c === cols) {
        opt.selected = true;
      }
      select.appendChild(opt);
    }
  }

  function renderRotors() {
    const list = $("rotors-list");
    const rotors = (state.board && state.board.rotors) || [];
    list.innerHTML = "";
    if (!rotors.length) {
      list.innerHTML = '<div class="helper-text">No rotor telemetry reported by board.</div>';
      return;
    }
    for (const rotor of rotors) {
      const row = document.createElement("div");
      row.className = "rotor-row";

      const left = document.createElement("div");
      left.style.display = "flex";
      left.style.alignItems = "center";
      left.style.gap = "10px";

      const charBox = document.createElement("div");
      charBox.className = "rotor-char";
      charBox.textContent = rotor.current_char === " " ? "\u00A0" : rotor.current_char || "?";

      const info = document.createElement("div");
      const roleLabel = rotor.role ? rotor.role.charAt(0).toUpperCase() + rotor.role.slice(1) : "Slave";
      const title = document.createElement("div");
      title.style.fontWeight = "600";
      title.textContent = `Rotor ${rotor.index} • ${roleLabel}`;

      const sub = document.createElement("div");
      sub.className = "helper-text";
      sub.textContent = `Status: ${rotor.status} • Home: "${rotor.home_char}" • Offset: ${rotor.step_offset}`;

      info.appendChild(title);
      info.appendChild(sub);
      left.appendChild(charBox);
      left.appendChild(info);

      const actions = document.createElement("div");
      actions.style.display = "flex";
      actions.style.gap = "6px";

      const wiggleBtn = document.createElement("button");
      wiggleBtn.type = "button";
      wiggleBtn.className = "btn btn-sm";
      wiggleBtn.textContent = "Wiggle";
      wiggleBtn.addEventListener("click", () => runCalibrate("wiggle", rotor.index));

      const homeBtn = document.createElement("button");
      homeBtn.type = "button";
      homeBtn.className = "btn btn-sm";
      homeBtn.textContent = "Home";
      homeBtn.addEventListener("click", () => runCalibrate("home", rotor.index));

      actions.appendChild(wiggleBtn);
      actions.appendChild(homeBtn);

      row.appendChild(left);
      row.appendChild(actions);
      list.appendChild(row);
    }
  }

  function findChannelDescriptor(type) {
    return state.catalog.find((ch) => ch.type === type) || null;
  }

  function summarizeRecipeConfig(recipe, descriptor) {
    const entries = Object.entries(recipe.config || {}).filter(
      ([, v]) => v !== null && v !== undefined && v !== ""
    );
    if (!entries.length) {
      return descriptor ? descriptor.description : recipe.type;
    }
    return entries
      .slice(0, 3)
      .map(([k, v]) => `${k}: ${v === SECRET_MASK ? "••••" : v}`)
      .join(" • ");
  }

  function renderRecipes() {
    const container = $("recipes-list");
    container.innerHTML = "";
    if (!state.recipes.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.style.gridColumn = "1 / -1";
      empty.innerHTML =
        "<p style='margin:0 0 8px;'>No channels configured yet.</p><p class='helper-text' style='margin:0;'>Click <strong>+ Add Channel</strong> to connect weather, clocks, sports, flights, or custom plugins.</p>";
      container.appendChild(empty);
      return;
    }

    for (const recipe of state.recipes) {
      const descriptor = findChannelDescriptor(recipe.type);
      const card = document.createElement("div");
      card.className = "card item-card";

      const head = document.createElement("div");
      head.className = "item-head";

      const titleWrap = document.createElement("div");
      titleWrap.className = "item-title-wrap";

      const icon = document.createElement("div");
      icon.className = "icon-box";
      icon.innerHTML = iconSvg(descriptor ? descriptor.icon : "default");

      const textWrap = document.createElement("div");
      textWrap.style.minWidth = "0";
      const h3 = document.createElement("h3");
      h3.className = "item-title";
      h3.textContent = recipe.name || (descriptor ? descriptor.name : recipe.type);
      const meta = document.createElement("div");
      meta.className = "item-meta";
      meta.textContent = summarizeRecipeConfig(recipe, descriptor);
      textWrap.appendChild(h3);
      textWrap.appendChild(meta);

      titleWrap.appendChild(icon);
      titleWrap.appendChild(textWrap);

      const toggleLabel = document.createElement("label");
      toggleLabel.className = "switch";
      toggleLabel.title = recipe.enabled ? "Disable channel" : "Enable channel";
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.checked = Boolean(recipe.enabled);
      checkbox.addEventListener("change", () => toggleRecipe(recipe, checkbox.checked));
      const slider = document.createElement("span");
      slider.className = "slider";
      toggleLabel.appendChild(checkbox);
      toggleLabel.appendChild(slider);

      head.appendChild(titleWrap);
      head.appendChild(toggleLabel);

      const badges = document.createElement("div");
      badges.className = "badges-row";
      badges.innerHTML = `
        <span class="badge">${recipe.type}</span>
        <span class="badge">Every ${recipe.refresh_interval_minutes}m</span>
        <span class="badge badge-accent">Priority ${recipe.priority}</span>
        ${recipe.transient ? `<span class="badge badge-warning">Transient ${recipe.hold_seconds}s</span>` : ""}
      `;

      const actions = document.createElement("div");
      actions.className = "item-actions";

      const pushBtn = document.createElement("button");
      pushBtn.type = "button";
      pushBtn.className = "btn btn-sm btn-primary";
      pushBtn.textContent = "Push Now";
      pushBtn.addEventListener("click", () => pushRecipe(recipe.id));

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-sm";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => openChannelEditor(recipe.type, recipe));

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-sm btn-danger";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", () => deleteRecipe(recipe.id));

      actions.appendChild(pushBtn);
      actions.appendChild(editBtn);
      actions.appendChild(delBtn);

      card.appendChild(head);
      card.appendChild(badges);
      card.appendChild(actions);
      container.appendChild(card);
    }
  }

  function formatCronHuman(cron) {
    const parts = String(cron || "").trim().split(/\s+/);
    if (parts.length !== 5) return cron;
    const [minStr, hourStr, dom, mon, dow] = parts;
    if (dom !== "*" || mon !== "*" || !/^\d+$/.test(minStr) || !/^\d+$/.test(hourStr)) {
      return `Cron: ${cron}`;
    }
    const hour = Number(hourStr);
    const min = Number(minStr);
    const ampm = hour >= 12 ? "PM" : "AM";
    const hour12 = hour % 12 || 12;
    const timeLabel = `${hour12}:${String(min).padStart(2, "0")} ${ampm}`;

    let dayLabel = "Every day";
    if (dow === "1-5") {
      dayLabel = "Weekdays";
    } else if (dow === "0,6" || dow === "6,0") {
      dayLabel = "Weekends";
    } else if (dow !== "*") {
      const nums = parseDowField(dow);
      if (nums) {
        dayLabel = nums.map((d) => DOW_NAMES[d]).join(", ");
      } else {
        return `Cron: ${cron}`;
      }
    }
    return `${timeLabel} • ${dayLabel}`;
  }

  function renderSchedules() {
    const container = $("schedules-list");
    container.innerHTML = "";
    if (!state.schedules.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.style.gridColumn = "1 / -1";
      empty.innerHTML =
        "<p style='margin:0 0 8px;'>No scheduled messages yet.</p><p class='helper-text' style='margin:0;'>Click <strong>+ Add Schedule</strong> to display timed messages automatically.</p>";
      container.appendChild(empty);
      return;
    }

    for (const sched of state.schedules) {
      const card = document.createElement("div");
      card.className = "card item-card";

      const head = document.createElement("div");
      head.className = "item-head";

      const left = document.createElement("div");
      left.style.minWidth = "0";
      const h3 = document.createElement("h3");
      h3.className = "item-title";
      h3.textContent = sched.name || sched.text;
      const meta = document.createElement("div");
      meta.className = "item-meta";
      meta.textContent = formatCronHuman(sched.cron);
      left.appendChild(h3);
      left.appendChild(meta);

      const toggleLabel = document.createElement("label");
      toggleLabel.className = "switch";
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.checked = Boolean(sched.enabled);
      checkbox.addEventListener("change", () => toggleSchedule(sched, checkbox.checked));
      const slider = document.createElement("span");
      slider.className = "slider";
      toggleLabel.appendChild(checkbox);
      toggleLabel.appendChild(slider);

      head.appendChild(left);
      head.appendChild(toggleLabel);

      const badges = document.createElement("div");
      badges.className = "badges-row";
      badges.innerHTML = `
        <span class="badge badge-accent" style="font-family: var(--font-flap);">${escapeHtml(sched.text)}</span>
        <span class="badge">Priority ${sched.priority}</span>
        ${sched.transient ? `<span class="badge badge-warning">Transient ${sched.hold_seconds}s</span>` : ""}
      `;

      const actions = document.createElement("div");
      actions.className = "item-actions";

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-sm";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => openScheduleEditor(sched));

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-sm btn-danger";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", () => deleteSchedule(sched.id));

      actions.appendChild(editBtn);
      actions.appendChild(delBtn);

      card.appendChild(head);
      card.appendChild(badges);
      card.appendChild(actions);
      container.appendChild(card);
    }
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function formatInstallMethod(method) {
    switch (method) {
      case "git":
        return "Pi / Git";
      case "home_assistant":
        return "Home Assistant";
      case "docker":
        return "Docker";
      case "cloud":
        return "Cloud";
      default:
        return method || "Package";
    }
  }

  function renderUpdateStatus() {
    const info = state.updateStatus;
    const headerBadge = $("header-update-badge");
    const availBox = $("update-available-box");
    const errBox = $("update-error-box");
    const applyBtn = $("apply-update-btn");
    const releaseLink = $("update-release-link");

    if (!info) {
      headerBadge.classList.add("hidden");
      availBox.classList.add("hidden");
      errBox.classList.add("hidden");
      applyBtn.classList.add("hidden");
      releaseLink.classList.add("hidden");
      return;
    }

    $("update-version").textContent = `v${info.current_version}`;
    $("update-method").textContent = formatInstallMethod(info.install_method);
    $("update-commit").textContent = info.current_commit || "N/A";
    $("update-checked-at").textContent = info.checked_at
      ? `Checked ${new Date(info.checked_at).toLocaleTimeString()}`
      : "Checked recently";

    if (info.error) {
      errBox.textContent = info.error;
      errBox.classList.remove("hidden");
    } else {
      errBox.classList.add("hidden");
    }

    if (info.update_available) {
      headerBadge.classList.remove("hidden");
      availBox.classList.remove("hidden");
      $("update-state").textContent = "Update available";

      if (info.commits_behind > 0) {
        $("update-available-title").textContent = `${info.commits_behind} commit${info.commits_behind === 1 ? "" : "s"} behind origin/main`;
      } else {
        $("update-available-title").textContent = `Version ${info.latest_version || ""} available`;
      }

      if (info.can_self_update) {
        $("update-available-summary").textContent = info.latest_summary || "Ready to pull and restart.";
        applyBtn.classList.remove("hidden");
        applyBtn.disabled = info.working_tree_dirty;
        if (info.working_tree_dirty) {
          $("update-available-summary").textContent +=
            " (Local uncommitted changes detected — clean git working tree to enable 1-click update.)";
        }
      } else {
        const hint =
          info.install_method === "home_assistant"
            ? "Update available — install via Home Assistant Apps panel."
            : "Update available — install via Home Assistant Apps panel or `docker compose pull && docker compose up -d`.";
        $("update-available-summary").textContent = info.latest_summary
          ? `${info.latest_summary} — ${hint}`
          : hint;
        applyBtn.classList.add("hidden");
      }
    } else {
      headerBadge.classList.add("hidden");
      availBox.classList.add("hidden");
      applyBtn.classList.add("hidden");
      $("update-state").textContent = info.error ? "Check failed" : "Up to date";
    }

    if (info.release_url) {
      releaseLink.href = info.release_url;
      releaseLink.classList.remove("hidden");
    } else {
      releaseLink.classList.add("hidden");
    }
  }

  async function refreshBoard() {
    try {
      state.board = await apiFetch("api/v1/board");
      renderHeaderAndBoard();
    } catch (err) {
      if (err.message !== "Authentication required") {
        $("status-pill").className = "status-pill error";
        $("status-text").textContent = "Middleware Error";
      }
    }
  }

  async function refreshCatalog() {
    try {
      const res = await apiFetch("api/v1/catalog");
      state.catalog = res.channels || [];
    } catch (err) {
      if (err.message !== "Authentication required") {
        showToast(err.message, "error");
      }
    }
  }

  async function refreshRecipes() {
    try {
      state.recipes = await apiFetch("api/v1/recipes");
      renderRecipes();
    } catch (err) {
      if (err.message !== "Authentication required") {
        showToast(err.message, "error");
      }
    }
  }

  async function refreshSchedules() {
    try {
      state.schedules = await apiFetch("api/v1/schedules");
      renderSchedules();
    } catch (err) {
      if (err.message !== "Authentication required") {
        showToast(err.message, "error");
      }
    }
  }

  async function refreshUpdateStatus(force = false) {
    const btn = $("check-updates-btn");
    btn.disabled = true;
    try {
      state.updateStatus = await apiFetch(
        `api/v1/system/update/status?force=${force ? "true" : "false"}`
      );
      renderUpdateStatus();
    } catch (err) {
      if (err.message !== "Authentication required") {
        showToast(err.message, "error");
      }
    } finally {
      btn.disabled = false;
    }
  }

  async function loadAllData() {
    await Promise.all([
      refreshBoard(),
      refreshCatalog(),
      refreshRecipes(),
      refreshSchedules(),
      refreshUpdateStatus(false),
    ]);
  }

  function scheduleNextPoll() {
    if (state.pollTimerId) {
      clearTimeout(state.pollTimerId);
      state.pollTimerId = null;
    }
    if (state.restarting) return;
    const delay = document.hidden ? 30000 : 5000;
    state.pollTimerId = setTimeout(async () => {
      if (!state.restarting && state.inFlightActions === 0) {
        await refreshBoard();
      }
      scheduleNextPoll();
    }, delay);
  }

  // Quick Send
  async function handleQuickSend(event) {
    event.preventDefault();
    const text = $("quick-send-input").value;
    const transient = $("quick-transient").checked;
    const holdSeconds = Number($("quick-hold").value || 30);
    const priority = Number($("quick-priority").value || 50);

    const btn = $("quick-send-btn");
    btn.disabled = true;
    try {
      const res = await withAction(() =>
        apiFetch("api/v1/display", {
          method: "POST",
          body: JSON.stringify({
            text,
            transient,
            hold_seconds: holdSeconds,
            priority,
          }),
        })
      );
      showToast(`Displayed "${res.formatted_text}"`, "success");
      await refreshBoard();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  }

  async function runCalibrate(action, rotorIndex) {
    try {
      await withAction(() =>
        apiFetch("api/v1/calibrate/action", {
          method: "POST",
          body: JSON.stringify({ action, rotor_index: rotorIndex }),
        })
      );
      showToast(`Sent ${action} to Rotor ${rotorIndex}`, "success");
      await refreshBoard();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function handleLayoutChange(event) {
    const [r, c] = event.target.value.split("x").map(Number);
    if (!r || !c) return;
    try {
      await withAction(() =>
        apiFetch("api/v1/layout", {
          method: "POST",
          body: JSON.stringify({ rows: r, cols: c }),
        })
      );
      showToast(`Layout updated to ${r}×${c}`, "success");
      await refreshBoard();
    } catch (err) {
      showToast(err.message, "error");
      renderLayoutOptions();
    }
  }

  // Recipes / Channels
  async function toggleRecipe(recipe, enabled) {
    try {
      await withAction(() =>
        apiFetch(`api/v1/recipes/${encodeURIComponent(recipe.id)}`, {
          method: "PUT",
          body: JSON.stringify({ ...recipe, enabled }),
        })
      );
      showToast(`${recipe.name || recipe.type} ${enabled ? "enabled" : "paused"}`, "success");
      await refreshRecipes();
    } catch (err) {
      showToast(err.message, "error");
      await refreshRecipes();
    }
  }

  async function pushRecipe(recipeId) {
    try {
      const res = await withAction(() =>
        apiFetch(`api/v1/recipes/${encodeURIComponent(recipeId)}/push`, {
          method: "POST",
        })
      );
      showToast(`Pushed "${res.formatted_text}"`, "success");
      await refreshBoard();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function deleteRecipe(recipeId) {
    try {
      await withAction(() =>
        apiFetch(`api/v1/recipes/${encodeURIComponent(recipeId)}`, {
          method: "DELETE",
        })
      );
      showToast("Channel deleted", "success");
      await refreshRecipes();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function openCatalogModal() {
    const grid = $("catalog-grid");
    grid.innerHTML = "";
    for (const channel of state.catalog) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "catalog-item";

      const icon = document.createElement("div");
      icon.className = "icon-box";
      icon.innerHTML = iconSvg(channel.icon);

      const copy = document.createElement("div");
      const title = document.createElement("div");
      title.style.fontWeight = "700";
      title.textContent = channel.name;
      const desc = document.createElement("div");
      desc.className = "helper-text";
      desc.textContent = channel.description;

      copy.appendChild(title);
      copy.appendChild(desc);
      btn.appendChild(icon);
      btn.appendChild(copy);
      btn.addEventListener("click", () => {
        closeModal("catalog");
        openChannelEditor(channel.type, null);
      });
      grid.appendChild(btn);
    }
    $("catalog-modal-backdrop").classList.remove("hidden");
  }

  function openChannelEditor(channelType, recipe) {
    const channel = findChannelDescriptor(channelType);
    if (!channel) {
      showToast(`Channel type "${channelType}" is unavailable`, "error");
      return;
    }

    state.editingChannel = channel;
    state.editingRecipe = recipe;
    state.maskedSecretKeys = new Set();

    $("channel-modal-title").textContent = recipe ? `Edit ${channel.name}` : `Add ${channel.name}`;
    $("channel-name-input").value = recipe ? recipe.name : channel.name;
    $("channel-refresh-input").value = recipe
      ? recipe.refresh_interval_minutes
      : channel.default_refresh_minutes || 15;
    $("channel-priority-input").value = recipe ? recipe.priority : 20;
    $("channel-transient-input").checked = recipe
      ? Boolean(recipe.transient)
      : Boolean(channel.default_transient);
    $("channel-hold-input").value = recipe
      ? recipe.hold_seconds
      : channel.default_hold_seconds || 0;

    updateRefreshPresetPills(Number($("channel-refresh-input").value));

    const authNote = $("channel-auth-note");
    if (channel.requires_auth && channel.auth_url) {
      authNote.classList.remove("hidden");
      $("channel-auth-link").href = String(channel.auth_url).replace(/^\/+/, "");
    } else {
      authNote.classList.add("hidden");
    }

    const fieldsWrap = $("channel-dynamic-fields");
    fieldsWrap.innerHTML = "";
    const existingConfig = (recipe && recipe.config) || {};

    for (const field of channel.fields || []) {
      const group = document.createElement("div");
      group.className = "form-group";
      const val =
        existingConfig[field.key] !== undefined && existingConfig[field.key] !== null
          ? existingConfig[field.key]
          : field.default ?? "";

      if (field.type === "toggle") {
        const label = document.createElement("label");
        label.className = "checkbox-row";
        const input = document.createElement("input");
        input.type = "checkbox";
        input.checked = Boolean(val);
        input.dataset.fieldKey = field.key;
        input.dataset.fieldType = field.type;
        input.addEventListener("change", scheduleChannelPreview);
        const span = document.createElement("span");
        span.textContent = field.label;
        label.appendChild(input);
        label.appendChild(span);
        group.appendChild(label);
      } else {
        const label = document.createElement("label");
        label.className = "label";
        label.textContent = field.label + (field.required ? " *" : "");
        group.appendChild(label);

        let control;
        if (field.type === "select") {
          control = document.createElement("select");
          control.className = "select";
          for (const optDef of field.options || []) {
            const opt = document.createElement("option");
            opt.value = optDef.value;
            opt.textContent = optDef.label;
            if (String(val) === String(optDef.value)) {
              opt.selected = true;
            }
            control.appendChild(opt);
          }
          control.addEventListener("change", scheduleChannelPreview);
        } else {
          control = document.createElement("input");
          control.className = "input";
          if (field.type === "number") {
            control.type = "number";
            if (field.min_value !== null && field.min_value !== undefined) {
              control.min = String(field.min_value);
            }
            if (field.max_value !== null && field.max_value !== undefined) {
              control.max = String(field.max_value);
            }
            control.value = val;
          } else if (field.type === "secret") {
            control.type = "password";
            if (val === SECRET_MASK) {
              state.maskedSecretKeys.add(field.key);
              control.value = "";
              control.placeholder = "Saved secret (leave blank to keep)";
            } else {
              control.value = val;
              if (field.placeholder) control.placeholder = field.placeholder;
            }
          } else {
            control.type = "text";
            control.value = val;
            if (field.placeholder) control.placeholder = field.placeholder;
          }
          if (field.required) control.required = true;
          control.addEventListener("input", scheduleChannelPreview);
        }
        control.dataset.fieldKey = field.key;
        control.dataset.fieldType = field.type;
        group.appendChild(control);
      }

      if (field.helper_text) {
        const helper = document.createElement("div");
        helper.className = "helper-text";
        helper.textContent = field.helper_text;
        group.appendChild(helper);
      }
      fieldsWrap.appendChild(group);
    }

    $("channel-preview-error").classList.add("hidden");
    $("channel-modal-backdrop").classList.remove("hidden");
    runChannelPreview(false);
  }

  function collectChannelConfig() {
    const config = {};
    const controls = $("channel-dynamic-fields").querySelectorAll("[data-field-key]");
    controls.forEach((el) => {
      const key = el.dataset.fieldKey;
      const type = el.dataset.fieldType;
      if (type === "toggle") {
        config[key] = el.checked;
      } else if (type === "number") {
        if (el.value !== "") {
          config[key] = Number(el.value);
        }
      } else if (type === "secret") {
        if (el.value === "" && state.maskedSecretKeys.has(key)) {
          config[key] = SECRET_MASK;
        } else if (el.value !== "") {
          config[key] = el.value;
        }
      } else {
        config[key] = el.value;
      }
    });
    return config;
  }

  function scheduleChannelPreview() {
    if (state.previewTimerId) {
      clearTimeout(state.previewTimerId);
    }
    state.previewTimerId = setTimeout(() => {
      runChannelPreview(false);
    }, 300);
  }

  async function runChannelPreview(live) {
    if (!state.editingChannel) return;
    const { rows, cols } = getDimensions();
    const errEl = $("channel-preview-error");
    const badge = $("channel-preview-badge");
    errEl.classList.add("hidden");

    try {
      const res = await apiFetch(
        `api/v1/catalog/${encodeURIComponent(state.editingChannel.type)}/preview`,
        {
          method: "POST",
          body: JSON.stringify({
            config: collectChannelConfig(),
            rows,
            cols,
            live,
          }),
        }
      );
      renderFlapGrid($("channel-preview-grid"), res.text, res.rows, res.cols);
      if (live) {
        if (res.used_live_data) {
          badge.textContent = "Live Data OK";
          badge.className = "badge badge-success";
        } else {
          badge.textContent = "Live Failed • Sample Shown";
          badge.className = "badge badge-warning";
          errEl.textContent =
            "Could not fetch live upstream data with current settings; verify inputs and try again.";
          errEl.classList.remove("hidden");
        }
      } else {
        badge.textContent = "Sample Preview";
        badge.className = "badge";
      }
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  }

  function updateRefreshPresetPills(minutes) {
    document.querySelectorAll("#refresh-presets .pill-btn").forEach((btn) => {
      btn.classList.toggle("active", Number(btn.dataset.refresh) === minutes);
    });
  }

  async function saveChannelEditor(event) {
    event.preventDefault();
    if (!state.editingChannel) return;
    const id =
      (state.editingRecipe && state.editingRecipe.id) ||
      `${state.editingChannel.type}_${Date.now().toString(36)}`;

    const payload = {
      id,
      name: $("channel-name-input").value.trim() || state.editingChannel.name,
      type: state.editingChannel.type,
      enabled: state.editingRecipe ? Boolean(state.editingRecipe.enabled) : true,
      priority: Number($("channel-priority-input").value || 20),
      refresh_interval_minutes: Number($("channel-refresh-input").value || 15),
      transient: $("channel-transient-input").checked,
      hold_seconds: Number($("channel-hold-input").value || 0),
      config: collectChannelConfig(),
    };

    try {
      await withAction(() =>
        apiFetch(`api/v1/recipes/${encodeURIComponent(id)}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        })
      );
      closeModal("channel");
      showToast(`Saved ${payload.name}`, "success");
      await refreshRecipes();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  // Schedules & Cron Helpers
  function parseDowField(dow) {
    if (dow === "*") return [0, 1, 2, 3, 4, 5, 6];
    const result = new Set();
    for (const part of dow.split(",")) {
      if (/^\d+$/.test(part)) {
        const n = Number(part) === 7 ? 0 : Number(part);
        if (n < 0 || n > 6) return null;
        result.add(n);
      } else if (/^\d+-\d+$/.test(part)) {
        const [aRaw, bRaw] = part.split("-").map(Number);
        if (aRaw < 0 || bRaw > 7 || aRaw > bRaw) return null;
        for (let i = aRaw; i <= bRaw; i += 1) {
          result.add(i === 7 ? 0 : i);
        }
      } else {
        return null;
      }
    }
    return Array.from(result).sort((a, b) => a - b);
  }

  function setActiveDowPills(days) {
    const set = new Set(days);
    document.querySelectorAll("#dow-pills .pill-btn").forEach((btn) => {
      btn.classList.toggle("active", set.has(Number(btn.dataset.dow)));
    });
    const key = Array.from(set).sort((a, b) => a - b).join(",");
    document.querySelectorAll("#dow-presets .pill-btn").forEach((btn) => {
      const preset = btn.dataset.dowPreset;
      const match =
        (preset === "everyday" && key === "0,1,2,3,4,5,6") ||
        (preset === "weekdays" && key === "1,2,3,4,5") ||
        (preset === "weekends" && key === "0,6");
      btn.classList.toggle("active", match);
    });
  }

  function getSelectedDowValues() {
    const selected = [];
    document.querySelectorAll("#dow-pills .pill-btn.active").forEach((btn) => {
      selected.push(Number(btn.dataset.dow));
    });
    return selected.sort((a, b) => a - b);
  }

  function updateCronFromControls() {
    const timeVal = $("schedule-time-input").value || "08:00";
    const [hourStr, minStr] = timeVal.split(":");
    const hour = Number(hourStr || 0);
    const min = Number(minStr || 0);
    const days = getSelectedDowValues();

    let dowExpr = "*";
    if (days.length === 0 || days.length === 7) {
      dowExpr = "*";
    } else if (days.join(",") === "1,2,3,4,5") {
      dowExpr = "1-5";
    } else {
      dowExpr = days.join(",");
    }
    $("schedule-cron-input").value = `${min} ${hour} * * ${dowExpr}`;
  }

  function syncControlsFromCron(cron) {
    const parts = String(cron || "").trim().split(/\s+/);
    if (parts.length !== 5) return;
    const [minStr, hourStr, dom, mon, dow] = parts;
    if (/^\d+$/.test(minStr) && /^\d+$/.test(hourStr)) {
      const hh = String(Math.min(23, Math.max(0, Number(hourStr)))).padStart(2, "0");
      const mm = String(Math.min(59, Math.max(0, Number(minStr)))).padStart(2, "0");
      $("schedule-time-input").value = `${hh}:${mm}`;
    }
    if (dom === "*" && mon === "*") {
      const parsed = parseDowField(dow);
      if (parsed) {
        setActiveDowPills(parsed);
      }
    }
  }

  function updateSchedulePreview() {
    const { rows, cols } = getDimensions();
    const text = $("schedule-text-input").value || "";
    renderFlapGrid($("schedule-preview-grid"), text, rows, cols);
  }

  function openScheduleEditor(sched) {
    state.editingSchedule = sched;
    $("schedule-modal-title").textContent = sched ? "Edit Schedule" : "Add Schedule";
    $("schedule-name-input").value = sched ? sched.name : "";
    $("schedule-text-input").value = sched ? sched.text : "";
    $("schedule-priority-input").value = sched ? sched.priority : 80;
    $("schedule-transient-input").checked = sched ? Boolean(sched.transient) : false;
    $("schedule-hold-input").value = sched ? sched.hold_seconds : 60;

    if (sched && sched.cron) {
      $("schedule-cron-input").value = sched.cron;
      syncControlsFromCron(sched.cron);
    } else {
      $("schedule-time-input").value = "08:00";
      setActiveDowPills([0, 1, 2, 3, 4, 5, 6]);
      updateCronFromControls();
    }

    updateSchedulePreview();
    $("schedule-modal-backdrop").classList.remove("hidden");
  }

  async function saveScheduleEditor(event) {
    event.preventDefault();
    const id =
      (state.editingSchedule && state.editingSchedule.id) ||
      `sched_${Date.now().toString(36)}`;
    const payload = {
      id,
      name: $("schedule-name-input").value.trim(),
      text: $("schedule-text-input").value.trim(),
      cron: $("schedule-cron-input").value.trim(),
      enabled: state.editingSchedule ? Boolean(state.editingSchedule.enabled) : true,
      priority: Number($("schedule-priority-input").value || 80),
      transient: $("schedule-transient-input").checked,
      hold_seconds: Number($("schedule-hold-input").value || 60),
    };

    try {
      await withAction(() =>
        apiFetch(`api/v1/schedules/${encodeURIComponent(id)}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        })
      );
      closeModal("schedule");
      showToast(`Saved schedule "${payload.name}"`, "success");
      await refreshSchedules();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function toggleSchedule(sched, enabled) {
    try {
      await withAction(() =>
        apiFetch(`api/v1/schedules/${encodeURIComponent(sched.id)}`, {
          method: "PUT",
          body: JSON.stringify({ ...sched, enabled }),
        })
      );
      showToast(`Schedule ${enabled ? "enabled" : "paused"}`, "success");
      await refreshSchedules();
    } catch (err) {
      showToast(err.message, "error");
      await refreshSchedules();
    }
  }

  async function deleteSchedule(scheduleId) {
    try {
      await withAction(() =>
        apiFetch(`api/v1/schedules/${encodeURIComponent(scheduleId)}`, {
          method: "DELETE",
        })
      );
      showToast("Schedule deleted", "success");
      await refreshSchedules();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  // Self-Update & Reconnect Flow
  async function applyMiddlewareUpdate() {
    const btn = $("apply-update-btn");
    btn.disabled = true;
    state.restarting = true;
    if (state.pollTimerId) {
      clearTimeout(state.pollTimerId);
      state.pollTimerId = null;
    }

    $("restarting-banner").classList.remove("hidden");
    $("restarting-sub").textContent = "Pulling update & restarting middleware... Waiting for Pi to reconnect...";

    try {
      const res = await withAction(() =>
        apiFetch("api/v1/system/update/apply", {
          method: "POST",
        })
      );
      $("restarting-sub").textContent = `${res.message} Waiting for reconnection...`;
      setTimeout(pollForReconnect, 1500);
    } catch (err) {
      state.restarting = false;
      $("restarting-banner").classList.add("hidden");
      btn.disabled = false;
      showToast(err.message, "error");
      scheduleNextPoll();
    }
  }

  async function pollForReconnect() {
    try {
      const resp = await fetch("api/v1/health", { cache: "no-store" });
      if (resp.ok) {
        window.location.reload();
        return;
      }
    } catch (_) {
      // Middleware is still restarting
    }
    setTimeout(pollForReconnect, 1500);
  }

  function closeModal(name) {
    $(`${name}-modal-backdrop`).classList.add("hidden");
  }

  function switchTab(tabName) {
    state.activeTab = tabName;
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      const active = btn.dataset.tab === tabName;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", String(active));
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("hidden", panel.id !== `tab-${tabName}`);
    });
  }

  function bindEvents() {
    document.querySelectorAll("[data-theme-choice]").forEach((btn) => {
      btn.addEventListener("click", () => applyTheme(btn.dataset.themeChoice));
    });

    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    $("header-update-badge").addEventListener("click", () => {
      switchTab("board");
      refreshUpdateStatus(true);
    });

    $("auth-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const token = $("auth-token-input").value.trim();
      if (!token) return;
      setToken(token);
      showAuthBanner(false);
      await loadAllData();
    });

    $("quick-send-input").addEventListener("input", (e) => {
      const val = e.target.value.toUpperCase();
      $("quick-send-preview").textContent = `Preview: ${val || "---"}`;
    });
    $("quick-send-form").addEventListener("submit", handleQuickSend);

    $("add-channel-btn").addEventListener("click", openCatalogModal);
    $("add-schedule-btn").addEventListener("click", () => openScheduleEditor(null));
    $("layout-select").addEventListener("change", handleLayoutChange);
    $("check-updates-btn").addEventListener("click", () => refreshUpdateStatus(true));
    $("apply-update-btn").addEventListener("click", applyMiddlewareUpdate);

    document.querySelectorAll("[data-close-modal]").forEach((btn) => {
      btn.addEventListener("click", () => closeModal(btn.dataset.closeModal));
    });
    ["catalog", "channel", "schedule"].forEach((name) => {
      $(`${name}-modal-backdrop`).addEventListener("click", (e) => {
        if (e.target === e.currentTarget) closeModal(name);
      });
    });

    $("test-live-preview-btn").addEventListener("click", () => runChannelPreview(true));
    $("channel-editor-form").addEventListener("submit", saveChannelEditor);
    $("channel-refresh-input").addEventListener("input", (e) => {
      updateRefreshPresetPills(Number(e.target.value));
    });
    document.querySelectorAll("#refresh-presets .pill-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mins = Number(btn.dataset.refresh);
        $("channel-refresh-input").value = String(mins);
        updateRefreshPresetPills(mins);
      });
    });

    $("schedule-editor-form").addEventListener("submit", saveScheduleEditor);
    $("schedule-text-input").addEventListener("input", updateSchedulePreview);
    $("schedule-time-input").addEventListener("change", updateCronFromControls);
    document.querySelectorAll("#dow-pills .pill-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        btn.classList.toggle("active");
        updateCronFromControls();
        setActiveDowPills(getSelectedDowValues());
      });
    });
    document.querySelectorAll("#dow-presets .pill-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const preset = btn.dataset.dowPreset;
        if (preset === "everyday") setActiveDowPills([0, 1, 2, 3, 4, 5, 6]);
        if (preset === "weekdays") setActiveDowPills([1, 2, 3, 4, 5]);
        if (preset === "weekends") setActiveDowPills([0, 6]);
        updateCronFromControls();
      });
    });

    document.addEventListener("visibilitychange", () => {
      scheduleNextPoll();
    });
  }

  async function init() {
    applyTheme(localStorage.getItem(THEME_KEY) || "auto");
    bindEvents();
    await loadAllData();
    scheduleNextPoll();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
