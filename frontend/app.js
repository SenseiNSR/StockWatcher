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
  view: "watch",
  side: "BUY",
  paper: null, // latest /api/paper/portfolio
  equityChart: null,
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

// `background`: the first automatic pick on page load, which must not pull you away from Paper or Backtest.
function select(sym, { scroll = true, background = false } = {}) {
  if (state.view !== "watch" && !background) {
    state.selected = sym;
    return setView("watch");  // setView loads this stock's details
  }
  const changed = state.detailFor !== sym;
  state.selected = sym;
  if (changed) $("t-result").replaceChildren();
  if (state.view !== "watch") { renderWatchlist(); return; }  // details load when you switch back
  state.detailFor = sym;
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
  renderTicketInfo();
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

// ---------- Paper trading (practice money; the user decides every trade) ----------
const rupees = (n) => (n == null ? "—" : `₹${fmt(n)}`);
const signedRupees = (n) => (n == null ? "—" : `${sign(n)}₹${fmt(Math.abs(n))}`);
const pnlCell = (n) => el("td", { class: `num ${dir(n)}` }, signedRupees(n));
const when = (iso) => new Date(iso).toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
const TYPE_NAMES = { MARKET: "Market", LIMIT: "Limit", SL: "Stop-loss" };

function setView(view) {
  state.view = view;
  for (const b of $("view-switch").children) b.classList.toggle("active", b.dataset.view === view);
  const watch = view === "watch";
  $("paper-view").hidden = view !== "paper";
  $("backtest-view").hidden = view !== "backtest";
  $("screen-view").hidden = view !== "screen";
  $("bots-view").hidden = view !== "bots";
  $("detail-body").hidden = !watch || !state.selected;
  $("empty").hidden = !watch || !!state.selected;
  document.querySelector(".stage").scrollTop = 0;
  // On narrow screens the watchlist sits above the stage, so bring the chosen view itself into sight.
  const target = { watch: "detail-body", paper: "paper-view", backtest: "backtest-view", screen: "screen-view", bots: "bots-view" }[view];
  if (window.innerWidth < 820) $(target).scrollIntoView({ block: "start" });
  else window.scrollTo(0, 0);
  if (watch && state.selected && state.detailFor !== state.selected) select(state.selected, { scroll: false });
  if (view === "paper") loadPaper();
  if (view === "backtest") openBacktest();
  if (view === "bots") loadBots();
}

function heldText(sym) {
  const rows = (state.paper?.positions || []).filter((p) => p.symbol === sym);
  return rows.length ? `You hold ${rows.map((p) => `${p.qty} ${p.product}`).join(" · ")}` : "";
}

function renderTicketInfo() {
  if (!state.selected) return;
  const qty = parseInt($("t-qty").value, 10) || 0;
  const typed = parseFloat($("t-price").value);
  const ref = $("t-type").value !== "MARKET" && typed > 0 ? typed : state.quotes[state.selected]?.price;
  $("t-estimate").textContent = qty && ref ? `≈ ${rupees(qty * ref)} before charges` : "";
  $("t-held").textContent = heldText(state.selected);
}

function setSide(side) {
  state.side = side;
  for (const b of $("side-switch").children) b.classList.toggle("active", b.dataset.side === side);
  $("t-submit").textContent = side === "BUY" ? "Place paper buy" : "Place paper sell";
  $("t-submit").classList.toggle("sell", side === "SELL");
}

function syncTypeField() {
  const type = $("t-type").value;
  $("t-price-wrap").hidden = type === "MARKET";
  $("t-price").required = type !== "MARKET";
  $("t-price-label").textContent = type === "LIMIT" ? "Limit price" : "Trigger price";
  if (type !== "MARKET" && !$("t-price").value && state.quotes[state.selected]?.price) {
    $("t-price").value = state.quotes[state.selected].price.toFixed(2);
  }
  renderTicketInfo();
}

function orderMessage(o) {
  if (o.status === "filled") return el("p", { class: "ok" }, `${o.side === "BUY" ? "Bought" : "Sold"} · ${o.reason}`);
  if (o.status === "open") {
    const price = o.type === "LIMIT" ? o.limit_price : o.trigger_price;
    return el("p", {}, `${TYPE_NAMES[o.type]} order waiting. It fills when the price reaches ${rupees(price)} during market hours.`);
  }
  return el("p", { class: "error" }, `Not placed: ${o.reason}`);
}

async function placeOrder(body) {
  return api("/api/paper/orders", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
}

async function submitTicket(e) {
  e.preventDefault();
  const type = $("t-type").value;
  const price = parseFloat($("t-price").value);
  const body = {
    symbol: state.selected, side: state.side, qty: parseInt($("t-qty").value, 10), type,
    product: $("t-product").value, note: $("t-note").value,
    limitPrice: type === "LIMIT" ? price : null, triggerPrice: type === "SL" ? price : null,
  };
  const btn = $("t-submit");
  btn.disabled = true;
  try {
    const o = await placeOrder(body);
    $("t-result").replaceChildren(orderMessage(o));
    if (o.status !== "rejected") $("t-note").value = "";
  } catch (err) {
    $("t-result").replaceChildren(el("p", { class: "error" }, err.message));
  } finally {
    btn.disabled = false;
  }
  await loadPortfolio();
  renderTicketInfo();
}

async function loadPortfolio() {
  try {
    state.paper = await api("/api/paper/portfolio");
  } catch (e) {
    state.paper = null;
    throw e;
  } finally {
    renderTicketInfo();
  }
  return state.paper;
}

function table(id, head, rows, empty) {
  const t = $(id);
  t.replaceChildren(
    el("thead", {}, el("tr", {}, ...head.map(([h, cls = ""]) => el("th", { class: cls }, h)))),
    el("tbody", {}, ...(rows.length ? rows : [el("tr", {}, el("td", { class: "muted", colspan: head.length }, empty))])));
}

async function loadPaper() {
  try {
    const [p, open, history] = await Promise.all([
      loadPortfolio(), api("/api/paper/orders?status=open"), api("/api/paper/orders?limit=50")]);
    $("p-error").replaceChildren();
    renderPaper(p, open, history.filter((o) => o.status !== "open"));
  } catch (e) {
    $("p-error").replaceChildren(el("p", { class: "error" }, e.message));
  }
  loadRecord();
}

// ---------- Your record (phase 3) ----------
async function loadRecord() {
  try {
    renderRecord(await api("/api/paper/stats"));
  } catch (e) {
    $("r-note").textContent = e.message;
  }
}

function renderRecord({ trades: t, curve, curveError }) {
  const pct = (n) => (n == null ? "—" : `${n.toFixed(1)}%`);
  const money = (n) => (n == null ? "—" : signedRupees(n));
  const tone = (n) => (n == null ? "" : dir(n));
  $("r-stats").replaceChildren(
    ...[["Closed trades", t.closedTrades ? `${t.closedTrades} (${t.wins}W · ${t.losses}L)` : "0", ""],
        ["Win rate", pct(t.winRatePct), ""],
        ["Average win", money(t.avgWin), tone(t.avgWin)],
        ["Average loss", money(t.avgLoss), tone(t.avgLoss)],
        ["Average per trade", money(t.avgPerTrade), tone(t.avgPerTrade)],
        ["Profit factor", t.profitFactor == null ? "—" : t.profitFactor.toFixed(2), ""],
        ["Max drawdown", curve ? `${curve.maxDrawdownPct.toFixed(2)}%` : "—", curve?.maxDrawdownPct ? "down" : ""],
        ["Trades with a note", t.filledOrders ? `${t.filledWithNote} of ${t.filledOrders}` : "—", ""]]
      .map(([k, v, cls]) => el("div", {}, el("dt", {}, k), el("dd", { class: cls }, v))));

  const notes = [];
  if (!t.closedTrades) notes.push("Stats appear after your first sell. Each sell counts as one closed trade.");
  else notes.push("Average per trade is what a typical trade made or lost after charges. " +
                  "Profit factor is total wins ÷ total losses: above 1 means wins outweigh losses.");
  if (curveError) notes.push(curveError);
  else if (curve && curve.points.length < 2) notes.push("The chart fills in one point per trading day.");
  $("r-note").textContent = notes.join(" ");
  drawEquity(curve?.points || []);
}

function drawEquity(points) {
  state.equityChart?.destroy();
  state.equityChart = new Chart($("equity-chart"), {
    type: "line",
    data: {
      labels: points.map((p) => p.d),
      datasets: [
        { label: "Your account", data: points.map((p) => p.equity), borderColor: "#f4f4f2", borderWidth: 1.8,
          pointRadius: points.length < 20 ? 3 : 0, pointBackgroundColor: "#f4f4f2", tension: 0.2 },
        { label: "Nifty 50, same start", data: points.map((p) => p.benchmark), borderColor: "#6a6a67", borderWidth: 1.4,
          borderDash: [5, 4], pointRadius: 0, tension: 0.2, spanGaps: true },
      ],
    },
    options: {
      responsive: true, maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: "rgba(0,0,0,0.92)", borderColor: "rgba(255,255,255,0.16)", borderWidth: 1, padding: 12,
          titleColor: "#6a6a67", bodyColor: "#f4f4f2", bodyFont: { family: "Manrope", size: 12 },
          callbacks: { label: (c) => `${c.dataset.label}: ${c.parsed.y == null ? "—" : rupees(c.parsed.y)}` },
        },
      },
      scales: {
        x: { ticks: { color: "#6a6a67", maxRotation: 0, autoSkipPadding: 16, font: { family: "Manrope", size: 11 } },
             grid: { display: false }, border: { color: "rgba(255,255,255,0.07)" } },
        y: { position: "right", ticks: { color: "#6a6a67", font: { family: "Manrope", size: 11 }, callback: (v) => `₹${v.toLocaleString("en-IN", { maximumFractionDigits: 0 })}` },
             grid: { color: "rgba(255,255,255,0.05)" }, border: { display: false } },
      },
    },
  });
}

