const state = {
  dashboard: null,
  settings: null,
  selectedTeams: [],
  moduleLayout: [],
  viewMonth: new Date(new Date().getFullYear(), new Date().getMonth(), 1),
  selectedDayKey: null,
  seenAlerts: new Set(),
  activeAlert: null,
  alertQueue: [],
  dashboardTimer: null,
  contentCycleTimer: null,
  softwarePollTimer: null,
  softwareStatus: null,
  audioContext: null,
  alarmInterval: null,
};

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

const DEFAULT_MODULE_LAYOUT = [
  { id: "weather", label: "Weather", enabled: true, columns: 4 },
  { id: "calendar", label: "Calendar", enabled: true, columns: 5 },
  { id: "tasks", label: "Timers & schedules", enabled: true, columns: 3 },
  { id: "news", label: "Headlines", enabled: true, columns: 4 },
  { id: "sports", label: "Sports scores", enabled: true, columns: 3 },
  { id: "market", label: "Stocks", enabled: true, columns: 2 },
  { id: "productivity", label: "Productivity", enabled: true, columns: 3 },
];

const MODULE_WIDTHS = [
  { columns: 2, label: "2 columns · compact" },
  { columns: 3, label: "3 columns · small" },
  { columns: 4, label: "4 columns · standard" },
  { columns: 5, label: "5 columns" },
  { columns: 6, label: "6 columns · half row" },
  { columns: 8, label: "8 columns · wide" },
  { columns: 12, label: "12 columns · full row" },
];

function normalizeModuleLayout(modules = []) {
  const defaults = new Map(DEFAULT_MODULE_LAYOUT.map((item) => [item.id, item]));
  const normalized = [];
  modules.forEach((item) => {
    const fallback = defaults.get(item.id);
    if (!fallback || normalized.some((existing) => existing.id === item.id)) return;
    normalized.push({
      ...fallback,
      enabled: item.enabled !== false,
      columns: Math.max(2, Math.min(12, Number(item.columns) || fallback.columns)),
    });
  });
  DEFAULT_MODULE_LAYOUT.forEach((item) => {
    if (!normalized.some((existing) => existing.id === item.id)) normalized.push({ ...item });
  });
  return normalized;
}

function applyModuleLayout(modules) {
  const layout = normalizeModuleLayout(modules);
  layout.forEach((item, index) => {
    const module = $(`[data-module="${item.id}"]`);
    if (!module) return;
    module.hidden = !item.enabled;
    module.style.order = String(index);
    module.style.setProperty("--module-columns", String(item.columns));
    const tabletColumns = item.columns <= 3 ? 4 : item.columns <= 5 ? 6 : item.columns <= 8 ? 8 : 12;
    module.style.setProperty("--module-tablet-columns", String(tabletColumns));
  });
}

function escapeHtml(value = "") {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function safeUrl(value = "") {
  try {
    const url = new URL(value, window.location.origin);
    return ["http:", "https:"].includes(url.protocol) ? url.href : "";
  } catch {
    return "";
  }
}

async function api(path, options = {}) {
  const request = {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  };
  if (request.body && typeof request.body !== "string") request.body = JSON.stringify(request.body);
  const response = await fetch(path, request);
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try {
      const error = await response.json();
      if (Array.isArray(error.detail)) {
        message = error.detail.map((item) => item.msg).join("; ");
      } else {
        message = error.detail || message;
      }
    } catch {
      // Keep the HTTP status when the response is not JSON.
    }
    throw new Error(message);
  }
  if (response.status === 204) return null;
  return response.json();
}

function setConnection(online, label = online ? "Connected" : "Offline") {
  const pill = $("#connection-pill");
  pill.classList.toggle("online", online);
  pill.classList.toggle("offline", !online);
  $("span", pill).textContent = label;
}

function showToast(title, message = "", type = "success") {
  const toast = document.createElement("div");
  toast.className = `toast ${type}`;
  toast.innerHTML = `<i></i><div><strong>${escapeHtml(title)}</strong><span>${escapeHtml(message)}</span></div>`;
  $("#toast-region").append(toast);
  window.setTimeout(() => toast.remove(), 4200);
}

function hubTimezone() {
  return state.dashboard?.timezone || state.settings?.general?.timezone || "America/New_York";
}

function hubClockFormat() {
  return state.dashboard?.clock_format || state.settings?.general?.clock_format || "12";
}

function dateKey(date, timezone = hubTimezone()) {
  if (!(date instanceof Date) || Number.isNaN(date.valueOf())) return "";
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: timezone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(date);
  const values = Object.fromEntries(parts.map((part) => [part.type, part.value]));
  return `${values.year}-${values.month}-${values.day}`;
}

function dateFromKey(key) {
  const [year, month, day] = key.split("-").map(Number);
  return new Date(year, month - 1, day, 12);
}

function getHubDate() {
  return dateFromKey(dateKey(new Date()));
}

function parseEventDate(value) {
  if (!value) return null;
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return dateFromKey(value);
  const parsed = new Date(value);
  return Number.isNaN(parsed.valueOf()) ? null : parsed;
}

function eventDateKey(event) {
  if (event.all_day && /^\d{4}-\d{2}-\d{2}$/.test(event.start || "")) return event.start;
  return dateKey(parseEventDate(event.start));
}

function updateClock() {
  const now = new Date();
  const hour12 = hubClockFormat() === "12";
  const timeOptions = {
    timeZone: hubTimezone(),
    hour: "numeric",
    minute: "2-digit",
    second: "2-digit",
  };
  if (hour12) timeOptions.hour12 = true;
  else timeOptions.hourCycle = "h23";
  const timeParts = new Intl.DateTimeFormat("en-US", timeOptions).formatToParts(now);
  const values = Object.fromEntries(timeParts.map((part) => [part.type, part.value]));
  $("#clock").textContent = `${values.hour}:${values.minute}`;
  $("#clock-seconds").textContent = `:${values.second}${hour12 ? ` ${values.dayPeriod || ""}` : ""}`;
  $("#date-primary").textContent = new Intl.DateTimeFormat("en-US", {
    timeZone: hubTimezone(),
    weekday: "long",
  }).format(now);
  $("#date-secondary").textContent = new Intl.DateTimeFormat("en-US", {
    timeZone: hubTimezone(),
    month: "long",
    day: "numeric",
    year: "numeric",
  }).format(now);
  updateCountdowns();
  applyDimming();
}

function formatTime(value, includeDate = false) {
  const date = parseEventDate(value);
  if (!date) return "Time TBD";
  const options = {
    timeZone: hubTimezone(),
    hour: "numeric",
    minute: "2-digit",
  };
  if (hubClockFormat() === "12") options.hour12 = true;
  else options.hourCycle = "h23";
  if (includeDate) Object.assign(options, { month: "short", day: "numeric" });
  return new Intl.DateTimeFormat("en-US", options).format(date);
}

function formatDate(value, options = {}) {
  const date = value instanceof Date ? value : parseEventDate(value);
  if (!date) return "";
  return new Intl.DateTimeFormat("en-US", { timeZone: hubTimezone(), ...options }).format(date);
}

function timeAgo(value) {
  const date = parseEventDate(value);
  if (!date) return "Recently";
  const seconds = Math.round((date.valueOf() - Date.now()) / 1000);
  const formatter = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
  if (Math.abs(seconds) < 90) return formatter.format(seconds, "second");
  if (Math.abs(seconds) < 5400) return formatter.format(Math.round(seconds / 60), "minute");
  if (Math.abs(seconds) < 129600) return formatter.format(Math.round(seconds / 3600), "hour");
  return formatter.format(Math.round(seconds / 86400), "day");
}

function weatherGlyph(icon) {
  return {
    sun: "☀",
    "partly-cloudy": "⛅",
    cloud: "☁",
    fog: "≋",
    rain: "🌧",
    sleet: "🌨",
    snow: "❄",
    storm: "⛈",
  }[icon] || "☁";
}

