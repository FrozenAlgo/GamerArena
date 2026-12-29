(() => {
  const CART_STORAGE_KEY = "gamerarena_cart_v1";
  const CHAT_STORAGE_KEY = "gamerarena_chat_v1";
  const MINE_STORAGE_KEY = "gamerarena_reservations_v1";
  const MANAGEMENT_TOKENS_KEY = "gamerarena_management_tokens_v1";

  const GAME_SUMMARIES = {
    Minecraft: "Explore, build, and craft in a block-based world, solo or with friends.",
    Fortnite: "Drop into a battle royale, gather gear, and try to outlast every other squad.",
    "Grand Theft Auto V": "Explore Los Santos in a story-driven open-world action game.",
    "EA Sports FC 26": "Play football matches, build a squad, and compete across multiple modes.",
    "Call of Duty: Black Ops 7": "A first-person shooter with campaign, multiplayer, and co-op modes.",
    Roblox: "Discover a huge collection of player-created games and experiences.",
    "Rocket League": "Score goals in fast-paced football matches played with rocket-powered cars.",
    Valorant: "Compete in a 5v5 tactical shooter where agents bring unique abilities.",
    "Counter-Strike 2": "A team-based tactical shooter centered on objective rounds and precise aim.",
    "League of Legends": "Team up in a 5v5 battle arena and work together to destroy the enemy Nexus.",
    "Apex Legends": "Join a squad-based battle royale featuring distinct Legends and abilities.",
    "Overwatch 2": "Play a team-based hero shooter with objective-focused matches.",
    "Forza Horizon 5": "Race across an open-world Mexico, collect cars, and take on driving events.",
    "Rainbow Six Siege": "A tactical 5v5 shooter built around operators, gadgets, and destructible environments.",
    "Elden Ring": "Explore the Lands Between in an open-world action RPG with challenging combat.",
    "Red Dead Redemption 2": "Experience a story-driven Western adventure across a vast open world.",
    "Marvel's Spider-Man 2": "Swing through New York as Peter Parker and Miles Morales in a superhero adventure.",
    "God of War Ragnarök": "Join Kratos and Atreus on a Norse-inspired action-adventure journey.",
    "Tekken 8": "Compete in a 3D fighting game with a large roster and combo-based battles.",
    "Mortal Kombat 1": "Fight in a rebooted Mortal Kombat universe with cinematic story and one-on-one combat.",
  };

  const state = {
    catalog: null,
    health: null,
    selectedGenre: "All",
    selectedPlatform: "All",
    searchQuery: "",
    stationQuantities: {},
    cart: loadJson(localStorage, CART_STORAGE_KEY, {}),
    chatHistory: [], // [{role, content}] for API
    chatMessages: loadJson(sessionStorage, CHAT_STORAGE_KEY, []), // [{role, content, items?, not_available?, estimate?, isError?}]
    explorerSlot: null, // { requested_date, start_time, duration_hours, byId }
    serverEstimate: null, // latest PriceEstimate from POST /api/bookings/estimate
    estimateTimer: null,
    bookingsCache: {}, // ref -> BookingResponse
    managementTokens: {},
    pendingCancelRef: null,
    pendingRescheduleRef: null,
    activeReceiptRef: null,
    lastFocusedEl: null,
  };

  // Rebuild API chat history from persisted messages (excluding error bubbles)
  state.chatHistory = state.chatMessages
    .filter((m) => !m.isError && (m.role === "user" || m.role === "assistant"))
    .map((m) => ({ role: m.role, content: m.content }));

  const STATION_ICONS = {
    ps5: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="6" width="20" height="12" rx="4"/><path d="M6 12h4"/><path d="M8 10v4"/><circle cx="15.5" cy="11" r="1" fill="currentColor"/><circle cx="18" cy="13.5" r="1" fill="currentColor"/></svg>`,
    xbox: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M6.5 7.5c3 2.5 8 2.5 11 0"/><path d="M7 17c1.5-3.5 3.5-5.5 5-6.5 1.5 1 3.5 3 5 6.5"/></svg>`,
    "pc gaming": `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8"/><path d="M12 17v4"/></svg>`,
    vr: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="7" width="20" height="10" rx="3"/><path d="M10 17l2-3 2 3"/><circle cx="8" cy="12" r="1.5"/><circle cx="16" cy="12" r="1.5"/></svg>`,
    arcade: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 21V9a3 3 0 0 1 3-3h6a3 3 0 0 1 3 3v12"/><path d="M4 21h16"/><rect x="8" y="9" width="8" height="5" rx="1"/><circle cx="12" cy="17" r="1" fill="currentColor"/></svg>`,
  };

  function $(id) {
    return document.getElementById(id);
  }

  function loadJson(storage, key, fallback) {
    try {
      const raw = storage.getItem(key);
      if (!raw) return fallback;
      const parsed = JSON.parse(raw);
      return parsed ?? fallback;
    } catch {
      return fallback;
    }
  }

  function saveCart() {
    localStorage.setItem(CART_STORAGE_KEY, JSON.stringify(state.cart));
    state.serverEstimate = null;
    renderCartBadge();
    renderCartDrawer();
    scheduleEstimateSync();
  }

  function saveChat() {
    try {
      sessionStorage.setItem(CHAT_STORAGE_KEY, JSON.stringify(state.chatMessages.slice(-40)));
    } catch {
      // Ignore storage quota errors
    }
  }

  function formatPKR(value) {
    return `${Number(value || 0).toLocaleString("en-US")} PKR`;
  }

  function formatTime12h(timeStr) {
    const [hStr, mStr] = String(timeStr || "13:00").split(":");
    const hour = Number(hStr);
    const minute = Number(mStr || 0);
    const suffix = hour >= 12 ? "PM" : "AM";
    const h12 = hour % 12 || 12;
    return `${h12}:${String(minute).padStart(2, "0")} ${suffix}`;
  }

  function formatTimestamp(isoStr) {
    if (!isoStr) return "—";
    try {
      return new Date(isoStr).toLocaleString("en-US", {
        month: "short",
        day: "numeric",
        year: "numeric",
        hour: "numeric",
        minute: "2-digit",
      });
    } catch {
      return String(isoStr);
    }
  }

  function getLocalTodayIso() {
    const today = new Date();
    return new Date(today.getTime() - today.getTimezoneOffset() * 60000)
      .toISOString()
      .slice(0, 10);
  }

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text == null ? "" : String(text);
    return div.innerHTML;
  }

  function getStationAccent(stationId) {
    const found = state.catalog?.games.find((s) => s.id === stationId);
    return found ? found.accent : "indigo";
  }

  function getStationZoneClass(stationId) {
    const map = {
      ps5: "zone-ps5",
      xbox: "zone-xbox",
      "pc gaming": "zone-pc",
      vr: "zone-vr",
      arcade: "zone-arcade",
    };
    return map[stationId] || "zone-ps5";
  }

  function showToast(message, type = "info") {
    const toast = document.createElement("div");
    toast.className = `toast ${type}`;
    toast.textContent = message;
    $("toastContainer").appendChild(toast);
    setTimeout(() => toast.remove(), 3200);
  }

  async function apiFetch(url, options = {}) {
    const response = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const isJson = (response.headers.get("content-type") || "").includes("application/json");
    const data = isJson ? await response.json() : null;
    if (!response.ok) {
      let detail = `Request failed (${response.status})`;
      if (data && data.detail) {
        detail = Array.isArray(data.detail)
          ? data.detail.map((d) => d.msg || String(d)).join("; ")
          : String(data.detail);
      }
      const err = new Error(detail);
      err.status = response.status;
      throw err;
    }
    return data;
  }

  /* ==================== NAVIGATION ==================== */
  function switchTab(tabName) {
    document.querySelectorAll(".nav-tab, .mobile-nav-item[data-tab]").forEach((btn) => {
      const isActive = btn.dataset.tab === tabName;
      btn.classList.toggle("active", isActive);
      if (isActive) btn.setAttribute("aria-current", "page");
      else btn.removeAttribute("aria-current");
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === `tab-${tabName}`);
    });
    if (tabName === "bookings") {
      loadBookings();
    }
  }

  function openAgent() {
    $("agentPanel").classList.remove("hidden");
    $("agentFab").setAttribute("aria-expanded", "true");
    $("agentFab").setAttribute("aria-label", "Close booking assistant");
    $("chatInput").focus();
  }

  function closeAgent() {
    $("agentPanel").classList.add("hidden");
    $("agentFab").setAttribute("aria-expanded", "false");
    $("agentFab").setAttribute("aria-label", "Open booking assistant");
    $("agentFab").focus();
  }

  function isOpenNow(openHour, closeHour) {
    const hour = new Date().getHours();
    if (closeHour < openHour) return hour >= openHour || hour < closeHour;
    return hour >= openHour && hour < closeHour;
  }

  function updateFloorStatus() {
    const openHour = state.catalog?.open_hour ?? 13;
    const closeHour = state.catalog?.close_hour ?? 3;
    const open = isOpenNow(openHour, closeHour);
    const pill = $("floorStatusPill");
    pill.classList.toggle("ok", open);
    pill.classList.toggle("degraded", !open);
    $("floorStatusText").textContent = open ? "Open now" : "Closed";
  }

  function rememberReservation(referenceCode, managementToken) {
    state.managementTokens[referenceCode] = managementToken;
    try {
      const mine = loadJson(localStorage, MINE_STORAGE_KEY, []);
      const next = [referenceCode, ...mine.filter((code) => code !== referenceCode)].slice(0, 12);
      localStorage.setItem(MINE_STORAGE_KEY, JSON.stringify(next));
      const storedTokens = loadJson(localStorage, MANAGEMENT_TOKENS_KEY, {});
      const tokens =
        storedTokens && typeof storedTokens === "object" && !Array.isArray(storedTokens)
          ? storedTokens
          : {};
      tokens[referenceCode] = managementToken;
      Object.keys(tokens).forEach((code) => {
        if (!next.includes(code)) delete tokens[code];
      });
      localStorage.setItem(MANAGEMENT_TOKENS_KEY, JSON.stringify(tokens));
      return true;
    } catch (error) {
      console.warn("Could not save this reservation's management key in browser storage.", error);
      return false;
    }
  }

  function getManagementToken(referenceCode) {
    if (typeof state.managementTokens[referenceCode] === "string") {
      return state.managementTokens[referenceCode];
    }
    const storedTokens = loadJson(localStorage, MANAGEMENT_TOKENS_KEY, {});
    if (!storedTokens || typeof storedTokens !== "object" || Array.isArray(storedTokens)) {
      return null;
    }
    return typeof storedTokens[referenceCode] === "string"
      ? storedTokens[referenceCode]
      : null;
  }

  function forgetManagementToken(referenceCode) {
    delete state.managementTokens[referenceCode];
    try {
      const storedTokens = loadJson(localStorage, MANAGEMENT_TOKENS_KEY, {});
      if (!storedTokens || typeof storedTokens !== "object" || Array.isArray(storedTokens)) {
        return;
      }
      delete storedTokens[referenceCode];
      localStorage.setItem(MANAGEMENT_TOKENS_KEY, JSON.stringify(storedTokens));
    } catch (error) {
      console.warn("Could not remove the cancelled reservation's management key.", error);
    }
  }

  /* ==================== SELECT OPTIONS ==================== */
  function populateTimeSelect(selectId, defaultValue = "20:00") {
    const select = $(selectId);
    if (!select) return;
    select.innerHTML = "";
    const hours = [];
    for (let h = 13; h < 24; h += 1) hours.push(h);
    for (let h = 0; h < 3; h += 1) hours.push(h);
    hours.forEach((h) => {
      [0, 30].forEach((m) => {
        const value = `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
        const opt = document.createElement("option");
        opt.value = value;
        opt.textContent = formatTime12h(value);
        select.appendChild(opt);
      });
    });
    select.value = defaultValue;
  }

  function populateDurationSelect(selectId, defaultValue = "2") {
    const select = $(selectId);
    if (!select) return;
    select.innerHTML = "";
    for (let h = 1; h <= 12; h += 1) {
      const opt = document.createElement("option");
      opt.value = String(h);
      opt.textContent = h === 1 ? "1 hour" : `${h} hours`;
      select.appendChild(opt);
    }
    select.value = String(defaultValue);
  }

  function initDatePickers() {
    const localIso = getLocalTodayIso();
    ["requestedDate", "explorerDate", "rescheduleDate"].forEach((id) => {
      const el = $(id);
      if (el) {
        el.min = localIso;
        if (!el.value) el.value = localIso;
      }
    });
  }

  /* ==================== HEALTH & CATALOG ==================== */
  async function loadHealth() {
    try {
      const health = await apiFetch("/api/health");
      state.health = health;
      const statusEl = $("assistantStatus");
      statusEl.textContent = health.assistant_configured
        ? "Ready to help"
        : "Assistant unavailable for now";
      statusEl.className = `agent-status mono ${health.assistant_configured ? "status-ready" : "status-missing"}`;
      $("chatLiveDot").classList.toggle("offline", !health.assistant_configured);
      $("dbBanner").classList.toggle("hidden", health.database_connected);
      if (!health.database_connected) {
        $("dbBannerMsg").textContent = "New bookings cannot be confirmed until the database is reachable.";
      }
    } catch {
      $("assistantStatus").textContent = "Assistant unavailable for now";
    }
  }

  async function loadCatalog() {
    try {
      const catalog = await apiFetch("/api/games");
      state.catalog = catalog;

      $("venueNameTop").textContent = catalog.venue_name;
      $("venueHoursTop").textContent = catalog.opening_hours.replace(" (venue-local time)", "");
      $("heroHours").textContent = catalog.opening_hours;
      $("chatMetaHours").textContent = catalog.opening_hours.replace(" (venue-local time)", "");
      $("statStations").textContent = catalog.games.length;
      const totalUnits = catalog.games.reduce((sum, s) => sum + s.capacity, 0);
      $("statUnits").textContent = totalUnits;
      $("statTitles").textContent = catalog.game_titles.length;
      $("stationSummaryMeta").textContent = `${catalog.games.length} zones · ${totalUnits} units total`;
      updateFloorStatus();

      catalog.games.forEach((s) => {
        if (!state.stationQuantities[s.id]) state.stationQuantities[s.id] = 1;
      });

      renderStations();
      renderGenreChips();
      renderPlatformChips();
      renderGames();
      renderCartBadge();
      renderCartDrawer();
      scheduleEstimateSync();
    } catch (error) {
      $("stationsGrid").innerHTML = `<div class="empty-state">Could not load catalog: ${escapeHtml(error.message)}</div>`;
    }
  }

  /* ==================== PLAY & BOOK ==================== */
  function renderStations() {
    const grid = $("stationsGrid");
    if (!state.catalog) return;
    const liveMap = state.explorerSlot?.byId || null;
    const stationSpecs = {
      ps5: ["DualSense", "4K HDR"],
      xbox: ["Game Pass", "High refresh"],
      "pc gaming": ["Esports-ready", "Gaming desktop"],
      vr: ["Room-scale", "Motion tracked"],
      arcade: ["Classic cabinets", "Head-to-head"],
    };

    grid.innerHTML = state.catalog.games
      .map((station) => {
        const qty = state.stationQuantities[station.id] || 1;
        const icon = STATION_ICONS[station.id] || STATION_ICONS.ps5;
        const live = liveMap ? liveMap[station.id] : null;
        const capClass = live
          ? live.available > 0
            ? "capacity-pill live-ok"
            : "capacity-pill live-full"
          : "capacity-pill";
        const capText = live
          ? `${live.available} / ${live.capacity} free`
          : `${station.capacity} units`;
        const specs = stationSpecs[station.id] || [
          station.billing_unit,
          `${station.capacity} units`,
        ];

        return `
          <article class="station-card" data-zone="${escapeHtml(station.id.replace(/\s+/g, "-"))}">
            <div>
              <div class="station-top">
                <span class="zone-badge accent-${escapeHtml(station.accent)}">
                  ${icon}
                  <span>${escapeHtml(station.tagline)}</span>
                </span>
                <span class="${capClass}">${escapeHtml(capText)}</span>
              </div>
              <h3>${escapeHtml(station.display_name)}</h3>
              <p class="station-desc">${escapeHtml(station.description)}</p>
              <div class="station-specs" aria-label="Station features">
                ${specs.map((spec) => `<span>${escapeHtml(spec)}</span>`).join("")}
              </div>
            </div>
            <footer class="station-footer">
              <div class="station-price-row">
                <span class="station-price">${Number(station.rate).toLocaleString("en-US")} PKR / ${escapeHtml(station.billing_unit)}</span>
                <div class="stepper" aria-label="Quantity for ${escapeHtml(station.display_name)}">
                  <button type="button" data-qty-step="-1" data-station="${escapeHtml(station.id)}" aria-label="Decrease ${escapeHtml(station.display_name)} quantity">−</button>
                  <span id="qty-${escapeHtml(station.id)}">${qty}</span>
                  <button type="button" data-qty-step="1" data-station="${escapeHtml(station.id)}" aria-label="Increase ${escapeHtml(station.display_name)} quantity">+</button>
                </div>
              </div>
              <button
                type="button"
                class="btn btn-primary full-width"
                data-add-station="${escapeHtml(station.id)}"
              >
                Add to cart
              </button>
            </footer>
          </article>
        `;
      })
      .join("");
  }

  async function runExplorerAvailability(event) {
    if (event) event.preventDefault();
    const dateVal = $("explorerDate").value;
    const startVal = $("explorerStartTime").value;
    const durVal = Number($("explorerDuration").value);
    const btn = $("explorerCheckBtn");
    const statusBar = $("explorerStatusBar");
    const barsEl = $("explorerBars");

    btn.disabled = true;
    barsEl.innerHTML = `<div class="capacity-placeholder">Checking live PostgreSQL capacity…</div>`;

    try {
      const data = await apiFetch("/api/bookings/availability", {
        method: "POST",
        body: JSON.stringify({
          requested_date: dateVal,
          start_time: startVal,
          duration_hours: durVal,
        }),
      });
      const byId = Object.fromEntries(data.stations.map((s) => [s.station_id, s]));
      state.explorerSlot = {
        requested_date: dateVal,
        start_time: startVal,
        duration_hours: durVal,
        byId,
      };

      const totalFree = data.stations.reduce((sum, s) => sum + s.available, 0);
      const totalCap = data.stations.reduce((sum, s) => sum + s.capacity, 0);
      statusBar.innerHTML = `
        <span>Showing live window: <strong>${escapeHtml(dateVal)} · ${formatTime12h(startVal)} (${durVal}h)</strong></span>
        <span>${totalFree} / ${totalCap} total units free</span>
      `;
      statusBar.classList.remove("hidden");

      barsEl.innerHTML = data.stations
        .map((s) => {
          const accent = getStationAccent(s.station_id);
          const pct = s.capacity > 0 ? Math.round((s.available / s.capacity) * 100) : 0;
          return `
            <div class="capacity-bar-card">
              <div class="capacity-bar-top">
                <strong title="${escapeHtml(s.display_name)}">${escapeHtml(s.display_name)}</strong>
                <span class="capacity-ratio text-${escapeHtml(accent)}">${s.available} / ${s.capacity} free</span>
              </div>
              <div class="capacity-track" role="progressbar" aria-label="${escapeHtml(s.display_name)} free units" aria-valuemin="0" aria-valuemax="${s.capacity}" aria-valuenow="${s.available}">
                <div class="capacity-fill fill-${escapeHtml(accent)}" style="width:${pct}%"></div>
              </div>
            </div>
          `;
        })
        .join("");

      renderStations();
    } catch (error) {
      statusBar.classList.add("hidden");
      barsEl.innerHTML = `<div class="warning-alert" style="grid-column:1/-1">${escapeHtml(error.message)}</div>`;
    } finally {
      btn.disabled = false;
    }
  }

  function applyExplorerSlotToCart() {
    $("requestedDate").value = $("explorerDate").value;
    $("startTime").value = $("explorerStartTime").value;
    $("durationHours").value = $("explorerDuration").value;
    openCartDrawer();
    if (getCartEntries().length > 0) {
      checkSlotAvailability();
    }
    showToast(
      `Slot set to ${$("explorerDate").value} · ${formatTime12h($("explorerStartTime").value)}`,
      "success"
    );
  }

  /* ==================== GAME LIBRARY ==================== */
  function renderGenreChips() {
    if (!state.catalog) return;
    const lib = state.catalog.game_library;
    const counts = {};
    lib.forEach((g) => {
      counts[g.genre] = (counts[g.genre] || 0) + 1;
    });
    const genres = ["All", ...Object.keys(counts)];
    $("genreChips").innerHTML = genres
      .map((genre) => {
        const label = genre === "All" ? `All (${lib.length})` : `${genre} (${counts[genre]})`;
        const active = state.selectedGenre === genre;
        return `
          <button
            type="button"
            class="chip ${active ? "active" : ""}"
            data-genre="${escapeHtml(genre)}"
            aria-pressed="${active}"
          >
            ${escapeHtml(label)}
          </button>
        `;
      })
      .join("");
  }

  function renderPlatformChips() {
    if (!state.catalog) return;
    const platforms = ["All", "PC", "PS5", "Xbox"];
    $("platformChips").innerHTML = platforms
      .map((plat) => {
        const active = state.selectedPlatform === plat;
        return `
          <button
            type="button"
            class="chip chip-platform ${active ? "active" : ""}"
            data-platform="${escapeHtml(plat)}"
            aria-pressed="${active}"
          >
            ${escapeHtml(plat === "All" ? "All platforms" : plat)}
          </button>
        `;
      })
      .join("");
  }

  function openGameModal(title) {
    const game = state.catalog?.game_library.find((item) => item.title === title);
    if (!game) return;

    rememberFocus();
    $("gameModalTitle").textContent = game.title;
    $("gameModalArtTitle").textContent = game.title;
    $("gameModalGenre").textContent = game.genre;
    $("gameModalDescription").textContent =
      GAME_SUMMARIES[game.title] || `${game.genre} game available on ${game.platforms.join(", ")}.`;
    $("gameModalPlatformList").innerHTML = game.platforms
      .map((platform) => {
        const platformClass =
          platform.toLowerCase() === "pc"
            ? "plat-pc"
            : platform.toLowerCase() === "xbox"
              ? "plat-xbox"
              : "";
        return `<span class="platform-pill ${platformClass}">${escapeHtml(platform)}</span>`;
      })
      .join("");

    const artwork = $("gameModalArtwork");
    $("gameModalArt").classList.remove("has-artwork");
    artwork.classList.add("hidden");
    artwork.alt = `${game.title} artwork`;
    artwork.src = `/api/game-artwork?title=${encodeURIComponent(game.title)}&v=2`;
    artwork.dataset.requestedUrl = artwork.src;
    $("gameModalBackdrop").classList.remove("hidden");
    $("gameModalCloseBtn").focus();
  }

  function closeGameModal() {
    $("gameModalBackdrop").classList.add("hidden");
    const artwork = $("gameModalArtwork");
    $("gameModalArt").classList.remove("has-artwork");
    artwork.removeAttribute("src");
    delete artwork.dataset.requestedUrl;
    artwork.classList.add("hidden");
    restoreFocus();
  }

  function renderGames() {
    if (!state.catalog) return;
    const q = state.searchQuery.trim().toLowerCase();
    const filtered = state.catalog.game_library.filter((game) => {
      const matchesGenre = state.selectedGenre === "All" || game.genre === state.selectedGenre;
      const matchesPlatform =
        state.selectedPlatform === "All" ||
        game.platforms.some((p) => p.toLowerCase() === state.selectedPlatform.toLowerCase());
      const matchesQuery =
        !q ||
        game.title.toLowerCase().includes(q) ||
        game.genre.toLowerCase().includes(q) ||
        game.platforms.some((p) => p.toLowerCase().includes(q));
      return matchesGenre && matchesPlatform && matchesQuery;
    });

    $("gamesEmpty").classList.toggle("hidden", filtered.length > 0);
    $("gamesGrid").innerHTML = filtered
      .map(
        (game) => `
          <article
            class="game-tile"
            role="button"
            tabindex="0"
            aria-haspopup="dialog"
            data-game-title="${escapeHtml(game.title)}"
          >
            <img
              class="game-artwork"
              src="/api/game-artwork?title=${encodeURIComponent(game.title)}&v=2"
              alt=""
              aria-hidden="true"
              loading="lazy"
              decoding="async"
            >
            <strong>${escapeHtml(game.title)}</strong>
            <div class="game-meta">
              <span class="genre-tag">${escapeHtml(game.genre)}</span>
              <div class="platforms">
                ${game.platforms
                  .map((p) => {
                    const cls = p.toLowerCase() === "pc" ? "plat-pc" : p.toLowerCase() === "xbox" ? "plat-xbox" : "";
                    return `<span class="platform-pill ${cls}">${escapeHtml(p)}</span>`;
                  })
                  .join("")}
              </div>
            </div>
          </article>
        `
      )
      .join("");
  }

  /* ==================== CART & SERVER-SYNCED ESTIMATE ==================== */
  function getCartEntries() {
    if (!state.catalog) return [];
    const byId = Object.fromEntries(state.catalog.games.map((s) => [s.id, s]));
    return Object.entries(state.cart)
      .filter(([id, qty]) => byId[id] && qty > 0)
      .map(([id, qty]) => ({ station: byId[id], quantity: Number(qty) }));
  }

  function renderCartBadge() {
    const totalCount = getCartEntries().reduce((sum, entry) => sum + entry.quantity, 0);
    $("cartCount").textContent = totalCount;
    $("mobileCartCount").textContent = totalCount;
  }

  function scheduleEstimateSync() {
    if (state.estimateTimer) clearTimeout(state.estimateTimer);
    const entries = getCartEntries();
    if (!entries.length) {
      $("estimateSyncLabel").textContent = "Synced with catalog";
      return;
    }
    $("estimateSyncLabel").textContent = "Syncing with server…";
    state.estimateTimer = setTimeout(async () => {
      try {
        const estimate = await apiFetch("/api/bookings/estimate", {
          method: "POST",
          body: JSON.stringify({
            items: entries.map((e) => ({ name: e.station.id, quantity: e.quantity })),
            duration_hours: Number($("durationHours").value || 1),
          }),
        });
        state.serverEstimate = estimate;
        $("cartTotal").textContent = formatPKR(estimate.total);
        $("estimateSyncLabel").textContent = "Server-verified PKR total";
      } catch {
        $("estimateSyncLabel").textContent = "Local estimate (offline)";
      }
    }, 180);
  }

  function renderCartDrawer() {
    const entries = getCartEntries();
    const hasItems = entries.length > 0;
    const totalItems = entries.reduce((sum, e) => sum + e.quantity, 0);

    $("cartEmptyState").classList.toggle("hidden", hasItems);
    $("cartFilledState").classList.toggle("hidden", !hasItems);
    $("drawerFooter").classList.toggle("hidden", !hasItems);
    $("cartSubtitle").textContent = `${totalItems} ${totalItems === 1 ? "item" : "items"}`;

    if (!hasItems) return;

    let localTotal = 0;
    const liveMap = state.explorerSlot?.byId || null;

    $("cartItems").innerHTML = entries
      .map(({ station, quantity }) => {
        const lineTotal = station.rate * quantity;
        localTotal += lineTotal;
        const live = liveMap ? liveMap[station.id] : null;
        const freeSuffix = live ? ` · ${live.available}/${live.capacity} free` : "";
        const durationSuffix = getCartDuration();
        return `
          <div class="cart-item">
            <div class="cart-item-info">
              <strong>${escapeHtml(station.display_name)}</strong>
              <small class="text-${escapeHtml(station.accent)}">${formatPKR(station.rate)} / ${escapeHtml(station.billing_unit)}${freeSuffix}</small>
              ${durationSuffix ? `<small class="text-${escapeHtml(station.accent)}">${escapeHtml(durationSuffix)}</small>` : ""}
            </div>
            <div class="cart-item-controls">
              <div class="stepper">
                <button type="button" data-cart-step="-1" data-station="${escapeHtml(station.id)}" aria-label="Decrease ${escapeHtml(station.display_name)}">−</button>
                <span>${quantity}</span>
                <button type="button" data-cart-step="1" data-station="${escapeHtml(station.id)}" aria-label="Increase ${escapeHtml(station.display_name)}">+</button>
              </div>
              <button type="button" class="icon-btn icon-btn-danger" data-cart-remove="${escapeHtml(station.id)}" aria-label="Remove ${escapeHtml(station.display_name)}">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14"/>
                </svg>
              </button>
            </div>
          </div>
        `;
      })
      .join("");

    const displayTotal = state.serverEstimate ? state.serverEstimate.total : localTotal;
    $("cartTotal").textContent = formatPKR(displayTotal);
  }

  function addToCart(stationId, quantity) {
    const current = state.cart[stationId] || 0;
    state.cart[stationId] = Math.min(20, current + quantity);
    $("cartConfirmation").classList.add("hidden");
    saveCart();
    const station = state.catalog?.games.find((s) => s.id === stationId);
    showToast(`Added ${quantity} × ${station ? station.display_name : stationId} to cart`, "success");
  }

  function getCartDuration() {
    const startVal = $("startTime")?.value || state.explorerSlot?.start_time;
    const durVal = Number($("durationHours")?.value || state.explorerSlot?.duration_hours || 0);
    if (!startVal || !durVal) return null;
    const [hStr, mStr] = String(startVal).split(":");
    const start = new Date(1970, 0, 1, Number(hStr), Number(mStr || 0), 0);
    const end = new Date(start.getTime() + durVal * 3600000);
    const fmt = (d) => {
      const hours = d.getHours();
      return `${hours % 12 || 12}:${String(d.getMinutes()).padStart(2, "0")} ${hours >= 12 ? "PM" : "AM"}`;
    };
    return `${fmt(start)} – ${fmt(end)} (${durVal}h)`;
  }

  function rememberFocus() {
    state.lastFocusedEl = document.activeElement;
  }

  function restoreFocus() {
    if (state.lastFocusedEl && typeof state.lastFocusedEl.focus === "function") {
      state.lastFocusedEl.focus();
      state.lastFocusedEl = null;
    }
  }

  function openCartDrawer() {
    rememberFocus();
    $("drawerBackdrop").classList.remove("hidden");
    $("cartDrawer").classList.remove("hidden");
    renderCartDrawer();
    $("closeCartBtn").focus();
  }

  function closeCartDrawer() {
    $("drawerBackdrop").classList.add("hidden");
    $("cartDrawer").classList.add("hidden");
    restoreFocus();
  }

  async function checkSlotAvailability() {
    const resultEl = $("availabilityResult");
    const errEl = $("bookingFormError");
    const hintEl = $("availabilityHint");
    errEl.classList.add("hidden");
    resultEl.classList.remove("hidden");
    resultEl.innerHTML = `<span style="color:var(--on-surface-variant)">Checking PostgreSQL availability…</span>`;

    try {
      const data = await apiFetch("/api/bookings/availability", {
        method: "POST",
        body: JSON.stringify({
          requested_date: $("requestedDate").value,
          start_time: $("startTime").value,
          duration_hours: Number($("durationHours").value),
        }),
      });
      const entries = getCartEntries();
      const neededMap = Object.fromEntries(entries.map((e) => [e.station.id, e.quantity]));
      let allOk = true;
      resultEl.innerHTML = data.stations
        .filter((s) => neededMap[s.station_id] != null)
        .map((s) => {
          const need = neededMap[s.station_id];
          const ok = s.available >= need;
          if (!ok) allOk = false;
          return `
            <div class="avail-row">
              <span>${escapeHtml(s.display_name)} (need ${need})</span>
              <strong class="${ok ? "avail-ok" : "avail-low"}">
                ${s.available} / ${s.capacity} free
              </strong>
            </div>
          `;
        })
        .join("");

      hintEl.textContent = allOk ? "All selected units available" : "Insufficient capacity for this slot";
      hintEl.className = `mono avail-hint ${allOk ? "avail-ok" : "avail-low"}`;
    } catch (error) {
      resultEl.classList.add("hidden");
      errEl.textContent = error.message;
      errEl.classList.remove("hidden");
    }
  }

  async function submitBooking(event) {
    event.preventDefault();
    const entries = getCartEntries();
    if (!entries.length) return;

    const btn = $("submitBookingBtn");
    const errEl = $("bookingFormError");
    errEl.classList.add("hidden");
    btn.disabled = true;
    btn.textContent = "Confirming…";

    try {
      const booking = await apiFetch("/api/bookings", {
        method: "POST",
        body: JSON.stringify({
          customer_name: $("customerName").value.trim(),
          phone: $("customerPhone").value.trim(),
          requested_date: $("requestedDate").value,
          start_time: $("startTime").value,
          duration_hours: Number($("durationHours").value),
          notes: $("bookingNotes").value.trim() || null,
          items: entries.map((e) => ({ name: e.station.id, quantity: e.quantity })),
        }),
      });

      state.bookingsCache[booking.reference_code] = booking;
      const managementKeySaved = rememberReservation(
        booking.reference_code,
        booking.management_token
      );
      state.cart = {};
      saveCart();
      $("bookingForm").reset();
      initDatePickers();
      populateTimeSelect("startTime", "20:00");
      populateDurationSelect("durationHours", "2");
      $("availabilityResult").classList.add("hidden");
      $("availabilityHint").textContent = "Check slot capacity before confirming";
      $("availabilityHint").className = "mono avail-hint";

      const confirmEl = $("cartConfirmation");
      confirmEl.innerHTML = `
        <h4>Booking Confirmed</h4>
        <p>Your reservation is confirmed. Pay in PKR at the venue desk and show this reference:</p>
        <div class="confirmation-ref-box">
          <span style="font-size:12px;color:var(--outline)">Reference</span>
          <button type="button" class="ref-code" data-copy="${escapeHtml(booking.reference_code)}" title="Click to copy">
            ${escapeHtml(booking.reference_code)}
          </button>
        </div>
        <div class="confirmation-ref-box">
          <span style="font-size:12px;color:var(--outline)">Private management key — save it</span>
          <button type="button" class="ref-code" data-copy="${escapeHtml(booking.management_token)}" title="Copy private management key">
            ${escapeHtml(booking.management_token)}
          </button>
        </div>
        <p>Anyone with this key can change or cancel this reservation. It is not included in the shareable receipt link.</p>
        <p>
          <strong>${escapeHtml(booking.requested_date)}</strong> · ${formatTime12h(booking.start_time)} (${booking.duration_hours}h) ·
          <strong class="mono">${formatPKR(booking.total_amount)}</strong>
        </p>
        <div class="confirmation-actions">
          <button type="button" class="btn btn-secondary" id="confirmReceiptBtn">View receipt</button>
          <button type="button" class="btn btn-primary" id="viewMyBookingsBtn">View reservation</button>
        </div>
      `;
      confirmEl.classList.remove("hidden");
      $("confirmReceiptBtn").addEventListener("click", () => {
        closeCartDrawer();
        openReceiptModal(booking.reference_code);
      });
      $("viewMyBookingsBtn").addEventListener("click", () => {
        closeCartDrawer();
        switchTab("bookings");
      });
      showToast(
        managementKeySaved
          ? `Confirmed ${booking.reference_code}`
          : "Booking confirmed. Save the management key shown above; browser storage was unavailable.",
        managementKeySaved ? "success" : "warning"
      );
    } catch (error) {
      errEl.textContent = error.message;
      errEl.classList.remove("hidden");
    } finally {
      btn.disabled = false;
      btn.textContent = "Confirm Booking";
    }
  }

  /* ==================== AI ASSISTANT ==================== */
  function renderChatMessage(entry, scroll = true) {
    const welcome = $("chatWelcome");
    if (welcome) welcome.classList.add("hidden");

    const wrapper = document.createElement("div");
    wrapper.className = `msg ${entry.role} ${entry.isError ? "error" : ""}`;

    const bubble = document.createElement("div");
    bubble.className = "msg-bubble";
    bubble.textContent = entry.content;
    wrapper.appendChild(bubble);

    if (Array.isArray(entry.not_available) && entry.not_available.length) {
      const warn = document.createElement("div");
      warn.className = "msg-unavailable";
      warn.setAttribute("role", "status");
      warn.textContent = `Not available: ${entry.not_available.join(", ")}`;
      wrapper.appendChild(warn);
    }

    if (entry.estimate && Array.isArray(entry.estimate.lines) && entry.estimate.lines.length) {
      const card = document.createElement("div");
      card.className = "estimate-card";
      card.innerHTML = `
        <div class="estimate-card-header">
          <span>Booking Estimate</span>
          <span class="meta-mono">${escapeHtml(entry.estimate.currency || "PKR")}</span>
        </div>
        ${entry.estimate.lines
          .map(
            (line) => `
              <div class="estimate-line">
                <span>${line.quantity} × ${escapeHtml(line.display_name || line.name)} <small>@ ${Number(line.rate || 0).toLocaleString("en-US")}/${escapeHtml(line.billing_unit || "unit")}</small></span>
                <span class="mono">${formatPKR(line.line_total)}</span>
              </div>
            `
          )
          .join("")}
        <div class="estimate-total">
          <span>Estimated Total</span>
          <strong>${formatPKR(entry.estimate.total)}</strong>
        </div>
        <div class="estimate-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-apply-items="apply">
            Apply to cart
          </button>
          <button type="button" class="btn btn-primary btn-sm" data-apply-items="checkout">
            Apply &amp; checkout
          </button>
        </div>
      `;
      card.querySelectorAll("[data-apply-items]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const nextCart = {};
          (entry.items || []).forEach((item) => {
            nextCart[item.name] = item.quantity;
          });
          state.cart = nextCart;
          $("cartConfirmation").classList.add("hidden");
          saveCart();
          showToast("Booking items applied to cart", "success");
          if (btn.dataset.applyItems === "checkout") {
            openCartDrawer();
          }
        });
      });
      wrapper.appendChild(card);
    }

    const container = $("chatMessages");
    container.appendChild(wrapper);
    if (scroll) container.scrollTop = container.scrollHeight;
    return wrapper;
  }

  function hydrateChatHistory() {
    if (!state.chatMessages.length) return;
    state.chatMessages.forEach((m) => renderChatMessage(m, false));
    const container = $("chatMessages");
    container.scrollTop = container.scrollHeight;
  }

  async function sendChatMessage(text) {
    const cleaned = text.trim();
    if (!cleaned) return;

    $("chatInput").value = "";
    const userEntry = { role: "user", content: cleaned };
    state.chatMessages.push(userEntry);
    saveChat();
    renderChatMessage(userEntry);

    const pendingMessages = [...state.chatHistory, { role: "user", content: cleaned }];
    const thinkingEl = renderChatMessage({ role: "assistant", content: "Thinking…" });
    $("chatSendBtn").disabled = true;

    try {
      const answer = await apiFetch("/api/chat", {
        method: "POST",
        body: JSON.stringify({
          messages: pendingMessages,
          duration_hours: Number($("durationHours").value || 1),
        }),
      });
      thinkingEl.remove();
      const assistantEntry = {
        role: "assistant",
        content: answer.reply,
        items: answer.items,
        not_available: answer.not_available,
        estimate: answer.estimate,
      };
      state.chatMessages.push(assistantEntry);
      state.chatHistory.push(
        { role: "user", content: cleaned },
        { role: "assistant", content: answer.reply }
      );
      saveChat();
      renderChatMessage(assistantEntry);
    } catch (error) {
      thinkingEl.remove();
      const errEntry = { role: "assistant", content: error.message, isError: true };
      state.chatMessages.push(errEntry);
      saveChat();
      renderChatMessage(errEntry);
    } finally {
      $("chatSendBtn").disabled = false;
      $("chatInput").focus();
    }
  }

  /* ==================== MY BOOKINGS & MANAGEMENT ==================== */
  function renderBookingCards(bookings, emptyMessage) {
    const listEl = $("bookingsList");
    const summaryEl = $("bookingsSummaryBar");
    bookings.forEach((booking) => {
      state.bookingsCache[booking.reference_code] = booking;
    });

    if (!bookings.length) {
      summaryEl.classList.add("hidden");
      listEl.innerHTML = `<div class="empty-state">${emptyMessage}</div>`;
      return;
    }

    const confirmedCount = bookings.filter((booking) => booking.status === "confirmed").length;
    summaryEl.innerHTML = `
      <span>Showing <strong>${bookings.length}</strong> ${bookings.length === 1 ? "reservation" : "reservations"}</span>
      <span>${confirmedCount} confirmed · ${bookings.length - confirmedCount} cancelled</span>
    `;
    summaryEl.classList.remove("hidden");

    listEl.innerHTML = bookings
      .map(
        (booking) => `
          <article class="booking-card">
            <div class="booking-card-body">
              <div class="booking-card-top">
                <div class="booking-ref-group">
                  <button type="button" class="ref-code" data-copy="${escapeHtml(booking.reference_code)}" title="Click to copy reference">
                    ${escapeHtml(booking.reference_code)}
                  </button>
                </div>
                <span class="status-badge ${escapeHtml(booking.status)}">${escapeHtml(booking.status)}</span>
              </div>

              <div class="booking-meta-grid" style="margin-top:14px">
                <div><span>Reference</span><strong class="mono">${escapeHtml(booking.reference_code)}</strong></div>
                <div><span>Date &amp; Slot</span><strong class="mono">${escapeHtml(booking.requested_date)} · ${formatTime12h(booking.start_time)} (${booking.duration_hours}h)</strong></div>
                <div><span>Total</span><strong class="mono">${formatPKR(booking.total_amount)}</strong></div>
              </div>

              <div class="booking-items-chips" style="margin-top:14px">
                ${booking.items
                  .map(
                    (item) => `
                      <span class="item-chip ${getStationZoneClass(item.station_id)}">
                        ${item.quantity} × ${escapeHtml(item.station_name)}
                      </span>
                    `
                  )
                  .join("")}
              </div>

            </div>

            <footer class="booking-card-footer">
              <button type="button" class="btn btn-secondary btn-sm" data-receipt-ref="${escapeHtml(booking.reference_code)}">
                View receipt
              </button>
              ${
                booking.status === "confirmed" && getManagementToken(booking.reference_code)
                  ? `
                    <button type="button" class="btn btn-primary btn-sm" data-reschedule-ref="${escapeHtml(booking.reference_code)}">
                      Reschedule
                    </button>
                    <button type="button" class="btn btn-danger btn-sm" data-cancel-ref="${escapeHtml(booking.reference_code)}">
                    Cancel booking
                    </button>
                  `
                  : booking.status === "confirmed"
                    ? '<span class="booking-management-note">Use the key from booking confirmation; older reservations require staff assistance.</span>'
                    : ""
              }
            </footer>
          </article>
        `
      )
      .join("");
  }

  async function loadSavedReservations() {
    const listEl = $("bookingsList");
    const codes = loadJson(localStorage, MINE_STORAGE_KEY, []);
    if (!codes.length) {
      $("bookingsSummaryBar").classList.add("hidden");
      listEl.innerHTML = `
        <div class="empty-state">
          No reservations on this device yet. Book a station or search using its reference code.
        </div>
      `;
      return;
    }

    listEl.innerHTML = `<div class="empty-state">Loading your reservations…</div>`;
    const bookings = [];
    for (const code of codes) {
      try {
        bookings.push(await apiFetch(`/api/bookings/${encodeURIComponent(code)}`));
      } catch (error) {
        if (error.status === 503) {
          $("dbBanner").classList.remove("hidden");
          $("dbBannerMsg").textContent = "New bookings cannot be confirmed until the database is reachable.";
          listEl.innerHTML = `<div class="empty-state">The reservation desk is offline.</div>`;
          return;
        }
      }
    }
    renderBookingCards(
      bookings,
      "Those saved references are no longer on file. Search with another reference code."
    );
  }

  async function loadBookings() {
    const listEl = $("bookingsList");
    const ref = $("filterRef").value.trim();
    if (!ref) {
      await loadSavedReservations();
      return;
    }
    const enteredManagementKey = $("filterManagementKey").value.trim();

    listEl.innerHTML = `<div class="empty-state">Looking up reservations…</div>`;
    const params = new URLSearchParams();
    params.set("reference_code", ref);

    try {
      const data = await apiFetch(`/api/bookings?${params.toString()}`);
      $("dbBanner").classList.add("hidden");
      if (enteredManagementKey && !rememberReservation(ref, enteredManagementKey)) {
        showToast("The key could not be saved in browser storage. Keep it available for this session.", "warning");
      }
      renderBookingCards(data.bookings, "No reservation matches that reference code.");
    } catch (error) {
      $("bookingsSummaryBar").classList.add("hidden");
      if (error.status === 503) {
        $("dbBanner").classList.remove("hidden");
        $("dbBannerMsg").textContent = "New bookings cannot be confirmed until the database is reachable.";
        listEl.innerHTML = `<div class="empty-state">The reservation desk is offline.</div>`;
      } else {
        listEl.innerHTML = `<div class="empty-state">${escapeHtml(error.message)}</div>`;
      }
    }
  }

  /* ==================== RECEIPT / DETAIL MODAL ==================== */
  async function openReceiptModal(refCode) {
    rememberFocus();
    state.activeReceiptRef = refCode;
    $("receiptModalBackdrop").classList.remove("hidden");
    $("receiptRefMeta").textContent = `${refCode} · Loading…`;
    $("receiptBody").innerHTML = `<div class="empty-inline">Loading receipt…</div>`;
    $("receiptRescheduleBtn").classList.add("hidden");
    $("receiptCloseBtn").focus();

    try {
      const booking = await apiFetch(`/api/bookings/${encodeURIComponent(refCode)}`);
      state.bookingsCache[booking.reference_code] = booking;

      const badge = $("receiptStatusBadge");
      badge.textContent = booking.status;
      badge.className = `status-badge ${booking.status}`;
      $("receiptRefMeta").textContent = `${booking.reference_code} · Created ${formatTimestamp(booking.created_at)}`;
      $("receiptRescheduleBtn").classList.toggle(
        "hidden",
        booking.status !== "confirmed" || !getManagementToken(booking.reference_code)
      );

      $("receiptBody").innerHTML = `
        <div class="receipt-meta">
          <div><span>Reference</span><strong class="mono">${escapeHtml(booking.reference_code)}</strong></div>
          <div><span>Date &amp; Time</span><strong class="mono">${escapeHtml(booking.requested_date)} · ${formatTime12h(booking.start_time)} (${booking.duration_hours}h)</strong></div>
          <div><span>Last Updated</span><strong class="mono">${formatTimestamp(booking.updated_at)}</strong></div>
        </div>
        <div class="receipt-lines">
          ${booking.items
            .map(
              (item) => `
                <div class="receipt-line">
                  <span>${item.quantity} × ${escapeHtml(item.station_name)} <small style="color:var(--on-surface-variant)">(@ ${Number(item.unit_price).toLocaleString("en-US")} PKR)</small></span>
                  <span class="mono">${formatPKR(item.line_total)}</span>
                </div>
              `
            )
            .join("")}
        </div>
        <div class="receipt-total-row">
          <span>Total Due at Venue</span>
          <strong class="mono">${formatPKR(booking.total_amount)}</strong>
        </div>
      `;
    } catch (error) {
      $("receiptStatusBadge").textContent = "Error";
      $("receiptStatusBadge").className = "status-badge cancelled";
      $("receiptRefMeta").textContent = refCode;
      $("receiptBody").innerHTML = `<div class="inline-error">${escapeHtml(error.message)}</div>`;
    }
  }

  function closeReceiptModal() {
    state.activeReceiptRef = null;
    $("receiptModalBackdrop").classList.add("hidden");
    restoreFocus();
  }

  /* ==================== RESCHEDULE & EDIT NOTES MODAL ==================== */
  function openRescheduleModal(refCode) {
    const booking = state.bookingsCache[refCode];
    if (!booking) return;
    rememberFocus();
    state.pendingRescheduleRef = refCode;
    $("rescheduleRefLabel").textContent = `Reference: ${refCode}`;
    $("rescheduleDate").value = booking.requested_date;
    $("rescheduleStartTime").value = String(booking.start_time).slice(0, 5);
    $("rescheduleDuration").value = String(booking.duration_hours);
    $("rescheduleNotes").value = "";
    $("rescheduleError").classList.add("hidden");
    $("rescheduleModalBackdrop").classList.remove("hidden");
    $("rescheduleDate").focus();
  }

  function closeRescheduleModal() {
    state.pendingRescheduleRef = null;
    $("rescheduleModalBackdrop").classList.add("hidden");
    restoreFocus();
  }

  async function submitReschedule(event) {
    event.preventDefault();
    const refCode = state.pendingRescheduleRef;
    if (!refCode) return;

    const btn = $("rescheduleSaveBtn");
    const errEl = $("rescheduleError");
    errEl.classList.add("hidden");
    btn.disabled = true;
    btn.textContent = "Saving…";

    try {
      const managementToken = getManagementToken(refCode);
      if (!managementToken) {
        throw new Error("The private management key is not available on this device.");
      }
      const updated = await apiFetch(`/api/bookings/${encodeURIComponent(refCode)}`, {
        method: "PATCH",
        body: JSON.stringify({
          management_token: managementToken,
          requested_date: $("rescheduleDate").value,
          start_time: $("rescheduleStartTime").value,
          duration_hours: Number($("rescheduleDuration").value),
          ...($("rescheduleNotes").value.trim()
            ? { notes: $("rescheduleNotes").value.trim() }
            : {}),
        }),
      });
      state.bookingsCache[updated.reference_code] = updated;
      closeRescheduleModal();
      showToast(`Updated ${refCode}`, "success");
      loadBookings();
    } catch (error) {
      errEl.textContent = error.message;
      errEl.classList.remove("hidden");
    } finally {
      btn.disabled = false;
      btn.textContent = "Save changes";
    }
  }

  /* ==================== CANCEL MODAL ==================== */
  function openCancelModal(refCode) {
    rememberFocus();
    state.pendingCancelRef = refCode;
    $("cancelModalDesc").textContent = `Booking ${refCode} will be marked cancelled and its reserved stations will be released immediately.`;
    $("cancelModalBackdrop").classList.remove("hidden");
    $("cancelModalKeepBtn").focus();
  }

  function closeCancelModal() {
    state.pendingCancelRef = null;
    $("cancelModalBackdrop").classList.add("hidden");
    restoreFocus();
  }

  async function confirmCancelBooking() {
    const refCode = state.pendingCancelRef;
    if (!refCode) return;
    const managementToken = getManagementToken(refCode);
    closeCancelModal();
    if (!managementToken) {
      showToast("The private management key is not available on this device.", "error");
      return;
    }
    try {
      await apiFetch(`/api/bookings/${encodeURIComponent(refCode)}/cancel`, {
        method: "POST",
        body: JSON.stringify({ management_token: managementToken }),
      });
      forgetManagementToken(refCode);
      showToast(`Cancelled ${refCode}`, "success");
      loadBookings();
    } catch (error) {
      showToast(error.message, "error");
    }
  }

  /* ==================== EVENTS & INIT ==================== */
  function wireEvents() {
    const heroArt = $("heroArt");
    const prefersReducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    heroArt.addEventListener("pointermove", (event) => {
      if (prefersReducedMotion || event.pointerType !== "mouse") return;
      const bounds = heroArt.getBoundingClientRect();
      const x = (event.clientX - bounds.left) / bounds.width;
      const y = (event.clientY - bounds.top) / bounds.height;
      heroArt.style.setProperty("--hero-glow-x", `${(x * 100).toFixed(1)}%`);
      heroArt.style.setProperty("--hero-glow-y", `${(y * 100).toFixed(1)}%`);
      heroArt.style.setProperty("--hero-tilt-x", `${((0.5 - y) * 4).toFixed(2)}deg`);
      heroArt.style.setProperty("--hero-tilt-y", `${((x - 0.5) * 6).toFixed(2)}deg`);
    });
    heroArt.addEventListener("pointerleave", () => {
      heroArt.style.removeProperty("--hero-glow-x");
      heroArt.style.removeProperty("--hero-glow-y");
      heroArt.style.removeProperty("--hero-tilt-x");
      heroArt.style.removeProperty("--hero-tilt-y");
    });

    $("gamesGrid").addEventListener(
      "error",
      (event) => {
        const image = event.target;
        if (image instanceof HTMLImageElement && image.classList.contains("game-artwork")) {
          image.remove();
        }
      },
      true
    );
    $("gameModalArtwork").addEventListener("load", (event) => {
      const artwork = event.currentTarget;
      if (artwork.currentSrc === artwork.dataset.requestedUrl) {
        artwork.classList.remove("hidden");
        $("gameModalArt").classList.add("has-artwork");
      }
    });
    $("gameModalArtwork").addEventListener("error", (event) => {
      const artwork = event.currentTarget;
      if (artwork.currentSrc === artwork.dataset.requestedUrl) {
        artwork.classList.add("hidden");
        $("gameModalArt").classList.remove("has-artwork");
      }
    });

    $("brandHome").addEventListener("click", (e) => {
      e.preventDefault();
      switchTab("explore");
    });

    document.querySelectorAll(".nav-tab, .mobile-nav-item[data-tab]").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    document.querySelectorAll("[data-open-agent]").forEach((btn) => {
      btn.addEventListener("click", openAgent);
    });

    $("agentFab").addEventListener("click", () => {
      if ($("agentPanel").classList.contains("hidden")) openAgent();
      else closeAgent();
    });
    $("closeAgentBtn").addEventListener("click", closeAgent);

    $("heroBookBtn").addEventListener("click", () => {
      $("stationsSection").scrollIntoView({ behavior: "smooth" });
    });

    $("openCartBtn").addEventListener("click", openCartDrawer);
    $("mobileCartBtn").addEventListener("click", openCartDrawer);
    $("closeCartBtn").addEventListener("click", closeCartDrawer);
    $("drawerBackdrop").addEventListener("click", closeCartDrawer);

    $("emptyCartBrowseBtn").addEventListener("click", () => {
      closeCartDrawer();
      switchTab("explore");
      $("stationsSection").scrollIntoView({ behavior: "smooth" });
    });

    $("emptyCartAiBtn").addEventListener("click", () => {
      closeCartDrawer();
      openAgent();
    });

    // Stations
    $("stationsGrid").addEventListener("click", (e) => {
      const stepBtn = e.target.closest("[data-qty-step]");
      if (stepBtn) {
        const id = stepBtn.dataset.station;
        const delta = Number(stepBtn.dataset.qtyStep);
        const next = Math.min(20, Math.max(1, (state.stationQuantities[id] || 1) + delta));
        state.stationQuantities[id] = next;
        const label = document.getElementById(`qty-${id}`);
        if (label) label.textContent = next;
        return;
      }
      const addBtn = e.target.closest("[data-add-station]");
      if (addBtn) {
        const id = addBtn.dataset.addStation;
        addToCart(id, state.stationQuantities[id] || 1);
      }
    });

    // Live availability explorer
    $("explorerForm").addEventListener("submit", runExplorerAvailability);
    $("useSlotInCartBtn").addEventListener("click", applyExplorerSlotToCart);

    // Cart items
    $("cartItems").addEventListener("click", (e) => {
      const stepBtn = e.target.closest("[data-cart-step]");
      if (stepBtn) {
        const id = stepBtn.dataset.station;
        const delta = Number(stepBtn.dataset.cartStep);
        const next = (state.cart[id] || 0) + delta;
        if (next <= 0) delete state.cart[id];
        else state.cart[id] = Math.min(20, next);
        saveCart();
        return;
      }
      const removeBtn = e.target.closest("[data-cart-remove]");
      if (removeBtn) {
        delete state.cart[removeBtn.dataset.cartRemove];
        saveCart();
      }
    });

    $("clearCartBtn").addEventListener("click", () => {
      state.cart = {};
      saveCart();
      $("availabilityResult").classList.add("hidden");
    });

    // Game library
    $("genreChips").addEventListener("click", (e) => {
      const chip = e.target.closest("[data-genre]");
      if (!chip) return;
      state.selectedGenre = chip.dataset.genre;
      renderGenreChips();
      renderGames();
    });

    $("platformChips").addEventListener("click", (e) => {
      const chip = e.target.closest("[data-platform]");
      if (!chip) return;
      state.selectedPlatform = chip.dataset.platform;
      renderPlatformChips();
      renderGames();
    });

    $("gameSearchInput").addEventListener("input", (e) => {
      state.searchQuery = e.target.value;
      renderGames();
    });
    $("gamesGrid").addEventListener("click", (event) => {
      const tile = event.target.closest("[data-game-title]");
      if (tile) openGameModal(tile.dataset.gameTitle);
    });
    $("gamesGrid").addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      const tile = event.target.closest("[data-game-title]");
      if (!tile) return;
      event.preventDefault();
      openGameModal(tile.dataset.gameTitle);
    });
    $("gameModalCloseBtn").addEventListener("click", closeGameModal);
    $("gameModalBackdrop").addEventListener("click", (event) => {
      if (event.target === $("gameModalBackdrop")) closeGameModal();
    });

    // Checkout form
    $("checkAvailabilityBtn").addEventListener("click", checkSlotAvailability);
    $("bookingForm").addEventListener("submit", submitBooking);

    // Keep the cart duration tag in sync with the selected booking slot
    ["startTime", "durationHours", "requestedDate"].forEach((id) => {
      const el = $(id);
      if (el) {
        el.addEventListener("change", () => {
          renderCartDrawer();
          scheduleEstimateSync();
        });
      }
    });

    // AI Assistant
    $("chatForm").addEventListener("submit", (e) => {
      e.preventDefault();
      sendChatMessage($("chatInput").value);
    });

    $("quickPrompts").addEventListener("click", (e) => {
      const chip = e.target.closest("[data-prompt]");
      if (chip) sendChatMessage(chip.dataset.prompt);
    });

    $("clearChatBtn").addEventListener("click", () => {
      state.chatMessages = [];
      state.chatHistory = [];
      saveChat();
      $("chatMessages").innerHTML = `
        <div class="chat-welcome" id="chatWelcome">
          <h3>Conversation cleared</h3>
          <p>Ask for a station, a price, or a group booking.</p>
        </div>
      `;
    });

    // Bookings filters
    $("bookingsFilterForm").addEventListener("submit", (e) => {
      e.preventDefault();
      loadBookings();
    });

    $("clearFiltersBtn").addEventListener("click", () => {
      $("filterRef").value = "";
      $("filterManagementKey").value = "";
      loadBookings();
    });

    $("refreshBookingsBtn").addEventListener("click", () => {
      loadHealth();
      loadBookings();
    });

    $("retryDbBtn").addEventListener("click", () => {
      loadHealth();
      loadBookings();
    });

    // Reschedule modal
    $("rescheduleForm").addEventListener("submit", submitReschedule);
    $("rescheduleCloseBtn").addEventListener("click", closeRescheduleModal);
    $("rescheduleCancelBtn").addEventListener("click", closeRescheduleModal);
    $("rescheduleModalBackdrop").addEventListener("click", (e) => {
      if (e.target === $("rescheduleModalBackdrop")) closeRescheduleModal();
    });

    // Receipt modal
    $("receiptCloseBtn").addEventListener("click", closeReceiptModal);
    $("receiptModalBackdrop").addEventListener("click", (e) => {
      if (e.target === $("receiptModalBackdrop")) closeReceiptModal();
    });
    $("receiptPrintBtn").addEventListener("click", () => window.print());
    $("receiptCopyLinkBtn").addEventListener("click", () => {
      if (!state.activeReceiptRef) return;
      const url = `${window.location.origin}/?ref=${encodeURIComponent(state.activeReceiptRef)}`;
      if (navigator.clipboard) {
        navigator.clipboard.writeText(url).then(() => {
          showToast("Shareable receipt link copied", "success");
        });
      }
    });
    $("receiptRescheduleBtn").addEventListener("click", () => {
      const ref = state.activeReceiptRef;
      closeReceiptModal();
      if (ref) openRescheduleModal(ref);
    });

    // Cancel modal
    $("cancelModalKeepBtn").addEventListener("click", closeCancelModal);
    $("cancelModalCloseBtn").addEventListener("click", closeCancelModal);
    $("cancelModalConfirmBtn").addEventListener("click", confirmCancelBooking);
    $("cancelModalBackdrop").addEventListener("click", (e) => {
      if (e.target === $("cancelModalBackdrop")) closeCancelModal();
    });

    // Delegated actions (copy, receipt, reschedule, cancel)
    document.body.addEventListener("click", (e) => {
      const receiptBtn = e.target.closest("[data-receipt-ref]");
      if (receiptBtn) {
        openReceiptModal(receiptBtn.dataset.receiptRef);
        return;
      }
      const rescheduleBtn = e.target.closest("[data-reschedule-ref]");
      if (rescheduleBtn) {
        openRescheduleModal(rescheduleBtn.dataset.rescheduleRef);
        return;
      }
      const cancelBtn = e.target.closest("[data-cancel-ref]");
      if (cancelBtn) {
        openCancelModal(cancelBtn.dataset.cancelRef);
        return;
      }
      const copyBtn = e.target.closest("[data-copy]");
      if (copyBtn && navigator.clipboard) {
        navigator.clipboard.writeText(copyBtn.dataset.copy).then(() => {
          showToast(`Copied ${copyBtn.dataset.copy}`, "success");
        });
      }
    });

    // Escape key closes open dialogs / drawer
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      if (!$("cancelModalBackdrop").classList.contains("hidden")) closeCancelModal();
      else if (!$("rescheduleModalBackdrop").classList.contains("hidden")) closeRescheduleModal();
      else if (!$("receiptModalBackdrop").classList.contains("hidden")) closeReceiptModal();
      else if (!$("gameModalBackdrop").classList.contains("hidden")) closeGameModal();
      else if (!$("cartDrawer").classList.contains("hidden")) closeCartDrawer();
      else if (!$("agentPanel").classList.contains("hidden")) closeAgent();
    });
  }

  function handleDeepLink() {
    const params = new URLSearchParams(window.location.search);
    const ref = params.get("ref");
    if (ref) {
      $("filterRef").value = ref.trim().toUpperCase();
      switchTab("bookings");
      openReceiptModal(ref.trim().toUpperCase());
    }
  }

  function init() {
    initDatePickers();
    populateTimeSelect("startTime", "20:00");
    populateTimeSelect("explorerStartTime", "20:00");
    populateTimeSelect("rescheduleStartTime", "20:00");
    populateDurationSelect("durationHours", "2");
    populateDurationSelect("explorerDuration", "2");
    populateDurationSelect("rescheduleDuration", "2");
    hydrateChatHistory();
    wireEvents();
    loadHealth();
    loadCatalog();
    handleDeepLink();
  }

  init();
})();
