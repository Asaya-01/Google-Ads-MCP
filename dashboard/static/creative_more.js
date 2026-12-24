// ------------------------------------------------ creative: decay, competitor
/* Launch Decay (app/creative/decay.py) and Competitor
   (app/creative/competitors.py). The server does the sums; this only draws. */
CR.dc = { metric: null, window: 90 };
CR.cp = { view: "feed", brand: "all", state: "all", format: "all", days: "all", own: false, q: "", sort: "long", board: "", limit: 40, d: null, one: null };
const crName = (key) => (CR.page.creatives[key] || {}).name || key;
const crNameHtml = (key) => esc(crName(key)).replace(/_/g, "_<wbr>");
const crUnitName = (u) => { const x = (CR.v.units || {})[u] || (CR.page.units || {})[u]; return x ? x.label : String(u).split("|")[1] || u; };
const crDate = (s) => (s ? new Date(s.slice(0, 10) + "T00:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "–");
const crPct = (x) => (x == null ? "–" : `${Math.round(x * 100)}%`);
// rows of creatives that are in the picked dates open the side panel
const crRowAttr = (r) => (CR.v.items.some((x) => x.key === r.key && x.unit === r.unit) ? `data-item="${esc(r.key)}" data-unit="${esc(r.unit)}" tabindex="0"` : "");
const crGridTable = (cols, rows, none) => `<div class="table-wrap"><table class="cr-el"><thead><tr>${cols.map((c, i) => `<th scope="col" ${i && c[0] !== "<" ? "" : 'class="text"'}>${c.replace(/^</, "")}</th>`).join("")}</tr></thead><tbody>${rows || `<tr><td colspan="${cols.length}" class="text na">${none}</td></tr>`}</tbody></table></div>`;

const CR_ACT = { Pause: "q-bleed", "Refresh hook": "q-learn", "Iterate visual": "q-learn", "Move budget here": "q-win" };
const CR_RARE = { pur: "purchases", atc: "add to carts", lpv: "landing page views", thru: "ThruPlays", link: "link clicks", v3s: "3-second views" };

async function crDecay(host, P, c, g) {
  crScope(P, "");
  const seq = (CR.seq = (CR.seq || 0) + 1);
  let d;
  if (embedded) {
    d = (embedded.creative_decay || {})[`${CR.acct}|${CR.v.cur_days.join(",")}`];
    if (!d) throw new Error("the preview carries only the last 7, 14 and 30 days");
  } else d = await crPost("/api/creative/decay", { account: CR.acct, unit: CR.unit, metric: CR.dc.metric, window: CR.dc.window, cur_days: g.cur, prev_days: g.prev || [] });
  if (seq !== CR.seq || state.tab !== "creative" || !host.isConnected) return;
  const again = () => crDecay(host, P, c, g).catch((e) => { host.innerHTML = `<section class="card"><p class="na">Data unavailable: ${esc(e.message)}</p></section>`; });
  CR.redraw = null;
  const m = d.metric, ml = CR_M[m][0], [from, to, have, span] = d.history;
  const win = `<div class="seg" id="cr-win" role="group" aria-label="Launched in">${d.windows.map((n) => `<button type="button" data-w="${n}" aria-pressed="${n === d.window}" ${embedded ? "disabled" : ""}>Last ${n} days</button>`).join("")}</div>`;
  const cut = d.cut.rows.map((r) => `<tr ${crRowAttr(r)}><td class="text">${crNameHtml(r.key)}<br><span class="cr-stage">${esc(crUnitName(r.unit))}</span></td><td><span class="cr-q ${CR_ACT[r.action]}">${esc(r.action)}</span></td><td class="text">${esc(r.why.charAt(0).toUpperCase() + r.why.slice(1))}${r.fatigue.length ? `<br><span class="sub">Fatigue: ${esc(r.fatigue.join(", "))}</span>` : ""}</td><td>${crFmt("spend", r.spend, true)}</td><td>${crFmt(r.metric === "cpr" ? "cpr" : "roas", r.value)}<br><span class="sub">line ${crFmt(r.metric === "cpr" ? "cpr" : "roas", r.line)}</span></td></tr>`).join("");
  const totals = Object.entries(d.cut.totals).map(([k, t]) => `<div class="cr-tot"><span class="cr-q ${CR_ACT[k]}">${esc(k)}</span><b>${t.n}</b><span class="sub">${crFmt("spend", t.spend, true)} spent</span></div>`).join("");
  const still = Object.entries(d.still).map(([n, s]) => `<div class="cr-tot"><span class="sub">Still holding on day ${n}</span><b>${crPct(s)}</b></div>`).join("");
  const lines = d.rows.slice(0, 60).map((r) => `<tr ${crRowAttr(r)}><td class="text">${crNameHtml(r.key)}<br><span class="cr-stage">${esc(crUnitName(r.unit))}</span></td><td>${crDate(r.launch)}</td><td>${r.day ? `Day ${r.day}` : `<span class="sub">Not yet<br>(${r.seen} days)</span>`}</td><td>${crFmt(m, r.base)}</td><td>${r.day ? `${r.change == null ? "no results" : `${r.change > 0 ? "+" : ""}${Math.round(r.change * 100)}%`}${r.stage_too ? '<br><span class="sub">stage fell too</span>' : ""}` : "–"}</td><td>${crFmt("spend", r.spend, true)}</td></tr>`).join("");
  const mark = (x) => (x.share == null ? '<span class="sub">–</span>' : `${crPct(x.share)}<br><span class="sub">${x.good} of ${x.of}${x.open ? "*" : ""}</span>`);
  const weeks = d.cohorts.map((w) => `<tr><td class="text">${crDate(w.week)} – ${crDate(w.to)}${w.partial ? '<br><span class="sub">part week</span>' : ""}</td><td>${w.launched}</td><td>${w.eligible}</td><td>${w.winners}</td>${["7", "14", "21", "30"].map((k) => `<td>${mark(w.marks[k])}</td>`).join("")}</tr>`).join("");
  const box = (id, l) => `<div class="chart-box cr-ret"><canvas id="${id}" aria-label="${esc(l)}"></canvas></div>`;
  host.innerHTML = crScope(P, crMetricSel(d, "cr-dmetric") + win) + `${CR.v.preview_note ? `<p class="na">${esc(CR.v.preview_note)}</p>` : ""}<div class="cr-main">
    ${have < span ? `<p class="na">The history kept for this tab has ${have} of the ${span} days from ${esc(from)} to ${esc(to)}; the Creative job is still filling it in.</p>` : ""}
    ${rgSec("What to pause, refresh or scale now", `${CR.v.cur_days.length} picked days, only creatives still spending`, `<div class="cr-tots">${totals}</div>${crGridTable(["Creative", "Do", "<Why", "Spend", "Result"], cut, "Nothing to change among the creatives with enough data in these dates.")}<p class="legend-note">Advice only: the dashboard never changes anything in Meta.${d.cut.stopped ? ` ${d.cut.stopped} more had already stopped spending and are left out.` : ""} ROAS here is what Meta reports.</p>`, { comp: "creative-cut" })}
    ${rgSec("How long a creative lasts", `launched in the last ${d.window} days, whatever dates are picked above`, `<p class="sub">${d.launched} launches, ${d.judged} with a strong enough first week to follow. ${d.decayed} of those fell ${Math.round(d.drop * 100)}% below their own first ${d.first_days} days on ${esc(ml)}${d.stage_too ? `, ${d.stage_too} of them while the whole stage fell as much (often the end of a sale, not a tired creative)` : ""}. ${d.half_day ? `<b>Half are tired by day ${d.half_day}.</b>` : d.judged ? "Fewer than half have tired so far." : ""}</p>
      ${d.judged ? `<div class="cr-tots">${still}</div><div class="cr-two"><div><h3 class="cr-h3">${esc(ml)} by days since launch</h3>${box("cr-d-curve", `${ml} by days since launch`)}</div><div><h3 class="cr-h3">Share still holding</h3>${box("cr-d-surv", "Share of creatives not yet decayed")}</div></div>` : ""}
      ${crGridTable(["Creative", "Launched", "Decay day", `${esc(ml)}, first week`, "Change", "Spend"], lines, `No launch in this window has ${d.least.n}+ ${CR_RARE[d.least.of]} in its first ${d.first_days} days.`)}
      <p class="legend-note">Decay day: the first day, from day ${d.first_days + 1}, when the recent average (3 days, up to 7 on small budgets) is ${Math.round(d.drop * 100)}% worse than the creative's own first ${d.first_days} days. Needs ${d.least.n}+ ${CR_RARE[d.least.of]} in the first week. Later days on the left chart hold fewer creatives, mostly the ones that lasted. Creatives already running before ${esc(from)} are left out.</p>`, { comp: "creative-decay" })}
    ${rgSec("Launch weeks", "how many launches earned their place, and how long they kept it", `${d.cohorts.length ? box("cr-d-vel", "Launched, judged and Winner creatives per week") : ""}${crGridTable(["Launched in", "Launched", "Enough data", "Ever a Winner", "Day 7", "Day 14", "Day 21", "Day 30"], weeks, "No launches in the kept history.")}<p class="legend-note">Day 7 to 30: of the launches that had enough data to judge, the share that were Winner or Scale over the 7 days ending that day, by today's benchmarks. * = some of that week's launches have not reached that day yet.</p>`, { comp: "creative-cohorts" })}</div>`;
  crScopeBind(host, again);
  host.querySelector("#cr-dmetric").addEventListener("change", (e) => { CR.dc.metric = e.target.value; again(); });
  host.querySelector("#cr-win").addEventListener("click", (e) => { const b = e.target.closest("button[data-w]"); if (b && !b.disabled) { CR.dc.window = Number(b.dataset.w); again(); } });
  crBindItems(host);
  const ax = (cb) => ({ beginAtZero: true, ticks: { color: css("--muted"), ...(cb ? { callback: cb } : {}) }, grid: { color: css("--line") } });
  const xs = (title) => ({ ticks: { color: css("--muted"), maxTicksLimit: 10 }, grid: { display: false }, title: { display: !!title, text: title, color: css("--muted") } });
  const line = (id, vals, tip, y) => { const el = document.getElementById(id); if (el) baseChart(el, { type: "line", data: { labels: vals.map((_, i) => i + 1), datasets: [{ data: vals, borderColor: css("--accent"), backgroundColor: css("--accent"), borderWidth: 2, pointRadius: 0, spanGaps: false }] }, options: { plugins: { legend: { display: false }, tooltip: { callbacks: { title: (x) => `Day ${x[0].label}`, label: tip } } }, scales: { x: xs("Days since launch"), y } } }); };
  if (d.judged) {
    line("cr-d-curve", d.curve.map((x) => x.value), (x) => ` ${ml} ${crFmt(m, x.raw)}, ${d.curve[x.dataIndex].creatives} creatives`, ax((v) => crFmt(m, v, true)));
    line("cr-d-surv", d.survival, (x) => ` ${crPct(x.raw)} still holding`, { ...ax((v) => `${Math.round(v * 100)}%`), max: 1 });
  }
  const vel = document.getElementById("cr-d-vel");
  if (vel) {
    const w = [...d.cohorts].reverse(), set = (label, k, col) => ({ label, data: w.map((x) => x[k]), backgroundColor: css(col), ...barStyle });
    baseChart(vel, { type: "bar", data: { labels: w.map((x) => crDate(x.week)), datasets: [set("Launched", "launched", "--line"), set("Enough data", "eligible", "--series-1"), set("Ever a Winner", "winners", "--good")] }, options: { plugins: { legend: { display: true, position: "bottom", labels: { boxWidth: 10 } }, tooltip: { callbacks: { label: (x) => ` ${x.dataset.label}: ${x.raw}` } } }, scales: { x: xs("Week starting"), y: { ...ax(), ticks: { color: css("--muted"), precision: 0 } } } } });
  }
}

// -------------------------------------------------------------- Competitor
const CP_VIEWS = [["feed", "Inspiration"], ["brands", "Brands"], ["bench", "Benchmark"], ["gaps", "Gaps"]];
const CP_PART = { velocity: "Launch pace", survival: "Still live after 30 days", format: "Format mix", coverage: "Offers and claims covered" };
const cpLib = (id) => `https://www.facebook.com/ads/library/?id=${encodeURIComponent(id)}`;
// a followed ad's own video or pictures in the player (app/creative/ad_media.py finds them)
async function cpPlay(a) {
  const id = new URL(a.href).searchParams.get("id"), ad = CR.cp.d.feed.find((x) => x.id === id);
  const name = ad ? `${ad.brand}${ad.title ? ` · ${ad.title}` : ""}` : "Competitor ad";
  const { body, foot } = crPlayerBox(name, a), seq = ++crPlaySeq;
  foot.innerHTML = `<a href="${cpLib(id)}" target="_blank" rel="noopener noreferrer">Open in Meta's Ad Library</a>`;
  const say = (t) => { body.innerHTML = `<p class="cr-pmsg">${esc(t)}</p>`; };
  say("Finding the ad… this can take a few seconds.");
  let d;
  try {
    const r = await fetch(`/api/creative/competitors/media/${encodeURIComponent(id)}`, { credentials: "same-origin" });
    d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
  } catch (e) { if (seq === crPlaySeq) say(`Can't show this ad: ${e.message}`); return; }
  if (seq !== crPlaySeq) return; // closed, or another one opened meanwhile
  let i = 0;
  const show = () => {
    const it = d.items[i], el = document.createElement(it.type === "video" ? "video" : "img");
    if (it.type === "video") { el.controls = true; el.autoplay = true; el.playsInline = true; if (it.poster) el.poster = it.poster; } else el.alt = name;
    let alt = it.alt;
    el.addEventListener("error", () => { if (!el.isConnected) return; if (alt) { el.src = alt; alt = null; } else say("This ad's file would not load. Open it in Meta's Ad Library below."); });
    el.src = it.url;
    body.replaceChildren(el);
    const n = foot.querySelector(".cp-n"); if (n) n.textContent = `${i + 1} of ${d.items.length}`;
  };
  if (d.items.length > 1) {
    foot.insertAdjacentHTML("afterbegin", '<div class="cp-steps"><button type="button" class="cr-link" data-step="-1">← Previous</button><span class="cp-n"></span><button type="button" class="cr-link" data-step="1">Next →</button></div>');
    foot.querySelectorAll("[data-step]").forEach((b) => b.addEventListener("click", () => { i = (i + Number(b.dataset.step) + d.items.length) % d.items.length; show(); }));
  }
  show();
}
// Without the video service, the ad's page at Meta opens in a window beside the dashboard: Meta gives no
// file for other brands' ads and forbids framing (X-Frame-Options: DENY).
function cpWatch(e) {
  const a = e.target.closest("a[data-watch]");
  if (a && CR.cp.d.media && !(e.ctrlKey || e.metaKey || e.shiftKey)) { e.preventDefault(); cpPlay(a); return; }
  if (!a || e.ctrlKey || e.metaKey || e.shiftKey || !window.matchMedia("(min-width: 900px) and (pointer: fine)").matches) return; // phones: a new tab
  const w = Math.min(620, Math.round(screen.availWidth * 0.42)), h = screen.availHeight;
  const win = window.open(a.href, "_blank", `popup,width=${w},height=${h},left=${(screen.availLeft || 0) + screen.availWidth - w},top=${screen.availTop || 0}`);
  if (win) { e.preventDefault(); win.focus(); } // blocked by the browser: the link opens a tab as usual
  document.querySelectorAll(".cp-card.on").forEach((x) => x.classList.remove("on"));
  a.closest(".cp-card")?.classList.add("on");
}
const cpAge = (x) => (x == null ? "–" : x < 1 ? "under a day" : `${x < 10 ? Math.round(x * 10) / 10 : Math.round(x)} days`);
const cpNum = (x) => (x == null ? "–" : x.toLocaleString("en-IN"));
const cpNew = (n) => (n ? `${n.at_least ? "at least " : ""}${cpNum(n.n)}` : "–");

async function crCompetitor(host) {
  const S = CR.cp;
  if (!S.d) {
    if (embedded) S.d = embedded.creative_competitors || null;
    else { const r = await fetch("/api/creative/competitors", { credentials: "same-origin" }); if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `HTTP ${r.status}`); S.d = await r.json(); }
  }
  if (state.tab !== "creative" || !host.isConnected) return;
  if (!S.d) { host.innerHTML = '<section class="card"><p class="na">The preview has no competitor sync.</p></section>'; return; }
  const d = S.d, again = () => crCompetitor(host);
  const up = embedded ? "" : '<label class="cr-up"><input type="file" id="cp-file" accept=".json,application/json"><span>Upload a sync</span></label>';
  const names = d.follow.filter((f) => !f.own).map((f) => f.brand).join(", ");
  const api = d.api && !d.api.api_ok ? `<p class="sub">Tried Meta's own Ad Library API on ${esc((d.api.api_tried_at || "").slice(0, 10))}: ${esc(d.api.api_said || "")}. So the ads come from uploads.</p>` : "";
  const head = `<div class="cr-sync"><p class="sub">${d.synced_at ? `Meta Ad Library, India, as of <b>${esc(d.synced_at.slice(0, 16).replace("T", " "))} IST</b>. The dates picked above don't apply here.` : "No sync yet."}</p>${up}</div><p class="cr-fmsg na" role="alert" id="cp-msg"></p>${api}`;
  if (!d.brands.length) {
    host.innerHTML = `<div class="cr-main">${head}<section class="card"><h2>No competitor ads yet</h2><p>This tab follows ${esc(names)}. In Claude Code, run <b>/sync-competitors</b> and upload the file it gives you here.</p></section></div>`;
  } else {
    const body = { feed: cpFeed, brands: cpBrands, bench: cpBench, gaps: cpGaps }[S.view](d);
    host.innerHTML = `<div class="cr-main">${head}<div class="seg cr-pills" id="cp-view" role="group" aria-label="Competitor views">${CP_VIEWS.map(([k, l]) => `<button type="button" data-v="${k}" aria-pressed="${k === S.view}">${l}</button>`).join("")}</div>${body}</div>`;
  }
  if (!host.dataset.watch) { host.dataset.watch = "1"; host.addEventListener("click", cpWatch); }
  host.querySelector("#cp-file")?.addEventListener("change", async (e) => {
    const f = e.target.files[0], msg = host.querySelector("#cp-msg");
    if (!f) return;
    msg.textContent = "Uploading…";
    try {
      const r = await fetch("/api/creative/competitors/upload", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: f });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `HTTP ${r.status}`);
      S.d = null; await again();
    } catch (x) { msg.textContent = `That didn't upload: ${x.message}`; e.target.value = ""; }
  });
  host.querySelector("#cp-view")?.addEventListener("click", (e) => { const b = e.target.closest("button[data-v]"); if (b) { S.view = b.dataset.v; again(); } });
  for (const [id, k] of [["cp-brand", "brand"], ["cp-state", "state"], ["cp-format", "format"], ["cp-days", "days"], ["cp-sort", "sort"], ["cp-board", "board"], ["cp-one", "one"]]) host.querySelector("#" + id)?.addEventListener("change", (e) => { S[k] = e.target.value; S.limit = 40; again(); });
  host.querySelector("#cp-own")?.addEventListener("change", (e) => { S.own = e.target.checked; again(); });
  host.querySelector("#cp-form")?.addEventListener("submit", (e) => { e.preventDefault(); S.q = e.target.elements.q.value.trim(); S.limit = 40; again(); });
  host.querySelector("#cp-find")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget, out = host.querySelector("#cp-found");
    btn.disabled = true;
    let found = 0, used = 0, left = 0, said = "";
    for (const b of cpTodo(d)) {
      out.textContent = `Looking up ${b.brand}…`;
      try {
        const r = await fetch("/api/creative/competitors/formats", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ page_id: b.page_id }) });
        const x = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(x.detail || `HTTP ${r.status}`);
        found += x.found; used += x.credits; left += x.left;
      } catch (x) { said = `Stopped at ${b.brand}: ${x.message}`; break; }
    }
    S.found = `${said ? `${said} ` : ""}Found the format of ${cpNum(found)} ads for ${used} credit${used === 1 ? "" : "s"}.${left ? ` ${cpNum(left)} weren't in the service's list.` : ""}`;
    S.d = null;
    try { await again(); } catch (x) { out.textContent = `${S.found} Reload the page to see them.`; }
  });
  host.querySelector("#cp-more")?.addEventListener("click", () => { S.limit += 40; again(); });
  host.querySelectorAll("[data-save]").forEach((b) => b.addEventListener("click", () => cpSave(b.dataset.save, again)));
  host.querySelectorAll("[data-brand]").forEach((b) => b.addEventListener("click", () => { S.view = "feed"; S.brand = b.dataset.brand; S.own = true; S.q = b.dataset.q || ""; S.state = "all"; S.format = "all"; S.days = "all"; S.board = ""; again(); }));
}

