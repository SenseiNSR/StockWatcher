const DEFAULT_WATCHLIST = ["RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "INFY.NS", "ITC.NS", "SBIN.NS"];
const INDEX = "^NSEI";
const REFRESH_MS = 60_000;
const UP = "#7cc49d";
const DOWN = "#e0897f";
const SVG_NS = "http://www.w3.org/2000/svg";

const state = {
  watchlist: JSON.parse(localStorage.getItem("watchlist") || "null") || DEFAULT_WATCHLIST,
  quotes: {},
  selected: null,
  range: "1mo",
  chart: null,
};

const $ = (id) => document.getElementById(id);
const fmt = (n) => (n == null ? "—" : n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const sign = (n) => (n > 0 ? "+" : n < 0 ? "−" : "");
const dir = (n) => (n > 0 ? "up" : n < 0 ? "down" : "flat");
const short = (sym) => sym.replace(/\.(NS|BO)$/, "");
const exch = (sym) => (sym.endsWith(".BO") ? "BSE" : sym.startsWith("^") ? "Index" : "NSE");

function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v);
  }
  for (const c of children) e.append(c ?? "");
  return e;
}

function svg(tag, attrs = {}) {
  const e = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  return e;
}

function chip(pct, { arrow = true, cls = "" } = {}) {
  if (pct == null) return el("span");
  const a = arrow ? (pct > 0 ? "▲ " : pct < 0 ? "▼ " : "") : "";
  return el("span", { class: `chip ${dir(pct)} ${cls}` }, `${a}${sign(pct)}${Math.abs(pct).toFixed(2)}%`);
}

async function api(path, opts) {
  const res = await fetch(path, opts);
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  return res.json();
}

const saveWatchlist = () => localStorage.setItem("watchlist", JSON.stringify(state.watchlist));

// ---------- Sparklines ----------
let sparkId = 0;
function sparkline(values, up) {
  const w = 74, h = 28, pad = 2;
  const s = svg("svg", { viewBox: `0 0 ${w} ${h}`, class: "wl-spark", preserveAspectRatio: "none" });
  if (!values || values.length < 2) return s;
  const min = Math.min(...values), max = Math.max(...values), span = max - min || 1;
  const pts = values.map((v, i) => [
    pad + (i / (values.length - 1)) * (w - pad * 2),
    pad + (1 - (v - min) / span) * (h - pad * 2),
  ]);
  const line = pts.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const color = up ? UP : DOWN;
  const id = `sg${++sparkId}`;
  const defs = svg("defs");
  const grad = svg("linearGradient", { id, x1: 0, y1: 0, x2: 0, y2: 1 });
  grad.append(svg("stop", { offset: "0%", "stop-color": color, "stop-opacity": 0.28 }),
              svg("stop", { offset: "100%", "stop-color": color, "stop-opacity": 0 }));
  defs.append(grad);
  s.append(defs,
    svg("polygon", { points: `${pad},${h} ${line} ${w - pad},${h}`, fill: `url(#${id})` }),
    svg("polyline", { points: line, fill: "none", stroke: color, "stroke-width": 1.4, "stroke-linejoin": "round", "stroke-linecap": "round" }));
  return s;
}

// ---------- Market status ----------
function marketStatus() {
  const now = new Date(new Date().toLocaleString("en-US", { timeZone: "Asia/Kolkata" }));
  const day = now.getDay();
  const mins = now.getHours() * 60 + now.getMinutes();
  const open = day >= 1 && day <= 5 && mins >= 555 && mins < 930; // 09:15–15:30 IST
  $("market-pill").classList.toggle("open", open);
  $("market-text").textContent = open ? "Market open" : "Market closed";
}

// ---------- Quotes & watchlist ----------
async function refreshQuotes() {
  const syms = [INDEX, ...state.watchlist];
  try {
    const quotes = await api(`/api/quotes?symbols=${encodeURIComponent(syms.join(","))}`);
    for (const q of quotes) state.quotes[q.symbol] = q;
    $("updated").textContent = `Updated ${new Date().toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" })}`;
  } catch (e) {
    $("updated").textContent = "Prices unavailable";
  }
  renderIndex();
  renderWatchlist();
  if (state.selected) renderHeader();
}