function renderWeather(weather) {
  const content = $("#weather-content");
  const forecast = $("#forecast-row");
  $("#weather-location").textContent = weather.location || "Weather";
  $("#weather-updated").textContent = weather.updated_at ? timeAgo(weather.updated_at) : "";
  $("#weather-attribution").textContent = weather.attribution || "";
  if (weather.error || !weather.current) {
    content.innerHTML = `<div class="error-state">Weather is temporarily unavailable</div>`;
    forecast.innerHTML = "";
    return;
  }
  const current = weather.current;
  const temperature = current.temperature == null ? "—" : Math.round(current.temperature);
  content.innerHTML = `
    <div class="current-weather">
      <div class="weather-icon-wrap"><span class="weather-glyph">${weatherGlyph(current.icon)}</span></div>
      <div>
        <div class="temperature-line"><strong>${temperature}</strong><span>${escapeHtml(weather.temperature_unit || "°")}</span></div>
        <p class="condition-label">${escapeHtml(current.condition || "")}</p>
        <div class="weather-meta">
          <span>Feels ${current.feels_like == null ? "—" : Math.round(current.feels_like)}°</span>
          <span>${current.humidity ?? "—"}% humidity</span>
          <span>${current.wind_speed ?? "—"} ${escapeHtml(weather.wind_unit || "")}</span>
        </div>
      </div>
    </div>`;
  forecast.innerHTML = (weather.daily || []).slice(0, 5).map((day, index) => `
    <div class="forecast-day">
      <span class="day-name">${index === 0 ? "TODAY" : formatDate(day.date, { weekday: "short" }).toUpperCase()}</span>
      <span class="mini-weather-icon">${weatherGlyph(day.icon)}</span>
      <span class="forecast-temps"><b>${day.high == null ? "—" : Math.round(day.high)}°</b><i>${day.low == null ? "—" : Math.round(day.low)}°</i></span>
    </div>`).join("");
}

function calendarEvents() {
  return state.dashboard?.calendar?.events || [];
}

function renderWeekStrip(events) {
  const today = getHubDate();
  const sunday = new Date(today);
  sunday.setDate(today.getDate() - today.getDay());
  const todayKey = dateKey(new Date());
  $("#week-strip").innerHTML = Array.from({ length: 7 }, (_, index) => {
    const date = new Date(sunday);
    date.setDate(sunday.getDate() + index);
    const key = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
    const hasEvent = events.some((event) => eventDateKey(event) === key);
    return `<button class="week-day bare-button ${key === todayKey ? "today" : ""} ${hasEvent ? "has-event" : ""}" data-calendar-day="${key}" type="button">
      <span>${new Intl.DateTimeFormat("en-US", { weekday: "short" }).format(date).toUpperCase()}</span>
      <strong>${date.getDate()}</strong>
    </button>`;
  }).join("");
}

function renderAgenda(calendar) {
  const list = $("#agenda-list");
  const events = calendar.events || [];
  renderWeekStrip(events);
  if (calendar.error) {
    list.innerHTML = `<div class="error-state">Calendar could not connect. Check Home Assistant settings.</div>`;
    return;
  }
  if (!calendar.configured) {
    list.innerHTML = `<div class="empty-state compact"><span class="empty-icon">□</span><p>Connect calendar entities through Home Assistant in Settings</p></div>`;
    return;
  }
  const now = Date.now();
  const upcoming = events.filter((event) => {
    const end = parseEventDate(event.end || event.start);
    return event.all_day || !end || end.valueOf() >= now;
  }).slice(0, 4);
  if (!upcoming.length) {
    list.innerHTML = `<div class="empty-state compact"><span class="empty-icon">✓</span><p>Your calendar is clear</p></div>`;
    return;
  }
  list.innerHTML = upcoming.map((event) => {
    const day = eventDateKey(event) === dateKey(new Date()) ? "Today" : formatDate(event.start, { weekday: "short" });
    const time = event.all_day ? `${day}<br>All day` : `${day}<br>${formatTime(event.start)}`;
    return `<article class="agenda-item">
      <time class="agenda-time">${time}</time><i class="agenda-marker"></i>
      <div class="agenda-copy"><strong>${escapeHtml(event.title)}</strong><span>${escapeHtml(event.location || event.calendar || "Calendar")}</span></div>
    </article>`;
  }).join("");
}

function renderNews(news) {
  const list = $("#news-list");
  list.scrollTop = 0;
  if (news.error) {
    list.innerHTML = `<div class="error-state">Headlines are temporarily unavailable</div>`;
    return;
  }
  const headlines = news.headlines || [];
  if (!headlines.length) {
    list.innerHTML = `<div class="empty-state"><span class="empty-icon">≡</span><p>Add an RSS feed in Settings</p></div>`;
    return;
  }
  list.innerHTML = headlines.map((item, index) => {
    const url = safeUrl(item.url);
    const tag = url ? "a" : "article";
    const attributes = url ? `href="${escapeHtml(url)}" target="_blank" rel="noopener"` : "";
    return `<${tag} class="headline-item" ${attributes}>
      <span class="headline-number">${String(index + 1).padStart(2, "0")}</span>
      <div class="headline-copy"><strong>${escapeHtml(item.title)}</strong><span>${escapeHtml(item.source)} · ${escapeHtml(timeAgo(item.published_at))}</span></div>
    </${tag}>`;
  }).join("");
  $("#news-errors").textContent = (news.errors || []).length ? `${news.errors.length} feed${news.errors.length > 1 ? "s" : ""} unavailable` : "";
}

function initials(team) {
  return String(team || "?").split(/\s+/).filter(Boolean).slice(-2).map((word) => word[0]).join("").toUpperCase();
}

function renderSports(sports) {
  const list = $("#sports-list");
  list.scrollTop = 0;
  $("#sports-attribution").textContent = sports.attribution || "";
  if (sports.error) {
    list.innerHTML = `<div class="error-state">Sports data is temporarily unavailable</div>`;
    return;
  }
  if (!sports.configured) {
    list.innerHTML = `<div class="empty-state"><span class="empty-icon">◇</span><p>Add favorite teams in Settings</p></div>`;
    return;
  }
  const events = sports.events || [];
  const now = Date.now();
  const recentAndUpcoming = (source) => {
    const past = source
      .filter((event) => event.home_score != null || (parseEventDate(event.starts_at)?.valueOf() || Infinity) < now)
      .slice(-3);
    const future = source
      .filter((event) => event.home_score == null && (parseEventDate(event.starts_at)?.valueOf() || 0) >= now)
      .slice(0, 3);
    return [...past.slice(-2), ...future.slice(0, 3)];
  };
  const college = events.filter((event) => ["ncaa", "espn"].includes(event.provider));
  const followed = events.filter((event) => !["ncaa", "espn"].includes(event.provider));
  const candidates = [
    ...recentAndUpcoming(college).slice(0, 2),
    ...recentAndUpcoming(followed),
    ...recentAndUpcoming(college),
  ];
  const selected = candidates.filter(
    (event, index) => candidates.findIndex((item) => item.id === event.id) === index,
  ).slice(0, 5);
  if (!selected.length) {
    list.innerHTML = `<div class="empty-state"><span class="empty-icon">◇</span><p>No recent or upcoming games were returned</p></div>`;
    return;
  }
  list.innerHTML = selected.map((event) => {
    const hasScore = event.home_score != null || event.away_score != null;
    const score = hasScore
      ? `<div class="score-lines"><b>${escapeHtml(event.away_score ?? "—")}</b><b>${escapeHtml(event.home_score ?? "—")}</b></div>`
      : `<div class="score-lines"><time>${escapeHtml(formatTime(event.starts_at, true))}</time></div>`;
    return `<article class="game-item">
      <div class="game-meta"><span>${escapeHtml(event.league || "Sports")}</span><span class="game-status">${escapeHtml(event.status || "Scheduled")}</span></div>
      <div class="team-lines">
        <div class="team-line"><span class="team-monogram">${escapeHtml(initials(event.away_team))}</span><strong>${escapeHtml(event.away_team)}</strong></div>
        <div class="team-line"><span class="team-monogram">${escapeHtml(initials(event.home_team))}</span><strong>${escapeHtml(event.home_team)}</strong></div>
      </div>${score}
    </article>`;
  }).join("");
}

function formatMarketPrice(value, currency = "USD") {
  const price = Number(value);
  if (!Number.isFinite(price)) return "—";
  try {
    return new Intl.NumberFormat("en-US", {
      style: "currency",
      currency: /^[A-Z]{3}$/.test(currency) ? currency : "USD",
      minimumFractionDigits: price < 1 ? 4 : 2,
      maximumFractionDigits: price < 1 ? 4 : 2,
    }).format(price);
  } catch {
    return `${price.toFixed(2)} ${currency}`;
  }
}