function cpSave(ad, again) {
  const boards = CR.cp.d.boards || [];
  let d = document.getElementById("cr-drawer");
  if (!d) { d = document.createElement("div"); d.id = "cr-drawer"; document.body.appendChild(d); }
  const close = () => { d.innerHTML = ""; };
  d.innerHTML = `<div class="cr-scrim"></div><div class="cr-detail" role="dialog" aria-label="Save to a board"><button type="button" class="cr-x" aria-label="Close">×</button><h3>Save to a board</h3><p class="sub">Boards are shared with everyone who uses this dashboard.</p>${CR.cp.d.boards_na ? `<p class="na">${esc(CR.cp.d.boards_na)}</p>` : ""}<div class="cr-boards">${boards.map((b) => `<label><input type="checkbox" value="${esc(b.name)}" ${b.ads.includes(ad) ? "checked" : ""}> ${esc(b.name)} <span class="sub">${b.ads.length}</span></label>`).join("")}</div><form class="cr-tagform"><label><span>New board</span><input name="name" maxlength="60" placeholder="e.g. Underarm hooks" required></label><p class="cr-fmsg na" role="alert"></p><div class="cr-fbtn"><button type="submit" class="primary">Create and save</button></div></form></div>`;
  const msg = d.querySelector(".cr-fmsg");
  const put = async (name, on) => { try { CR.cp.d.boards = (await crPost("/api/creative/boards", { name, ad, on })).boards; again(); return true; } catch (e) { msg.textContent = `That didn't save: ${e.message}`; return false; } };
  d.querySelector(".cr-x").addEventListener("click", close);
  d.querySelector(".cr-scrim").addEventListener("click", close);
  d.querySelectorAll(".cr-boards input").forEach((i) => i.addEventListener("change", async () => { if (!(await put(i.value, i.checked))) i.checked = !i.checked; }));
  d.querySelector("form").addEventListener("submit", async (e) => { e.preventDefault(); if (await put(e.target.elements.name.value, true)) close(); });
  d.querySelector(".cr-x").focus({ preventScroll: true });
}