function renderPaper(p, open, history) {
  $("p-equity").replaceChildren(el("span", { class: "rupee" }, "₹"), fmt(p.equity));
  const pct = p.startCash ? (p.totalPnl / p.startCash) * 100 : 0;
  const total = $("p-total");
  total.className = `chip large ${dir(p.totalPnl)}`;
  total.textContent = `${signedRupees(p.totalPnl)}  (${sign(pct)}${Math.abs(pct).toFixed(2)}%) since start`;
  $("p-stats").replaceChildren(
    ...[["Cash", rupees(p.cash)], ["Invested", rupees(p.invested)], ["Realised P&L", signedRupees(p.realisedPnl)],
        ["Today", signedRupees(p.todayPnl)], ["Charges paid", rupees(p.chargesPaid)]]
      .map(([k, v]) => el("div", {}, el("dt", {}, k), el("dd", {}, v))));

  table("p-positions",
    [["Stock"], ["Product"], ["Qty", "num"], ["Avg price", "num"], ["Last price", "num"], ["Value", "num"], ["P&L", "num"], [""]],
    p.positions.map((x) => el("tr", {},
      el("td", {}, el("button", { class: "link-btn", onclick: () => addSymbol(x.symbol) }, short(x.symbol))),
      el("td", {}, x.product),
      el("td", { class: "num" }, x.qty.toLocaleString("en-IN")),
      el("td", { class: "num" }, fmt(x.avgPrice)),
      el("td", { class: "num" }, fmt(x.ltp)),
      el("td", { class: "num" }, fmt(x.value)),
      pnlCell(x.unrealisedPnl),
      el("td", { class: "num" }, el("button", { class: "ghost-btn", onclick: () => closePosition(x) }, "Close")))),
    "No open positions. Pick a stock under Watch and place a practice order.");

  table("p-open",
    [["Placed"], ["Stock"], ["Side"], ["Type"], ["Qty", "num"], ["Price", "num"], ["Product"], [""]],
    open.map((o) => el("tr", {},
      el("td", {}, when(o.created_at)),
      el("td", {}, short(o.symbol)),
      el("td", { class: o.side === "BUY" ? "up" : "down" }, o.side),
      el("td", {}, TYPE_NAMES[o.type]),
      el("td", { class: "num" }, o.qty),
      el("td", { class: "num" }, fmt(o.limit_price ?? o.trigger_price)),
      el("td", {}, o.product),
      el("td", { class: "num" }, el("button", { class: "ghost-btn", onclick: () => cancelOrder(o.id) }, "Cancel")))),
    "No waiting orders.");

  table("p-history",
    [["Time"], ["Stock"], ["Side"], ["Qty", "num"], ["P&L", "num"], ["Status"], ["Details"], ["Your note"]],
    history.map((o) => el("tr", {},
      el("td", {}, when(o.updated_at)),
      el("td", {}, short(o.symbol)),
      el("td", { class: o.side === "BUY" ? "up" : "down" }, o.side),
      el("td", { class: "num" }, o.qty),
      o.pnl == null ? el("td", { class: "num muted" }, "") : pnlCell(o.pnl),
      el("td", {}, el("span", { class: `ostatus ${o.status}` }, o.status)),
      el("td", { class: "muted" }, o.reason || ""),
      el("td", { class: "note-cell" }, o.note || ""))),
    "No orders yet.");

  $("l-pct").value = p.maxTradePct;
  $("l-loss").value = p.dailyLossLimit;
}