function renderMarket(market) {
  const list = $("#market-list");
  list.scrollTop = 0;
  $("#market-attribution").textContent = market.attribution || "";
  if (market.error) {
    list.innerHTML = `<div class="error-state">Market data is temporarily unavailable</div>`;
    return;
  }
  if (!market.configured) {
    list.innerHTML = `<div class="empty-state compact"><span class="empty-icon">↗</span><p>Add stock symbols in Settings</p></div>`;
    return;
  }
  const quotes = market.quotes || [];
  if (!quotes.length) {
    const hint = (market.errors || [])[0] || (market.demo_mode
      ? "Add a Twelve Data API key in Settings to track symbols other than AAPL"
      : "No quotes were returned for the configured symbols");
    list.innerHTML = `<div class="empty-state compact"><span class="empty-icon">↗</span><p>${escapeHtml(hint)}</p></div>`;
    return;
  }
  list.innerHTML = quotes.map((quote) => {
    const change = Number(quote.change) || 0;
    const percent = Number(quote.percent_change) || 0;
    const direction = change > 0 ? "positive" : change < 0 ? "negative" : "flat";
    const sign = change > 0 ? "+" : "";
    return `<article class="quote-item">
      <strong class="quote-symbol">${escapeHtml(quote.symbol)}</strong>
      <span class="quote-name">${escapeHtml(quote.name || quote.exchange || "Market quote")}</span>
      <strong class="quote-price">${escapeHtml(formatMarketPrice(quote.price, quote.currency))}</strong>
      <span class="quote-change ${direction}">${sign}${escapeHtml(change.toFixed(2))} · ${sign}${escapeHtml(percent.toFixed(2))}%</span>
    </article>`;
  }).join("");
}

function renderProductivity(productivity) {
  const list = $("#todo-list");
  const items = productivity.items || [];
  const overall = Math.max(0, Math.min(100, Number(productivity.overall_progress) || 0));
  const completed = Number(productivity.completed_count) || 0;
  const total = Number(productivity.total_count) || items.length;
  list.scrollTop = 0;
  $("#productivity-percent").textContent = `${overall}%`;
  $("#productivity-count").textContent = total
    ? `${completed} of ${total} complete`
    : "No to-dos yet";
  const overallBar = $("#productivity-progress-bar");
  overallBar.style.width = `${overall}%`;
  overallBar.parentElement.setAttribute("aria-valuenow", String(overall));
  if (!items.length) {
    list.innerHTML = `<div class="empty-state compact"><span class="empty-icon">✓</span><p>Add your first assigned to-do</p></div>`;
    return;
  }
  list.innerHTML = items.map((item) => {
    const progress = Math.max(0, Math.min(100, Number(item.progress) || 0));
    const due = item.due_on
      ? ` · Due ${formatDate(item.due_on, { month: "short", day: "numeric" })}`
      : "";
    return `<button class="todo-item ${progress === 100 ? "complete" : ""}" data-edit-todo="${escapeHtml(item.id)}" type="button">
      <span class="todo-check" aria-hidden="true">${progress === 100 ? "✓" : ""}</span>
      <span class="todo-copy">
        <strong>${escapeHtml(item.title)}</strong>
        <small>${escapeHtml(item.assignee || "Unassigned")}${escapeHtml(due)}</small>
        <span class="todo-progress-track"><i style="width: ${progress}%"></i></span>
      </span>
      <b>${progress}%</b>
    </button>`;
  }).join("");
}

function cycleDashboardContent() {
  if (document.hidden || $("dialog[open]")) return;
  ["#news-list", "#sports-list", "#market-list", "#todo-list"].forEach((selector) => {
    const list = $(selector);
    if (!list || list.matches(":hover") || list.contains(document.activeElement)) return;
    const maximum = list.scrollHeight - list.clientHeight;
    if (maximum < 8) return;
    const atEnd = list.scrollTop >= maximum - 8;
    const next = atEnd
      ? 0
      : Math.min(maximum, list.scrollTop + Math.max(90, list.clientHeight * 0.85));
    list.scrollTo({
      top: next,
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches
        ? "auto"
        : "smooth",
    });
  });
}

function startContentCycling() {
  window.clearInterval(state.contentCycleTimer);
  state.contentCycleTimer = window.setInterval(cycleDashboardContent, 10000);
}

function taskIcon(kind) {
  return { timer: "◷", alarm: "◉", reminder: "□", automation: "ϟ" }[kind] || "◷";
}

function countdown(value) {
  const due = parseEventDate(value);
  if (!due) return "";
  let seconds = Math.max(0, Math.round((due.valueOf() - Date.now()) / 1000));
  const days = Math.floor(seconds / 86400);
  seconds %= 86400;
  const hours = Math.floor(seconds / 3600);
  seconds %= 3600;
  const minutes = Math.floor(seconds / 60);
  const remainder = seconds % 60;
  if (days) return `${days}d ${hours}h`;
  if (hours) return `${hours}h ${minutes}m`;
  return `${String(minutes).padStart(2, "0")}:${String(remainder).padStart(2, "0")}`;
}

function renderTasks(tasks) {
  const list = $("#task-list");
  if (!tasks?.length) {
    list.innerHTML = `<div class="empty-state compact"><span class="empty-icon">◷</span><p>No active items</p></div>`;
    return;
  }
  list.innerHTML = tasks.slice(0, 7).map((task) => `
    <article class="task-item" data-task-id="${escapeHtml(task.id)}">
      <span class="task-icon">${taskIcon(task.kind)}</span>
      <div class="task-copy"><strong>${escapeHtml(task.title)}</strong><span>${escapeHtml(task.kind)} · ${task.recurrence.frequency === "none" ? formatTime(task.due_at, true) : task.recurrence.frequency}</span></div>
      <time class="task-countdown" data-due="${escapeHtml(task.due_at)}">${countdown(task.due_at)}</time>
      <button class="task-delete" data-delete-task="${escapeHtml(task.id)}" type="button" aria-label="Delete ${escapeHtml(task.title)}">×</button>
    </article>`).join("");
}

function updateCountdowns() {
  $$('[data-due]').forEach((element) => { element.textContent = countdown(element.dataset.due); });
}

function renderDashboard(data) {
  state.dashboard = data;
  $("#hub-name").textContent = data.hub_name || "Home Hub";
  document.title = data.hub_name || "Smart Hub";
  applyDisplay(data.display || {});
  renderWeather(data.weather || {});
  renderAgenda(data.calendar || {});
  renderNews(data.news || {});
  renderSports(data.sports || {});
  renderMarket(data.market || {});
  renderProductivity(data.productivity || {});
  renderTasks(data.tasks || []);
  updateClock();
}

function applyDisplay(display) {
  if (!display) return;
  document.body.dataset.theme = display.theme || "midnight";
  applyModuleLayout(display.modules || DEFAULT_MODULE_LAYOUT);
  if (/^#[0-9a-f]{6}$/i.test(display.accent || "")) {
    document.documentElement.style.setProperty("--accent", display.accent);
    const values = display.accent.match(/[0-9a-f]{2}/gi).map((value) => Number.parseInt(value, 16));
    document.documentElement.style.setProperty("--accent-rgb", values.join(", "));
  }
  applyDimming();
}

function applyDimming() {
  const display = state.dashboard?.display || state.settings?.display;
  if (!display?.dim_enabled) {
    document.body.classList.remove("dimmed");
    return;
  }
  const current = new Intl.DateTimeFormat("en-US", {
    timeZone: hubTimezone(), hour: "2-digit", minute: "2-digit", hour12: false,
  }).format(new Date()).replace("24:", "00:");
  const start = display.dim_start;
  const end = display.dim_end;
  const shouldDim = start > end ? current >= start || current < end : current >= start && current < end;
  document.body.classList.toggle("dimmed", shouldDim);
}

async function loadDashboard(force = false) {
  const refreshButton = $("#refresh-button");
  refreshButton.classList.add("spinning");
  try {
    const data = await api(`/api/dashboard${force ? "?refresh=true" : ""}`);
    renderDashboard(data);
    setConnection(true);
    const seconds = Number(data.display?.refresh_seconds || 300);
    window.clearTimeout(state.dashboardTimer);
    state.dashboardTimer = window.setTimeout(() => loadDashboard(false), seconds * 1000);
  } catch (error) {
    setConnection(false);
    showToast("Hub unavailable", error.message, "error");
  } finally {
    refreshButton.classList.remove("spinning");
  }
}

function formElement(form, name) {
  return form.elements.namedItem(name);
}

function setFormValue(form, name, value) {
  const element = formElement(form, name);
  if (!element) return;
  if (element.type === "checkbox") element.checked = Boolean(value);
  else element.value = value ?? "";
}

function renderFeedEditor(feeds) {
  $("#feed-editor").innerHTML = feeds.map((feed, index) => `
    <div class="editor-row" data-feed-index="${index}">
      <input class="feed-name" type="text" value="${escapeHtml(feed.name)}" placeholder="Source name" aria-label="Feed name" />
      <input class="feed-url" type="url" value="${escapeHtml(feed.url)}" placeholder="https://example.com/rss.xml" aria-label="Feed URL" />
      <input class="feed-enabled" type="checkbox" ${feed.enabled ? "checked" : ""} aria-label="Feed enabled" />
      <button class="remove-row-button" data-remove-feed="${index}" type="button" aria-label="Remove feed">×</button>
    </div>`).join("");
}