const cpOpt = (rows, cur) => rows.map(([k, l]) => `<option value="${esc(k)}" ${String(k) === String(cur) ? "selected" : ""}>${esc(l)}</option>`).join("");

// brands on show with live ads whose format isn't known
function cpTodo(d) {
  const S = CR.cp;
  return d.follow.filter((b) => d.feed.some((a) => a.brand === b.brand && a.state === "Live" && !a.format && (S.brand === "all" ? S.own || !a.own : a.brand === S.brand)));
}
// Meta's own Ad Library, already filtered to one brand's live videos or images (it has no carousel filter)
function cpByFormat(d) {
  const S = CR.cp, on = d.follow.filter((b) => (S.brand === "all" ? S.own || !b.own : b.brand === S.brand));
  const url = (b, m) => `https://www.facebook.com/ads/library/?active_status=active&ad_type=all&country=IN&media_type=${m}&search_type=page&view_all_page_id=${encodeURIComponent(b.page_id)}`;
  const link = (b, m, l) => `<a href="${esc(url(b, m))}" target="_blank" rel="noopener noreferrer" aria-label="${esc(`${b.brand}: ${l.toLowerCase()} in Meta's Ad Library`)}">${l}</a>`;
  return on.length ? `<div class="cp-fmt"><span class="sub">By format, in Meta's Ad Library:</span>${on.map((b) => `<span><b>${esc(b.brand)}</b> ${link(b, "video", "Videos")} · ${link(b, "image", "Images")}</span>`).join("")}</div>` : "";
}
function cpFeed(d) {
  const S = CR.cp, boards = d.boards || [], board = boards.find((b) => b.id === S.board);
  if (!board) S.board = "";
  const same = {};
  for (const a of d.feed) if (a.title && a.state === "Live") { const k = a.brand + "\n" + a.title.toLowerCase(); same[k] = (same[k] || 0) + 1; }
  const terms = S.q.toLowerCase().split(",").map((x) => x.trim()).filter(Boolean);
  const now = new Date(d.synced_at).getTime();
  let list = d.feed.filter((a) => (board ? board.ads.includes(a.id) : (S.brand === "all" ? S.own || !a.own : a.brand === S.brand))
    && (S.state === "all" || a.state === S.state) && (S.days === "all" || now - new Date(a.start).getTime() <= Number(S.days) * 864e5)
    && (!terms.length || terms.some((t) => `${a.brand} ${a.title} ${a.body || ""}`.toLowerCase().includes(t))));
  const nf = {}; // the formats on offer count the ads the other filters leave
  for (const a of list) { const f = a.format || "Not known yet"; nf[f] = (nf[f] || 0) + 1; }
  const fmts = ["Video", "Image", "Carousel", "Catalogue", "Other", "Not known yet"].filter((f) => nf[f] || f === S.format || ["Video", "Image", "Carousel"].includes(f));
  const every = list.length;
  if (S.format !== "all") list = list.filter((a) => (a.format || "Not known yet") === S.format);
  const todo = cpTodo(d);
  const unknown = d.feed.filter((a) => a.state === "Live" && !a.format && todo.some((b) => b.brand === a.brand)).length;
  const by = { long: (a, b) => (b.days ?? -1) - (a.days ?? -1) || (a.start < b.start ? -1 : 1), new: (a, b) => (a.start < b.start ? 1 : -1), brand: (a, b) => a.brand.localeCompare(b.brand) || (a.start < b.start ? 1 : -1) };
  list.sort(by[S.sort]);
  const card = (a) => { const n = same[a.brand + "\n" + (a.title || "").toLowerCase()] || 0, saved = boards.some((b) => b.ads.includes(a.id)); return `<article class="cr-card cp-card">${a.thumb ? `<a href="${cpLib(a.id)}" data-watch target="_blank" rel="noopener noreferrer" class="cr-media cp-pic" aria-label="Watch ad"><img class="cr-thumb" loading="lazy" alt="" src="${esc(a.thumb)}">${a.format === "Video" ? '<span class="cr-play" aria-hidden="true"><svg viewBox="0 0 24 24" width="22" height="22"><path d="M8 5v14l11-7z" fill="currentColor"/></svg></span>' : ""}</a>` : ""}<div class="cr-cb"><div class="cr-badges"><span class="cp-dot ${a.state === "Live" ? "on" : ""}"></span><b>${esc(a.brand)}</b><span class="sub">${esc(a.state)}</span>${a.format ? `<span class="cr-stage">${esc(a.format)}</span>` : ""}</div><p class="cp-title">${a.title ? esc(a.title) : '<span class="sub">No headline (Meta gives none for this ad)</span>'}</p>${a.body ? `<p class="sub cp-body">${esc(a.body)}</p>` : ""}<p class="sub">${a.days == null ? "Run time not known" : a.days < 1 ? "Running under a day" : `Seen running ${a.days} day${a.days === 1 ? "" : "s"}`} · since ${crDate(a.start)}${a.domain ? ` · ${esc(a.domain)}` : ""}${n > 1 ? `<br>${n} live ads with this headline` : ""}</p><div class="cr-cfoot"><a href="${cpLib(a.id)}" data-watch target="_blank" rel="noopener noreferrer" class="cp-watch">▶ Watch ad</a>${embedded ? "" : `<button type="button" class="cr-link" data-save="${esc(a.id)}">${saved ? "★ Saved" : "☆ Save"}</button>`}</div></div></article>`; };
  const bar = `<div class="cp-bar"><label class="cr-sel">Brand <select id="cp-brand">${cpOpt([["all", "All"], ...d.brands.map((b) => [b.brand, b.brand])], S.brand)}</select></label><label class="cr-sel">Status <select id="cp-state">${cpOpt([["all", "All"], ["Live", "Live"], ["Stopped", "Stopped"], ["Not seen since", "Not seen since"]], S.state)}</select></label>${d.media ? `<label class="cr-sel">Format <select id="cp-format">${cpOpt([["all", `All (${cpNum(every)})`], ...fmts.map((f) => [f, `${f} (${cpNum(nf[f] || 0)})`])], S.format)}</select></label>` : ""}<label class="cr-sel">Launched in <select id="cp-days">${cpOpt([["all", "Any time"], ["1", "Last day"], ["7", "Last 7 days"], ["30", "Last 30 days"]], S.days)}</select></label><label class="cr-sel">Sort <select id="cp-sort">${cpOpt([["long", "Longest running"], ["new", "Newest"], ["brand", "Brand"]], S.sort)}</select></label>${boards.length ? `<label class="cr-sel">Board <select id="cp-board">${cpOpt([["", "None"], ...boards.map((b) => [b.id, `${b.name} (${b.ads.length})`])], S.board)}</select></label>` : ""}<label class="cp-chk"><input type="checkbox" id="cp-own" ${S.own ? "checked" : ""}> Include Asaya</label><form id="cp-form" class="cp-q"><input name="q" value="${esc(S.q)}" placeholder="Search: tan, underarm" aria-label="Search brand and headline; commas mean or"><button type="submit">Search</button></form></div>`;
  return bar + `<p class="sub">${cpNum(list.length)} ads. Each sync lists a brand's newest 50 live ads, so older ones appear only as syncs add up. ${d.media ? "Watch ad plays the video here." : "Meta doesn't share the picture or video, so Watch ad opens it on Meta's own page."}</p>${S.found ? `<p class="sub" role="status">${esc(S.found)}</p>` : ""}${!d.media ? cpByFormat(d) : !unknown || embedded ? "" : `<p class="cp-find"><button type="button" id="cp-find">Find the format of ${cpNum(unknown)} ads</button> <span class="sub" id="cp-found">Video, image or carousel, with pictures. Uses at most ${d.format_credits * todo.length} credits (${d.format_credits} a brand).</span></p>`}<div class="cr-grid">${list.slice(0, S.limit).map(card).join("") || '<p class="na">No ads match.</p>'}</div>${list.length > S.limit ? `<p><button type="button" class="cr-link" id="cp-more">Show more (${cpNum(list.length - S.limit)} left)</button></p>` : ""}`;
}