async function closePosition(x) {
  if (!confirm(`Paper-sell all ${x.qty} ${short(x.symbol)} (${x.product}) at market?`)) return;
  try {
    const o = await placeOrder({ symbol: x.symbol, side: "SELL", qty: x.qty, type: "MARKET",
                                 product: x.product, note: "Closed from portfolio" });
    $("p-error").replaceChildren(orderMessage(o));
  } catch (e) {
    $("p-error").replaceChildren(el("p", { class: "error" }, e.message));
  }
  loadPaper();
}

async function cancelOrder(id) {
  try { await api(`/api/paper/orders/${id}`, { method: "DELETE" }); }
  catch (e) { $("p-error").replaceChildren(el("p", { class: "error" }, e.message)); }
  loadPaper();
}

async function sendSettings(path, body, okText) {
  try {
    await api(path, { method: path.endsWith("reset") ? "POST" : "PUT",
                      headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    $("l-result").replaceChildren(el("p", { class: "ok" }, okText));
  } catch (e) {
    $("l-result").replaceChildren(el("p", { class: "error" }, e.message));
  }
  loadPaper();
}

$("view-switch").addEventListener("click", (e) => { if (e.target.dataset?.view) setView(e.target.dataset.view); });
$("side-switch").addEventListener("click", (e) => { if (e.target.dataset?.side) setSide(e.target.dataset.side); });
$("t-type").addEventListener("change", syncTypeField);
for (const id of ["t-qty", "t-price"]) $(id).addEventListener("input", renderTicketInfo);
$("ticket").addEventListener("submit", submitTicket);
$("limits-form").addEventListener("submit", (e) => {
  e.preventDefault();
  sendSettings("/api/paper/limits", { maxTradePct: parseFloat($("l-pct").value), dailyLossLimit: parseFloat($("l-loss").value) },
               "Rules saved.");
});
$("reset-btn").addEventListener("click", () => {
  const cash = parseFloat($("r-cash").value);
  if (!confirm(`Erase all paper positions, orders and history, and start over with ₹${fmt(cash)}?`)) return;
  sendSettings("/api/paper/reset", { startCash: cash }, "Account reset.");
});
loadPortfolio().catch(() => {});
setInterval(() => { if (state.view === "paper") loadPaper(); }, REFRESH_MS);

// ---------- Time machine (phase 4) ----------
const PARAM_LABELS = { fast: "Fast average (days)", slow: "Slow average (days)", entry: "N: high of last N days",
  exit: "M: low of last M days", period: "RSI period (days)", buyBelow: "Buy when RSI below", sellAbove: "Sell when RSI above",
  kind: "Model", horizon: "Looks ahead (days)", topN: "Buys from top", buyAbove: "Buy if chance ≥", sellBelow: "Sell if chance <",
  exitRank: "Sell when ranked below #", minHoldDays: "Min hold (days)" };
let btRules = null;
let btChart = null;

async function openBacktest() {
  if (!$("bt-symbol").value) $("bt-symbol").value = short(state.selected || state.watchlist[0] || "RELIANCE.NS");
  if (!$("bt-end").value) {
    const today = new Date();
    const iso = (d) => d.toISOString().slice(0, 10);
    $("bt-end").value = iso(today);
    $("bt-start").value = iso(new Date(today.getFullYear() - 3, today.getMonth(), today.getDate()));
  }
  if (btRules) return;
  try {
    btRules = await api("/api/backtest/rules");
    $("bt-rule").replaceChildren(...Object.entries(btRules).map(([k, r]) => el("option", { value: k }, r.name)));
    renderRuleParams();
  } catch (e) {
    $("bt-error").replaceChildren(el("p", { class: "error" }, e.message));
  }
}

function renderRuleParams() {
  const rule = btRules[$("bt-rule").value];
  $("bt-help").textContent = rule.help;
  $("bt-params").replaceChildren(...Object.entries(rule.params).map(([k, p]) =>
    el("label", {}, PARAM_LABELS[k] || k,
      el("input", { type: "number", "data-param": k, min: p.min, max: p.max, step: 1, value: p.default, required: "" }))));
}

async function runBacktest(e) {
  e.preventDefault();
  const params = {};
  for (const input of $("bt-params").querySelectorAll("input")) params[input.dataset.param] = parseInt(input.value, 10);
  const stop = parseFloat($("bt-stop").value);
  const body = {
    symbol: $("bt-symbol").value, rule: $("bt-rule").value, params,
    start: $("bt-start").value, end: $("bt-end").value,
    capital: parseFloat($("bt-capital").value), stopLossPct: stop > 0 ? stop : null,
  };
  const btn = $("bt-submit");
  btn.disabled = true;
  btn.textContent = "Replaying…";
  $("bt-error").replaceChildren();
  try {
    const r = await api("/api/backtest", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    renderBacktest(r);
  } catch (err) {
    $("bt-error").replaceChildren(el("p", { class: "error" }, err.message));
  } finally {
    btn.disabled = false;
    btn.textContent = "Run test";
  }
}

function renderBacktest(r) {
  const s = r.summary;
  const pctTxt = (n) => (n == null ? "—" : `${sign(n)}${Math.abs(n).toFixed(2)}%`);
  const day = (d) => new Date(d).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
  $("bt-results").hidden = false;
  $("bt-title").textContent = `${short(r.symbol)} · ${r.ruleName} · ${day(r.from)} – ${day(r.to)}`;
  const vs = s.returnPct - s.buyHoldPct;
  $("bt-headline").textContent = `Your rule ${s.returnPct >= 0 ? "made" : "lost"} ${Math.abs(s.returnPct).toFixed(2)}%, ` +
    `${vs >= 0 ? "beating" : "trailing"} buy & hold by ${Math.abs(vs).toFixed(2)} points`;
  $("bt-stats").replaceChildren(
    ...[["Your rule", pctTxt(s.returnPct), dir(s.returnPct)],
        ["Buy & hold", pctTxt(s.buyHoldPct), dir(s.buyHoldPct)],
        ["Nifty 50", pctTxt(s.benchmarkPct), s.benchmarkPct == null ? "" : dir(s.benchmarkPct)],
        ["Final value", rupees(s.finalValue), ""],
        ["Closed trades", String(s.trades), ""],
        ["Win rate", s.winRatePct == null ? "—" : `${s.winRatePct.toFixed(1)}%`, ""],
        ["Max drawdown", `${s.maxDrawdownPct.toFixed(1)}% (hold ${s.buyHoldDrawdownPct.toFixed(1)}%)`, s.maxDrawdownPct ? "down" : ""],
        ["Time in market", `${s.timeInMarketPct.toFixed(0)}%`, ""]]
      .map(([k, v, cls]) => el("div", {}, el("dt", {}, k), el("dd", { class: cls }, v))));

  btChart?.destroy();
  const pts = r.curve;
  btChart = new Chart($("bt-chart"), {
    type: "line",
    data: {
      labels: pts.map((p) => p.d),
      datasets: [
        { label: "Your rule", data: pts.map((p) => p.equity), borderColor: "#f4f4f2", borderWidth: 1.8, pointRadius: 0, tension: 0.1 },
        { label: "Buy & hold", data: pts.map((p) => p.buyHold), borderColor: "#e8c37a", borderWidth: 1.3, pointRadius: 0, tension: 0.1 },
        { label: "Nifty 50", data: pts.map((p) => p.benchmark ?? null), borderColor: "#6a6a67", borderWidth: 1.3,
          borderDash: [5, 4], pointRadius: 0, tension: 0.1, spanGaps: true },
      ],
    },
    options: {
      responsive: true, maintainAspectRatio: false, animation: { duration: 400 },
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: "rgba(0,0,0,0.92)", borderColor: "rgba(255,255,255,0.16)", borderWidth: 1, padding: 12,
          titleColor: "#6a6a67", bodyColor: "#f4f4f2", bodyFont: { family: "Manrope", size: 12 },
          callbacks: { label: (c) => `${c.dataset.label}: ${c.parsed.y == null ? "—" : rupees(c.parsed.y)}` },
        },
      },
      scales: {
        x: { ticks: { color: "#6a6a67", maxRotation: 0, autoSkipPadding: 24, maxTicksLimit: 6, font: { family: "Manrope", size: 11 } },
             grid: { display: false }, border: { color: "rgba(255,255,255,0.07)" } },
        y: { position: "right", ticks: { color: "#6a6a67", font: { family: "Manrope", size: 11 },
               callback: (v) => `₹${v.toLocaleString("en-IN", { maximumFractionDigits: 0 })}` },
             grid: { color: "rgba(255,255,255,0.05)" }, border: { display: false } },
      },
    },
  });

  table("bt-trades",
    [["Bought"], ["Price", "num"], ["Sold"], ["Price", "num"], ["Qty", "num"], ["Charges", "num"], ["P&L", "num"], ["Return", "num"], ["Exit"]],
    r.trades.slice().reverse().map((t) => el("tr", {},
      el("td", {}, day(t.entryDate)),
      el("td", { class: "num" }, fmt(t.entryPrice)),
      el("td", {}, t.open ? "—" : day(t.exitDate)),
      el("td", { class: "num" }, fmt(t.exitPrice)),
      el("td", { class: "num" }, t.qty.toLocaleString("en-IN")),
      el("td", { class: "num" }, fmt(t.charges)),
      pnlCell(t.pnl),
      el("td", { class: `num ${dir(t.returnPct)}` }, pctTxt(t.returnPct)),
      el("td", { class: "muted" }, t.reason))),
    "The rule never bought in this period. Try a longer range or different settings.");
}

$("bt-rule").addEventListener("change", renderRuleParams);
$("bt-form").addEventListener("submit", runBacktest);

// ---------- Screen (phase 5): facts that match YOUR conditions, A to Z ----------
function testOnBacktest(sym) {
  $("bt-symbol").value = short(sym);
  setView("backtest");
}

async function runScreen(e) {
  e.preventDefault();
  const filters = {};
  for (const input of $("sc-form").querySelectorAll("[data-f]")) {
    if (input.value === "") continue;
    filters[input.dataset.f] = input.tagName === "SELECT" ? input.value : parseFloat(input.value);
  }
  const universe = $("sc-universe").value;
  const symbols = universe === "custom" ? $("sc-custom").value.split(/[\s,]+/).filter(Boolean)
    : universe === "watchlist" ? state.watchlist : [];
  const btn = $("sc-submit");
  btn.disabled = true;
  btn.textContent = "Checking…";
  $("sc-error").replaceChildren();
  try {
    const r = await api("/api/screen", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ universe, symbols, filters }) });
    renderScreen(r);
  } catch (err) {
    $("sc-error").replaceChildren(el("p", { class: "error" }, err.message));
  } finally {
    btn.disabled = false;
    btn.textContent = "Run screen";
  }
}

