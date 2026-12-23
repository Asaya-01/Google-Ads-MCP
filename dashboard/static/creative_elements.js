// ---------------------------------------------------------------- creative: tags, Elemental, Audience, settings
/* Phase 2 of the Creative tab. Tags come from /api/creative/tags (name, Meta
   fields, the AI tagging job, and people's edits, which always win). Elemental
   and Audience are computed on the server (app/creative/elemental.py and
   audience.py); this file only draws and edits. */
const CR_SRC = { manual: "Set by hand", name_parse: "From the ad name", meta: "From Meta", ai_vision: "AI" };
const CR_AUD_DIMS = [["gender", "Gender"], ["age", "Age"], ["placement", "Placement"], ["device", "Device"]];
Object.assign(CR_M, { thrurate: ["ThruPlay rate", "percent", "higher"] });

async function crPost(path, body) {
  const r = await fetch(path, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `HTTP ${r.status}`);
  return r.json();
}
async function crTagsLoad(fresh) {
  if (CR.tg && !fresh && CR.tg.of === CR.page.generated_at && Date.now() - CR.tg.at < 3e5) return;
  let d;
  try {
    if (embedded) d = embedded.creative_tags;
    else { const r = await fetch("/api/creative/tags", { credentials: "same-origin" }); if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `HTTP ${r.status}`); d = await r.json(); }
  } catch (e) { if (!CR.tg) CR.tgNa = `Tags are unavailable: ${e.message}`; return; }
  if (d) { CR.tg = { ...d, of: CR.page.generated_at, at: Date.now() }; CR.tgNa = null; }
}
const crTagOf = (ckey, dim) => ((CR.tg && CR.tg.tags[ckey]) || {})[dim] || ["Not tagged yet", null, null];
const crDimLabel = (dim) => (dim === "length" ? "Video length" : ((CR.tg && CR.tg.dims[dim]) || { label: dim }).label);
const crTagValues = (dim) => [...new Set(Object.values((CR.tg || { tags: {} }).tags).map((t) => t[dim] && t[dim][0]).filter(Boolean))].sort();

// ---------------------------------------------------------------- the tags of one creative
function crTagsPanel(box, it, edit) {
  if (!box) return;
  const { ckey } = crInfo(it);
  if (!CR.tg || !CR.tg.tags[ckey]) { box.innerHTML = CR.tgNa ? `<h4>Tags</h4><p class="na">${esc(CR.tgNa)}</p>` : ""; return; }
  const ev = (CR.tg.evidence || {})[ckey];
  const dims = Object.entries(CR.tg.dims).filter(([d]) => CR.tg.tags[ckey][d]);
  const src = ([, s, conf]) => (s ? `${CR_SRC[s] || s}${s === "ai_vision" && conf != null ? ` · ${conf >= 0.8 ? "high" : conf >= 0.5 ? "medium" : "low"} confidence` : ""}` : "");
  const saw = !ev ? "The tagging job has not looked at this creative yet."
    : ev.video === "not shared" ? "Meta doesn't share this video's file with the dashboard, so its opening hook, structure and language can't be judged automatically. Watch it and set them here."
    : ev.state === "declined" ? "The AI declined to tag this creative; set its tags by hand."
    : ev.used.length ? `The AI looked at: ${ev.used.map((u) => ({ cover: "the cover image", frames: "frames of the video", transcript: "what is said", copy: "the ad copy" }[u] || u)).join(", ")}.` : "There was no picture or copy to look at.";
  const show = () => {
    box.innerHTML = `<h4>Tags ${embedded ? "" : '<button type="button" class="cr-link" id="cr-tedit">Edit tags</button>'}</h4><dl class="cr-tags">${dims.map(([d, x]) => { const t = CR.tg.tags[ckey][d]; return `<div><dt>${esc(x.label)}</dt><dd class="${t[1] ? "" : "none"}">${esc(t[0])}${t[1] ? `<span>${esc(src(t))}</span>` : ""}</dd></div>`; }).join("")}</dl><p class="sub">${esc(saw)}</p>${ev && ev.used.includes("transcript") && !embedded ? '<details class="cr-said"><summary>What is said in the video</summary><p class="cr-copy">Loading…</p></details>' : ""}`;
    box.querySelector("#cr-tedit")?.addEventListener("click", form);
    box.querySelector(".cr-said")?.addEventListener("toggle", async (e) => {
      const el = e.currentTarget, p = el.querySelector("p");
      if (!el.open || el.dataset.done) return;
      try { const r = await fetch(`/api/creative/transcript?ckey=${encodeURIComponent(ckey)}`, { credentials: "same-origin" }); if (!r.ok) throw new Error(`HTTP ${r.status}`); const t = await r.json(); p.textContent = t.transcript || "No speech was heard."; el.dataset.done = "1"; } catch (x) { p.textContent = `Couldn't load it: ${x.message}`; }
    });
  };
  const form = () => {
    box.innerHTML = `<h4>Edit tags</h4><form id="cr-tagform" class="cr-tagform">${dims.filter(([, x]) => x.edit).map(([d, x]) => {
      const t = CR.tg.tags[ckey][d], manual = t[1] === "manual";
      const auto = manual ? "Automatic (undo the manual tag)" : `Automatic: ${t[0]}`;
      return `<label><span>${esc(x.label)}</span>${x.values ? `<select name="${d}"><option value="">${esc(auto)}</option>${x.values.map((v) => `<option ${manual && v === t[0] ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>` : `<input name="${d}" maxlength="60" value="${manual ? esc(t[0]) : ""}" placeholder="${esc(auto)}">`}</label>`;
    }).join("")}<p class="sub">Tags set here win over the automatic ones, for everyone, and are never overwritten.</p><p class="cr-fmsg na" role="alert"></p><div class="cr-fbtn"><button type="submit" class="primary">Save tags</button><button type="button" id="cr-tcancel">Cancel</button></div></form>`;
    const f = box.querySelector("form");
    box.querySelector("#cr-tcancel").addEventListener("click", show);
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      const ch = {};
      for (const [d, x] of dims) {
        if (!x.edit) continue;
        const t = CR.tg.tags[ckey][d], was = t[1] === "manual" ? t[0] : "", now = f.elements[d].value.trim();
        if (now !== was) ch[d] = now || null;
      }
      if (!Object.keys(ch).length) { show(); return; }
      const btn = f.querySelector(".primary"); btn.disabled = true; btn.textContent = "Saving…";
      try { const r = await crPost("/api/creative/tags", { ckey, tags: ch }); CR.tg.tags[ckey] = r.tags; show(); CR.redraw?.(); } catch (x) { btn.disabled = false; btn.textContent = "Save tags"; f.querySelector(".cr-fmsg").textContent = `That didn't save: ${x.message}`; }
    });
  };
  if (edit && !embedded) { form(); box.scrollIntoView({ block: "start" }); } else show();
}