const cpPulse = (b) => { const p = b.pulse; return `<div class="cr-tot"><span class="sub">Competitive pulse</span><b>${p.score == null ? "–" : `${p.score}<span class="sub"> / 100</span>`}</b></div><details class="sub"><summary>What it is made of</summary><ul class="notes">${p.parts.map((x) => `<li>${CP_PART[x.part]} (${Math.round(x.weight * 100)}%): ${x.score == null ? "no data yet, left out" : `${Math.round(x.score)}`}</li>`).join("")}</ul><p>50 is the followed brands' median. Parts without data are dropped and the rest re-weighted, so this score rests on ${Math.round(p.weight * 100)}% of the full recipe.</p></details>`; };

function cpBrands(d) {
  const S = CR.cp, b = d.brands.find((x) => x.brand === S.one) || d.brands[0];
  const stat = (l, v, s) => `<div class="cr-tot"><span class="sub">${l}</span><b>${v}</b>${s ? `<span class="sub">${s}</span>` : ""}</div>`;
  const sv = (n) => { const x = b.survival[n]; return stat(`Still live after ${n} days`, crPct(x.share), x.share == null ? `${x.known} of ${d.min_fates} ads needed` : `${x.known} ads`); };
  const th = d.themes.filter((t) => b.themes[t.term]).map((t) => ({ ...t, ...b.themes[t.term] })).sort((x, y) => y.total - x.total);
  return `<label class="cr-sel">Brand <select id="cp-one">${cpOpt(d.brands.map((x) => [x.brand, x.brand]), b.brand)}</select></label>
    ${rgSec(esc(b.brand), esc(b.page), `<div class="cr-tots">${stat("Live ads", cpNum(b.live), b.live_before ? `${cpNum(b.live_before.live)} on ${crDate(b.live_before.at)}` : "")}${stat("New a day", b.pace == null ? "–" : `~${b.pace < 10 ? b.pace.toFixed(1) : Math.round(b.pace)}`, b.span_days ? `newest ${b.listed} span ${cpAge(b.span_days)}` : "")}${stat("Typical ad life", b.life == null ? "–" : `~${cpAge(b.life)}`, "estimate")}${stat("New in 7 days", cpNew(b.new["7"]))}${stat("New in 14 days", cpNew(b.new["14"]))}${sv("14")}${sv("30")}${cpPulse(b)}</div>
      <p class="legend-note">Typical ad life = live ads ÷ new ads a day, if the number live is steady. Stopped ads are only known once two syncs overlap (${cpNum(b.stopped_seen)} seen so far).</p><p><button type="button" class="cr-link" data-brand="${esc(b.brand)}">View its ads →</button></p>`, { comp: "creative-cp-brand" })}
    <div class="cr-elgrid">${rgSec("Headlines", `on its newest ${b.listed} live ads${b.no_headline ? `; ${b.no_headline} have none` : ""}`, crGridTable(["Headline", "Ads", ""], b.headlines.map((h) => `<tr><td class="text">${esc(h.title)}</td><td>${h.ads}</td><td><a href="${cpLib(h.ids[0])}" data-watch target="_blank" rel="noopener noreferrer">See one</a></td></tr>`).join(""), "None of its newest ads has a headline."), { comp: "creative-cp-heads" })}
    ${rgSec("Themes", "live ads that Meta's search finds for each word", crGridTable(["Theme", "Live ads", "Share of live"], th.map((t) => `<tr><td class="text">${esc(t.label)}</td><td>${cpNum(t.total)}</td><td>${crPct(t.share)}</td></tr>`).join(""), "The last sync has no theme counts."), { comp: "creative-cp-themes" })}</div>
    <p class="legend-note">Not shown, because Meta's search doesn't give it: format, video length, button, landing page, partnership label.</p>`;
}