function renderModuleLayoutEditor() {
  $("#module-layout-editor").innerHTML = state.moduleLayout.map((item, index) => `
    <article class="module-layout-row" data-layout-module="${escapeHtml(item.id)}">
      <div class="module-order-buttons" aria-label="Reorder ${escapeHtml(item.label)}">
        <button data-move-module="up" type="button" aria-label="Move ${escapeHtml(item.label)} up" ${index === 0 ? "disabled" : ""}>↑</button>
        <button data-move-module="down" type="button" aria-label="Move ${escapeHtml(item.label)} down" ${index === state.moduleLayout.length - 1 ? "disabled" : ""}>↓</button>
      </div>
      <label class="module-visibility">
        <input data-module-enabled type="checkbox" ${item.enabled ? "checked" : ""} />
        <span><strong>${escapeHtml(item.label)}</strong><small>${item.enabled ? "Shown on display" : "Hidden from display"}</small></span>
      </label>
      <label class="module-width-field">
        <span>Width</span>
        <select data-module-columns aria-label="${escapeHtml(item.label)} width">
          ${MODULE_WIDTHS.map((width) => `<option value="${width.columns}" ${item.columns === width.columns ? "selected" : ""}>${escapeHtml(width.label)}</option>`).join("")}
        </select>
      </label>
    </article>`).join("");
}

function teamVisual(team) {
  const url = safeUrl(team.badge_url);
  return url
    ? `<img src="${escapeHtml(url)}" alt="" loading="lazy" referrerpolicy="no-referrer" />`
    : `<span class="team-placeholder">${escapeHtml(initials(team.name))}</span>`;
}

function teamDetail(team) {
  const sportNames = {
    "mens-college-basketball": "Men's basketball",
    "womens-college-basketball": "Women's basketball",
  };
  const sport = team.sport_name || sportNames[team.sport] || team.sport || "";
  return [team.league, sport].filter((value, index, values) => value && values.indexOf(value) === index).join(" · ");
}

function renderSelectedTeams() {
  const container = $("#selected-teams");
  if (!state.selectedTeams.length) {
    container.innerHTML = `<div class="empty-state compact"><span class="empty-icon">◇</span><p>No teams followed yet</p></div>`;
    return;
  }
  container.innerHTML = state.selectedTeams.map((team) => `
    <article class="selected-team">
      ${teamVisual(team)}
      <div><strong>${escapeHtml(team.name)}</strong><span>${escapeHtml(teamDetail(team))}</span></div>
      <button data-remove-team="${escapeHtml(team.id)}" type="button">Remove</button>
    </article>`).join("");
}

function populateSettings(settings) {
  const form = $("#settings-form");
  state.settings = settings;
  state.selectedTeams = structuredClone(settings.sports.teams || []);
  const general = settings.general;
  setFormValue(form, "hub_name", general.hub_name);
  setFormValue(form, "timezone", general.timezone);
  setFormValue(form, "clock_format", general.clock_format);
  setFormValue(form, "location_name", general.location_name);
  setFormValue(form, "latitude", general.latitude);
  setFormValue(form, "longitude", general.longitude);
  setFormValue(form, "unit_system", general.unit_system);
  $("#location-search-input").value = general.location_name || "";
  $("#location-search-results").innerHTML = "";

  const ha = settings.home_assistant;
  setFormValue(form, "ha_url", ha.url);
  setFormValue(form, "ha_token", "");
  formElement(form, "ha_token").placeholder = ha.token_configured
    ? "Saved token •••••••• — enter a new one to replace it"
    : "Paste a long-lived access token";
  setFormValue(form, "calendar_entities", (ha.calendar_entities || []).join(", "));
  setFormValue(form, "notify_services", (ha.notify_services || []).join(", "));
  setFormValue(form, "sync_dashboard_sensors", ha.sync_dashboard_sensors);

  setFormValue(form, "headline_limit", settings.news.headline_limit);
  renderFeedEditor(settings.news.feeds || []);
  setFormValue(form, "sports_api_key", "");
  formElement(form, "sports_api_key").placeholder = settings.sports.api_key_configured
    ? "Saved key •••••••• — leave blank to keep it"
    : "Free key is 123";
  const college = settings.sports.college_basketball || {};
  setFormValue(form, "ncaa_mens_d1", college.mens_division_i ?? true);
  setFormValue(form, "ncaa_womens_d1", college.womens_division_i ?? false);
  renderSelectedTeams();

  setFormValue(form, "market_api_key", "");
  formElement(form, "market_api_key").placeholder = settings.market.api_key_configured
    ? "Saved key •••••••• — leave blank to keep it"
    : "Optional for the AAPL demo quote";
  setFormValue(form, "market_symbols", (settings.market.symbols || []).join(", "));

  const display = settings.display;
  state.moduleLayout = normalizeModuleLayout(display.modules);
  renderModuleLayoutEditor();
  setFormValue(form, "theme", display.theme);
  setFormValue(form, "accent", display.accent);
  setFormValue(form, "refresh_seconds", display.refresh_seconds);
  setFormValue(form, "dim_enabled", display.dim_enabled);
  setFormValue(form, "dim_start", display.dim_start);
  setFormValue(form, "dim_end", display.dim_end);
  $("#discovered-calendars").innerHTML = "";
  $("#discovered-notify").innerHTML = "";
  $("#ha-test-result").textContent = "";
}

async function openSettings(tab = "general") {
  const dialog = $("#settings-dialog");
  try {
    const settings = await api("/api/settings");
    populateSettings(settings);
    selectSettingsTab(tab);
    if (!dialog.open) dialog.showModal();
    const health = await api("/api/health");
    $("#settings-version").textContent = health.version;
    $("#about-health").textContent = `Service online · database ready · ${formatDate(health.time, { hour: "numeric", minute: "2-digit" })}`;
    $("#about-health-dot").classList.add("online");
    loadSoftwareStatus(true);
  } catch (error) {
    showToast("Could not open settings", error.message, "error");
  }
}

const settingsTitles = {
  general: "General",
  "home-assistant": "Home Assistant",
  news: "News feeds",
  sports: "Sports",
  market: "Stocks",
  layout: "Layout",
  display: "Display",
  software: "Software",
  about: "About",
};

function selectSettingsTab(tab) {
  $$('[data-settings-tab]').forEach((button) => button.classList.toggle("active", button.dataset.settingsTab === tab));
  $$('[data-settings-panel]').forEach((panel) => panel.classList.toggle("active", panel.dataset.settingsPanel === tab));
  $("#settings-section-title").textContent = settingsTitles[tab] || "Settings";
  if (tab === "software") loadSoftwareStatus(true);
}

const SOFTWARE_STATUS_LABELS = {
  disabled: "Managed updates unavailable",
  idle: "Updater ready",
  queued: "Update check queued",
  checking: "Checking GitHub",
  current: "Software is current",
  installing: "Installing update",
  updated: "Update installed",
  rolled_back: "Previous release restored",
  failed: "Update needs attention",
};

function renderSoftwareStatus(status) {
  state.softwareStatus = status;
  const stateName = status.state || "idle";
  const busy = ["queued", "checking", "installing"].includes(stateName);
  const failed = ["failed", "rolled_back"].includes(stateName);
  const dot = $("#software-status-dot");
  dot.classList.toggle("active", status.enabled && !failed);
  dot.classList.toggle("busy", busy);
  dot.classList.toggle("error", failed || !status.enabled);
  $("#software-status-title").textContent = SOFTWARE_STATUS_LABELS[stateName] || "Software updater";
  $("#software-status-message").textContent = status.message || "Ready to check for updates";
  $("#software-current-commit").textContent = status.current_commit
    ? status.current_commit.slice(0, 12)
    : $("#settings-version").textContent || "—";
  $("#software-last-checked").textContent = status.checked_at
    ? formatDate(status.checked_at, {
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit",
      })
    : "Never";
  const button = $("#software-update-button");
  button.disabled = !status.enabled || busy;
  button.textContent = busy ? "Update in progress…" : "Check for updates now";
  $("#software-update-result").textContent = status.enabled
    ? "Automatic checks are enabled"
    : "Run install.sh on the Raspberry Pi to enable updates";
  $("#software-update-result").className = `inline-result ${failed ? "error" : ""}`;
  return busy;
}

