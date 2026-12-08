/* Today tab: App vs Web, the same switch as the other tabs (All | Web | App |
   iOS app | Android app). Inlined into app.html inside the dashboard closure,
   after the Today tab. With "All" (the default) nothing here changes the tab.

   The live job reads the app's Orders and Total sales by IST hour for each
   app platform from Shopify's Sales report, by order tag (mobile_app_ios,
   mobile_app_android: the tag, the platform attribute and source=app agree
   on every order): today in pages/live.json "channels", past days in
   pages/live_history.json "channels". App = those orders; Web = the store
   total less the app, so App + Web is always the All view. Shopify records
   no app sessions (Web's sessions are all of the store's), and spend is not
   split by channel, so those cards say so instead of guessing. */

const liveCh = () => { const c = liveQ().get("ch"); return RG_CHANNELS.some(([k]) => k === c) ? c : "all"; };
function liveSetCh(v) {
  const q = liveQ();
  if (v && v !== "all") q.set("ch", v); else q.delete("ch");
  history.replaceState(null, "", "#live" + (q.toString() ? "?" + q.toString() : ""));
}
const liveChSeg = () => `<div class="seg rg-ch" id="live-ch" role="group" aria-label="Sales channel" title="Which orders the numbers count. Shopify records no app sessions and spend is not split by channel, so the App views show orders, sales and AOV; the Web view adds conversion rate.">${RG_CHANNELS.map(([k, l, tt]) => `<button type="button" data-ch="${k}" title="${esc(tt)}" aria-pressed="${liveCh() === k}">${esc(l)}</button>`).join("")}</div>`;

/* one day's hourly {orders, gmv} for the channel: `total` is the store's
   hours, `chDay` the app's {platform: [orders, sales] | null} */
function liveChHours(total, chDay, ch) {
  const plats = ch === "app_ios" ? ["ios"] : ch === "app_android" ? ["android"] : ["ios", "android"];
  const app = { orders: new Array(24).fill(0), gmv: new Array(24).fill(0) };
  for (const pl of plats) {
    const v = chDay && chDay[pl];
    if (v) for (let h = 0; h < 24; h++) { app.orders[h] += v[0][h] || 0; app.gmv[h] += v[1][h] || 0; }
  }
  if (ch !== "web") return app;
  return { orders: total.orders.map((v, h) => (v == null ? null : v - app.orders[h])), gmv: total.gmv.map((v, h) => (v == null ? null : v - app.gmv[h])) };
}

const LIVE_CH_NA = {
  spend: "Not split by app vs web — Spend is not split between the app and the website, so it shows in the All view only.",
  app: "Not tracked for the app — Shopify records no app sessions, so app conversion needs the app's own analytics.",
  perf: "In the All view — Perf CVR counts all orders against Perf sessions; it is not split by channel.",
};

/* The channel's cards, curves and note, or null for All. `ctx` carries the
   comparison the tab is showing: past (a picked date), typ (typical day). */