function renderScreen(r) {
  const pctTxt = (n) => (n == null ? "—" : `${sign(n)}${Math.abs(n).toFixed(2)}%`);
  $("sc-results").hidden = false;
  $("sc-headline").textContent = r.matches.length
    ? `${r.matches.length} of ${r.checked} stocks meet your conditions`
    : `None of the ${r.checked} stocks meet your conditions`;
  $("sc-meta").textContent = r.missing.length ? `No data for ${r.missing.map(short).join(", ")}` : "";
  table("sc-table",
    [["Stock"], ["Price", "num"], ["Today", "num"], ["Volume vs avg", "num"], ["Below 52w high", "num"],
     ["Above 52w low", "num"], ["vs 50-day", "num"], ["vs 200-day", "num"], ["RSI", "num"], [""]],
    r.matches.map((m) => el("tr", {},
      el("td", {}, el("button", { class: "link-btn", onclick: () => addSymbol(m.symbol) }, short(m.symbol))),
      el("td", { class: "num" }, fmt(m.price)),
      el("td", { class: `num ${dir(m.changePct)}` }, pctTxt(m.changePct)),
      el("td", { class: "num" }, m.volumeRatio == null ? "—" : `${m.volumeRatio.toFixed(2)}×`),
      el("td", { class: "num" }, m.fromHighPct == null ? "—" : `${m.fromHighPct.toFixed(1)}%`),
      el("td", { class: "num" }, m.fromLowPct == null ? "—" : `${m.fromLowPct.toFixed(1)}%`),
      el("td", { class: `num ${m.vsSma50Pct == null ? "" : dir(m.vsSma50Pct)}` }, pctTxt(m.vsSma50Pct)),
      el("td", { class: `num ${m.vsSma200Pct == null ? "" : dir(m.vsSma200Pct)}` }, pctTxt(m.vsSma200Pct)),
      el("td", { class: "num" }, m.rsi14 == null ? "—" : m.rsi14.toFixed(0)),
      el("td", { class: "num" }, el("button", { class: "ghost-btn", onclick: () => testOnBacktest(m.symbol) }, "Test a rule")))),
    "Try looser conditions or a bigger list.");
}

