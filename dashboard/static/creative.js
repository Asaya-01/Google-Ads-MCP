// ---------------------------------------------------------------- creative
/* The Creative tab (behind features.creative). Overview: the format table,
   each creative's quadrant (Winner / Scale / Bleeding / Retire, plus Learning
   and Not enough data) in a grid, a table or a scatter, a dimension pivot and
   saved Custom Reports. The server sums the days and places the quadrants
   (/api/creative/view, app/creative/engine.py); this file only draws. */
const CR = {
  acct: null, unit: "all", group: "creative", view: "grid", quad: "all", sort: "spend", desc: true,
  ungated: false, filters: [{ f: "spend", op: ">", v: 1 }], pivot: "sku", fcols: null, reports: null,
  report: null, cache: new Map(), entered: false, page: null, v: null, limit: 60,
  tg: null, el: { media: "Video", section: "mix", metric: null }, aud: { metric: null, ckey: null }, // creative_elements.js
};
const CR_SUBS = [["overview", "Overview"], ["elemental", "Elemental"], ["audience", "Audience"], ["decay", "Launch Decay"], ["competitor", "Competitor"]];
const CR_QUADS = ["Winner", "Scale", "Bleeding", "Retire", "Learning", "Not enough data"];
const CR_QCLS = { Winner: "q-win", Scale: "q-scale", Bleeding: "q-bleed", Retire: "q-retire", Learning: "q-learn", "Not enough data": "q-nd" };
// label, format, direction (higher | lower | neutral)
const CR_M = {
  spend: ["Spend", "currency", "neutral"], imp: ["Impressions", "count", "neutral"], val: ["Revenue", "currency", "higher"],
  pur: ["Purchases", "count", "higher"], roas: ["ROAS", "ratio", "higher"], cpa: ["CPA", "currency", "lower"],
  aov: ["AOV", "currency", "higher"], ctr: ["CTR", "percent", "higher"], cvr: ["Conversion rate", "percent", "higher"],
  cpm: ["CPM", "currency", "lower"], cpatc: ["Cost per ATC", "currency", "lower"], cplpv: ["Cost per LPV", "currency", "lower"],
  cpthru: ["Cost per ThruPlay", "currency2", "lower"], hook: ["Hook rate", "percent", "higher"], hold: ["Hold rate", "percent", "higher"],
  avg_watch: ["Avg watch (s)", "decimal1", "higher"], freq: ["Frequency (7d)", "decimal", "neutral"], results: ["Results", "count", "higher"],
  cpr: ["Cost per result", "currency", "lower"], atc: ["Add to carts", "count", "higher"], lpv: ["Landing page views", "count", "higher"],
  thru: ["ThruPlays", "count", "higher"], creatives: ["Creatives", "count", "neutral"], ads: ["Ads", "count", "neutral"], share: ["Spend %", "percent", "neutral"],
};
const CR_FCOLS = ["creatives", "ads", "spend", "share", "imp", "ctr", "roas", "val", "pur", "cpa", "aov", "cvr", "cpm"];
// Top Funnel is never judged on ROAS: its format table shows the cost per result of each goal
const CR_FCOLS_TF = ["creatives", "ads", "spend", "share", "imp", "ctr", "cpm", "atc", "cpatc", "lpv", "cplpv", "thru", "cpthru"];
const CR_PIVOTS = [["sku", "Hero product"], ["creator", "Creator"], ["concept", "Angle"], ["language", "Language"], ["geo", "Geo"], ["offer", "Offer"], ["format", "Format"], ["stage", "Stage"], ["t:category", "Category"], ["t:format", "Creative format"], ["t:hook", "Hook"], ["t:structure", "Structure"], ["t:claim", "Claim"], ["t:zone", "Body zone"], ["t:offer", "Offer type"], ["t:cta", "CTA"]];
const CR_FILTER_FIELDS = [["spend", "Spend", "num"], ["imp", "Impressions", "num"], ["pur", "Purchases", "num"], ["roas", "ROAS", "num"], ["ctr", "CTR %", "num"], ["hook", "Hook rate %", "num"], ["name", "Name", "text"], ["campaign", "Campaign", "text"]];

const crFmt = (k, v, compact) => mFormat((CR_M[k] || [k, "count"])[1], v, compact) ?? "–";
const crDelta = (k, cur, prev) => (prev == null || cur == null || !prev ? '<span class="flat">–</span>' : mDeltaHtml(k, cur / prev - 1, { dir: (CR_M[k] || [])[2] || "neutral" }));
const crSave = () => { try { localStorage.setItem("cr.view", JSON.stringify({ view: CR.view, fcols: CR.fcols, pivot: CR.pivot })); } catch (e) { /* private window */ } };
(() => { try { const s = JSON.parse(localStorage.getItem("cr.view") || "null"); if (s) Object.assign(CR, { view: s.view || CR.view, fcols: s.fcols || null, pivot: s.pivot || CR.pivot }); } catch (e) { /* none */ } })();

// "1d_view_7d_click_1d_ev" -> "7-day click, 1-day view, 1-day engaged view"
function crAttr(code) {
  if (!code) return null;
  const words = { click: "click", view: "view", ev: "engaged view" };
  const parts = (code.match(/\d+d_[a-z]+/g) || []).map((t) => { const [n, k] = t.split("_"); return [k, `${n.replace("d", "")}-day ${words[k] || k}`]; });
  const order = { click: 0, view: 1, ev: 2 };
  return parts.sort((a, b) => (order[a[0]] ?? 9) - (order[b[0]] ?? 9)).map((p) => p[1]).join(", ") || code;
}

function crIndex(P) {
  if (P._ix) return P._ix;
  const ad = new Map(P.ads.map((a) => [a.id, a]));
  P._ix = { ad };
  return P._ix;
}

// what an item (a creative or an ad) is called, its ads, tags and thumbnail
function crInfo(it) {
  const P = CR.page, { ad } = crIndex(P);
  const top = ad.get(it.top_ad) || ad.get(it.key) || {};
  const ckey = CR.v.group_by === "ad" ? top.ckey : it.key;
  const c = P.creatives[ckey] || {};
  const name = CR.v.group_by === "ad" ? top.name : c.name || top.name || it.key;
  return { top, c, ckey, name: name || "(no name)", camps: [...new Set(it.ads.map((a) => (ad.get(a) || {}).campaign).filter(Boolean))] };
}
const crTag = (it, dim) => {
  const { top, c, ckey } = crInfo(it);
  if (dim.startsWith("t:")) return crTagOf(ckey, dim.slice(2))[0];
  const t = top.tags || {};
  switch (dim) {
    case "sku": return top.sku_label || "Other";
    case "creator": return t.creator || "No creator";
    case "concept": return (t.concepts || [])[0] || "No angle";
    case "language": return t.language || "Not tagged";
    case "geo": return t.geo || "Not tagged";
    case "offer": return top.offer || "Not tagged";
    case "format": return c.format || top.format || "Unknown";
    case "stage": return top.stage || "–";
    default: return "–";
  }
};

function crUnitsOf(acct) {
  const V = CR.v;
  return Object.values(V.units).filter((u) => u.account === acct).sort((a, b) => crUnitOrder(a, b) || b.totals.spend - a.totals.spend);
}
// stages in funnel order; Top Funnel campaigns by spend
const CR_STAGES = ["TOF", "MOF", "BOF", "Catalog"];
const crStagePos = (u) => { const i = u.goal ? -1 : CR_STAGES.indexOf(u.stage); return i < 0 ? 9 : i; };
const crUnitOrder = (a, b) => crStagePos(a) - crStagePos(b);
const crUnitShort = (u) => (u.goal ? u.goal.toUpperCase() : u.stage || u.label);
// the stage picker: buttons for the few stages, a list for Top Funnel's many campaigns
function crUnitSel(units, dis = false) {
  if (units.length > 1 && units.length <= 5 && units.every((u) => !u.goal)) return `<div class="seg" id="cr-unit" role="group" aria-label="Stage">${[["all", "All stages"], ...units.map((u) => [u.key, u.label])].map(([k, l]) => `<button type="button" data-u="${esc(k)}" aria-pressed="${k === CR.unit}" ${dis ? "disabled" : ""}>${esc(l)}</button>`).join("")}</div>`;
  return `<label class="cr-sel">Stage <select id="cr-unit" ${dis ? "disabled" : ""}><option value="all">All ${units.length > 1 ? `(${units.length})` : ""}</option>${units.map((u) => `<option value="${esc(u.key)}" ${u.key === CR.unit ? "selected" : ""}>${esc(u.label)}${u.goal ? ` (${u.goal.toUpperCase()})` : ""}</option>`).join("")}</select></label>`;
}
function crUnitBind(host, pick) {
  const el = host.querySelector("#cr-unit");
  if (!el) return;
  if (el.tagName === "SELECT") el.addEventListener("change", () => pick(el.value));
  else el.addEventListener("click", (ev) => { const b = ev.target.closest("button[data-u]"); if (b && b.dataset.u !== CR.unit) pick(b.dataset.u); });
}