function liveChannelView(p, H, t, ctx) {
  const ch = liveCh();
  if (ch === "all" || !p.shopify) return null;
  const sh = p.shopify, label = (RG_CHANNELS.find(([k]) => k === ch) || [])[1], isApp = ch !== "web";
  const note = `<p class="legend-note rg-ch-note">Showing <b>${esc(label)}</b> orders: ${isApp ? "orders tagged by the app (mobile_app_ios / mobile_app_android)" : "every order except the app's"}. ${isApp ? "Sessions, conversion and spend are not tracked for the app." : "Sessions are the whole store's (the app has none); spend is not split."} Spend, campaigns and checkout below are the whole store.</p>`;
  const cards7 = (na) => [["orders", "orders"], ["gmv", "total_sales"], ["aov", "aov"], ["spend", "perf_spend"], ["roas", "blended_roas"], ["cvr", "cvr"], ["perf", "perf_cvr"]]
    .map(([k, id]) => kpiCard(id, { value: null, na: k === "spend" || k === "roas" ? LIVE_CH_NA.spend : k === "perf" ? LIVE_CH_NA.perf : k === "cvr" && isApp ? LIVE_CH_NA.app : na })).join("");
  if (!p.channels) return { ch, label, isApp, note, cards: cards7("The app split fills in on the next live run — the live job has not read the app's orders yet."), today: null, cmp: null };

  const hNow = Math.min(23, Math.floor(t));
  const per = (c) => (c ? c.map((v, h) => (v == null ? null : h ? v - (c[h - 1] ?? 0) : v)) : null);
  const run = (a) => { let r = 0; return a.map((v) => (v == null ? null : (r += v))); };
  const S = sh.curves.series;
  const todayH = liveChHours({ orders: per(S.orders.today), gmv: per(S.gmv.today) }, p.channels.today, ch);
  for (const k of ["orders", "gmv"]) todayH[k] = todayH[k].map((v, h) => (h <= hNow ? v : null));
  const todaySess = isApp ? null : per(S.sessions.today);
  const sum = (a) => (a ? a.reduce((x, v) => x + (v || 0), 0) : null);
  const now = { orders: sum(todayH.orders), gmv: sum(todayH.gmv), sessions: sum(todaySess) };

  // a past day's hours for the channel (null until the history and its app split are loaded)
  const dayH = (d) => {
    if (!H || !H.days[d] || !H.channels || !(d in H.channels)) return null;
    const a = H.days[d], x = liveChHours({ orders: a[0], gmv: a[1] }, H.channels[d], ch);
    return { ...x, sessions: isApp ? null : a[2] };
  };
  const cmpDays = (ctx.past ? [LIVE.date] : ctx.typ ? sh.typical_dates || [] : [H && H.as_of]).filter(Boolean).map(dayH);
  const ready = cmpDays.length && cmpDays.every(Boolean);
  const at = (x, tt) => {
    const o = liveCum(x.orders, tt), g = liveCum(x.gmv, tt), s = x.sessions ? liveCum(x.sessions, tt) : null;
    return { orders: o, gmv: g, aov: o ? g / o : null, cvr: s ? o / s : null };
  };
  const med = (vals) => { const v = vals.filter((x) => x != null).sort((a, b) => a - b); return v.length ? (v.length % 2 ? v[(v.length - 1) / 2] : (v[v.length / 2 - 1] + v[v.length / 2]) / 2) : null; };
  const combine = (list) => (list.length === 1 ? list[0] : Object.fromEntries(["orders", "gmv", "aov", "cvr"].map((k) => [k, med(list.map((m) => m[k]))])));
  const cmpAt = ready ? combine(cmpDays.map((x) => at(x, t))) : null;
  const cmpFull = ready && ctx.past ? at(cmpDays[0], 24) : null;

  const val = { orders: now.orders, gmv: now.gmv, aov: now.orders ? now.gmv / now.orders : null, cvr: !isApp && now.sessions ? now.orders / now.sessions : null };
  const waiting = !ready ? (H && !H.channels ? "the app split of past days fills in on the next live run" : "loading past days…") : "";
  const small = cmpAt && (cmpAt.orders || 0) < METRIC_RULES.min_orders;
  const card = (k, id) => kpiCard(id, {
    value: val[k], prev: cmpAt ? cmpAt[k] ?? null : null, change: cmpAt && cmpAt[k] ? val[k] / cmpAt[k] - 1 : null,
    small: k !== "cvr" && small,
    tipExtra: cmpAt ? `${label} orders only, compared with ${ctx.label} at the same time of day.` : `${label} orders only. No comparison yet: ${waiting}.`,
    sub: cmpFull && cmpFull[k] != null ? `${ctx.dLabel} full day: ${mVal(id, cmpFull[k], true)}` : "",
  });
  const cards = [card("orders", "orders"), card("gmv", "total_sales"), card("aov", "aov"),
    kpiCard("perf_spend", { value: null, na: LIVE_CH_NA.spend }), kpiCard("blended_roas", { value: null, na: LIVE_CH_NA.spend }),
    isApp ? kpiCard("cvr", { value: null, na: LIVE_CH_NA.app }) : card("cvr", "cvr"),
    kpiCard("perf_cvr", { value: null, na: isApp ? LIVE_CH_NA.app : LIVE_CH_NA.perf })].join("");

  // running totals for the chart and the hour table (sessions: Web only)
  const today = { orders: run(todayH.orders), gmv: run(todayH.gmv), sessions: isApp ? null : S.sessions.today };
  let cmp = null;
  if (ready) {
    const curves = cmpDays.map((x) => ({ orders: run(x.orders), gmv: run(x.gmv), sessions: x.sessions ? run(x.sessions) : null }));
    cmp = Object.fromEntries(["orders", "gmv", "sessions"].map((k) => [k, curves[0][k] ? Array.from({ length: 24 }, (_, h) => med(curves.map((c) => c[k] && c[k][h]))) : null]));
  }
  return { ch, label, isApp, note, cards, today, cmp };
}