$("sc-universe").addEventListener("change", () => { $("sc-custom-wrap").hidden = $("sc-universe").value !== "custom"; });
$("sc-form").addEventListener("submit", runScreen);
$("sc-clear").addEventListener("click", () => {
  for (const input of $("sc-form").querySelectorAll("[data-f]")) input.value = "";
  $("sc-error").replaceChildren();
});

// ---------- Bots: rule-following auto-traders on practice money ----------
const botState = { selected: null, liveChart: null, btChart: null, marks: null };
const pct2 = (n) => (n == null ? "—" : `${sign(n)}${Math.abs(n).toFixed(2)}%`);
const shortDay = (d) => (d ? new Date(d).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "—");

function lineChart(holder, canvas, labels, series) {
  botState[holder]?.destroy();
  botState[holder] = new Chart($(canvas), {
    type: "line",
    data: { labels, datasets: series.map((s) => ({
      label: s.label, data: s.data, borderColor: s.color, borderWidth: s.dash ? 1.3 : 1.8, borderDash: s.dash || [],
      pointRadius: labels.length < 20 ? 3 : 0, pointBackgroundColor: s.color, tension: 0.15, spanGaps: true })) },
    options: {
      responsive: true, maintainAspectRatio: false, animation: { duration: 400 },
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: { backgroundColor: "rgba(0,0,0,0.92)", borderColor: "rgba(255,255,255,0.16)", borderWidth: 1, padding: 12,
          titleColor: "#6a6a67", bodyColor: "#f4f4f2", bodyFont: { family: "Manrope", size: 12 },
          callbacks: { label: (c) => `${c.dataset.label}: ${c.parsed.y == null ? "—" : rupees(c.parsed.y)}` } },
      },
      scales: {
        x: { ticks: { color: "#6a6a67", maxRotation: 0, autoSkipPadding: 24, maxTicksLimit: 6, font: { family: "Manrope", size: 11 } },
             grid: { display: false }, border: { color: "rgba(255,255,255,0.07)" } },
        y: { position: "right", ticks: { color: "#6a6a67", font: { family: "Manrope", size: 11 },
               callback: (v) => `₹${v.toLocaleString("en-IN", { maximumFractionDigits: 0 })}` },
             grid: { color: "rgba(255,255,255,0.05)" }, border: { display: false } },
      },
    },
  });
}