// ---------------------------------------------------------------- shared pieces
function crScope(P, extra) {
  const accts = Object.keys(P.accounts);
  if (!CR.acct || !accts.includes(CR.acct)) CR.acct = accts[0];
  if (embedded) CR.unit = "all"; // the offline preview carries only all stages, each section's own metric
  const units = crUnitsOf(CR.acct);
  if (CR.unit !== "all" && !units.some((u) => u.key === CR.unit)) CR.unit = "all";
  return `<div class="tab-filters"><div class="filter-row"><div class="seg" id="cr-acct" role="group" aria-label="Account">${accts.map((a) => `<button type="button" data-acct="${a}" aria-pressed="${a === CR.acct}">${esc(P.accounts[a].label)}</button>`).join("")}</div>
    <label class="cr-sel">Stage <select id="cr-unit" ${embedded ? "disabled" : ""}><option value="all">All ${units.length > 1 ? `(${units.length})` : ""}</option>${units.map((u) => `<option value="${esc(u.key)}" ${u.key === CR.unit ? "selected" : ""}>${esc(u.label)}${u.goal ? ` (${u.goal.toUpperCase()})` : ""}</option>`).join("")}</select></label>${extra}</div></div>`;
}
function crScopeBind(host, again) {
  host.querySelector("#cr-acct").addEventListener("click", (e) => { const b = e.target.closest("button[data-acct]"); if (b && b.dataset.acct !== CR.acct) { CR.acct = b.dataset.acct; CR.unit = "all"; CR.aud.ckey = null; CR.el.metric = null; CR.aud.metric = null; CR.dc.metric = null; again(); } });
  host.querySelector("#cr-unit").addEventListener("change", (e) => { CR.unit = e.target.value; again(); });
}
const crMetricSel = (d, id) => `<label class="cr-sel">Judge by <select id="${id}" ${embedded ? "disabled" : ""}>${d.metrics.map((m) => `<option value="${m}" ${m === d.metric ? "selected" : ""}>${esc(CR_M[m][0])}</option>`).join("")}</select></label>`;
const crScore = (r, avg) => (r.score == null ? '<span class="sub">–</span>' : `<span class="cr-sbar" title="${r.score} of 100"><i style="width:${r.score}%"></i>${avg == null ? "" : `<b style="left:${Math.min(100, avg)}%"></b>`}</span><span class="cr-snum">${r.score}</span>`);