function cpBench(d) {
  const bs = [...d.brands].sort((a, b) => b.own - a.own || (b.live || 0) - (a.live || 0));
  const row = (l, f) => `<tr><td class="text">${l}</td>${bs.map((b) => `<td class="${b.own ? "cp-own" : ""}">${f(b)}</td>`).join("")}</tr>`;
  const rows = row("Competitive pulse", (b) => b.pulse.score ?? "–") + row("Live ads", (b) => cpNum(b.live)) + row("New ads a day (est.)", (b) => (b.pace == null ? "–" : `~${b.pace < 10 ? b.pace.toFixed(1) : Math.round(b.pace)}`)) + row("Typical ad life (est.)", (b) => (b.life == null ? "–" : cpAge(b.life))) + row("New in 7 days", (b) => cpNew(b.new["7"])) + row("Still live after 14 days", (b) => crPct(b.survival["14"].share)) + row("Still live after 30 days", (b) => crPct(b.survival["30"].share))
    + d.themes.filter((t) => bs.some((b) => b.themes[t.term])).map((t) => row(`${esc(t.label)}: share of live ads`, (b) => (b.themes[t.term] ? `${crPct(b.themes[t.term].share)}<br><span class="sub">${cpNum(b.themes[t.term].total)}</span>` : "–"))).join("");
  return rgSec("Asaya against the brands we follow", "live ads in India", crGridTable(["", ...bs.map((b) => esc(b.brand))], rows, "") + `<p class="legend-note">A brand's live count says how much it runs, not how well: Meta shows no spend or results for these ads. Theme shares can add up to more than 100%, since one ad can mention several.</p>`, { comp: "creative-cp-bench" });
}