function statTiles(id, items) {
  $(id).replaceChildren(...items.map(([k, v, cls = ""]) => el("div", {}, el("dt", {}, k), el("dd", { class: cls }, v))));
}

async function loadBots() {
  try {
    const r = await api("/api/bots");
    botState.marks = r.scorecard;
    renderBotsTable(r.bots);
    renderRunnerStatus(r.bots, r.newsArchive);
    if (!botState.selected && r.bots.length) botState.selected = r.bots[0].id;
    if (botState.selected) loadBot(botState.selected);
  } catch (e) {
    $("bots-status").replaceChildren(el("p", { class: "error" }, e.message));
  }
}

function renderRunnerStatus(list, news) {
  const last = list.map((b) => b.lastScan).filter(Boolean).sort().pop();
  const msg = last
    ? `Last close scan: ${shortDay(last)}. The runner reads each close at 15:40 and acts at the next open.`
    : "The bots haven't run yet. Their first scan happens after the next market close (15:40), and their first trades at the following open.";
  const archive = news?.total
    ? ` News archive: ${news.total.toLocaleString("en-IN")} headlines for ${news.stocks} stocks, collected over ${news.days} day${news.days === 1 ? "" : "s"} since ${shortDay(news.since)}.`
    : " News archive: collection starts after the next close.";
  $("bots-status").replaceChildren(el("p", {}, msg + archive));
}

function renderBotsTable(list) {
  table("bots-table",
    [["Bot"], ["Rule"], ["Value", "num"], ["Return", "num"], ["Nifty", "num"], ["Max drop", "num"], ["Trades", "num"],
     ["Win rate", "num"], ["Holding", "num"], ["Backtest return", "num"], ["Backtest vs Nifty", "num"]],
    list.map((b) => el("tr", { class: `clickable ${b.id === botState.selected ? "active" : ""}`, onclick: () => { botState.selected = b.id; loadBots(); } },
      el("td", {}, el("strong", {}, b.name)),
      el("td", { class: "muted" }, b.ruleName),
      el("td", { class: "num" }, rupees(b.equity)),
      el("td", { class: `num ${dir(b.returnPct)}` }, pct2(b.returnPct)),
      el("td", { class: `num ${b.niftyPct == null ? "" : dir(b.niftyPct)}` }, pct2(b.niftyPct)),
      el("td", { class: "num" }, b.maxDrawdownPct == null ? "—" : `${b.maxDrawdownPct.toFixed(1)}%`),
      el("td", { class: "num" }, String(b.trades.closedTrades)),
      el("td", { class: "num" }, b.trades.winRatePct == null ? "—" : `${b.trades.winRatePct.toFixed(0)}%`),
      el("td", { class: "num" }, `${b.positions.length} / ${b.maxPositions}`),
      el("td", { class: `num ${b.backtest ? dir(b.backtest.returnPct) : ""}` }, b.backtest ? `${pct2(b.backtest.returnPct)} · ${b.backtest.years}y` : "not run"),
      el("td", { class: "num" }, b.backtest?.niftyPct == null ? "—" : pct2(b.backtest.returnPct - b.backtest.niftyPct)))),
    "No bots configured.");
}