// the creatives behind a number, in the side panel
function crListOpen(title, pairs, metric) {
  let d = document.getElementById("cr-drawer");
  if (!d) { d = document.createElement("div"); d.id = "cr-drawer"; document.body.appendChild(d); }
  const by = new Map(CR.v.items.map((x) => [`${x.key}\n${x.unit}`, x]));
  const list = pairs.map((p) => by.get(p.join("\n"))).filter(Boolean);
  const draw = () => {
    d.innerHTML = `<div class="cr-scrim"></div><div class="cr-detail" role="dialog" aria-label="${esc(title)}"><button type="button" class="cr-x" aria-label="Close">×</button><h3 class="cr-ltitle">${esc(title)}</h3><p class="sub">${list.length} line${list.length === 1 ? "" : "s"}, biggest spend first. A creative running in two stages has a line for each.</p><ul class="cr-list">${list.slice(0, 100).map((it) => { const { c, name } = crInfo(it); return `<li data-item="${esc(it.key)}" data-unit="${esc(it.unit)}" tabindex="0">${crThumb(c, "sm")}<div><b data-opens>${esc(name)}</b><span class="sub">${esc(CR.v.units[it.unit].label)} · ${crFmt("spend", it.s.spend, true)} · ${esc(CR_M[metric][0])} ${crFmt(metric, crVal(it, metric))}</span>${crQBadge(it)}</div></li>`; }).join("")}</ul></div>`;
    d.querySelector(".cr-x").addEventListener("click", () => { d.innerHTML = ""; });
    d.querySelector(".cr-scrim").addEventListener("click", () => { d.innerHTML = ""; });
    crBindItems(d, { back: draw });
    d.querySelector(".cr-x").focus({ preventScroll: true });
  };
  draw();
}
const crVal = (it, m) => (m === "thrurate" ? (it.s.imp ? it.s.thru / it.s.imp : null) : it.m[m]);