// ---- one creative over all the stages it runs in: sums of its stage lines, never averages of their rates
const CR_RES = { atc: "atc", lpv: "lpv", thruplay: "thru" };
function crDerive(s, goal) {
  const d = (a, b) => (b ? a / b : null), res = goal ? s[CR_RES[goal]] || 0 : null;
  return { roas: d(s.val, s.spend), cpa: d(s.spend, s.pur), aov: d(s.val, s.pur), ctr: d(s.link, s.imp), cpm: d(s.spend * 1000, s.imp), cvr: d(s.pur, s.link), cpatc: d(s.spend, s.atc), cplpv: d(s.spend, s.lpv), cpthru: d(s.spend, s.thru), hook: d(s.v3s, s.imp), hold: d(s.thru, s.v3s), avg_watch: d(s.watch, s.plays), results: res, cpr: goal ? d(s.spend, res) : null };
}
const crSum = (list) => { const t = {}; for (const s of list) for (const [k, v] of Object.entries(s)) t[k] = (t[k] || 0) + v; return t; };
function crMerged(acct) {
  const V = CR.v;
  V._merged = V._merged || {};
  if (V._merged[acct]) return V._merged[acct];
  const by = new Map(), gone = new Map(), of = (m, k) => { if (!m.has(k)) m.set(k, []); return m.get(k); };
  for (const it of V.items) if (V.units[it.unit].account === acct) of(by, it.key).push(it);
  // stages that ran only in the comparison dates still count in its total then
  for (const x of V.prev_only || []) if ((V.units[x.unit] || CR.page.units[x.unit] || {}).account === acct) of(gone, x.key).push(x.s);
  const out = new Map();
  for (const [key, list] of by) {
    const before = gone.get(key) || [];
    if (list.length + before.length < 2) { out.set(key, list[0]); continue; }
    const parts = [...list].sort((a, b) => crUnitOrder(V.units[a.unit], V.units[b.unit]) || b.s.spend - a.s.spend);
    const top = parts.reduce((a, b) => (b.s.spend > a.s.spend ? b : a)), goals = new Set(parts.map((p) => V.units[p.unit].goal || ""));
    const goal = goals.size === 1 ? [...goals][0] || null : null, s = crSum(parts.map((p) => p.s));
    const prev = [...parts.map((p) => p.ps).filter(Boolean), ...before], ps = prev.length ? crSum(prev) : null;
    const days = parts.map((p) => p.daily).filter(Boolean), launches = parts.map((p) => p.launch).filter(Boolean).sort();
    out.set(key, {
      key, unit: "all", acct, parts, s, ps, m: crDerive(s, goal), pm: ps ? crDerive(ps, goal) : null, goal, mixed: goals.size > 1,
      launch: launches[0] || null, learning: parts.every((p) => p.learning), eligible: parts.some((p) => p.eligible && !p.learning), freq: top.freq, top_ad: top.top_ad, ads: parts.flatMap((p) => p.ads),
      fatigue: [...new Set(parts.flatMap((p) => (p.fatigue || []).map((f) => `${crUnitShort(V.units[p.unit])} ${f}`)))],
      daily: days.length ? { spend: days[0].spend.map((_, i) => days.reduce((t, d) => t + d.spend[i], 0)) } : null,
    });
  }
  return (V._merged[acct] = out);
}
// the group an item is shown in; a merged one stands for all its stages
const crU = (it) => (it.parts ? { account: it.acct, account_label: CR.page.accounts[it.acct].label, label: it.parts.map((p) => crUnitShort(CR.v.units[p.unit])).filter((x, i, a) => a.indexOf(x) === i).join(" + "), goal: it.goal, metric: it.mixed ? null : it.goal ? "cpr" : "roas" } : CR.v.units[it.unit]);
const crIsIn = (it, q) => (it.parts ? it.parts.some((p) => p.quadrant === q) : it.quadrant === q);
const crFind = (key, unit) => (unit === "all" ? crMerged(CR.acct).get(key) : CR.v.items.find((x) => x.key === key && x.unit === unit));
const crMetricOf = (u) => (u.metric === "cpr" ? "cpr" : u.metric === null ? null : "roas"); // null: campaigns with different goals have no shared measure

function crPass(it) {
  const { name, camps } = crInfo(it);
  for (const f of CR.filters) {
    let x;
    if (f.f.startsWith("t:")) { if (crTag(it, f.f) !== f.v) return false; continue; }
    if (f.f === "name") x = [name, ...it.ads.map((a) => (crIndex(CR.page).ad.get(a) || {}).name || "")].join(" | ");
    else if (f.f === "campaign") x = camps.join(" | ");
    else if (f.f === "ctr" || f.f === "hook") x = it.m[f.f] == null ? null : it.m[f.f] * 100;
    else if (f.f === "roas") x = it.m.roas;
    else x = it.s[f.f];
    const v = f.v;
    if (f.op === ">" && !(x != null && x > Number(v))) return false;
    if (f.op === "<" && !(x != null && x < Number(v))) return false;
    if (f.op === "contains" && !String(x || "").toLowerCase().includes(String(v).toLowerCase())) return false;
    if (f.op === "!contains" && String(x || "").toLowerCase().includes(String(v).toLowerCase())) return false;
  }
  return true;
}

function crItems(acct, unitKey) {
  const V = CR.v;
  let list = (unitKey === "all" ? [...crMerged(acct).values()] : V.items.filter((it) => it.unit === unitKey)).filter(crPass);
  const total = list.length, several = list.some((it) => it.parts);
  const counts = Object.fromEntries(CR_QUADS.map((q) => [q, list.filter((it) => crIsIn(it, q)).length]));
  if (CR.quad !== "all") list = list.filter((it) => crIsIn(it, CR.quad));
  const ratio = ["roas", "cpa", "cpr", "ctr", "hook"].includes(CR.sort);
  if (ratio && !CR.ungated) list = list.filter((it) => it.eligible && !it.learning);
  const key = (it) => (CR.sort === "freq" ? it.freq : CR.sort === "launch" ? it.launch || "" : CR.sort in it.m ? it.m[CR.sort] : it.s[CR.sort]);
  list.sort((a, b) => { const x = key(a), y = key(b); if (x == null && y == null) return 0; if (x == null) return 1; if (y == null) return -1; return (x < y ? -1 : x > y ? 1 : 0) * (CR.desc ? -1 : 1); });
  return { list, counts, total, several };
}

async function crFetchView(g, group = CR.group) {
  const key = `${group}|${g.cur.join(",")}|${(g.prev || []).join(",")}`;
  if (CR.cache.has(key)) return CR.cache.get(key);
  let v;
  if (embedded) {
    const all = embedded.creative_views || {};
    v = all[key] || Object.entries(all).find(([k]) => k.startsWith(`${group}|${g.cur.join(",")}|`))?.[1];
    if (!v) {
      const first = Object.entries(all).find(([k]) => k.startsWith(`${group}|`));
      if (!first) throw new Error("the preview has no Creative data");
      v = { ...first[1], preview_note: `The preview carries only the last 7, 14 and 30 days of its data; showing ${first[1].cur_days[0]} to ${first[1].cur_days[first[1].cur_days.length - 1]}.` };
    }
  } else {
    const r = await fetch("/api/creative/view", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ cur_days: g.cur, prev_days: g.prev || [], group_by: group }) });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `HTTP ${r.status}`);
    v = await r.json();
  }
  if (CR.cache.size > 20) CR.cache.clear();
  CR.cache.set(key, v);
  return v;
}