async function loadBot(id) {
  try {
    const b = await api(`/api/bots/${id}`);
    if (id !== botState.selected) return;
    renderBot(b);
  } catch (e) {
    $("bots-status").replaceChildren(el("p", { class: "error" }, e.message));
  }
}

function renderBot(b) {
  $("bot-detail").hidden = false;
  const p = b.params;
  $("bd-rule").textContent = `${b.ruleName} · ${Object.entries(p).map(([k, v]) => `${PARAM_LABELS[k] || k} ${v}`).join(" · ")} · stop-loss ${b.stopLossPct}% · max ${b.maxPositions} stocks`;
  $("bd-name").textContent = b.name;
  $("bd-equity").replaceChildren(el("span", { class: "rupee" }, "₹"), fmt(b.equity));
  const ret = $("bd-return");
  ret.className = `chip large ${dir(b.returnPct)}`;
  ret.textContent = `${pct2(b.returnPct)} since ${shortDay(b.started)}`;

  $("bd-scorecard").replaceChildren(...b.scorecardItems.map((it) =>
    el("li", { class: it.status.replace(" ", "-") },
      el("span", { class: "mark" }, it.status === "pass" || it.status === "on track" ? "✓" : it.status === "fail" ? "✕" : "…"),
      el("span", { class: "what" }, it.check),
      el("span", { class: "val" }, it.value),
      el("span", { class: "st" }, it.status))));
  const m = botState.marks;
  if (m) {
    $("m-days").value = m.minDays; $("m-trades").value = m.minTrades; $("m-dd").value = m.maxDrawdownPct;
    $("m-gap").value = m.maxWinRateGap; $("m-nifty").checked = !!m.beatNifty;
  }

  const t = b.trades;
  statTiles("bd-live-stats", [
    ["Return", pct2(b.returnPct), dir(b.returnPct)], ["Nifty 50", pct2(b.niftyPct), b.niftyPct == null ? "" : dir(b.niftyPct)],
    ["Closed trades", String(t.closedTrades)], ["Win rate", t.winRatePct == null ? "—" : `${t.winRatePct.toFixed(1)}%`],
    ["Average per trade", t.avgPerTrade == null ? "—" : signedRupees(t.avgPerTrade), t.avgPerTrade == null ? "" : dir(t.avgPerTrade)],
    ["Max drawdown", b.maxDrawdownPct == null ? "—" : `${b.maxDrawdownPct.toFixed(1)}%`],
    ["Charges paid", rupees(t.chargesPaid)], ["Waiting for open", String(b.queued)]]);
  const pts = b.curve?.points || [];
  lineChart("liveChart", "bd-live-chart", pts.map((x) => x.d), [
    { label: "Bot", data: pts.map((x) => x.equity), color: "#f4f4f2" },
    { label: "Nifty 50", data: pts.map((x) => x.benchmark ?? null), color: "#6a6a67", dash: [5, 4] }]);
  $("bd-live-note").textContent = b.curveError ? `Chart unavailable: ${b.curveError}`
    : pts.length < 2 ? "The chart fills in one point per trading day once the bot is running." : "";

  renderBotBacktest(b.backtest);
  renderModel(b.model);

  table("bd-positions",
    [["Stock"], ["Qty", "num"], ["Avg price", "num"], ["Last price", "num"], ["Value", "num"], ["P&L", "num"]],
    b.positions.map((x) => el("tr", {},
      el("td", {}, el("button", { class: "link-btn", onclick: () => addSymbol(x.symbol) }, short(x.symbol))),
      el("td", { class: "num" }, x.qty.toLocaleString("en-IN")), el("td", { class: "num" }, fmt(x.avgPrice)),
      el("td", { class: "num" }, fmt(x.ltp)), el("td", { class: "num" }, fmt(x.value)), pnlCell(x.unrealisedPnl))),
    "Not holding anything right now.");

  table("bd-decisions",
    [["Close of"], ["Stock"], ["Action"], ["Why"], ["Status"], ["What happened"]],
    b.decisions.map((d) => el("tr", {},
      el("td", {}, shortDay(d.session)),
      el("td", {}, short(d.symbol)),
      el("td", { class: d.action === "BUY" ? "up" : "down" }, d.action),
      el("td", { class: "note-cell" }, d.reason),
      el("td", {}, el("span", { class: `ostatus ${d.status === "placed" ? "filled" : d.status === "rejected" ? "rejected" : "cancelled"}` }, d.status)),
      el("td", { class: "muted" }, d.detail || (d.status === "queued" ? "Will be placed at the next open" : "")))),
    "No decisions yet. The first ones appear after the bot's first close scan.");
}