// ---------------------------------------------------------------- Elemental
async function crElemental(host, P, c, g) {
  if (!CR.tg) { host.innerHTML = `<section class="card"><p class="na">${esc(CR.tgNa || "Data unavailable: the tags have not loaded.")}</p></section>`; return; }
  crScope(P, ""); // settles the account and stage
  const seq = (CR.seq = (CR.seq || 0) + 1);
  const q = { account: CR.acct, unit: CR.unit, media: CR.el.media, section: CR.el.section, metric: CR.el.metric };
  let d;
  if (embedded) {
    const all = embedded.creative_elemental || {}, k = `${q.account}|${q.media}|${q.section}|`;
    d = all[k + CR.v.cur_days.join(",")];
    if (!d) throw new Error("the preview carries only the last 7, 14 and 30 days");
  } else d = await crPost("/api/creative/elemental", { ...q, cur_days: g.cur, prev_days: g.prev || [] });
  if (seq !== CR.seq || state.tab !== "creative" || !host.isConnected) return;
  const m = d.metric, secs = CR.tg.sections;
  const again = () => crElemental(host, P, c, g).catch((e) => { host.innerHTML = `<section class="card"><p class="na">Data unavailable: ${esc(e.message)}</p></section>`; });
  CR.redraw = again;
  const media = `<div class="seg" id="cr-media" role="group" aria-label="Media">${["Video", "Image"].map((x) => `<button type="button" data-m="${x}" aria-pressed="${d.media === x}" ${d.section === "retention" && x === "Image" ? "disabled" : ""}>${x}</button>`).join("")}</div>`;
  const bar = `<div class="seg cr-pills" id="cr-sec" role="group" aria-label="Section">${Object.entries(secs).map(([k, l]) => `<button type="button" data-s="${k}" aria-pressed="${d.section === k}">${esc(l)}</button>`).join("")}</div>`;
  const tagged = d.cards.length ? Math.max(...d.cards.map((x) => x.tagged_share || 0)) : 0;
  const intro = `<p class="sub">${d.judged} of ${d.creatives} ${d.media.toLowerCase()} creatives have enough data to judge${d.spend_share == null ? "" : ` (${crFmt("share", d.spend_share)} of their spend)`}. ${esc(CR_M[m][0])} over all of them: <b>${crFmt(m, d.overall.value)}</b>. <b>vs line</b> compares each tag with what its own mix of ${P.accounts[CR.acct].role === "top_funnel" ? "campaigns" : "stages"} should give, so a tag isn't rewarded for running mostly in BOF; above 1.00× is better.</p>`;
  const table = (x, i) => {
    const rows = x.rows.map((r, j) => `<tr class="${r.known ? "" : "cr-dim"}"><td class="text">${esc(r.value)}</td><td class="cr-sc0">${crScore(r)}</td><td>${crFmt(m, r.metric)}<br>${crDelta(m, r.metric, r.prev)}</td><td>${r.index == null || !r.known ? "–" : `${r.index.toFixed(2)}×`}${r.verdict ? `<br><span class="cr-q ${r.verdict === "Winner" ? "q-win" : "q-bleed"}">${r.verdict}</span>` : r.known ? `<br><span class="sub">under ${d.min_creatives} creatives</span>` : ""}</td><td><button type="button" class="cr-link" data-list="${i}:${j}" title="See these creatives">${r.ads} ad${r.ads === 1 ? "" : "s"}</button><br><span class="sub">${r.creatives} creative${r.creatives === 1 ? "" : "s"}</span></td><td>${crFmt("spend", r.spend, true)}<br><span class="sub">${crFmt("share", r.share)}</span></td></tr>`).join("");
    return rgSec(crDimLabel(x.dim), x.tagged_share == null ? "" : `tagged: ${crFmt("share", x.tagged_share)} of spend`, `<div class="table-wrap"><table class="cr-el"><thead><tr><th class="text" scope="col">${esc(crDimLabel(x.dim))}</th><th scope="col">Score</th><th scope="col">${esc(CR_M[m][0])}</th><th scope="col">vs line</th><th scope="col">Ads</th><th scope="col">Spend</th></tr></thead><tbody>${rows || '<tr><td colspan="6" class="text na">No creatives with enough data in these dates.</td></tr>'}</tbody></table></div>`, { comp: `creative-el-${x.dim}` });
  };
  const combo = (n) => {
    const rows = d.combos[n].map((r, j) => `<tr><td class="text">${r.tags.map((t) => `<span class="cr-stage" title="${esc(crDimLabel(t.dim))}">${esc(t.value)}</span>`).join(" + ")}</td><td>${crFmt(m, r.metric)}</td><td>${r.index.toFixed(2)}×</td><td><button type="button" class="cr-link" data-list="c${n}:${j}">${r.ads} ad${r.ads === 1 ? "" : "s"}</button><br><span class="sub">${r.creatives} creatives</span></td><td>${crFmt("spend", r.spend, true)}<br><span class="sub">${crFmt("share", r.share)}</span></td></tr>`).join("");
    return `<h3 class="cr-h3">${n} tags together</h3><div class="table-wrap"><table class="cr-el"><thead><tr><th class="text" scope="col">Combination</th><th scope="col">${esc(CR_M[m][0])}</th><th scope="col">vs line</th><th scope="col">Ads</th><th scope="col">Spend</th></tr></thead><tbody>${rows || `<tr><td colspan="5" class="text na">No ${n}-tag combination with ${d.min_creatives} judged creatives beat its line in these dates.</td></tr>`}</tbody></table></div>`;
  };
  let ret = "";
  if (d.retention) {
    const box = (id, t) => `<div><h3 class="cr-h3">${t}</h3><div class="chart-box cr-ret"><canvas id="${id}" aria-label="${t}"></canvas></div></div>`;
    ret = rgSec("Where people drop off", "share of video starts that reach each point of the video", `<div class="cr-two">${box("cr-ret-s", "By structure")}${box("cr-ret-c", "The six biggest videos")}</div>${d.retention.structures.length ? "" : `<p class="sub">No structure has ${d.min_creatives} judged videos yet, so only the overall curve is drawn.</p>`}`, { comp: "creative-retention" });
  }
  host.innerHTML = crScope(P, media + crMetricSel(d, "cr-metric")) + `${CR.v.preview_note ? `<p class="na">${esc(CR.v.preview_note)}</p>` : ""}${CR.tg.na ? `<p class="na">${esc(CR.tg.na)}</p>` : ""}<div class="cr-main">${bar}${intro}${tagged < 0.5 && d.judged ? '<p class="na">Most of these creatives are not tagged yet: the tagging job works through them, biggest spend first. See Data health.</p>' : ""}${ret}<div class="cr-elgrid">${d.cards.map(table).join("")}</div>
    ${rgSec("Best combinations", `tags that beat their line together, at least ${d.min_creatives} judged creatives each`, combo(2) + combo(3), { comp: "creative-combos" })}
    <p class="legend-note">Score: vs line as 0–100 of the best tag in that card, for tags with ${d.min_creatives}+ judged creatives. Winner = at or above its line. These are associations in what ran, not proof: test a combination before betting on it.</p></div>`;
  crScopeBind(host, again);
  host.querySelector("#cr-media").addEventListener("click", (e) => { const b = e.target.closest("button[data-m]"); if (b && !b.disabled) { CR.el.media = b.dataset.m; again(); } });
  host.querySelector("#cr-sec").addEventListener("click", (e) => { const b = e.target.closest("button[data-s]"); if (b) { CR.el.section = b.dataset.s; CR.el.metric = null; if (b.dataset.s === "retention") CR.el.media = "Video"; again(); } });
  host.querySelector("#cr-metric").addEventListener("change", (e) => { CR.el.metric = e.target.value; again(); });
  host.querySelectorAll("[data-list]").forEach((b) => b.addEventListener("click", () => {
    const [w, j] = b.dataset.list.split(":");
    const r = w[0] === "c" ? d.combos[w.slice(1)][j] : d.cards[w].rows[j];
    crListOpen(w[0] === "c" ? r.tags.map((t) => t.value).join(" + ") : `${crDimLabel(d.cards[w].dim)}: ${r.value}`, r.items, m);
  }));
  if (d.retention) {
    const cols = ["--accent", "--series-1", "--series-2", "--good", "--bad", "--muted", "--ink-2"], lab = ["Start", "25%", "50%", "75%", "95%", "100%"];
    const line = (label, pts, i, dash) => ({ label, data: [1, ...pts], borderColor: css(cols[i % cols.length]), backgroundColor: css(cols[i % cols.length]), borderWidth: 2, pointRadius: 2, borderDash: dash ? [5, 4] : [] });
    const draw = (id, sets) => { const el = document.getElementById(id); if (el) baseChart(el, { type: "line", data: { labels: lab, datasets: sets }, options: { plugins: { legend: { display: true, position: "bottom", labels: { boxWidth: 10, font: { size: 11 } } }, tooltip: { callbacks: { label: (x) => ` ${x.dataset.label}: ${crFmt("share", x.parsed.y)}` } } }, scales: { x: { ticks: { color: css("--muted") }, grid: { display: false } }, y: { min: 0, max: 1, ticks: { color: css("--muted"), callback: (v) => `${Math.round(v * 100)}%` }, grid: { color: css("--line") } } } } }); };
    const short = (n) => (n.length > 34 ? n.slice(0, 32) + "…" : n);
    draw("cr-ret-s", [line("All videos here", d.retention.all, 5, true), ...d.retention.structures.map((s, i) => line(`${s.label} (${s.creatives})`, s.points, i === 5 ? 6 : i))]);
    draw("cr-ret-c", d.retention.creatives.map((s, i) => line(short((P.creatives[s.key] || {}).name || s.key), s.points, i)));
  }
}