async function loadSoftwareStatus(silent = false) {
  try {
    const status = await api("/api/system/update");
    return renderSoftwareStatus(status);
  } catch (error) {
    if (!silent) showToast("Could not read updater status", error.message, "error");
    return ["queued", "checking", "installing"].includes(state.softwareStatus?.state);
  }
}

function pollSoftwareStatus() {
  window.clearTimeout(state.softwarePollTimer);
  state.softwarePollTimer = window.setTimeout(async () => {
    const busy = await loadSoftwareStatus(true);
    if (busy) pollSoftwareStatus();
  }, 2000);
}

async function requestSoftwareUpdate() {
  const button = $("#software-update-button");
  button.disabled = true;
  button.textContent = "Queuing update…";
  try {
    const status = await api("/api/system/update", { method: "POST" });
    renderSoftwareStatus(status);
    showToast("Update check queued", "The hub will restart automatically only if an update is installed.");
    pollSoftwareStatus();
  } catch (error) {
    showToast("Could not start update", error.message, "error");
    await loadSoftwareStatus(true);
  }
}

function splitList(value) {
  return [...new Set(String(value || "").split(/[\n,]/).map((item) => item.trim()).filter(Boolean))];
}

function collectFeeds() {
  return $$(".editor-row", $("#feed-editor")).map((row) => ({
    name: $(".feed-name", row).value.trim(),
    url: $(".feed-url", row).value.trim(),
    enabled: $(".feed-enabled", row).checked,
  })).filter((feed) => feed.name && feed.url);
}

function collectSettingsPayload() {
  const form = $("#settings-form");
  return {
    general: {
      hub_name: formElement(form, "hub_name").value.trim(),
      timezone: formElement(form, "timezone").value.trim(),
      clock_format: formElement(form, "clock_format").value,
      location_name: formElement(form, "location_name").value.trim(),
      latitude: Number(formElement(form, "latitude").value),
      longitude: Number(formElement(form, "longitude").value),
      unit_system: formElement(form, "unit_system").value,
    },
    home_assistant: {
      url: formElement(form, "ha_url").value.trim(),
      token: formElement(form, "ha_token").value.trim(),
      calendar_entities: splitList(formElement(form, "calendar_entities").value),
      notify_services: splitList(formElement(form, "notify_services").value),
      sync_dashboard_sensors: formElement(form, "sync_dashboard_sensors").checked,
    },
    news: {
      headline_limit: Number(formElement(form, "headline_limit").value),
      feeds: collectFeeds(),
    },
    sports: {
      provider: "thesportsdb",
      api_key: formElement(form, "sports_api_key").value.trim(),
      teams: state.selectedTeams,
      college_basketball: {
        mens_division_i: formElement(form, "ncaa_mens_d1").checked,
        womens_division_i: formElement(form, "ncaa_womens_d1").checked,
      },
    },
    market: {
      provider: "twelvedata",
      api_key: formElement(form, "market_api_key").value.trim(),
      symbols: splitList(formElement(form, "market_symbols").value).map((symbol) => symbol.toUpperCase()),
    },
    display: {
      theme: formElement(form, "theme").value,
      accent: formElement(form, "accent").value,
      refresh_seconds: Number(formElement(form, "refresh_seconds").value),
      dim_enabled: formElement(form, "dim_enabled").checked,
      dim_start: formElement(form, "dim_start").value,
      dim_end: formElement(form, "dim_end").value,
      modules: state.moduleLayout.map(({ id, enabled, columns }) => ({
        id,
        enabled,
        columns,
      })),
    },
  };
}

async function saveSettings(close = true) {
  const form = $("#settings-form");
  const error = $("#settings-error");
  if (!form.reportValidity()) return false;
  error.textContent = "";
  const button = $("#save-settings-button");
  const buttonLabel = button.textContent;
  button.disabled = true;
  button.textContent = "Saving…";
  try {
    const settings = await api("/api/settings", { method: "PATCH", body: collectSettingsPayload() });
    populateSettings(settings);
    applyDisplay(settings.display);
    if (close && $("#settings-dialog").open) $("#settings-dialog").close();
    showToast("Settings saved", "Dashboard sources are refreshing.");
    await loadDashboard(true);
    return true;
  } catch (exception) {
    error.textContent = exception.message;
    return false;
  } finally {
    button.disabled = false;
    button.textContent = buttonLabel;
  }
}

async function testHomeAssistant() {
  const result = $("#ha-test-result");
  result.className = "inline-result";
  result.textContent = "Saving and connecting…";
  if (!(await saveSettings(false))) {
    result.textContent = "Save failed";
    result.classList.add("error");
    return;
  }
  try {
    const response = await api("/api/integrations/home-assistant/test");
    result.textContent = response.message || "Connected";
    result.classList.add("success");
  } catch (error) {
    result.textContent = error.message;
    result.classList.add("error");
  }
}

function addListValue(fieldName, value) {
  const field = formElement($("#settings-form"), fieldName);
  const items = splitList(field.value);
  if (items.includes(value)) items.splice(items.indexOf(value), 1);
  else items.push(value);
  field.value = items.join(", ");
}

async function discoverHomeAssistant() {
  const button = $("#ha-discover-button");
  const result = $("#ha-test-result");
  button.disabled = true;
  result.textContent = "Discovering…";
  try {
    if (!(await saveSettings(false))) return;
    const discovery = await api("/api/integrations/home-assistant/discover");
    const selectedCalendars = splitList(formElement($("#settings-form"), "calendar_entities").value);
    const selectedNotify = splitList(formElement($("#settings-form"), "notify_services").value);
    $("#discovered-calendars").innerHTML = discovery.calendars.map((item) => `
      <button class="discovery-chip ${selectedCalendars.includes(item.entity_id) ? "selected" : ""}" data-discovery-field="calendar_entities" data-discovery-value="${escapeHtml(item.entity_id)}" type="button">${escapeHtml(item.name)}</button>`).join("");
    $("#discovered-notify").innerHTML = discovery.notify_services.map((service) => `
      <button class="discovery-chip ${selectedNotify.includes(service) ? "selected" : ""}" data-discovery-field="notify_services" data-discovery-value="${escapeHtml(service)}" type="button">${escapeHtml(service)}</button>`).join("");
    result.textContent = `Found ${discovery.calendars.length} calendars and ${discovery.notify_services.length} notification actions`;
    result.className = "inline-result success";
  } catch (error) {
    result.textContent = error.message;
    result.className = "inline-result error";
  } finally {
    button.disabled = false;
  }
}

async function testPhoneNotification() {
  const button = $("#ha-notification-button");
  const result = $("#ha-test-result");
  button.disabled = true;
  result.className = "inline-result";
  result.textContent = "Sending…";
  try {
    if (!(await saveSettings(false))) return;
    const response = await api("/api/integrations/home-assistant/test-notification", {
      method: "POST",
    });
    if (!response.ok) throw new Error(response.errors?.join("; ") || "No phone action selected");
    result.textContent = `Sent to ${response.sent} phone action${response.sent === 1 ? "" : "s"}`;
    result.className = "inline-result success";
  } catch (error) {
    result.textContent = error.message;
    result.className = "inline-result error";
  } finally {
    button.disabled = false;
  }
}

async function syncHomeAssistantModules() {
  const button = $("#ha-sync-button");
  const result = $("#ha-test-result");
  button.disabled = true;
  result.className = "inline-result";
  result.textContent = "Saving and syncing…";
  try {
    if (!(await saveSettings(false))) return;
    await api("/api/dashboard/sync-home-assistant", { method: "POST" });
    result.textContent = "All Smart Hub module entities are synced";
    result.className = "inline-result success";
  } catch (error) {
    result.textContent = error.message;
    result.className = "inline-result error";
  } finally {
    button.disabled = false;
  }
}

async function searchTeams() {
  const query = $("#team-search-input").value.trim();
  const results = $("#team-search-results");
  if (query.length < 2) return;
  results.innerHTML = `<div class="error-state">Searching…</div>`;
  try {
    const teams = await api(`/api/integrations/sports/search?q=${encodeURIComponent(query)}`);
    if (!teams.length) {
      results.innerHTML = `<div class="error-state">No teams found</div>`;
      return;
    }
    results.innerHTML = teams.map((team) => `
      <article class="team-result" data-team='${escapeHtml(JSON.stringify(team))}'>
        ${teamVisual(team)}
        <div><strong>${escapeHtml(team.name)}</strong><span>${escapeHtml(teamDetail(team))}</span></div>
        <button data-add-team="${escapeHtml(team.id)}" type="button">${state.selectedTeams.some((item) => item.id === team.id) ? "Added" : "Add"}</button>
      </article>`).join("");
  } catch (error) {
    results.innerHTML = `<div class="error-state">${escapeHtml(error.message)}</div>`;
  }
}