function renderIndex() {
  const q = state.quotes[INDEX];
  if (!q || q.error) return;
  $("nifty-value").textContent = fmt(q.price);
  $("nifty-change").replaceWith(Object.assign(chip(q.changePct), { id: "nifty-change" }));
}

function renderWatchlist() {
  $("wl-count").textContent = state.watchlist.length ? `${state.watchlist.length}` : "";
  const ul = $("watchlist");
  ul.replaceChildren(...state.watchlist.map((sym) => {
    const q = state.quotes[sym] || {};
    const spark = q.spark || [];
    const up = spark.length > 1 ? spark[spark.length - 1] >= spark[0] : (q.changePct ?? 0) >= 0;
    return el("li", { class: sym === state.selected ? "active" : "", onclick: () => select(sym) },
      el("div", { class: "wl-id" },
        el("div", { class: "wl-sym" }, short(sym)),
        el("div", { class: "wl-name" }, q.error ? "No data" : q.name || "Loading…")),
      sparkline(spark, up),
      el("div", { class: "wl-right" },
        el("div", { class: "wl-price" }, q.error ? "—" : fmt(q.price)),
        chip(q.changePct, { arrow: false })),
      el("button", {
        class: "wl-remove", title: "Remove", "aria-label": `Remove ${short(sym)}`,
        onclick: (ev) => { ev.stopPropagation(); removeSymbol(sym); },
      }, "×"));
  }));
}

function normalize(raw) {
  const s = raw.trim().toUpperCase();
  if (!s) return "";
  return s.startsWith("^") || s.includes(".") ? s : `${s}.NS`;
}

async function addSymbol(raw) {
  const sym = normalize(raw);
  $("add-error").textContent = "";
  if (!sym) return;
  if (state.watchlist.includes(sym)) return select(sym);
  try {
    const [q] = await api(`/api/quotes?symbols=${encodeURIComponent(sym)}`);
    if (q.error) throw new Error(`No data for ${sym}. Check the symbol.`);
    state.quotes[sym] = q;
    state.watchlist.push(sym);
    saveWatchlist();
    renderWatchlist();
    select(sym);
    $("add-input").value = "";
  } catch (e) {
    $("add-error").textContent = e.message;
  }
}

function removeSymbol(sym) {
  state.watchlist = state.watchlist.filter((s) => s !== sym);
  saveWatchlist();
  if (state.selected === sym) {
    state.selected = null;
    $("detail-body").hidden = true;
    $("empty").hidden = false;
  }
  renderWatchlist();
}

// ---------- Detail ----------
const BRIEF_PLACEHOLDER = "A plain-language reading of today's move: how it compares with the market, " +
  "what trading volume says, and which news most likely drove it, with sources.";

function select(sym, { scroll = true } = {}) {
  const changed = state.selected !== sym;
  state.selected = sym;
  if (scroll && changed && window.innerWidth < 820) {
    requestAnimationFrame(() => $("detail-body").scrollIntoView({ behavior: "smooth", block: "start" }));
  }
  $("empty").hidden = true;
  $("detail-body").hidden = false;
  $("explain-out").replaceChildren(el("p", { class: "placeholder" }, BRIEF_PLACEHOLDER));
  renderWatchlist();
  renderHeader();
  loadChart();
  loadNews();
}

function renderHeader() {
  const sym = state.selected;
  const q = state.quotes[sym] || {};
  $("d-symbol").textContent = `${exch(sym)} · ${short(sym)}`;
  $("d-name").textContent = q.name || short(sym);
  $("d-price").replaceChildren(el("span", { class: "rupee" }, "₹"), q.price != null ? fmt(q.price) : "—");
  const ch = $("d-change");
  ch.className = `chip large ${dir(q.change)}`;
  ch.textContent = q.change != null
    ? `${q.change > 0 ? "▲" : q.change < 0 ? "▼" : ""} ${sign(q.change)}${fmt(Math.abs(q.change))}  (${sign(q.changePct)}${Math.abs(q.changePct).toFixed(2)}%)`
    : "";
  const asOf = q.asOf ? new Date(q.asOf).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "—";
  $("d-stats").replaceChildren(
    ...[["Previous close", fmt(q.prevClose)], ["Day high", fmt(q.dayHigh)], ["Day low", fmt(q.dayLow)],
        ["Volume", q.volume != null ? q.volume.toLocaleString("en-IN") : "—"], ["As of", asOf]]
      .map(([k, v]) => el("div", {}, el("dt", {}, k), el("dd", {}, v))));
}