// ---------------------------------------------------------------- Audience
const crSeg = (s) => String(s || "unknown").split(" · ").map((x) => x.replace(/_/g, " ").replace(/^./, (y) => y.toUpperCase())).join(" · ").replace(/\bIphone\b/i, "iPhone").replace(/\bIpad\b/i, "iPad").replace(/\bIpod\b/i, "iPod");
async function crAudience(host, P, c, g) {
  crScope(P, "");
  const seq = (CR.seq = (CR.seq || 0) + 1);
  let d;
  if (embedded) {
    d = (embedded.creative_audience || {})[`${CR.acct}|${CR.v.cur_days.join(",")}`];
    if (!d) throw new Error("the preview carries only the last 7, 14 and 30 days");
  } else d = await crPost("/api/creative/audience", { account: CR.acct, unit: CR.unit, metric: CR.aud.metric, ckey: CR.aud.ckey, cur_days: g.cur, prev_days: g.prev || [] });
  if (seq !== CR.seq || state.tab !== "creative" || !host.isConnected) return;
  const again = () => crAudience(host, P, c, g).catch((e) => { host.innerHTML = `<section class="card"><p class="na">Data unavailable: ${esc(e.message)}</p></section>`; });
  CR.redraw = null;
  const m = d.metric, ml = CR_M[m][0];
  // one line per creative, whatever number of stages it runs in
  const pool = new Map();
  for (const it of CR.v.items) if (CR.v.units[it.unit].account === CR.acct && (CR.unit === "all" || it.unit === CR.unit)) pool.set(it.key, (pool.get(it.key) || 0) + it.s.spend);
  const top = [...pool].sort((a, b) => b[1] - a[1]).slice(0, 150).map(([k]) => k);
  if (CR.aud.ckey && !top.includes(CR.aud.ckey)) top.unshift(CR.aud.ckey);
  const nm = (k) => (P.creatives[k] || {}).name || k;
  const pick = embedded ? "" : `<label class="cr-sel">Creative <select id="cr-ackey"><option value="">All creatives</option>${top.map((k) => `<option value="${esc(k)}" ${k === CR.aud.ckey ? "selected" : ""}>${esc(nm(k))}</option>`).join("")}</select></label>`;
  const D0 = d.dims, days = Object.values(D0)[0] || {};
  const short = days.days < days.days_asked ? `<p class="na">Meta's audience breakdowns are kept for the last ${P.settings.breakdown_days || 30} days: this shows ${days.days} of the ${days.days_asked} days picked${days.first ? ` (${esc(days.first)} to ${esc(days.last)})` : ""}.</p>` : "";
  const avgScore = (x) => { const s = x.rows.find((r) => r.score === 100); return !s || x.average == null || !x.average ? null : 100 * (d.higher ? x.average / s.metric : s.metric / x.average); };
  const table = (k, l) => {
    const x = D0[k]; const a = avgScore(x);
    const rows = x.rows.slice(0, 25).map((r) => `<tr><td class="text">${esc(crSeg(r.segment))}</td><td class="cr-sc0">${crScore(r, a)}</td><td>${crFmt(m, r.metric)}${x.compared ? `<br>${crDelta(m, r.metric, r.prev)}` : ""}</td><td>${crFmt("spend", r.spend, true)}<br><span class="sub">${crFmt("share", r.share)}</span></td><td>${crFmt("count", r.results)}</td></tr>`).join("");
    return `<div class="table-wrap"><table class="cr-el"><thead><tr><th class="text" scope="col">${l}</th><th scope="col">Score</th><th scope="col">${esc(ml)}</th><th scope="col">Spend</th><th scope="col">${esc({ roas: "Purchases", cpa: "Purchases", cpatc: "ATCs", cplpv: "LPVs", cpthru: "ThruPlays" }[m] || "Link clicks")}</th></tr></thead><tbody>${rows || '<tr><td colspan="5" class="text na">No spend in these days.</td></tr>'}</tbody></table></div>`;
  };
  const sub = (x) => `${ml} overall ${crFmt(m, x.average)}`;
  const chart = (id, l) => `<div class="chart-box cr-ret"><canvas id="${id}" aria-label="${esc(l)}"></canvas></div>`;
  const has = (k) => D0[k] && D0[k].rows.length;
  host.innerHTML = crScope(P, crMetricSel(d, "cr-ametric") + pick) + `${CR.v.preview_note ? `<p class="na">${esc(CR.v.preview_note)}</p>` : ""}<div class="cr-main">${short}
    ${CR.aud.ckey ? `<p>Showing one creative: <b>${esc(nm(CR.aud.ckey))}</b> <button type="button" class="cr-link" id="cr-aall">Back to all creatives</button></p>` : ""}
    <div class="cr-elgrid">
    ${D0.age ? rgSec("Age", sub(D0.age), `${has("age") ? chart("cr-a-age", "Spend and return by age") + `<p class="legend-note">Two scales: bars are spend (left), the line is ${esc(ml)} (right). Don't compare a bar's height with the line's.</p>` : ""}${table("age", "Age")}`, { comp: "creative-aud-age" }) : ""}
    ${D0.gender ? rgSec("Gender", sub(D0.gender), table("gender", "Gender"), { comp: "creative-aud-gender" }) : ""}
    ${D0.device ? rgSec("Device", sub(D0.device), `${has("device") ? `<div class="cr-two"><div><h3 class="cr-h3">Spend</h3>${chart("cr-a-d1", "Spend by device")}</div><div><h3 class="cr-h3">${esc(ml)}</h3>${chart("cr-a-d2", `${ml} by device`)}</div></div>` : ""}${table("device", "Device")}`, { comp: "creative-aud-device" }) : ""}
    ${D0.placement ? rgSec("Placement", sub(D0.placement), table("placement", "Placement"), { comp: "creative-aud-placement" }) : ""}
    </div>
    <p class="legend-note">Score: ${d.higher ? "a segment's" : "the best segment's"} ${esc(ml)} ÷ ${d.higher ? "the best segment's" : "the segment's own"} × 100; the tick on each bar is the average over all segments. Segments with under ${d.min_results} results have no score. Age, gender, placement and device are four separate cuts of the same spend: Meta doesn't cross them here.${P.accounts[CR.acct].role === "top_funnel" && ["cpatc", "cplpv", "cpthru"].includes(m) ? ` ${esc(ml)} counts only the campaigns run for that goal.` : ""} Low return in a segment can also mean Meta is reaching new people there.</p></div>`;
  crScopeBind(host, again);
  host.querySelector("#cr-ametric").addEventListener("change", (e) => { CR.aud.metric = e.target.value; again(); });
  host.querySelector("#cr-ackey")?.addEventListener("change", (e) => { CR.aud.ckey = e.target.value || null; again(); });
  host.querySelector("#cr-aall")?.addEventListener("click", () => { CR.aud.ckey = null; again(); });
  const ax = (o) => ({ ticks: { color: css("--muted"), ...o }, grid: { display: false } });
  if (has("age")) {
    const rows = [...D0.age.rows].sort((a, b) => a.segment.localeCompare(b.segment));
    baseChart(document.getElementById("cr-a-age"), { type: "bar", data: { labels: rows.map((r) => crSeg(r.segment)), datasets: [{ type: "line", label: ml, data: rows.map((r) => r.metric), yAxisID: "y1", borderColor: css("--accent"), backgroundColor: css("--accent"), borderWidth: 2, pointRadius: 3 }, { label: "Spend", data: rows.map((r) => r.spend), yAxisID: "y", backgroundColor: css("--series-1"), ...barStyle }] }, options: { plugins: { legend: { display: true, position: "bottom", labels: { boxWidth: 10 } }, tooltip: { callbacks: { label: (x) => ` ${x.dataset.label}: ${crFmt(x.dataset.yAxisID === "y1" ? m : "spend", x.parsed.y)}` } } }, scales: { x: ax({}), y: { ...ax({ callback: (v) => mCompactInr(v) }), beginAtZero: true, title: { display: true, text: "Spend" }, grid: { color: css("--line") } }, y1: { ...ax({}), position: "right", beginAtZero: true, title: { display: true, text: ml } } } } });
  }
  if (has("device")) {
    const all = D0.device.rows, rows = all.slice(0, 5), rest = all.slice(5).reduce((t, r) => t + r.spend, 0);
    const cols = ["--series-1", "--series-2", "--accent", "--good", "--muted", "--line"].map((v) => css(v));
    const pie = (id, labels, data, k) => baseChart(document.getElementById(id), { type: "doughnut", data: { labels, datasets: [{ data, backgroundColor: cols, borderColor: css("--surface"), borderWidth: 2 }] }, options: { cutout: "60%", scales: {}, plugins: { legend: { display: true, position: "bottom", labels: { boxWidth: 10, font: { size: 11 } } }, tooltip: { callbacks: { label: (x) => ` ${x.label}: ${crFmt(k, x.raw)}` } } } } });
    pie("cr-a-d1", [...rows.map((r) => crSeg(r.segment)), ...(rest ? ["All the rest"] : [])], [...rows.map((r) => r.spend), ...(rest ? [rest] : [])], "spend");
    pie("cr-a-d2", rows.map((r) => crSeg(r.segment)), rows.map((r) => (r.enough ? r.metric : 0)), m);
  }
}