function renderModel(m) {
  $("bd-model").hidden = !m;
  if (!m) return;
  const rep = m.report;
  const t = rep?.test;
  const kind = (k) => (k === "gbm" ? "gradient-boosted trees" : "logistic regression");
  $("bd-model-title").textContent = t
    ? `Unseen years ${shortDay(t.from)} – ${shortDay(t.to)}: ${pct2(t.bot.returnPct)} vs Nifty ${pct2(t.bot.niftyPct)}`
    : "Not evaluated yet";
  statTiles("bd-model-stats", t ? [
    ["Model", kind(rep.chosen.kind)],
    ["AUC (0.5 = coin toss)", t.model.auc?.toFixed(3) ?? "—"],
    ["Right on direction", t.model.accuracy == null ? "—" : `${(t.model.accuracy * 100).toFixed(1)}%`],
    ["Top 5 picks, avg 10-day move", t.model.topNFwdPct == null ? "—" : pct2(t.model.topNFwdPct)],
    ["Average stock, same days", t.model.allFwdPct == null ? "—" : pct2(t.model.allFwdPct)],
    ["Days top 5 beat the average", t.model.topBeatsAllPct == null ? "—" : `${t.model.topBeatsAllPct.toFixed(0)}%`],
    ["Bot max drawdown", `${t.bot.maxDrawdownPct.toFixed(1)}%`],
    ["Bot closed trades", String(t.trades.closedTrades)]] : []);
  const rb = m.robustness || [];
  const robustText = rb.length
    ? `Started on ${rb.length} different dates in 2024, it beat the Nifty ${rb.filter((r) => r.bot > r.nifty).length} of ${rb.length} times ` +
      `(results from ${pct2(Math.min(...rb.map((r) => r.bot)))} to ${pct2(Math.max(...rb.map((r) => r.bot)))}). `
    : "";
  const live = m.through ? `The live model was trained on ${m.rows.toLocaleString("en-IN")} stock-days through ${shortDay(m.through)} and is retrained monthly. ` : "";
  $("bd-model-note").textContent = robustText + live + (t
    ? `Trained on ${rep.trainFrom.slice(0, 4)}–${+rep.validation.from.slice(0, 4) - 1}, settings chosen on ${rep.validation.from.slice(0, 4)}, then tested on later years it never trained on. ` +
      "Caution: the test years were looked at twice (the first design was fixed after it failed), and moving the start date changes the result a lot, so treat this as weak evidence. Live paper results are the real test. " +
      "It uses price and volume only; news sentiment is added once enough headlines are collected."
    : "Run the evaluation (python -m backend.bots evaluate-ml) to see how it does on years it never saw.");
}

function renderBotBacktest(bt) {
  if (!bt) {
    $("bd-bt-title").textContent = "Not run yet";
    $("bd-bt-stats").replaceChildren();
    $("bd-bt-wrap").hidden = true;
    return;
  }
  const t = bt.trades;
  $("bd-bt-title").textContent = `${shortDay(bt.from)} – ${shortDay(bt.to)}: ${pct2(bt.returnPct)} vs Nifty ${pct2(bt.niftyPct)}`;
  statTiles("bd-bt-stats", [
    ["Return", pct2(bt.returnPct), dir(bt.returnPct)], ["Nifty 50", pct2(bt.niftyPct), bt.niftyPct == null ? "" : dir(bt.niftyPct)],
    ["Closed trades", String(t.closedTrades)], ["Win rate", t.winRatePct == null ? "—" : `${t.winRatePct.toFixed(1)}%`],
    ["Average per trade", t.avgPerTrade == null ? "—" : signedRupees(t.avgPerTrade), t.avgPerTrade == null ? "" : dir(t.avgPerTrade)],
    ["Max drawdown", `${bt.maxDrawdownPct.toFixed(1)}%`], ["Profit factor", t.profitFactor == null ? "—" : t.profitFactor.toFixed(2)],
    ["Charges paid", rupees(t.chargesPaid)]]);
  $("bd-bt-wrap").hidden = false;
  lineChart("btChart", "bd-bt-chart", bt.curve.map((x) => x.d), [
    { label: "Bot", data: bt.curve.map((x) => x.equity), color: "#f4f4f2" },
    { label: "Nifty 50", data: bt.curve.map((x) => x.benchmark ?? null), color: "#6a6a67", dash: [5, 4] }]);
  $("bd-bt-note").textContent = `Run ${new Date(bt.ranAt).toLocaleString("en-IN")}. Same code as the live bot, with slippage and charges; ` +
    "orders fill at each day's open and stop-losses at the stop price (or the open, if it gaps below).";
}

$("bd-bt-run").addEventListener("click", async () => {
  const btn = $("bd-bt-run");
  const id = botState.selected;
  btn.disabled = true;
  btn.textContent = "Replaying…";
  $("bd-bt-note").textContent = "Downloading prices for 50 stocks and replaying every day. This can take a couple of minutes.";
  try {
    const bt = await api(`/api/bots/${id}/backtest?years=${$("bd-years").value}`, { method: "POST" });
    if (id === botState.selected) renderBotBacktest(bt);
    loadBots();
  } catch (e) {
    $("bd-bt-note").textContent = e.message;
  } finally {
    btn.disabled = false;
    btn.textContent = "Run backtest";
  }
});

$("marks-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/bots/scorecard", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({
      minDays: parseInt($("m-days").value, 10), minTrades: parseInt($("m-trades").value, 10),
      maxDrawdownPct: parseFloat($("m-dd").value), maxWinRateGap: parseFloat($("m-gap").value), beatNifty: $("m-nifty").checked }) });
    loadBots();
  } catch (err) {
    $("bots-status").replaceChildren(el("p", { class: "error" }, err.message));
  }
});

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
refreshQuotes().then(() => { if (state.watchlist.length) select(state.watchlist[0], { scroll: false, background: true }); });
setInterval(refreshQuotes, REFRESH_MS);