async function loadChart() {
  const sym = state.selected;
  try {
    const data = await api(`/api/history/${encodeURIComponent(sym)}?range=${state.range}`);
    if (sym !== state.selected) return;
    const pts = data.points;
    // Green for a gain over the selected period, red for a loss.
    const first = pts[0]?.c, last = pts[pts.length - 1]?.c;
    const periodPct = first ? ((last - first) / first) * 100 : 0;
    const gain = periodPct >= 0;
    const rgb = gain ? "124,196,157" : "224,137,127";
    const label = { "1d": "1D", "5d": "5D", "1mo": "1M", "6mo": "6M", "1y": "1Y", "5y": "5Y" }[state.range];
    const rc = chip(periodPct, { arrow: false });
    rc.id = "range-change";
    rc.append(` · ${label}`);
    $("range-change").replaceWith(rc);
    state.chart?.destroy();
    state.chart = new Chart($("chart"), {
      type: "line",
      data: {
        labels: pts.map((p) => p.t),
        datasets: [{
          data: pts.map((p) => p.c),
          borderColor: gain ? UP : DOWN,
          borderWidth: 1.8,
          pointRadius: 0,
          pointHoverRadius: 5,
          pointHoverBackgroundColor: gain ? UP : DOWN,
          pointHoverBorderColor: "#000000",
          pointHoverBorderWidth: 2,
          tension: 0.25,
          fill: true,
          backgroundColor: (c) => {
            const area = c.chart.chartArea;
            if (!area) return "transparent";
            const g = c.chart.ctx.createLinearGradient(0, area.top, 0, area.bottom);
            g.addColorStop(0, `rgba(${rgb},0.22)`);
            g.addColorStop(0.6, `rgba(${rgb},0.04)`);
            g.addColorStop(1, `rgba(${rgb},0)`);
            return g;
          },
        }],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        animation: { duration: 600, easing: "easeOutQuart" },
        plugins: {
          legend: { display: false },
          tooltip: {
            backgroundColor: "rgba(0,0,0,0.92)",
            borderColor: "rgba(255,255,255,0.16)",
            borderWidth: 1,
            padding: 12,
            titleColor: "#6a6a67",
            titleFont: { family: "Manrope", size: 11, weight: "600" },
            bodyColor: "#f4f4f2",
            bodyFont: { family: "Cormorant Garamond", size: 18, weight: "600" },
            displayColors: false,
            callbacks: { label: (c) => `₹${fmt(c.parsed.y)}` },
          },
        },
        scales: {
          x: {
            ticks: {
              color: "#6a6a67", maxRotation: 0, autoSkipPadding: 16,
              maxTicksLimit: window.innerWidth < 820 ? 4 : 6, font: { family: "Manrope", size: 11 },
            },
            grid: { display: false },
            border: { color: "rgba(255,255,255,0.07)" },
          },
          y: {
            position: "right",
            ticks: { color: "#6a6a67", font: { family: "Manrope", size: 11 }, callback: (v) => fmt(v) },
            grid: { color: "rgba(255,255,255,0.05)" },
            border: { display: false },
          },
        },
      },
    });
  } catch {
    state.chart?.destroy();
    state.chart = null;
  }
}

function timeAgo(iso) {
  if (!iso) return "";
  const mins = Math.round((Date.now() - new Date(iso)) / 60000);
  if (mins < 60) return `${Math.max(mins, 1)}m ago`;
  if (mins < 1440) return `${Math.round(mins / 60)}h ago`;
  const d = Math.round(mins / 1440);
  return d === 1 ? "1 day ago" : `${d} days ago`;
}

const skeleton = (n) => Array.from({ length: n }, (_, i) =>
  el("span", { class: `skeleton ${["w80", "w60", "w40"][i % 3]}` }));