// ---------------------------------------------------------------- settings
const CR_SET = {
  benchmarks_roas: ["ROAS benchmarks (Sales account)", { TOF: "TOF", MOF: "MOF", BOF: "BOF", Catalog: "Catalog" }],
  gates: ["When a creative is judged", { sales_min_purchases: "Sales: purchases needed", sales_spend_x_cpa: "or spend, × the group's CPA", tf_min_results: "Top Funnel: results needed", tf_spend_x_cpr: "or spend, × cost per result", hard_rule_x: "Retire with no results after, × CPA", learning_hours: "Learning, hours after launch", refresh_sales_share: "Refresh, not Cut: at least this share of the ROAS line", refresh_tf_share: "Refresh, not Cut: cost per result up to, × the line" }],
};
async function crSettingsOpen(done) {
  let d = document.getElementById("cr-drawer");
  if (!d) { d = document.createElement("div"); d.id = "cr-drawer"; document.body.appendChild(d); }
  const close = () => { d.innerHTML = ""; };
  let S;
  try { const r = await fetch("/api/creative/settings", { credentials: "same-origin" }); if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `HTTP ${r.status}`); S = await r.json(); } catch (e) { alert(`Settings could not be loaded: ${e.message}`); return; }
  await crTagsLoad();
  const cur = S.current, dims = Object.entries((CR.tg || { dims: {} }).dims).filter(([, x]) => x.edit && x.values && x.values.length < 20);
  const num = (g, k, l) => `<label><span>${esc(l)}</span><input type="number" step="any" min="0" name="${g}.${k}" value="${cur[g][k]}" required><span class="sub">default ${S.defaults[g][k]}</span></label>`;
  const concept = (tok, tags) => `<details class="cr-con" ${tok ? "" : "open"}><summary>${tok ? `<b>${esc(tok)}</b> → ${esc(Object.values(tags).join(", ") || "no tags")}` : "New word"}</summary><label><span>Word in the ad name</span><input data-tok value="${esc(tok)}" maxlength="60" placeholder="e.g. GreenScreen"></label>${dims.map(([k, x]) => `<label><span>${esc(x.label)}</span><select data-dim="${k}"><option value="">–</option>${x.values.map((v) => `<option ${tags[k] === v ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></label>`).join("")}<button type="button" class="cr-link" data-cdel>Remove this word</button></details>`;
  d.innerHTML = `<div class="cr-scrim"></div><div class="cr-detail" role="dialog" aria-label="Creative settings"><button type="button" class="cr-x" aria-label="Close">×</button><h3>Creative settings</h3><p class="sub">These change the Creative tab for everyone. The Marketing tab's own benchmarks stay as they are.</p>${S.na ? `<p class="na">${esc(S.na)}</p>` : ""}<form class="cr-tagform" id="cr-setform">
    ${Object.entries(CR_SET).map(([g, [t, f]]) => `<h4>${t}</h4>${Object.entries(f).filter(([k]) => k in cur[g]).map(([k, l]) => num(g, k, l)).join("")}`).join("")}
    <h4>AI tagging</h4><label><span>Most to spend a month (₹)</span><input type="number" min="0" step="any" name="cap" value="${cur.monthly_cap_inr}" required><span class="sub">default ${S.defaults.monthly_cap_inr}; tagging stops here until next month</span></label>
    <h4>Words in ad names</h4><p class="sub">A word between underscores in an ad's name sets these tags without AI.</p><div id="cr-cons">${Object.entries(cur.concept_tags).map(([k, v]) => concept(k, v)).join("")}</div><button type="button" class="cr-link" id="cr-cadd">+ Add a word</button>
    <p class="cr-fmsg na" role="alert"></p><div class="cr-fbtn"><button type="submit" class="primary">Save settings</button><button type="button" id="cr-sreset">Back to defaults</button></div></form></div>`;
  d.querySelector(".cr-x").addEventListener("click", close);
  d.querySelector(".cr-scrim").addEventListener("click", close);
  const f = d.querySelector("form"), msg = f.querySelector(".cr-fmsg");
  d.querySelector("#cr-cadd").addEventListener("click", () => d.querySelector("#cr-cons").insertAdjacentHTML("beforeend", concept("", {})));
  d.querySelector("#cr-cons").addEventListener("click", (e) => { if (e.target.closest("[data-cdel]")) e.target.closest(".cr-con").remove(); });
  const save = async (body) => {
    msg.textContent = "";
    try {
      const r = await crPost("/api/creative/settings", body);
      CR.page.settings = { ...CR.page.settings, benchmarks_roas: r.current.benchmarks_roas, gates: r.current.gates };
      CR.cache.clear(); CR.tg = null; close(); done();
    } catch (e) { msg.textContent = `That didn't save: ${e.message}`; }
  };
  f.addEventListener("submit", (e) => {
    e.preventDefault();
    const body = { monthly_cap_inr: Number(f.elements.cap.value), concept_tags: {} };
    for (const [g, [, flds]] of Object.entries(CR_SET)) { body[g] = {}; for (const k of Object.keys(flds)) if (f.elements[`${g}.${k}`]) body[g][k] = Number(f.elements[`${g}.${k}`].value); }
    for (const x of f.querySelectorAll(".cr-con")) {
      const tok = x.querySelector("[data-tok]").value.trim();
      const tags = Object.fromEntries([...x.querySelectorAll("[data-dim]")].filter((s) => s.value).map((s) => [s.dataset.dim, s.value]));
      if (tok && Object.keys(tags).length) body.concept_tags[tok] = tags;
    }
    save(body);
  });
  d.querySelector("#cr-sreset").addEventListener("click", () => { if (confirm("Put every Creative setting back to its default, for everyone?")) save({ reset: true }); });
}