// ---------------------------------------------------------------- reports
async function crReportsLoad() {
  if (embedded) { CR.reports = []; return; }
  try {
    const r = await fetch("/api/creative/reports", { credentials: "same-origin" });
    CR.reports = r.ok ? (await r.json()).reports : [];
    CR.reportsNa = r.ok ? null : `Saved reports are unavailable (HTTP ${r.status}).`;
  } catch (e) { CR.reports = []; CR.reportsNa = `Saved reports are unavailable: ${e.message}`; }
}
const crSettings = () => ({ acct: CR.acct, unit: CR.unit, group: CR.group, view: CR.view, quad: CR.quad, sort: CR.sort, desc: CR.desc, ungated: CR.ungated, filters: CR.filters, pivot: CR.pivot, fcols: CR.fcols });
function crApply(s) {
  if (!s) return;
  for (const k of ["acct", "unit", "group", "view", "quad", "sort", "desc", "ungated", "pivot", "fcols"]) if (s[k] !== undefined) CR[k] = s[k];
  if (Array.isArray(s.filters)) CR.filters = s.filters.filter((f) => f && typeof f.f === "string");
}
async function crReportCall(method, path, body) {
  const r = await fetch(path, { method, credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `HTTP ${r.status}`);
  return r.json();
}
function crReportsHtml() {
  const list = CR.reports || [];
  const rows = list.map((r) => `<li class="${CR.report === r.id ? "on" : ""}"><button type="button" class="cr-star" data-rstar="${esc(r.id)}" aria-pressed="${r.starred}" title="${r.starred ? "Unstar" : "Star"}">${r.starred ? "★" : "☆"}</button><button type="button" class="cr-rname" data-ropen="${esc(r.id)}" title="Owner: ${esc(r.owner || "")}">${esc(r.name)}</button><span class="cr-ract"><button type="button" data-rlink="${esc(r.id)}" title="Copy a share link">Link</button><button type="button" data-rren="${esc(r.id)}">Rename</button><button type="button" data-rdel="${esc(r.id)}">Delete</button></span></li>`).join("");
  return `<details class="cr-reports" ${CR.report || list.length ? "open" : ""}><summary>Custom Reports${list.length ? ` <span class="sub">${list.length}</span>` : ""}</summary>
    ${CR.reportsNa ? `<p class="na">${esc(CR.reportsNa)}</p>` : ""}
    <ul>${rows || '<li class="sub">No saved reports yet.</li>'}</ul>
    ${embedded ? '<p class="sub">Saving reports works on the live dashboard.</p>' : `<div class="cr-rsave"><button type="button" id="cr-rnew">+ Save this view</button>${CR.report ? '<button type="button" id="cr-rupd">Update this report</button>' : ""}</div>`}
    <p class="sub">A report keeps the account, stage, grouping, view, filters and sort; the dates stay the ones in the bar.</p></details>`;
}
function crReportsBind(again) {
  const host = document.querySelector(".cr-reports");
  if (!host) return;
  host.addEventListener("click", async (ev) => {
    const b = ev.target.closest("button");
    if (!b) return;
    try {
      if (b.id === "cr-rnew") {
        const name = prompt("Name this report");
        if (!name) return;
        const r = await crReportCall("POST", "/api/creative/reports", { name, settings: crSettings() });
        CR.report = r.id;
      } else if (b.id === "cr-rupd") {
        await crReportCall("PATCH", `/api/creative/reports/${encodeURIComponent(CR.report)}`, { settings: crSettings() });
      } else if (b.dataset.ropen) {
        const r = (CR.reports || []).find((x) => x.id === b.dataset.ropen);
        if (r) { CR.report = r.id; crApply(r.settings); history.replaceState(null, "", `#creative?report=${encodeURIComponent(r.id)}`); }
        again(); return;
      } else if (b.dataset.rstar) {
        await crReportCall("PATCH", `/api/creative/reports/${encodeURIComponent(b.dataset.rstar)}`, { star: b.getAttribute("aria-pressed") !== "true" });
      } else if (b.dataset.rren) {
        const name = prompt("New name");
        if (!name) return;
        await crReportCall("PATCH", `/api/creative/reports/${encodeURIComponent(b.dataset.rren)}`, { name });
      } else if (b.dataset.rdel) {
        if (!confirm("Delete this report for everyone?")) return;
        await crReportCall("DELETE", `/api/creative/reports/${encodeURIComponent(b.dataset.rdel)}`);
        if (CR.report === b.dataset.rdel) CR.report = null;
      } else if (b.dataset.rlink) {
        const url = `${location.origin}${location.pathname}#creative?report=${encodeURIComponent(b.dataset.rlink)}`;
        try { await navigator.clipboard.writeText(url); b.textContent = "Copied"; } catch (e) { prompt("Share link", url); }
        return;
      } else return;
      await crReportsLoad();
      again();
    } catch (e) { alert(`That didn't save: ${e.message}`); }
  });
}

// ---------------------------------------------------------------- pieces
function crSpark(vals, w = 90, h = 22) {
  const v = (vals || []).map((x) => x || 0);
  if (v.length < 2) return "";
  const max = Math.max(...v) || 1, step = w / (v.length - 1);
  const pts = v.map((x, i) => `${(i * step).toFixed(1)},${(h - 2 - (x / max) * (h - 4)).toFixed(1)}`).join(" ");
  return `<svg class="cr-spark" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" aria-hidden="true"><polyline points="${pts}" fill="none" stroke="currentColor" stroke-width="1.5"/></svg>`;
}
const CR_FLAME = '<svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true"><path fill="currentColor" d="M8 1c.5 2.4 3.5 3.8 3.5 7.3A3.5 3.5 0 0 1 8 12a3.5 3.5 0 0 1-3.5-3.7c0-1.3.6-2.2 1.3-3 .1 1.1.6 1.8 1.3 2.1C6.8 5.2 7.4 3 8 1zm0 15a5 5 0 0 1-5-5c0-.6.1-1.1.3-1.6A4.6 4.6 0 0 0 8 13.5a4.6 4.6 0 0 0 4.7-4.1c.2.5.3 1 .3 1.6a5 5 0 0 1-5 5z"/></svg>';
const crQBadge = (it) => (it.parts ? it.parts.slice(0, 4).map((p) => `<span class="cr-q ${CR_QCLS[p.quadrant]}" title="${esc(crWhy(p))}">${esc(crUnitShort(CR.v.units[p.unit]))} · ${esc(p.quadrant)}</span>`).join("") + (it.parts.length > 4 ? `<span class="cr-q q-nd">+${it.parts.length - 4}</span>` : "") : `<span class="cr-q ${CR_QCLS[it.quadrant]}" title="${esc(crWhy(it))}">${esc(it.quadrant)}${it.sub ? ` · ${esc(it.sub)}` : ""}</span>`);
const crFlame = (it) => (it.fatigue && it.fatigue.length ? `<span class="cr-fat" title="Fatigue: frequency ${crFmt("freq", it.freq)} and ${esc(it.fatigue.join(", "))}">${CR_FLAME} Fatigue</span>` : "");
function crWhy(it) {
  const u = CR.v.units[it.unit], k = crMetricOf(u);
  if (it.hard) return `Spent ${crFmt("spend", it.s.spend)} with no ${u.goal ? "results" : "purchases"}: at least ${CR.page.settings.gates.hard_rule_x}× the group's ${u.goal ? "cost per result" : "CPA"} (${crFmt("cpa", u.per)}).`;
  if (it.learning) return `Learning: first launched under ${CR.page.settings.gates.learning_hours} h before the end of the window.`;
  if (it.quadrant === "Not enough data") return `Not judged yet: needs ${u.gate}.`;
  const line = k === "cpr" ? `the campaign's cost per result ${crFmt("cpr", u.line)}` : `the ${u.stage} benchmark ${crFmt("roas", u.line)}`;
  return `${crMetricOf(u) === "cpr" ? "Cost per result" : "ROAS"} ${crFmt(k, it.value)} against ${line}; spend ${crFmt("spend", it.s.spend)} against the split ${crFmt("spend", u.split)}.${it.sub ? ` ${it.sub === "Refresh" ? "Refresh: close to the line or fatigued." : "Cut: well off the line."}` : ""}`;
}
const crThumb = (c, cls = "") => (c.thumb ? `<img class="cr-thumb ${cls}" loading="lazy" alt="" src="${embedded ? "" : "/api/creative/thumb/" + encodeURIComponent(c.thumb)}">` : `<span class="cr-thumb none ${cls}">${esc((c.format || "?").slice(0, 3))}</span>`);
const crAge = (launch) => { if (!launch) return null; const d = Math.floor((Date.now() - new Date(launch).getTime()) / 864e5); return d < 0 ? null : d; };

// a video creative's play button; `it` plays through its biggest ad
const crPlayBtn = (it, c, name) => {
  const ad = it.top_ad || it.ads[0];
  return embedded || c.format !== "Video" || !ad ? "" : `<button type="button" class="cr-play" data-play="${esc(ad)}" data-name="${esc(name)}" aria-label="Play ${esc(name)}"><svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M8 5v14l11-7z" fill="currentColor"/></svg></button>`;
};

const CR_PLAY_FMT = [["feed", "Facebook feed"], ["instagram", "Instagram feed"], ["story", "Story"]];
let crPlaySeq = 0;
function crPlayClose() { crPlaySeq++; const m = document.getElementById("cr-player"); if (m) { const back = m._from; m.remove(); if (back && back.isConnected) back.focus(); } }

// the empty player pop-up; closing it gives focus back to `from`
function crPlayerBox(name, from) {
  crPlayClose();
  const m = document.createElement("div");
  m.id = "cr-player"; m._from = from;
  m.innerHTML = `<div class="cr-pscrim"></div><div class="cr-pbox" role="dialog" aria-modal="true" aria-label="${esc(name)}"><div class="cr-phead"><h3>${esc(name)}</h3><button type="button" class="cr-px" aria-label="Close">×</button></div><div class="cr-pbody"></div><div class="cr-pfoot"></div></div>`;
  document.body.appendChild(m);
  m.querySelector(".cr-pscrim").addEventListener("click", crPlayClose);
  m.querySelector(".cr-px").addEventListener("click", crPlayClose);
  m.querySelector(".cr-px").focus();
  return { body: m.querySelector(".cr-pbody"), foot: m.querySelector(".cr-pfoot") };
}

async function crPlay(adId, name, from) {
  const a = crIndex(CR.page).ad.get(adId) || {};
  const ads = a.account ? `https://adsmanager.facebook.com/adsmanager/manage/ads?act=${encodeURIComponent(a.account.replace("act_", ""))}&selected_ad_ids=${encodeURIComponent(adId)}` : "";
  const { body, foot } = crPlayerBox(name, from);
  const link = ads ? `<a href="${esc(ads)}" target="_blank" rel="noopener">Open in Ads Manager</a>` : "";
  const load = async (fmt) => {
    const seq = ++crPlaySeq;
    body.innerHTML = '<p class="cr-pmsg">Loading the video from Meta…</p>';
    let d;
    try {
      const r = await fetch(`/api/creative/play/${encodeURIComponent(adId)}${fmt ? `?fmt=${fmt}` : ""}`, { credentials: "same-origin" });
      d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
    } catch (e) {
      if (seq !== crPlaySeq) return;
      body.innerHTML = `<p class="cr-pmsg">Can't play this video: ${esc(e.message)}</p>`;
      foot.innerHTML = link;
      return;
    }
    if (seq !== crPlaySeq) return; // closed, or another one opened meanwhile
    if (d.kind === "video") {
      const v = document.createElement("video");
      v.controls = true; v.autoplay = true; v.playsInline = true; v.src = d.url;
      v.addEventListener("error", () => { if (seq === crPlaySeq) load("feed"); });
      body.replaceChildren(v);
      foot.innerHTML = link;
      return;
    }
    const f = document.createElement("iframe");
    f.src = d.url; f.title = name; f.allow = "autoplay; fullscreen; encrypted-media"; f.allowFullscreen = true;
    f.style.width = `${Math.max(340, d.width || 0)}px`;
    f.style.height = `${Math.max(600, d.height || 0)}px`;
    body.replaceChildren(f);
    foot.innerHTML = `<div class="seg" role="group" aria-label="Placement">${CR_PLAY_FMT.map(([k, l]) => `<button type="button" data-pf="${k}" aria-pressed="${k === d.format}">${l}</button>`).join("")}</div><p class="sub">Meta's ad preview: press play inside it. ${link}</p>`;
    foot.querySelectorAll("[data-pf]").forEach((b) => b.addEventListener("click", () => load(b.dataset.pf)));
  };
  load("");
}

function crCard(it) {
  const u = crU(it), k = crMetricOf(u), { c, name } = crInfo(it);
  const stages = it.parts ? [] : [crUnitShort(u)];
  const age = crAge(it.launch);
  const met = [["spend", it.s.spend, it.ps?.spend], ...(k ? [[k, it.m[k], it.pm?.[k]], u.goal ? ["results", it.m.results, it.pm?.results] : ["cpa", it.m.cpa, it.pm?.cpa]] : [["cpm", it.m.cpm, it.pm?.cpm], ["hold", it.m.hold, it.pm?.hold]]), ["ctr", it.m.ctr, it.pm?.ctr], ["hook", it.m.hook, it.pm?.hook]];
  return `<article class="cr-card" data-item="${esc(it.key)}" data-unit="${esc(it.unit)}" tabindex="0">
    <div class="cr-media">${crThumb(c)}<span class="cr-fmt">${esc(c.format || "?")}</span>${crPlayBtn(it, c, name)}</div>
    <div class="cr-cb"><div class="cr-badges">${crQBadge(it)}${crFlame(it)}</div>
    <h3 title="${esc(name)}" data-opens>${esc(name)}</h3>
    <p class="sub">${CR.v.group_by === "ad" ? "" : `Active in ${it.ads.length}/${c.ads || it.ads.length} ads · `}${age == null ? "" : `${age} d old${stages.length ? " · " : ""}`}${stages.map((s) => `<span class="cr-stage">${esc(s)}</span>`).join(" ")}</p>
    <dl class="cr-met">${met.map(([mk, v, p]) => `<div><dt>${esc(CR_M[mk][0])}</dt><dd>${crFmt(mk, v, true)} ${mk === "spend" ? "" : crDelta(mk, v, p)}</dd></div>`).join("")}</dl>
    <div class="cr-cfoot">${crSpark(it.daily && it.daily.spend)}${embedded || !CR.tg ? "" : '<button type="button" class="cr-link" data-edit>Edit tags</button>'}</div></div></article>`;
}

function crHeat(vals, v, dir) {
  const xs = vals.filter((x) => x != null);
  if (v == null || xs.length < 3 || dir === "neutral") return "";
  const lo = Math.min(...xs), hi = Math.max(...xs);
  if (hi === lo) return "";
  let t = (v - lo) / (hi - lo);
  if (dir === "lower") t = 1 - t;
  const a = Math.abs(t - 0.5) * 2 * 0.28;
  return ` style="background:color-mix(in srgb, var(${t >= 0.5 ? "--good" : "--bad"}) ${(a * 100).toFixed(0)}%, transparent)"`;
}

function crTable(list, u0) {
  const goal = u0 && u0.goal;
  const cols = goal ? ["spend", "cpr", "results", "ctr", "hook", "hold", "cpm", "freq"] : ["spend", "roas", "pur", "cpa", "val", "ctr", "hook", "cvr", "cpm", "freq"];
  const val = (it, k) => (k === "freq" ? it.freq : k in it.m && !["spend"].includes(k) ? it.m[k] : it.s[k]);
  const pval = (it, k) => (k === "freq" ? null : k in (it.pm || {}) ? it.pm[k] : it.ps ? it.ps[k] : null);
  const all = Object.fromEntries(cols.map((k) => [k, list.map((it) => val(it, k))]));
  const head = `<tr><th class="text" scope="col">Creative</th><th class="text" scope="col">Quadrant</th><th scope="col">Trend</th>${cols.map((k) => `<th scope="col"><button type="button" class="cr-sort" data-sort="${k}" aria-pressed="${CR.sort === k}">${esc(CR_M[k][0])}${CR.sort === k ? (CR.desc ? " ↓" : " ↑") : ""}</button></th>`).join("")}<th scope="col"><button type="button" class="cr-sort" data-sort="launch">Launched${CR.sort === "launch" ? (CR.desc ? " ↓" : " ↑") : ""}</button></th></tr>`;
  const body = list.slice(0, CR.limit).map((it) => {
    const { c, name } = crInfo(it);
    return `<tr data-item="${esc(it.key)}" data-unit="${esc(it.unit)}"><td class="text cr-name">${crThumb(c, "sm")}<span><span class="cr-n" title="${esc(name)}" data-opens>${esc(name)}</span><br><span class="sub">${esc(crU(it).label)} · ${esc(c.format || "?")}</span></span></td><td class="text">${crQBadge(it)}${crFlame(it)}</td><td>${crSpark(it.daily && it.daily.spend, 70, 18)}</td>${cols.map((k) => `<td${crHeat(all[k], val(it, k), CR_M[k][2])}>${crFmt(k, val(it, k))}${k === "spend" || k === "freq" ? "" : `<br>${crDelta(k, val(it, k), pval(it, k))}`}</td>`).join("")}<td>${it.launch ? esc(it.launch.slice(0, 10)) : "–"}</td></tr>`;
  }).join("");
  return `<div class="table-wrap cr-tbl"><table><thead>${head}</thead><tbody>${body || `<tr><td colspan="${cols.length + 4}" class="text na">No creatives match.</td></tr>`}</tbody></table></div>`;
}

function crScatterHtml(units) {
  return `<div class="cr-scatters">${units.slice(0, 6).map((u, i) => `<div class="cr-sc"><h3>${esc(u.account_label)} · ${esc(u.label)}</h3><p class="sub">${u.metric === "cpr" ? `Cost per result (lower is better) · line = this campaign's ${crFmt("cpr", u.line)}` : `ROAS · line = ${esc(u.stage)} benchmark ${crFmt("roas", u.line)}`} · split = ${crFmt("spend", u.split)}</p><div class="chart-box"><canvas id="cr-sc-${i}" aria-label="Spend against ${u.metric === "cpr" ? "cost per result" : "ROAS"}"></canvas></div></div>`).join("")}${units.length > 6 ? `<p class="sub">Showing the 6 groups with the most spend; pick a stage to see another.</p>` : ""}</div>`;
}
function crScatterDraw(units, listOf) {
  const col = { Winner: css("--good"), Scale: css("--series-1"), Bleeding: css("--bad"), Retire: css("--muted"), Learning: css("--series-2"), "Not enough data": css("--line") };
  units.slice(0, 6).forEach((u, i) => {
    const el = document.getElementById(`cr-sc-${i}`);
    if (!el) return;
    const items = listOf(u.key).filter((it) => it.value != null && it.s.spend > 0);
    const k = crMetricOf(u);
    const xs = items.map((it) => it.s.spend), maxX = Math.max(1, ...xs);
    const ys = items.map((it) => it.value), maxY = Math.max(u.line || 0, ...ys, 0.1) * 1.08;
    const sets = CR_QUADS.map((q) => ({ label: q, data: items.filter((it) => it.quadrant === q).map((it) => ({ x: it.s.spend, y: it.value, n: crInfo(it).name })), backgroundColor: col[q], borderColor: col[q], pointRadius: 4, pointHoverRadius: 6 })).filter((s) => s.data.length);
    if (u.line != null) sets.push({ type: "line", label: "Line", data: [{ x: 0, y: u.line }, { x: maxX, y: u.line }], borderColor: css("--accent"), borderDash: [5, 4], borderWidth: 1.5, pointRadius: 0 });
    if (u.split != null) sets.push({ type: "line", label: "Split", data: [{ x: u.split, y: 0 }, { x: u.split, y: maxY }], borderColor: css("--muted"), borderDash: [3, 3], borderWidth: 1, pointRadius: 0 });
    baseChart(el, { type: "scatter", data: { datasets: sets }, options: {
      interaction: { mode: "nearest", intersect: true },
      plugins: { legend: { display: true, labels: { boxWidth: 10, filter: (l) => !["Line", "Split"].includes(l.text) } }, tooltip: { callbacks: { label: (c) => (c.raw.n ? `${c.raw.n}: ${crFmt("spend", c.raw.x)} · ${crFmt(k, c.raw.y)}` : c.dataset.label) } } },
      scales: { x: { type: "linear", min: 0, title: { display: true, text: "Spend" }, ticks: { callback: (v) => mCompactInr(v), color: css("--muted") } }, y: { min: 0, max: maxY, title: { display: true, text: CR_M[k][0] }, ticks: { color: css("--muted") } } },
    } });
  });
}

function crFormatTable(acct) {
  const rows = (CR.v.formats || {})[acct] || [];
  const all = CR.page.accounts[acct].role === "top_funnel" ? CR_FCOLS_TF : CR_FCOLS;
  const saved = CR.fcols && CR.fcols.length ? CR.fcols.filter((k) => all.includes(k)) : [];
  const cols = saved.length ? saved : all;
  // Top Funnel: ATC, LPV and ThruPlay columns come only from that goal's campaigns
  const tf = all === CR_FCOLS_TF, GK = { atc: ["atc", "results"], cpatc: ["atc", "cpr"], lpv: ["lpv", "results"], cplpv: ["lpv", "cpr"], thru: ["thruplay", "results"], cpthru: ["thruplay", "cpr"] };
  const val = (r, k) => (tf && GK[k] ? ((r.goals || {})[GK[k][0]] || {})[GK[k][1]] ?? null : k === "creatives" || k === "ads" || k === "share" ? r[k] : k in r.m ? r.m[k] : r.s[k]);
  const pv = (r, k) => (tf && GK[k] ? ((r.goals || {})[GK[k][0]] || {})[GK[k][1] === "cpr" ? "prev_cpr" : "prev_results"] ?? null : !r.pm ? null : k in r.pm ? r.pm[k] : r.ps ? r.ps[k] : null);
  const head = `<tr><th class="text" scope="col">Format</th>${cols.map((k) => `<th scope="col" draggable="true" data-fcol="${k}" title="Drag to reorder">${esc(CR_M[k][0])}</th>`).join("")}</tr>`;
  const body = rows.map((r) => `<tr class="${r.format === "Overall" ? "total" : ""}"><td class="text">${esc(r.format)}</td>${cols.map((k) => `<td>${crFmt(k, val(r, k))}${["creatives", "ads", "share", "spend"].includes(k) ? "" : `<br>${crDelta(k, val(r, k), pv(r, k))}`}</td>`).join("")}</tr>`).join("");
  const pick = `<details class="cr-colpick"><summary>Columns</summary>${all.map((k) => `<label><input type="checkbox" data-fpick="${k}" ${cols.includes(k) ? "checked" : ""}> ${esc(CR_M[k][0])}</label>`).join("")}</details>`;
  const note = tf ? '<p class="legend-note">Top Funnel: add to carts and cost per ATC count only ATC campaigns, landing page views and cost per LPV only LPV campaigns, ThruPlays and cost per ThruPlay only video-view campaigns.</p>' : "";
  return { pick, html: note + `<div class="table-wrap"><table class="cr-ftab"><thead>${head}</thead><tbody>${body || `<tr><td colspan="${cols.length + 1}" class="text na">No spend in these dates.</td></tr>`}</tbody></table></div>` };
}

function crPivot(list, u0) {
  const goals = new Set(list.flatMap((it) => it.parts || [it]).map((it) => CR.v.units[it.unit].goal || ""));
  const goal = goals.size === 1 ? [...goals][0] : "", k = goals.size > 1 ? null : goal ? "cpr" : "roas"; // campaigns with different goals share no cost per result
  const groups = new Map();
  for (const it of CR.pivot === "stage" ? list.flatMap((x) => x.parts || [x]) : list) {
    const t = crTag(it, CR.pivot);
    const gq = groups.get(t) || { t, n: 0, win: 0, s: {}, ps: {} };
    gq.n++; if (crIsIn(it, "Winner") || crIsIn(it, "Scale")) gq.win++;
    for (const [f, v] of Object.entries(it.s)) gq.s[f] = (gq.s[f] || 0) + v;
    if (it.ps) for (const [f, v] of Object.entries(it.ps)) gq.ps[f] = (gq.ps[f] || 0) + v;
    groups.set(t, gq);
  }
  const res = CR_RES[goal] || null;
  const der = (s) => (!s.spend && !s.imp ? null : { roas: s.spend ? s.val / s.spend : null, cpa: s.pur ? s.spend / s.pur : null, ctr: s.imp ? s.link / s.imp : null, hook: s.imp ? s.v3s / s.imp : null, cpr: res && s[res] ? s.spend / s[res] : null });
  const rows = [...groups.values()].map((g) => ({ ...g, m: der(g.s), pm: der(g.ps) })).sort((a, b) => b.s.spend - a.s.spend);
  const total = rows.reduce((t, r) => t + r.s.spend, 0);
  const main = rows.map((r) => r.m && r.m[k]);
  const cols = [...(k ? [k] : []), ...(k === "roas" ? ["cpa"] : []), "ctr", "hook"];
  const head = `<tr><th class="text" scope="col">${esc((CR_PIVOTS.find((p) => p[0] === CR.pivot) || [, ""])[1])}</th><th scope="col">Creatives</th><th scope="col">Winners + Scale</th><th scope="col">Spend</th><th scope="col">Spend %</th>${cols.map((c) => `<th scope="col">${esc(CR_M[c][0])}</th>`).join("")}</tr>`;
  const body = rows.slice(0, 40).map((r) => `<tr><td class="text">${esc(r.t)}</td><td>${r.n}</td><td>${r.win}</td><td>${crFmt("spend", r.s.spend)}</td><td>${crFmt("share", total ? r.s.spend / total : null)}</td>${cols.map((c) => `<td${c === k ? crHeat(main, r.m[c], CR_M[c][2]) : ""}>${crFmt(c, r.m[c])}<br>${crDelta(c, r.m[c], r.pm && r.pm[c])}</td>`).join("")}</tr>`).join("");
  return `<div class="table-wrap"><table><thead>${head}</thead><tbody>${body || '<tr><td colspan="9" class="text na">No creatives match.</td></tr>'}</tbody></table></div>`;
}

// each stage's own line, with its own target, under the creative's total
function crStageTable(all) {
  const anyGoal = all.parts.some((p) => CR.v.units[p.unit].goal), total = all.s.spend;
  const cols = anyGoal ? ["results", "cpr", "ctr", "hook", "cpm"] : ["roas", "cpa", "pur", "val", "ctr", "hook"];
  const val = (it, k) => (k in it.m ? it.m[k] : it.s[k]), pv = (it, k) => (it.pm && k in it.pm ? it.pm[k] : it.ps ? it.ps[k] : null);
  const row = (it, name, u) => `<tr class="${u ? "" : "total"}"><td class="text">${u ? `<button type="button" class="cr-link" data-du="${esc(it.unit)}">${esc(name)}</button><br>${crQBadge(it)}` : `<b>${esc(name)}</b>`}</td><td>${crFmt("spend", it.s.spend)}<br><span class="sub">${crFmt("share", total ? it.s.spend / total : null)}</span></td>${cols.map((k) => `<td>${crFmt(k, val(it, k))}<br>${k === "roas" && u ? `<span class="sub">target ${crFmt("roas", u.line)}</span>` : crDelta(k, val(it, k), pv(it, k))}</td>`).join("")}</tr>`;
  return `<h4>By ${anyGoal ? "campaign" : "stage"}</h4><div class="table-wrap cr-stab"><table><thead><tr><th class="text" scope="col">${anyGoal ? "Campaign" : "Stage"}</th><th scope="col">Spend</th>${cols.map((k) => `<th scope="col">${esc(CR_M[k][0])}</th>`).join("")}</tr></thead><tbody>${row(all, "Overall")}${all.parts.map((p) => row(p, CR.v.units[p.unit].label, CR.v.units[p.unit])).join("")}</tbody></table></div>`;
}

function crDetail(it) {
  const u = crU(it), { c, name } = crInfo(it), { ad } = crIndex(CR.page);
  const k = crMetricOf(u), all = crMerged(u.account).get(it.key);
  const elsewhere = CR.v.items.filter((x) => x.key === it.key && CR.v.units[x.unit].account !== u.account);
  const adRows = it.ads.map((a) => ad.get(a)).filter(Boolean);
  const mm = ["spend", ...(k ? [k] : []), ...(u.goal ? ["results"] : []), "cpa", "pur", "val", "ctr", "cpm", "hook", "hold", "avg_watch", "atc", "lpv"];
  const val = (m) => (m in it.m && m !== "spend" ? it.m[m] : it.s[m]);
  const pval = (m) => (m in (it.pm || {}) && m !== "spend" ? it.pm[m] : it.ps ? it.ps[m] : null);
  const tabs = all && all.parts && all.parts.length > 1 ? `<div class="seg cr-dtabs" role="group" aria-label="Show">${[["all", all.parts.some((p) => CR.v.units[p.unit].goal) ? "All campaigns" : "All stages"], ...all.parts.map((p) => [p.unit, CR.v.units[p.unit].label])].map(([uk, l]) => `<button type="button" data-du="${esc(uk)}" aria-pressed="${uk === it.unit}">${esc(l)}</button>`).join("")}</div>` : "";
  return `<div class="cr-detail" role="dialog" aria-label="${esc(name)}"><button type="button" class="cr-x" aria-label="Close">×</button>
    <div class="cr-dhead"><span class="cr-dmedia">${crThumb(c, "lg")}${crPlayBtn(it, c, name)}</span><div><h3>${esc(name)}</h3><p class="cr-badges">${crQBadge(it)} ${crFlame(it)}</p>${it.parts ? "" : `<p class="sub">${esc(u.label)}: ${esc(crWhy(it))}</p>`}${it.fatigue && it.fatigue.length ? `<p class="sub">Fatigue: ${it.parts ? "" : `frequency ${crFmt("freq", it.freq)}; `}${esc(it.fatigue.join(", "))} against the comparison.</p>` : ""}</div></div>
    ${tabs}
    <dl class="cr-met wide">${mm.map((m) => `<div><dt>${esc(CR_M[m][0])}</dt><dd>${crFmt(m, val(m))} ${m === "spend" ? "" : crDelta(m, val(m), pval(m))}</dd></div>`).join("")}<div><dt>Frequency (7d)</dt><dd>${crFmt("freq", it.freq)}</dd></div>${it.hook_score != null ? `<div><dt>Hook score</dt><dd>${it.hook_score}/100</dd></div>` : ""}</dl>
    ${it.parts ? crStageTable(it) + `<ul class="notes">${it.parts.map((p) => `<li><b>${esc(CR.v.units[p.unit].label)}</b>: ${esc(crWhy(p))}</li>`).join("")}</ul>` : ""}
    <div id="cr-dtags"></div>
    ${c.body || c.title ? `<h4>Copy</h4><p class="cr-copy">${c.title ? `<b>${esc(c.title)}</b><br>` : ""}${esc(c.body || "")}</p><p class="sub">${c.cta ? `CTA ${esc(c.cta.replace(/_/g, " ").toLowerCase())} · ` : ""}${c.variants > 1 ? `${c.variants} copy variants (Advantage+ creative)` : "one copy"}${c.partnership ? " · partnership ad" : ""}</p>` : ""}
    ${c.hidden ? '<p class="sub">Meta hides this creative\'s media from the API (partnership privacy check); it is grouped by its ad name.</p>' : ""}
    ${elsewhere.length ? `<h4>Also in the other account</h4><ul class="notes">${elsewhere.map((x) => { const xu = CR.v.units[x.unit], xk = crMetricOf(xu); return `<li>${esc(xu.account_label)} · ${esc(xu.label)}: ${crFmt("spend", x.s.spend)} spend, ${esc(CR_M[xk][0])} ${crFmt(xk, x.m[xk])} · ${esc(x.quadrant)}</li>`; }).join("")}</ul>` : ""}
    <h4>Ads (${adRows.length})</h4><ul class="notes">${adRows.slice(0, 30).map((a) => `<li><a href="https://adsmanager.facebook.com/adsmanager/manage/ads?act=${encodeURIComponent(a.account.replace("act_", ""))}&selected_ad_ids=${encodeURIComponent(a.id)}" target="_blank" rel="noopener">${esc(a.name)}</a><br><span class="sub">${esc(a.campaign)}${a.created ? ` · launched ${esc(a.created.slice(0, 10))}` : ""}</span></li>`).join("")}</ul></div>`;
}

function crChips() {
  const fl = (f) => { if (f.f.startsWith("t:")) return `${crDimLabel(f.f.slice(2))}: ${f.v}`; const d = CR_FILTER_FIELDS.find((x) => x[0] === f.f) || [f.f, f.f]; const op = { ">": ">", "<": "<", contains: "contains", "!contains": "doesn't contain" }[f.op]; return `${d[1]} ${op} ${f.v}`; };
  return `<div class="cr-chips">${CR.filters.map((f, i) => `<span class="chip on">${esc(fl(f))} <button type="button" data-fdel="${i}" aria-label="Remove filter">×</button></span>`).join("")}
    <details class="cr-add"><summary class="chip">+ Add filter</summary><form id="cr-fform"><select name="f">${CR_FILTER_FIELDS.map(([k, l]) => `<option value="${k}">${esc(l)}</option>`).join("")}</select><select name="op"><option value=">">&gt;</option><option value="<">&lt;</option><option value="contains">contains</option><option value="!contains">doesn't contain</option></select><input name="v" required size="8" aria-label="Value"><button type="submit">Add</button></form></details>${CR.tg ? `<details class="cr-add"><summary class="chip">+ Tag filter</summary><form id="cr-tform"><select name="d" aria-label="Tag">${Object.entries(CR.tg.dims).map(([k, d]) => `<option value="${k}">${esc(d.label)}</option>`).join("")}</select><select name="v" aria-label="Value"></select><button type="submit">Add</button></form></details>` : ""}</div>`;
}

// ---------------------------------------------------------------- render
function crBody(host, P, c, g) {
  const V = CR.v;
  const accts = Object.keys(P.accounts);
  if (!CR.acct || !accts.includes(CR.acct)) CR.acct = accts[0];
  const units = crUnitsOf(CR.acct);
  if (CR.unit !== "all" && !units.some((u) => u.key === CR.unit)) CR.unit = "all";
  const u0 = CR.unit === "all" ? (units.length && units.every((u) => !!u.goal === !!units[0].goal) ? units[0] : null) : V.units[CR.unit];
  const { list, counts, total, several } = crItems(CR.acct, CR.unit);
  const attr = Object.keys(P.accounts[CR.acct].attribution || {})[0];
  const mixed = MK.phase === "all" && c.groups.length > 1;
  const acctSel = `<div class="seg" id="cr-acct" role="group" aria-label="Account">${accts.map((a) => `<button type="button" data-acct="${a}" aria-pressed="${a === CR.acct}">${esc(P.accounts[a].label)}</button>`).join("")}</div>`;
  const unitSel = crUnitSel(units);
  const grp = `<div class="seg" id="cr-group" role="group" aria-label="Group by">${[["creative", "Creative"], ["ad", "Ad"]].map(([k, l]) => `<button type="button" data-g="${k}" aria-pressed="${CR.group === k}">${l}</button>`).join("")}</div>`;
  const filters = `<div class="tab-filters"><div class="filter-row">${acctSel}${unitSel}${grp}${mixed ? `<span class="spill late" title="Sale and BAU days are mixed in these dates and the comparison; pick Sale days or BAU days for like-for-like."><i></i>Mixes sale and BAU days</span>` : ""}</div>${crChips()}</div>`;
  const ft = crFormatTable(CR.acct);
  // group summary: lines, concentration and bleeding
  const shown = CR.unit === "all" ? units : units.filter((u) => u.key === CR.unit);
  const sumRows = shown.slice(0, 12).map((u) => `<tr><td class="text">${esc(u.label)}${u.goal ? ` <span class="sub">${esc(u.goal.toUpperCase())}</span>` : ""}</td><td>${crFmt("spend", u.totals.spend)}</td><td>${u.metric === "cpr" ? crFmt("cpr", u.m.cpr) + `<br><span class="sub">line ${crFmt("cpr", u.line)}</span>` : crFmt("roas", u.m.roas) + `<br><span class="sub">benchmark ${crFmt("roas", u.line)}</span>`}</td><td>${u.n}</td>${["Winner", "Scale", "Bleeding", "Retire"].map((q) => `<td>${u.counts[q]}</td>`).join("")}<td>${u.ungated + u.counts.Learning}</td><td>${crFmt("share", u.top3_share)}</td><td class="${u.bleeding ? "down" : ""}">${crFmt("spend", u.bleeding)}</td></tr>`).join("");
  const summary = `<div class="table-wrap"><table><thead><tr><th class="text" scope="col">Group</th><th scope="col">Spend</th><th scope="col">Return</th><th scope="col">Creatives</th><th scope="col">Winner</th><th scope="col">Scale</th><th scope="col">Bleeding</th><th scope="col">Retire</th><th scope="col">Not judged</th><th scope="col">Top 3 share</th><th scope="col">Bleeding ₹</th></tr></thead><tbody>${sumRows || '<tr><td colspan="11" class="text na">No spend in these dates.</td></tr>'}</tbody></table></div><p class="legend-note">Not judged = Learning (under ${P.settings.gates.learning_hours} h) or Not enough data (Sales: ${P.settings.gates.sales_min_purchases}+ purchases or spend ≥ ${P.settings.gates.sales_spend_x_cpa}× CPA; Top Funnel: ${P.settings.gates.tf_min_results}+ results or spend ≥ ${P.settings.gates.tf_spend_x_cpr}× cost per result). Top 3 share = spend on the three biggest creatives.</p>`;
  const pills = `<div class="seg cr-pills" id="cr-quad" role="group" aria-label="Quadrant">${[["all", `All ${total}`], ...CR_QUADS.map((q) => [q, `${q === "Winner" ? "Winners" : q} ${counts[q]}`])].map(([k, l]) => `<button type="button" data-q="${esc(k)}" aria-pressed="${CR.quad === k}">${esc(l)}</button>`).join("")}</div>${several ? '<p class="legend-note">One row per creative, added up over its stages. It is judged in each stage on that stage\'s target, so it can count under more than one label. Open it to see each stage.</p>' : ""}`;
  const views = `<div class="seg" id="cr-view" role="group" aria-label="View">${[["grid", "Grid"], ["table", "Table"], ["scatter", "Scatter"]].map(([k, l]) => `<button type="button" data-v="${k}" aria-pressed="${CR.view === k}">${l}</button>`).join("")}</div>`;
  const sortSel = `<label class="cr-sel">Sort <select id="cr-sort">${["spend", "roas", "cpa", "cpr", "ctr", "hook", "freq", "launch"].map((k) => `<option value="${k}" ${CR.sort === k ? "selected" : ""}>${esc(k === "launch" ? "Launch date" : CR_M[k][0])}</option>`).join("")}</select></label><label class="cr-sel"><input type="checkbox" id="cr-ungated" ${CR.ungated ? "checked" : ""}> Show not-judged when sorting by a rate</label>`;
  let perf;
  if (CR.view === "scatter") perf = crScatterHtml(shown);
  else if (CR.view === "table") perf = crTable(list, u0);
  else perf = `<div class="cr-grid">${list.slice(0, CR.limit).map(crCard).join("") || '<p class="na">No creatives match.</p>'}</div>`;
  const more = CR.view !== "scatter" && list.length > CR.limit ? `<p><button type="button" id="cr-more" class="chip">Show ${Math.min(60, list.length - CR.limit)} more of ${list.length}</button></p>` : "";
  host.innerHTML = filters + `<div class="cr-layout">${crReportsHtml()}<div class="cr-main">
    ${V.preview_note ? `<p class="na">${esc(V.preview_note)}</p>` : ""}<p class="cr-attr sub">Meta-attributed${attr ? ` (${esc(crAttr(attr))})` : ""}. Purchases and revenue are what Meta reports; Shopify stays the source of truth elsewhere. ${esc(rgVsText(g, "cur"))}${g.pw ? ` · vs ${esc(rgVsText(g, "prev"))}` : ""}.</p>
    ${rgSec("Formats", "what each format spent and returned", ft.html, { comp: "creative-formats", ctl: ft.pick })}
    ${rgSec("Groups", "each account + stage (Top Funnel: each campaign) has its own line", summary, { comp: "creative-groups" })}
    ${rgSec("Creative performance", `${list.length} ${CR.group === "ad" ? "ads" : "creatives"}${CR.quad === "all" ? "" : " · " + CR.quad}`, `${pills}<div class="cr-ctl">${views}${CR.view === "scatter" ? "" : sortSel}</div>${perf}${more}`, { comp: "creative-performance" })}
    ${rgSec("By dimension", "the same creatives, grouped by a tag", `<div class="seg" id="cr-pivot" role="group" aria-label="Dimension">${CR_PIVOTS.map(([k, l]) => `<button type="button" data-p="${k}" aria-pressed="${CR.pivot === k}">${l}</button>`).join("")}</div>${crPivot(list, u0)}`, { comp: "creative-pivot" })}
    ${CR.tg && CR.tg.na ? `<p class="na">${esc(CR.tg.na)}</p>` : ""}<ul class="notes">${(P.notes || []).map((n) => `<li>${esc(n)}</li>`).join("")}${P.excluded_spend ? `<li>Reach and Amazon spend left out over the whole history: ${esc(crFmt("spend", P.excluded_spend))}.</li>` : ""}</ul>
  </div></div>`;
  crBind(host, P, c, g, shown);
  if (CR.view === "scatter") crScatterDraw(shown, (uk) => CR.v.items.filter((it) => it.unit === uk && crPass(it) && (CR.quad === "all" || it.quadrant === CR.quad)));
}

// the creative's detail panel; edit: go straight to its tags; back: a way back to the list it came from
function crOpenItem(it, { edit = false, back = null } = {}) {
  let d = document.getElementById("cr-drawer");
  if (!d) { d = document.createElement("div"); d.id = "cr-drawer"; document.body.appendChild(d); }
  d.innerHTML = `<div class="cr-scrim"></div>${crDetail(it)}`;
  const close = () => { d.innerHTML = ""; };
  d.querySelector(".cr-x").addEventListener("click", close);
  d.querySelector(".cr-scrim").addEventListener("click", close);
  d.querySelector("[data-play]")?.addEventListener("click", (ev) => { const b = ev.currentTarget; crPlay(b.dataset.play, b.dataset.name, b); });
  d.querySelectorAll("[data-du]").forEach((b) => b.addEventListener("click", () => { const x = crFind2(it, b.dataset.du); if (x) crOpenItem(x, { back }); }));
  if (back) { const b = document.createElement("button"); b.type = "button"; b.className = "cr-link cr-back"; b.textContent = "← Back to the list"; b.addEventListener("click", back); d.querySelector(".cr-detail").prepend(b); }
  crTagsPanel(d.querySelector("#cr-dtags"), it, edit);
  d.querySelector(".cr-x").focus({ preventScroll: true });
}
// the same creative in another of its stages, or over all of them
const crFind2 = (it, unit) => (unit === "all" ? crMerged(crU(it).account).get(it.key) : CR.v.items.find((x) => x.key === it.key && x.unit === unit));
// cards and rows marked data-item open the panel
function crBindItems(host, opt = {}) {
  const open = (el, edit) => { const it = crFind(el.dataset.item, el.dataset.unit); if (it) crOpenItem(it, { ...opt, edit }); };
  host.querySelectorAll("[data-item]").forEach((el) => {
    el.addEventListener("click", (ev) => { if (ev.target.closest("[data-edit]")) open(el, true); else if (!ev.target.closest("a,button")) open(el, false); });
    el.addEventListener("keydown", (ev) => { if (ev.key === "Enter" && !ev.target.closest("a,button")) open(el, false); });
  });
}

function crBind(host, P, c, g, shown) {
  const again = () => crBody(host, P, c, g);
  const refetch = () => R.creative(P);
  host.querySelector("#cr-acct")?.addEventListener("click", (ev) => { const b = ev.target.closest("button[data-acct]"); if (b) { CR.acct = b.dataset.acct; CR.unit = "all"; CR.limit = 60; again(); } });
  crUnitBind(host, (u) => { CR.unit = u; CR.limit = 60; again(); });
  host.querySelector("#cr-group")?.addEventListener("click", (ev) => { const b = ev.target.closest("button[data-g]"); if (b && b.dataset.g !== CR.group) { CR.group = b.dataset.g; refetch(); } });
  host.querySelector("#cr-quad")?.addEventListener("click", (ev) => { const b = ev.target.closest("button[data-q]"); if (b) { CR.quad = b.dataset.q; again(); } });
  host.querySelector("#cr-view")?.addEventListener("click", (ev) => { const b = ev.target.closest("button[data-v]"); if (b) { CR.view = b.dataset.v; crSave(); again(); } });
  host.querySelector("#cr-pivot")?.addEventListener("click", (ev) => { const b = ev.target.closest("button[data-p]"); if (b) { CR.pivot = b.dataset.p; crSave(); again(); } });
  host.querySelector("#cr-sort")?.addEventListener("change", (ev) => { CR.sort = ev.target.value; CR.desc = !["cpa", "cpr"].includes(CR.sort); again(); });
  host.querySelector("#cr-ungated")?.addEventListener("change", (ev) => { CR.ungated = ev.target.checked; again(); });
  host.querySelector("#cr-more")?.addEventListener("click", () => { CR.limit += 60; again(); });
  host.querySelectorAll(".cr-sort").forEach((b) => b.addEventListener("click", () => { const k = b.dataset.sort; if (CR.sort === k) CR.desc = !CR.desc; else { CR.sort = k; CR.desc = !["cpa", "cpr"].includes(k); } again(); }));
  host.querySelector(".cr-chips")?.addEventListener("click", (ev) => { const b = ev.target.closest("button[data-fdel]"); if (b) { CR.filters.splice(Number(b.dataset.fdel), 1); again(); } });
  host.querySelector("#cr-fform")?.addEventListener("submit", (ev) => { ev.preventDefault(); const f = new FormData(ev.target); const fld = CR_FILTER_FIELDS.find((x) => x[0] === f.get("f")); let op = f.get("op"); if (fld[2] === "text" && (op === ">" || op === "<")) op = "contains"; if (fld[2] === "num" && op.includes("contains")) op = ">"; const v = String(f.get("v")).trim(); if (fld[2] === "num" && !Number.isFinite(Number(v))) return; CR.filters.push({ f: fld[0], op, v }); again(); });
  const tform = host.querySelector("#cr-tform");
  if (tform) {
    const fill = () => { tform.elements.v.innerHTML = crTagValues(tform.elements.d.value).map((v) => `<option>${esc(v)}</option>`).join(""); };
    tform.elements.d.addEventListener("change", fill); fill();
    tform.addEventListener("submit", (ev) => { ev.preventDefault(); if (!tform.elements.v.value) return; CR.filters = [...CR.filters.filter((f) => f.f !== "t:" + tform.elements.d.value), { f: "t:" + tform.elements.d.value, op: "is", v: tform.elements.v.value }]; again(); });
  }
  host.querySelectorAll("[data-fpick]").forEach((cb) => cb.addEventListener("change", () => { const all = CR.page.accounts[CR.acct].role === "top_funnel" ? CR_FCOLS_TF : CR_FCOLS; const keep = (CR.fcols || []).filter((x) => all.includes(x)); const cur = keep.length ? keep : [...all]; const k = cb.dataset.fpick; CR.fcols = (CR.fcols || []).filter((x) => !all.includes(x)); CR.fcols = [...CR.fcols, ...(cb.checked ? (cur.includes(k) ? cur : [...cur, k]) : cur.filter((x) => x !== k))]; crSave(); again(); }));
  let drag = null;
  host.querySelectorAll("th[data-fcol]").forEach((th) => {
    th.addEventListener("dragstart", () => { drag = th.dataset.fcol; });
    th.addEventListener("dragover", (ev) => ev.preventDefault());
    th.addEventListener("drop", (ev) => { ev.preventDefault(); const to = th.dataset.fcol; if (!drag || drag === to) return; const cols = [...host.querySelectorAll("th[data-fcol]")].map((x) => x.dataset.fcol).filter((x) => x !== drag); cols.splice(cols.indexOf(to), 0, drag); const all = CR.page.accounts[CR.acct].role === "top_funnel" ? CR_FCOLS_TF : CR_FCOLS; CR.fcols = [...(CR.fcols || []).filter((x) => !all.includes(x)), ...cols]; crSave(); again(); });
  });
  host.querySelectorAll("[data-item]").forEach((el) => el.querySelector("[data-play]")?.addEventListener("click", (ev) => { const b = ev.currentTarget; crPlay(b.dataset.play, b.dataset.name, b); }));
  crBindItems(host);
  crReportsBind(again);
}

R.creative = (page) => {
  if (!CR.escBound) { CR.escBound = true; document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") { if (document.getElementById("cr-player")) { crPlayClose(); return; } const d = document.getElementById("cr-drawer"); if (d) d.innerHTML = ""; } }); window.addEventListener("hashchange", () => { crPlayClose(); const d = document.getElementById("cr-drawer"); if (d) d.innerHTML = ""; }); }
  const q = new URLSearchParams(location.hash.split("?")[1] || "");
  const sub = q.get("sub") || "overview";
  const nav = `<nav class="subtabs" aria-label="Creative views">${CR_SUBS.map(([k, l]) => `<a href="#creative${k === "overview" ? "" : "?sub=" + k}" ${sub === k ? 'aria-current="page"' : ""}>${l}</a>`).join("")}${embedded ? "" : '<button type="button" class="cr-link cr-gear" id="cr-settings">Settings</button>'}</nav>`;
  rgTab("creative", ["creative"], nav, async () => {
    const host = document.getElementById("rg-body");
    const on = document.querySelector(".subtabs [aria-current]"); // on a phone the row scrolls: show where we are
    if (on) on.parentElement.scrollLeft = on.offsetLeft - on.parentElement.offsetLeft - 40;
    document.getElementById("cr-settings")?.addEventListener("click", () => crSettingsOpen(() => R.creative(page)));
    const failed = (e) => { if (state.tab === "creative" && host.isConnected) host.innerHTML = `<section class="card"><p class="na">Data unavailable: ${esc(e.message)}</p></section>`; };
    if (sub === "competitor") { host.innerHTML = '<p class="empty">Loading the competitors\' ads…</p>'; try { await crCompetitor(host); } catch (e) { failed(e); } return; }
    const P = state.pages.creative || page;
    CR.page = P;
    if (!P || !P.dates || !P.dates.length) { host.innerHTML = '<section class="card"><p class="na">Data unavailable: the Creative job has not built its data yet. It runs at 07:30 and 13:30 IST.</p></section>'; return; }
    const c = RG.eng.compare(RG.from, RG.to, RG.cmp);
    if (!CR.entered) {
      CR.entered = true;
      // like-for-like by default: the kind of day the window ends on
      if (MK.phase === "all" && c.groups.length > 1) { const last = c.groups.find((x) => x.cur.includes(RG.to)) || c.groups[c.groups.length - 1]; MK.phase = last.phase; rgRepaint(); }
    }
    const g = rgPick(c);
    if (!g) { host.innerHTML = rgNone(); return; }
    const inData = g.cur.filter((d) => P.dates.includes(d));
    if (!inData.length) { host.innerHTML = `<section class="card"><p class="na">Data unavailable: the Creative data covers ${esc(P.dates[0])} to ${esc(P.dates[P.dates.length - 1])}.</p></section>`; return; }
    host.innerHTML = '<p class="empty">Placing the creatives…</p>';
    await crTagsLoad();
    const draw = { elemental: crElemental, audience: crAudience, decay: crDecay }[sub];
    if (draw) {
      try { CR.v = await crFetchView(g, "creative"); await draw(host, P, c, g); } catch (e) { failed(e); }
      return;
    }
    if (CR.reports === null) await crReportsLoad();
    const rid = q.get("report");
    if (rid && rid !== CR.report) { const r = (CR.reports || []).find((x) => x.id === rid); if (r) { CR.report = r.id; crApply(r.settings); } }
    try { CR.v = await crFetchView(g); } catch (e) { host.innerHTML = `<section class="card"><p class="na">Data unavailable: ${esc(e.message)}</p></section>`; return; }
    if (state.tab !== "creative") return;
    crBody(host, P, c, g);
  });
};

/* Data health › Creative: the job's last run, coverage of the history, and
   Creative's Meta spend (judged + Reach / Amazon) against the Meta spend the
   other tabs use, day by day. */
function crHealth(P, D) {
  if (!P || !P.dates) return '<p class="na">Data unavailable: the Creative job has not built its data yet.</p>';
  const j = P.job || {};
  const errs = Object.entries(j.errors || {});
  const run = `<div class="ck"><span class="spill ${errs.length ? "late" : "ok"}"><i></i>${errs.length ? `Last run had ${errs.length} failed step${errs.length === 1 ? "" : "s"}` : "Last run OK"}</span><span class="why">${j.ran_at ? `ran ${esc(j.ran_at.replace("T", " ").slice(0, 16))} IST` : "no run recorded"}${j.last_ok_at && errs.length ? `; last clean run ${esc(j.last_ok_at.replace("T", " ").slice(0, 16))}` : ""}.</span></div>`;
  const cover = `<p>${j.days_cached ?? P.dates.length} of ${j.days_wanted ?? "?"} days cached (${esc(P.dates[0])} to ${esc(P.dates[P.dates.length - 1])}; the job backfills the rest a few weeks per run). ${P.ads.length} ads, ${Object.keys(P.creatives).length} creatives. Reach as of ${esc(P.reach_as_of || "–")}. Audience breakdowns latest: ${esc(Object.entries(j.breakdowns_latest || {}).map(([k, v]) => `${k} ${v || "none"}`).join(", ") || "–")}.</p>`;
  const how = Object.entries(Object.values(P.creatives).reduce((m, c) => { m[c.how] = (m[c.how] || 0) + 1; return m; }, {})).map(([k, n]) => `${esc(k.replace("_", " "))} ${n}`).join(" · ");
  const ident = `<p class="sub">How creatives were identified: ${how}. "name" means Meta returned no media for the ad (for example a partnership ad hidden by its privacy check), so it is grouped by its name without the placement prefix and stage token.</p>`;
  const errList = (errs.length ? `<ul class="notes">${errs.map(([k, v]) => `<li><b>${esc(k)}</b>: ${esc(v)}</li>`).join("")}</ul>` : "")
    + ((j.log || []).length ? `<details class="sub"><summary>Last run's steps</summary><ul class="notes">${j.log.map((l) => `<li>${esc(l)}</li>`).join("")}</ul></details>` : "");
  let tie = "";
  if (D && D.dates && P.day_spend) {
    const fi = D.values && D.values.meta_spend, di = new Map(D.dates.map((d, i) => [d, i]));
    let worst = 0, n = 0, worstDay = null;
    for (const d of P.dates.slice(-30)) {
      const ours = Object.values(P.day_spend[d] || {}).reduce((a, b) => a + b, 0), i = di.get(d);
      const theirs = i == null || !fi ? null : fi[i];
      if (theirs == null) continue;
      n++;
      // within ₹100 or 0.5% of the day is the same number (Meta settles late spend in paise)
      const diff = Math.abs(ours - theirs), allowed = Math.max(100, 0.005 * Math.abs(theirs));
      if (diff > allowed && diff > worst) { worst = diff; worstDay = d; }
    }
    tie = n ? `<div class="ck"><span class="spill ${worst < 1 ? "ok" : "late"}"><i></i>${worst < 1 ? "Creative's Meta spend ties to the dashboard" : "Creative's Meta spend differs from the dashboard"}</span><span class="why">${n} days compared${worst >= 1 && worstDay ? `; largest daily difference ${esc(mFormat("currency", worst))} on ${esc(worstDay)}` : ", all within ₹100 or 0.5% a day"}. Both pulls read the same two accounts; a difference usually means one of them ran before Meta settled the day.</span></div>` : "";
  }
  return run + errList + cover + ident + tie + crEnrichHealth(P) + crCompHealth(P);
}