async function searchLocations() {
  const query = $("#location-search-input").value.trim();
  const results = $("#location-search-results");
  const button = $("#location-search-button");
  if (query.length < 2) {
    results.innerHTML = `<div class="error-state">Enter a city or ZIP code</div>`;
    return;
  }
  button.disabled = true;
  results.innerHTML = `<div class="error-state">Searching…</div>`;
  try {
    const locations = await api(`/api/integrations/location/search?q=${encodeURIComponent(query)}`);
    if (!locations.length) {
      results.innerHTML = `<div class="error-state">No matching locations found</div>`;
      return;
    }
    results.innerHTML = locations.map((location) => {
      const latitude = Number(location.latitude);
      const longitude = Number(location.longitude);
      const detail = [
        location.timezone,
        Number.isFinite(latitude) && Number.isFinite(longitude)
          ? `${latitude.toFixed(3)}, ${longitude.toFixed(3)}`
          : "",
      ].filter(Boolean).join(" · ");
      return `<button class="location-result" data-location='${escapeHtml(JSON.stringify(location))}' type="button">
        <span aria-hidden="true">⌖</span>
        <div><strong>${escapeHtml(location.label || location.name)}</strong><small>${escapeHtml(detail)}</small></div>
      </button>`;
    }).join("");
  } catch (error) {
    results.innerHTML = `<div class="error-state">${escapeHtml(error.message)}</div>`;
  } finally {
    button.disabled = false;
  }
}

function selectLocation(location) {
  const latitude = Number(location.latitude);
  const longitude = Number(location.longitude);
  if (!Number.isFinite(latitude) || !Number.isFinite(longitude)) return;
  const form = $("#settings-form");
  setFormValue(form, "location_name", location.label || location.name);
  setFormValue(form, "latitude", latitude.toFixed(4));
  setFormValue(form, "longitude", longitude.toFixed(4));
  if (location.timezone) setFormValue(form, "timezone", location.timezone);
  $("#location-search-results").innerHTML = "";
  showToast("Location selected", "Save changes to refresh the weather.");
}

function toDatetimeLocal(date) {
  const offset = date.getTimezoneOffset() * 60000;
  return new Date(date.valueOf() - offset).toISOString().slice(0, 16);
}

function updateTaskForm() {
  const form = $("#task-form");
  const kind = formElement(form, "kind").value;
  const timer = kind === "timer";
  $("#timer-fields").classList.toggle("hidden", !timer);
  $("#due-field").classList.toggle("hidden", timer);
  formElement(form, "due_at").required = !timer;
  $("#task-dialog-title").textContent = `Add ${kind === "automation" ? "schedule" : kind}`;
  $("#task-title").placeholder = {
    timer: "Tea is ready",
    alarm: "Morning alarm",
    reminder: "Take out the trash",
    automation: "Turn on porch lights",
  }[kind];
  const frequency = formElement(form, "frequency").value;
  $("#weekday-picker").classList.toggle("hidden", frequency !== "weekdays");
  const action = formElement(form, "action_type").value;
  $("#ha-action-fields").classList.toggle("hidden", action !== "home_assistant_service");
  $("#message-field").classList.toggle("hidden", action === "home_assistant_service");
  formElement(form, "service").required = action === "home_assistant_service";
}

function openTaskDialog(kind = "timer") {
  const dialog = $("#task-dialog");
  const form = $("#task-form");
  form.reset();
  const kindControl = form.querySelector(`input[name="kind"][value="${kind}"]`);
  if (kindControl) kindControl.checked = true;
  formElement(form, "minutes").value = kind === "timer" ? 10 : 0;
  formElement(form, "due_at").value = toDatetimeLocal(new Date(Date.now() + 3600000));
  $("#task-form-error").textContent = "";
  updateTaskForm();
  dialog.showModal();
  window.setTimeout(() => $("#task-title").focus(), 80);
}

async function createTask() {
  const form = $("#task-form");
  const error = $("#task-form-error");
  if (!form.reportValidity()) return;
  error.textContent = "";
  const data = new FormData(form);
  const kind = data.get("kind");
  const title = String(data.get("title") || "").trim();
  if (!title) {
    error.textContent = "Enter a name for this item.";
    formElement(form, "title").focus();
    return;
  }
  const payload = {
    kind,
    title,
    recurrence: {
      frequency: data.get("frequency"),
      weekdays: data.getAll("weekday").map(Number),
      timezone: hubTimezone(),
    },
    action: {
      type: data.get("action_type"),
      message: String(data.get("message") || "").trim(),
      notify_services: [],
      service: String(data.get("service") || "").trim(),
      target: data.get("entity_id") ? { entity_id: String(data.get("entity_id")).trim() } : {},
      data: {},
    },
  };
  if (kind === "timer") {
    payload.duration_seconds = Number(data.get("hours")) * 3600 + Number(data.get("minutes")) * 60 + Number(data.get("seconds"));
    payload.recurrence.frequency = "none";
    if (payload.duration_seconds < 1) {
      error.textContent = "Choose a timer duration greater than zero.";
      return;
    }
  } else {
    const dueAt = new Date(String(data.get("due_at") || ""));
    if (Number.isNaN(dueAt.valueOf())) {
      error.textContent = "Choose a valid date and time.";
      return;
    }
    payload.due_at = dueAt.toISOString();
  }
  if (payload.recurrence.frequency === "weekdays" && !payload.recurrence.weekdays.length) {
    error.textContent = "Choose at least one repeat day.";
    return;
  }
  if (payload.action.type === "home_assistant_service") {
    if (!/^[a-z0-9_]+\.[a-z0-9_]+$/i.test(payload.action.service)) {
      error.textContent = "Enter a Home Assistant action such as light.turn_on.";
      return;
    }
    try {
      payload.action.data = data.get("action_data") ? JSON.parse(String(data.get("action_data"))) : {};
    } catch {
      error.textContent = "Additional action data must be valid JSON.";
      return;
    }
  }
  const button = $("#save-task-button");
  const buttonLabel = button.textContent;
  button.disabled = true;
  button.textContent = "Creating…";
  try {
    await api("/api/tasks", { method: "POST", body: payload });
    if ($("#task-dialog").open) $("#task-dialog").close();
    showToast(`${kind === "automation" ? "Schedule" : kind[0].toUpperCase() + kind.slice(1)} created`, payload.title);
    await loadDashboard(false);
  } catch (exception) {
    error.textContent = exception.message;
  } finally {
    button.disabled = false;
    button.textContent = buttonLabel;
  }
}

async function deleteTask(taskId) {
  try {
    await api(`/api/tasks/${encodeURIComponent(taskId)}`, { method: "DELETE" });
    showToast("Item removed");
    await loadDashboard(false);
  } catch (error) {
    showToast("Could not remove item", error.message, "error");
  }
}

function updateTodoProgressOutput() {
  $("#todo-progress-output").textContent = `${$("#todo-progress").value}%`;
}

function openTodoDialog(todo = null) {
  const dialog = $("#todo-dialog");
  const form = $("#todo-form");
  form.reset();
  setFormValue(form, "id", todo?.id || "");
  setFormValue(form, "title", todo?.title || "");
  setFormValue(form, "assignee", todo?.assignee || "");
  setFormValue(form, "due_on", todo?.due_on || "");
  setFormValue(form, "progress", todo?.progress ?? 0);
  setFormValue(form, "notes", todo?.notes || "");
  $("#todo-assignee-options").innerHTML = (
    state.dashboard?.productivity?.assignees || []
  ).map((assignee) => `<option value="${escapeHtml(assignee)}"></option>`).join("");
  $("#todo-dialog-title").textContent = todo ? "Edit to-do" : "Add to-do";
  $("#save-todo-button").textContent = todo ? "Save changes" : "Add to-do";
  $("#delete-todo-button").classList.toggle("hidden", !todo);
  $("#todo-form-error").textContent = "";
  updateTodoProgressOutput();
  if (!dialog.open) dialog.showModal();
  window.setTimeout(() => formElement(form, "title").focus(), 80);
}

async function saveTodo() {
  const form = $("#todo-form");
  const error = $("#todo-form-error");
  if (!form.reportValidity()) return;
  const todoId = formElement(form, "id").value;
  const payload = {
    title: formElement(form, "title").value.trim(),
    assignee: formElement(form, "assignee").value.trim(),
    due_on: formElement(form, "due_on").value || null,
    progress: Number(formElement(form, "progress").value),
    notes: formElement(form, "notes").value.trim(),
  };
  const button = $("#save-todo-button");
  const buttonLabel = button.textContent;
  button.disabled = true;
  button.textContent = "Saving…";
  error.textContent = "";
  try {
    await api(todoId ? `/api/todos/${encodeURIComponent(todoId)}` : "/api/todos", {
      method: todoId ? "PATCH" : "POST",
      body: payload,
    });
    if ($("#todo-dialog").open) $("#todo-dialog").close();
    showToast(todoId ? "To-do updated" : "To-do added", payload.title);
    await loadDashboard(false);
  } catch (exception) {
    error.textContent = exception.message;
  } finally {
    button.disabled = false;
    button.textContent = buttonLabel;
  }
}