// ---------------------------------------------------------------- Data health
function crEnrichHealth(P) {
  const e = P.enrich;
  if (!e) return '<div class="ck"><span class="spill late"><i></i>AI tagging has not run yet</span><span class="why">Its job runs at 08:20 and 14:20 IST; until then only tags from ad names and Meta show.</span></div>';
  const errs = Object.entries(e.errors || {}), capped = e.stopped === "the monthly AI cap";
  return `<div class="ck"><span class="spill ${errs.length || capped ? "late" : "ok"}"><i></i>${capped ? "AI tagging stopped at the monthly cap" : errs.length ? "AI tagging had a problem" : "AI tagging OK"}</span><span class="why">ran ${esc(String(e.ran_at).replace("T", " ").slice(0, 16))} IST; ${e.tagged} of ${e.creatives} creatives done, ${e.no_asset ? `${e.no_asset} with no picture or copy to look at, ` : ""}${e.backlog} waiting. AI spend in ${esc(e.month)}: <b>${esc(mFormat("currency2", e.spent_inr))}</b> of ${esc(mFormat("currency", e.cap_inr))} (${e.calls} calls).</span></div>
    <p class="sub">Videos opened: ${e.videos_read} of ${e.videos}. For the rest Meta doesn't share the file with the dashboard's token (mostly partnership and creators' own posts), so their hook, structure and language say "Needs Asset Review" until someone sets them.</p>
    ${errs.length ? `<ul class="notes">${errs.map(([k, v]) => `<li><b>${esc(k)}</b>: ${esc(v)}</li>`).join("")}</ul>` : ""}${(e.log || []).length ? `<details class="sub"><summary>Last tagging run's steps</summary><ul class="notes">${e.log.map((l) => `<li>${esc(l)}</li>`).join("")}</ul></details>` : ""}`;
}