function cpGaps(d) {
  const cls = { Gap: "q-bleed", Thin: "q-learn", Covered: "q-win", "Only Asaya": "q-scale", "Nobody runs it": "q-nd" };
  const rows = d.gaps.map((r) => `<tr><td class="text"><b>${esc(r.label)}</b><br><span class="sub">${esc(r.group_label)}</span></td><td>${r.verdict ? `<span class="cr-q ${cls[r.verdict]}">${r.verdict}</span>` : "–"}</td><td>${r.ours ? `${cpNum(r.ours.total)}<br><span class="sub">${crPct(r.ours.share)}</span>` : "–"}</td><td>${crPct(r.share)}<br><span class="sub">${r.running} of ${r.brands.length} brands</span></td><td class="text">${r.brands.filter((b) => b.total).map((b) => `<button type="button" class="cr-link" data-brand="${esc(b.brand)}">${esc(b.brand)}</button> ${cpNum(b.total)}`).join(", ") || "–"}</td><td class="text">${r.examples.slice(0, 3).map((e) => `<a href="${cpLib(e.id)}" data-watch target="_blank" rel="noopener noreferrer">${esc(e.brand)}</a>`).join(", ") || "–"}</td></tr>`).join("");
  return rgSec("What they run and Asaya doesn't", "live ads mentioning each theme", crGridTable(["Theme", "", "Asaya", "Their average share", "<Who", "<Example"], rows, "The last sync has no theme counts."), { comp: "creative-cp-gaps" })
    + `<p class="legend-note">Gap: at least one brand runs it and Asaya has no live ad for it. Thin: Asaya's share is under half of theirs. Counts come from Meta's own search over the ad's text, which also matches related words, so open the examples before acting on one.</p>`;
}

function crCompHealth(P) {
  const x = P.competitors;
  if (!x || !x.synced_at) return '<div class="ck"><span class="spill late"><i></i>No competitor sync yet</span><span class="why">Run /sync-competitors in Claude Code and upload the file on Creative › Competitor.</span></div>';
  const age = Math.floor((Date.now() - new Date(x.synced_at).getTime()) / 864e5);
  return `<div class="ck"><span class="spill ${age > 7 ? "late" : "ok"}"><i></i>Competitor ads ${age > 7 ? `are ${age} days old` : "OK"}</span><span class="why">last sync ${esc(x.synced_at.slice(0, 16).replace("T", " "))} IST.${x.api_said && !x.api_ok ? ` Meta's Ad Library API: ${esc(x.api_said)}.` : ""}</span></div>`;
}