async function deleteTodo() {
  const form = $("#todo-form");
  const todoId = formElement(form, "id").value;
  const title = formElement(form, "title").value.trim();
  if (!todoId || !window.confirm(`Delete “${title}”?`)) return;
  const button = $("#delete-todo-button");
  button.disabled = true;
  try {
    await api(`/api/todos/${encodeURIComponent(todoId)}`, { method: "DELETE" });
    if ($("#todo-dialog").open) $("#todo-dialog").close();
    showToast("To-do removed", title);
    await loadDashboard(false);
  } catch (error) {
    $("#todo-form-error").textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

function eventsForDay(key) {
  return calendarEvents().filter((event) => eventDateKey(event) === key);
}

function localCalendarKey(date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

function renderSelectedDay(key) {
  state.selectedDayKey = key;
  const date = dateFromKey(key);
  $("#selected-day-title").textContent = new Intl.DateTimeFormat("en-US", {
    weekday: "long", month: "long", day: "numeric",
  }).format(date);
  const events = eventsForDay(key);
  $("#selected-day-events").innerHTML = events.length
    ? events.map((event) => `<article class="day-event"><strong>${escapeHtml(event.title)}</strong><span>${event.all_day ? "All day" : escapeHtml(formatTime(event.start))}${event.location ? ` · ${escapeHtml(event.location)}` : ""}</span></article>`).join("")
    : `<div class="empty-state compact"><span class="empty-icon">✓</span><p>No events on this day</p></div>`;
  $$(".month-day", $("#month-grid")).forEach((button) => button.classList.toggle("selected", button.dataset.dayKey === key));
}

function renderMonth() {
  const month = state.viewMonth;
  $("#month-title").textContent = new Intl.DateTimeFormat("en-US", { month: "long", year: "numeric" }).format(month);
  const first = new Date(month.getFullYear(), month.getMonth(), 1);
  const gridStart = new Date(first);
  gridStart.setDate(1 - first.getDay());
  const weekdays = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
    .map((day) => `<div class="month-weekday">${day}</div>`).join("");
  const todayKey = dateKey(new Date());
  const days = Array.from({ length: 42 }, (_, index) => {
    const date = new Date(gridStart);
    date.setDate(gridStart.getDate() + index);
    const key = localCalendarKey(date);
    const events = eventsForDay(key);
    const outside = date.getMonth() !== month.getMonth();
    return `<button class="month-day ${outside ? "outside" : ""} ${key === todayKey ? "today" : ""} ${key === state.selectedDayKey ? "selected" : ""}" data-day-key="${key}" type="button">
      <span class="day-number">${date.getDate()}</span>
      ${events.length ? `<span class="month-event-dots">${events.slice(0, 3).map(() => "<i></i>").join("")}</span><span class="month-event-title">${escapeHtml(events[0].title)}</span>` : ""}
    </button>`;
  }).join("");
  $("#month-grid").innerHTML = weekdays + days;
  renderSelectedDay(state.selectedDayKey || todayKey);
}

function openCalendar(dayKey = dateKey(new Date())) {
  const selected = dateFromKey(dayKey);
  state.selectedDayKey = dayKey;
  state.viewMonth = new Date(selected.getFullYear(), selected.getMonth(), 1);
  renderMonth();
  const dialog = $("#calendar-dialog");
  if (!dialog.open) dialog.showModal();
}

function extractConversationSpeech(response) {
  return response?.response?.speech?.plain?.speech
    || response?.response?.speech?.ssml?.speech
    || response?.speech
    || "Home Assistant completed the request.";
}

function speak(text) {
  if (!("speechSynthesis" in window) || !text) return;
  window.speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(text);
  utterance.rate = 1;
  window.speechSynthesis.speak(utterance);
}

async function askHomeAssistant(query) {
  const responseBox = $("#assist-response");
  responseBox.classList.add("loading");
  responseBox.textContent = "Asking Home Assistant…";
  try {
    const response = await api("/api/integrations/home-assistant/conversation", {
      method: "POST", body: { query },
    });
    const speech = extractConversationSpeech(response);
    responseBox.classList.remove("loading");
    responseBox.textContent = speech;
    speak(speech);
  } catch (error) {
    responseBox.classList.remove("loading");
    responseBox.textContent = `Home Assistant is not ready: ${error.message}`;
  }
}

async function askHub(query) {
  const dialog = $("#assist-dialog");
  if (!dialog.open) dialog.showModal();
  const responseBox = $("#assist-response");
  responseBox.classList.add("loading");
  responseBox.textContent = "Building a briefing…";
  try {
    const response = await api("/api/voice/query", { method: "POST", body: { query } });
    responseBox.classList.remove("loading");
    responseBox.textContent = response.speech;
    speak(response.speech);
  } catch (error) {
    responseBox.classList.remove("loading");
    responseBox.textContent = error.message;
  }
}

function openAssist() {
  const dialog = $("#assist-dialog");
  $("#assist-response").textContent = "";
  $("#assist-query").value = "";
  if (!dialog.open) dialog.showModal();
  window.setTimeout(() => $("#assist-query").focus(), 100);
}

function ensureAudio() {
  if (!state.audioContext && (window.AudioContext || window.webkitAudioContext)) {
    const Context = window.AudioContext || window.webkitAudioContext;
    state.audioContext = new Context();
  }
  state.audioContext?.resume();
}

function beep() {
  if (!state.audioContext) return;
  const context = state.audioContext;
  const oscillator = context.createOscillator();
  const gain = context.createGain();
  oscillator.type = "sine";
  oscillator.frequency.setValueAtTime(660, context.currentTime);
  oscillator.frequency.exponentialRampToValueAtTime(880, context.currentTime + 0.18);
  gain.gain.setValueAtTime(0.0001, context.currentTime);
  gain.gain.exponentialRampToValueAtTime(0.28, context.currentTime + 0.02);
  gain.gain.exponentialRampToValueAtTime(0.0001, context.currentTime + 0.38);
  oscillator.connect(gain).connect(context.destination);
  oscillator.start();
  oscillator.stop(context.currentTime + 0.4);
}

function startAlarmSound() {
  ensureAudio();
  beep();
  window.clearInterval(state.alarmInterval);
  state.alarmInterval = window.setInterval(beep, 1600);
}

function stopAlarmSound() {
  window.clearInterval(state.alarmInterval);
  state.alarmInterval = null;
}

function showNextAlert() {
  if (state.activeAlert || !state.alertQueue.length) return;
  const alert = state.alertQueue.shift();
  state.activeAlert = alert;
  $("#alarm-kind").textContent = "HUB ALERT";
  $("#alarm-title").textContent = alert.title;
  $("#alarm-message").textContent = alert.message;
  $("#alarm-time").textContent = formatTime(alert.created_at);
  $("#alarm-overlay").classList.remove("hidden");
  startAlarmSound();
}

async function dismissAlert() {
  const alert = state.activeAlert;
  $("#alarm-overlay").classList.add("hidden");
  stopAlarmSound();
  state.activeAlert = null;
  if (alert) {
    try {
      await api(`/api/alerts/${encodeURIComponent(alert.id)}/acknowledge`, { method: "POST" });
    } catch (error) {
      showToast("Could not dismiss alert", error.message, "error");
    }
  }
  window.setTimeout(showNextAlert, 250);
  loadDashboard(false);
}

async function pollAlerts() {
  try {
    const alerts = await api("/api/alerts?unacknowledged=true&limit=20");
    alerts.slice().reverse().forEach((alert) => {
      if (state.seenAlerts.has(alert.id)) return;
      state.seenAlerts.add(alert.id);
      state.alertQueue.push(alert);
    });
    showNextAlert();
  } catch {
    // The main connection indicator handles service outages.
  } finally {
    window.setTimeout(pollAlerts, 2000);
  }
}

function wireEvents() {
  $("#settings-button").addEventListener("click", () => openSettings());
  $("#refresh-button").addEventListener("click", () => loadDashboard(true));
  $("#clock-button").addEventListener("click", () => openCalendar());
  $("#date-button").addEventListener("click", () => openCalendar());
  $("#open-calendar").addEventListener("click", () => openCalendar());
  $("#assist-button").addEventListener("click", openAssist);
  $("#dismiss-alarm").addEventListener("click", dismissAlert);

  $$('[data-open-task]').forEach((button) => button.addEventListener("click", () => openTaskDialog(button.dataset.openTask)));
  $$('[data-close-dialog]').forEach((button) => button.addEventListener("click", () => $("#" + button.dataset.closeDialog).close()));
  $$('[data-settings-tab]').forEach((button) => button.addEventListener("click", () => selectSettingsTab(button.dataset.settingsTab)));

  $("#task-form").addEventListener("submit", (event) => {
    event.preventDefault();
    createTask();
  });
  $("#settings-form").addEventListener("submit", (event) => {
    event.preventDefault();
  });
  $("#save-task-button").addEventListener("click", createTask);
  $("#save-settings-button").addEventListener("click", () => saveSettings(true));
  $("#add-todo-button").addEventListener("click", () => openTodoDialog());
  $("#save-todo-button").addEventListener("click", saveTodo);
  $("#delete-todo-button").addEventListener("click", deleteTodo);
  $("#todo-progress").addEventListener("input", updateTodoProgressOutput);
  $("#todo-form").addEventListener("submit", (event) => {
    event.preventDefault();
    saveTodo();
  });

  $("#task-form").addEventListener("change", (event) => {
    if (["kind", "frequency", "action_type"].includes(event.target.name)) updateTaskForm();
  });

  $("#task-list").addEventListener("click", (event) => {
    const button = event.target.closest("[data-delete-task]");
    if (button) deleteTask(button.dataset.deleteTask);
  });

  $("#todo-list").addEventListener("click", (event) => {
    const button = event.target.closest("[data-edit-todo]");
    if (!button) return;
    const todo = (state.dashboard?.productivity?.items || []).find(
      (item) => item.id === button.dataset.editTodo,
    );
    if (todo) openTodoDialog(todo);
  });

  $("#week-strip").addEventListener("click", (event) => {
    const button = event.target.closest("[data-calendar-day]");
    if (button) openCalendar(button.dataset.calendarDay);
  });

  $("#month-grid").addEventListener("click", (event) => {
    const button = event.target.closest("[data-day-key]");
    if (button) renderSelectedDay(button.dataset.dayKey);
  });
  $("#previous-month").addEventListener("click", () => {
    state.viewMonth = new Date(state.viewMonth.getFullYear(), state.viewMonth.getMonth() - 1, 1);
    renderMonth();
  });
  $("#next-month").addEventListener("click", () => {
    state.viewMonth = new Date(state.viewMonth.getFullYear(), state.viewMonth.getMonth() + 1, 1);
    renderMonth();
  });
  $("#today-month").addEventListener("click", () => {
    const today = getHubDate();
    state.viewMonth = new Date(today.getFullYear(), today.getMonth(), 1);
    state.selectedDayKey = dateKey(new Date());
    renderMonth();
  });

  $("#assist-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const query = $("#assist-query").value.trim();
    if (query) askHomeAssistant(query);
  });
  $$('[data-hub-query]').forEach((button) => button.addEventListener("click", () => askHub(button.dataset.hubQuery)));

  $("#add-feed-button").addEventListener("click", () => {
    const feeds = collectFeeds();
    feeds.push({ name: "", url: "", enabled: true });
    renderFeedEditor(feeds);
    $$(".feed-name", $("#feed-editor")).at(-1)?.focus();
  });
  $("#feed-editor").addEventListener("click", (event) => {
    const button = event.target.closest("[data-remove-feed]");
    if (!button) return;
    const feeds = collectFeeds();
    feeds.splice(Number(button.dataset.removeFeed), 1);
    renderFeedEditor(feeds);
  });

  $("#module-layout-editor").addEventListener("change", (event) => {
    const row = event.target.closest("[data-layout-module]");
    const item = state.moduleLayout.find((module) => module.id === row?.dataset.layoutModule);
    if (!item) return;
    if (event.target.matches("[data-module-enabled]")) {
      if (!event.target.checked && state.moduleLayout.filter((module) => module.enabled).length === 1) {
        showToast("Keep one module visible", "Hidden modules stay available in Home Assistant.", "error");
        renderModuleLayoutEditor();
        return;
      }
      item.enabled = event.target.checked;
    }
    if (event.target.matches("[data-module-columns]")) {
      item.columns = Number(event.target.value);
    }
    renderModuleLayoutEditor();
  });
  $("#module-layout-editor").addEventListener("click", (event) => {
    const button = event.target.closest("[data-move-module]");
    const row = button?.closest("[data-layout-module]");
    if (!button || !row) return;
    const index = state.moduleLayout.findIndex((module) => module.id === row.dataset.layoutModule);
    const target = index + (button.dataset.moveModule === "up" ? -1 : 1);
    if (index < 0 || target < 0 || target >= state.moduleLayout.length) return;
    [state.moduleLayout[index], state.moduleLayout[target]] = [
      state.moduleLayout[target],
      state.moduleLayout[index],
    ];
    renderModuleLayoutEditor();
  });
  $("#reset-layout-button").addEventListener("click", () => {
    state.moduleLayout = normalizeModuleLayout(DEFAULT_MODULE_LAYOUT);
    renderModuleLayoutEditor();
  });

  $("#ha-test-button").addEventListener("click", testHomeAssistant);
  $("#ha-discover-button").addEventListener("click", discoverHomeAssistant);
  $("#ha-notification-button").addEventListener("click", testPhoneNotification);
  $("#ha-sync-button").addEventListener("click", syncHomeAssistantModules);
  $("#software-update-button").addEventListener("click", requestSoftwareUpdate);
  $("#settings-form").addEventListener("click", (event) => {
    const chip = event.target.closest("[data-discovery-field]");
    if (!chip) return;
    addListValue(chip.dataset.discoveryField, chip.dataset.discoveryValue);
    chip.classList.toggle("selected");
  });

  $("#location-search-button").addEventListener("click", searchLocations);
  $("#location-search-input").addEventListener("keydown", (event) => {
    if (event.key === "Enter") { event.preventDefault(); searchLocations(); }
  });
  $("#location-search-results").addEventListener("click", (event) => {
    const button = event.target.closest("[data-location]");
    if (button) selectLocation(JSON.parse(button.dataset.location));
  });

  $("#use-location-button").addEventListener("click", () => {
    if (!window.isSecureContext) {
      showToast(
        "Device GPS needs HTTPS",
        "Use the city or ZIP search above when opening the hub over local HTTP.",
        "error",
      );
      $("#location-search-input").focus();
      return;
    }
    if (!navigator.geolocation) {
      showToast("Location unavailable", "This browser does not provide geolocation.", "error");
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (position) => {
        setFormValue($("#settings-form"), "latitude", position.coords.latitude.toFixed(4));
        setFormValue($("#settings-form"), "longitude", position.coords.longitude.toFixed(4));
        showToast("Location updated", "Save changes to refresh the weather.");
      },
      (error) => showToast("Location unavailable", error.message, "error"),
      { enableHighAccuracy: false, timeout: 10000 },
    );
  });

  $("#team-search-button").addEventListener("click", searchTeams);
  $("#team-search-input").addEventListener("keydown", (event) => {
    if (event.key === "Enter") { event.preventDefault(); searchTeams(); }
  });
  $("#team-search-results").addEventListener("click", (event) => {
    const button = event.target.closest("[data-add-team]");
    const row = button?.closest("[data-team]");
    if (!row) return;
    const raw = JSON.parse(row.dataset.team);
    const team = {
      id: raw.id,
      name: raw.name,
      league: raw.league || "",
      badge_url: raw.badge_url || "",
      provider: raw.provider || "thesportsdb",
      sport: raw.sport || "",
    };
    if (!state.selectedTeams.some((item) => item.id === team.id)) state.selectedTeams.push(team);
    renderSelectedTeams();
    button.textContent = "Added";
  });
  $("#selected-teams").addEventListener("click", (event) => {
    const button = event.target.closest("[data-remove-team]");
    if (!button) return;
    state.selectedTeams = state.selectedTeams.filter((team) => team.id !== button.dataset.removeTeam);
    renderSelectedTeams();
  });

  document.addEventListener("pointerdown", ensureAudio, { once: true });
  window.addEventListener("online", () => { setConnection(true, "Reconnecting"); loadDashboard(false); });
  window.addEventListener("offline", () => setConnection(false, "Network offline"));
}

async function init() {
  wireEvents();
  updateClock();
  window.setInterval(updateClock, 1000);
  await loadDashboard(false);
  startContentCycling();
  pollAlerts();
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
}

init();