async function loadNews() {
  const sym = state.selected;
  const ul = $("news");
  ul.replaceChildren(el("li", {}, ...skeleton(3)), el("li", {}, ...skeleton(3)));
  try {
    const items = await api(`/api/news/${encodeURIComponent(sym)}`);
    if (sym !== state.selected) return;
    ul.replaceChildren(...(items.length
      ? items.map((n) => el("li", {},
          el("a", { href: n.url, target: "_blank", rel: "noopener noreferrer" }, n.title),
          el("div", { class: "meta" }, el("span", { class: "src" }, n.source || ""), el("span", {}, timeAgo(n.published)))))
      : [el("li", { class: "muted" }, "No recent news found.")]));
  } catch (e) {
    ul.replaceChildren(el("li", { class: "muted" }, e.message));
  }
}

// ---------- The Brief ----------
// Renders the explainer's small markdown subset (bold, bullets, [n] citations) without using innerHTML.
function renderBrief(text, sources) {
  const frag = document.createDocumentFragment();
  let list = null;
  const inline = (line) => {
    const span = el("span");
    for (const part of line.split(/(\*\*[^*]+\*\*|\[\d+\])/g)) {
      if (!part) continue;
      const bold = part.match(/^\*\*(.+)\*\*$/);
      const cite = part.match(/^\[(\d+)\]$/);
      if (bold) span.append(el("strong", {}, bold[1]));
      else if (cite && sources[cite[1] - 1]) {
        const s = sources[cite[1] - 1];
        span.append(el("a", { class: "cite", href: s.url, target: "_blank", rel: "noopener noreferrer", title: s.title }, cite[1]));
      } else span.append(part);
    }
    return span;
  };
  let first = true;
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    if (!line) { list = null; continue; }
    const bullet = line.match(/^[-*•]\s+(.*)$/);
    const wholeBold = line.match(/^\*\*(.+)\*\*$/);
    if (first && wholeBold) {
      frag.append(el("h3", { class: "headline" }, wholeBold[1]));
    } else if (bullet) {
      if (!list) { list = el("ul"); frag.append(list); }
      list.append(el("li", {}, inline(bullet[1])));
    } else {
      list = null;
      const isNote = /^this summary is generated/i.test(line);
      frag.append(el("p", { class: isNote ? "note" : "" }, inline(line.replace(/^#+\s*/, ""))));
    }
    first = false;
  }
  return frag;
}

async function explainMove() {
  const sym = state.selected;
  const btn = $("explain-btn");
  const out = $("explain-out");
  btn.disabled = true;
  btn.textContent = "Reading the tape…";
  out.replaceChildren(...skeleton(5));
  try {
    const r = await api(`/api/explain/${encodeURIComponent(sym)}`, { method: "POST" });
    if (sym !== state.selected) return;
    const engines = { ollama: "AI · local model", claude: "AI · Claude", rules: "Quick read · rules-based" };
    out.replaceChildren(el("span", { class: "engine" }, engines[r.engine] || r.engine), renderBrief(r.explanation, r.sources));
    if (r.sources.length) {
      out.append(el("div", { class: "sources" },
        el("div", { class: "eyebrow" }, "Sources"),
        el("ol", {}, ...r.sources.map((s) => el("li", {},
          el("a", { href: s.url, target: "_blank", rel: "noopener noreferrer" }, s.title),
          el("span", { class: "meta" }, ` · ${s.source} · ${timeAgo(s.published)}`))))));
    }
  } catch (e) {
    out.replaceChildren(el("p", { class: "error" }, e.message));
  } finally {
    btn.disabled = false;
    btn.textContent = "Explain this move";
  }
}

// ---------- Wiring ----------
$("add-form").addEventListener("submit", (e) => { e.preventDefault(); addSymbol($("add-input").value); });
$("explain-btn").addEventListener("click", explainMove);
$("ranges").addEventListener("click", (e) => {
  const r = e.target.dataset?.range;
  if (!r) return;
  state.range = r;
  for (const b of $("ranges").children) b.classList.toggle("active", b.dataset.range === r);
  loadChart();
});

marketStatus();
setInterval(marketStatus, 60_000);
renderWatchlist();
refreshQuotes().then(() => { if (state.watchlist.length) select(state.watchlist[0], { scroll: false }); });
setInterval(refreshQuotes, REFRESH_MS);
