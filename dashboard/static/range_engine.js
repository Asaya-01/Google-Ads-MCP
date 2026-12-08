/* Date-range engine: any range against any comparison, like Shopify's date
   picker, but sale days are only ever compared with sale days and BAU days with
   BAU days. Pure functions over the "days" page (per-day counts), so it can be
   tested in Node.

   - Counts are summed over the days; a count is missing (null, with a reason)
     when any day in the window lacks it. Rates are recomputed from the sums,
     never averaged across days.
   - Changes compare per-day averages for counts (so 5 days against 7 is fair)
     and the rates directly. */
(function (root) {
  "use strict";

  const DAY = 86400000;
  const toMs = (iso) => Date.parse(iso + "T00:00:00Z");
  const iso = (ms) => new Date(ms).toISOString().slice(0, 10);
  const addDays = (s, n) => iso(toMs(s) + n * DAY);
  const diffDays = (a, b) => Math.round((toMs(b) - toMs(a)) / DAY);
  const rangeOf = (a, b) => {
    const out = [];
    for (let d = a; d <= b; d = addDays(d, 1)) out.push(d);
    return out;
  };
  const monthStart = (s) => s.slice(0, 7) + "-01";
  const daysInMonth = (y, m) => new Date(Date.UTC(y, m, 0)).getUTCDate(); // m is 1-12
  function shiftMonths(s, n) {
    // same day of the month, n months away, clamped to the month's length
    const y = +s.slice(0, 4), m = +s.slice(5, 7), d = +s.slice(8, 10);
    const t = y * 12 + (m - 1) + n, ny = Math.floor(t / 12), nm = (t % 12) + 1;
    return `${ny}-${String(nm).padStart(2, "0")}-${String(Math.min(d, daysInMonth(ny, nm))).padStart(2, "0")}`;
  }
  const ratio = (a, b) => (a == null || b == null || b === 0 ? null : a / b);
  const pctChange = (c, p) => (c == null || p == null || p === 0 ? null : (c - p) / p);

  /* The three views, with the D-1 tab's logic everywhere, so every tab shows
     the same numbers:
     - Performance and All: the whole store, as the team's D-1 sheet reads it.
       Orders and GMV are Shopify's own Sales report (Orders and Total sales:
       cancelled orders still count as orders, Total sales nets off returns),
       sessions, add-to-carts and checkouts are the whole store's, and Perf
       sessions are the team's rule. ROAS is Total sales over performance
       spend. The two views differ only in spend: Performance shows sales
       campaigns, All every campaign.
     - Awareness: awareness traffic and the orders and GMV credited to it.
     Fields with no such split say so instead of showing a number that belongs
     to something else. */
  const GK = ["ic", "gk_converted", "gk_address", "gk_payment"];
  const STORE = { orders: "sh_orders", gmv: "sh_sales", store_gmv: "sh_sales", perf_sessions: "report_perf_sessions" };
  const MODES = {
    all: { alias: { ...STORE }, blank: {}, why: "" },
    perf: {
      alias: { ...STORE, meta_spend: "meta_perf_spend", google_spend: "google_perf_spend", spend: "perf_spend", all_spend: "perf_all_spend" },
      blank: {},
      why: "",
    },
    aw: {
      alias: Object.assign(
        { sessions: "awareness_sessions", perf_sessions: "awareness_sessions", atc: "awareness_atc", perf_atc: "awareness_atc",
          orders: "awareness_orders", gmv: "awareness_gmv", meta_spend: "meta_aw_spend", google_spend: "google_aw_spend",
          spend: "aw_spend", perf_spend: "aw_spend", all_spend: "aw_spend", meta_perf_spend: "meta_aw_spend",
          meta_perf_value: "meta_aw_value", google_perf_spend: "google_aw_spend", google_perf_value: "google_aw_value" },
        ...GK.map((k) => ({ [k]: "awareness_" + k }))),
      blank: { new_orders: 1, repeat_orders: 1, new_gmv: 1, repeat_gmv: 1, affiliate_spend: 1, affiliate_revenue: 1, crm_flow_spend: 1,
        crm_flow_revenue: 1, crm_broadcast_spend: 1, crm_broadcast_revenue: 1, crm_spend: 1, crm_revenue: 1, reddit_spend: 1, other_spend: 1, perf_all_spend: 1,
        sh_orders: 1, sh_sales: 1, report_perf_sessions: 1 },
      why: "not an awareness channel, or not split by campaign type",
    },
  };
  /* ROAS, the one the team reads: Shopify's Total sales over the performance
     spend of every channel (Meta, Google and Reddit sales campaigns, CRM,
     affiliates). Awareness and Reach spend are never in it, and it is the
     same number in the Performance and All views. */
  function withStore(D) {
    if (D.fields.includes("store_gmv")) return D;
    return { ...D, fields: D.fields.concat(["store_gmv"]), values: { ...D.values, store_gmv: D.values.gmv || new Array(D.dates.length).fill(null) }, na: { ...D.na, store_gmv: D.na.gmv || {} } };
  }
  function applyMode(D, mode) {
    D = withStore(D);
    const m = MODES[mode] || MODES.all;
    const n = D.dates.length, values = {}, na = {};
    const reasons = m.why ? D.reasons.concat([m.why]) : D.reasons, why = reasons.length - 1;
    for (const k of D.fields) {
      if (m.blank[k]) { values[k] = new Array(n).fill(null); na[k] = { "*": why }; continue; }
      // a field the data does not have yet (an older page) keeps its own values
      const src = m.alias[k] && D.values[m.alias[k]] ? m.alias[k] : k;
      values[k] = D.values[src] || new Array(n).fill(null);
      na[k] = D.na[src] || {};
    }
    return { ...D, values, na, reasons, mode };
  }

  function createEngine(D) {
    const dates = D.dates, FIELDS = D.fields, N = dates.length;
    const at = new Map(dates.map((d, i) => [d, i]));
    const first = dates[0], last = dates[N - 1];
    const phaseOf = (d) => (at.has(d) ? D.phase[at.get(d)] || "bau" : null);
    const noteOf = (d) => (at.has(d) && D.phase_note ? D.phase_note[at.get(d)] || null : null);

    function derive(w) {
      w.aov = ratio(w.gmv, w.orders);
      w.cvr = ratio(w.orders, w.sessions);
      w.atc_rate = ratio(w.atc, w.sessions);
      w.atc_to_ic = ratio(w.ic, w.atc);
      w.ic_to_order = ratio(w.orders, w.ic);
      w.perf_cvr = ratio(w.orders, w.report_perf_sessions);
      w.cps = ratio(w.perf_all_spend, w.sessions);
      w.cps_all = ratio(w.all_spend, w.sessions);
      w.cps_ad = ratio(w.spend, w.sessions);
      w.sh_roas_all = ratio(w.sh_sales, w.all_spend);
      // the same rates on Shopify's own Orders and Total sales (D-1)
      w.sh_aov = ratio(w.sh_sales, w.sh_orders);
      w.sh_cvr = ratio(w.sh_orders, w.sessions);
      w.sh_perf_cvr = ratio(w.sh_orders, w.report_perf_sessions);
      w.sh_ic_to_order = ratio(w.sh_orders, w.ic);
      w.sh_roas = ratio(w.sh_sales, w.perf_all_spend);
      w.perf_overall_roas = ratio(w.gmv, w.perf_all_spend);
      w.roas = ratio(w.store_gmv, w.perf_all_spend);
      // cost per new customer: performance spend over first orders (customers with a Shopify ID)
      w.cpnc = ratio(w.perf_all_spend, w.new_orders);
      w.address_rate = ratio(w.gk_address, w.ic);
      w.payment_rate = ratio(w.gk_payment, w.gk_address);
      w.paid_rate = ratio(w.gk_converted, w.gk_payment);
      w.meta_sales_roas = ratio(w.meta_perf_value, w.meta_perf_spend);
      w.google_sales_roas = ratio(w.google_perf_value, w.google_perf_spend);
      w.mer = ratio(w.gmv, w.spend);
      w.perf_roas = ratio(w.gmv, w.perf_spend);
      w.overall_roas = ratio(w.gmv, w.all_spend);
      w.affiliate_roas = ratio(w.affiliate_revenue, w.affiliate_spend);
      w.crm_roas = ratio(w.crm_revenue, w.crm_spend);
      w.crm_flow_roas = ratio(w.crm_flow_revenue, w.crm_flow_spend);
      w.crm_broadcast_roas = ratio(w.crm_broadcast_revenue, w.crm_broadcast_spend);
      const known = (w.new_orders || 0) + (w.repeat_orders || 0);
      w.new_share = w.new_orders == null ? null : ratio(w.new_orders, known);
      return w;
    }

    /* Sum of the counts over `list` (dates). Days outside the data count as
       missing, with a reason. */
    function windowOf(list) {
      const w = { days: list.length, na: {}, est: {} };
      // spends estimated because a sheet has not reached the day yet: {field: [days]}
      for (const d of list) for (const f of (D.estimated && D.estimated[d]) || []) (w.est[f] = w.est[f] || []).push(d);
      for (const k of FIELDS) {
        let sum = 0, miss = null;
        for (const d of list) {
          const i = at.get(d);
          const v = i === undefined ? null : D.values[k][i];
          if (v == null) {
            if (miss === null) {
              const nk = D.na[k] || {};
              const idx = i === undefined ? undefined : nk[d] !== undefined ? nk[d] : nk["*"];
              miss = idx === undefined ? (i === undefined ? `no data for ${d}` : `not available for ${d}`) : `${D.reasons[idx]} (${d})`;
            }
          } else sum += v;
        }
        if (list.length && miss === null) w[k] = sum;
        else { w[k] = null; w.na[k] = list.length ? miss : "no days in this window"; }
      }
      return derive(w);
    }

    /* Per-day change: counts compare averages, rates compare directly. */
    const RATE_FIELDS = new Set(["cpnc", "roas", "aov", "cvr", "atc_rate", "atc_to_ic", "ic_to_order", "perf_cvr", "cps", "cps_all", "cps_ad", "sh_roas_all", "perf_overall_roas", "sh_aov", "sh_cvr", "sh_perf_cvr", "sh_ic_to_order", "sh_roas", "address_rate", "payment_rate", "paid_rate", "meta_sales_roas", "google_sales_roas", "mer", "perf_roas", "overall_roas", "affiliate_roas", "crm_roas", "crm_flow_roas", "crm_broadcast_roas", "new_share"]);
    function change(cur, prev, key) {
      if (!prev) return null;
      let c = cur[key], p = prev[key];
      if (c == null || p == null) return null;
      if (!RATE_FIELDS.has(key)) { c /= Math.max(cur.days, 1); p /= Math.max(prev.days, 1); }
      return pctChange(c, p);
    }

    // ------------------------------------------------------------- phases
    const inData = (list) => list.filter((d) => at.has(d));
    function runsOf(phase) { // contiguous runs of one phase, oldest first
      const runs = [];
      let cur = null;
      for (const d of dates) {
        if (phaseOf(d) === phase) {
          if (cur && diffDays(cur[cur.length - 1], d) === 1) cur.push(d);
          else runs.push((cur = [d]));
        } else cur = null;
      }
      return runs;
    }

    /* The comparison days for one phase. For "match" the days come from the
       most recent earlier days of the same phase; for the date-based modes
       they are the comparison window's days of that phase. */
    function compareDays(range, cmp, phase) {
      const [a, b] = range, len = diffDays(a, b) + 1;
      if (cmp.mode === "none") return null;
      const keep = (d) => phase === "all" || phaseOf(d) === phase; // "all": every day, sale or not
      if (cmp.mode === "match") {
        const mine = rangeOf(a, b).filter(keep).length;
        const pool = dates.filter((d) => d < a && keep(d));
        const out = [];
        for (let i = pool.length - 1; i >= 0 && out.length < mine; i--) {
          // a sale is one event: stop at a gap, so two sales are never blended
          if (phase === "sale" && out.length && diffDays(pool[i], out[0]) > 7) break;
          out.unshift(pool[i]);
        }
        return out;
      }
      let ca, cb;
      if (cmp.mode === "previous") { cb = addDays(a, -1); ca = addDays(a, -len); }
      else if (cmp.mode === "month") { ca = shiftMonths(a, -1); cb = shiftMonths(b, -1); }
      else if (cmp.mode === "year") { ca = shiftMonths(a, -12); cb = shiftMonths(b, -12); }
      else { ca = cmp.from; cb = cmp.to; }
      if (!ca || !cb || ca > cb) return null;
      return rangeOf(ca, cb).filter(keep);
    }

    const EV = (D.events || []).map((e) => ({ ...e, a: e.start.slice(0, 10), b: e.end.slice(0, 10) }));
    const eventsFor = (list) => (list && list.length ? EV.filter((e) => list.some((d) => d >= e.a && d <= e.b)) : []);

    // true when every one of these fields has a value on that day
    const hasAll = (d, fields) => at.has(d) && fields.every((f) => D.values[f] && D.values[f][at.get(d)] != null);

    function span(list) {
      return list && list.length ? [list[0], list[list.length - 1]] : null;
    }

    /* One block per phase present in the range, each against the same phase
       in the comparison, plus the whole range for reference. */
    function compare(a, b, cmp) {
      const all = inData(rangeOf(a, b));
      const groups = [];
      for (const phase of ["bau", "sale"]) {
        const cur = all.filter((d) => phaseOf(d) === phase);
        if (!cur.length) continue;
        const prevDays = compareDays([a, b], cmp, phase);
        const w = windowOf(cur);
        const pw = prevDays && prevDays.length ? windowOf(prevDays) : null;
        let note = null;
        if (cmp.mode !== "none" && !pw) {
          note = phase === "sale"
            ? "There are no sale days in the comparison period, so there is nothing fair to compare these with. Try “Last matching period”."
            : "There are no BAU days in the comparison period.";
        } else if (pw && cmp.mode !== "match" && pw.days < Math.max(1, Math.round(w.days / 2))) {
          note = `Only ${pw.days} ${phase === "sale" ? "sale" : "BAU"} day${pw.days === 1 ? "" : "s"} in the comparison period against ${w.days}; changes use per-day averages.`;
        }
        if (phase === "sale" && pw && !note) {
          const mine = new Set(eventsFor(cur).map((e) => e.start)), theirs = eventsFor(prevDays);
          if (mine.size && theirs.length && theirs.every((e) => mine.has(e.start))) {
            note = "Both periods are inside the same sale, so this compares later days of that sale with earlier days of it, not two different sales. Choose “Last matching period” to compare with the previous sale.";
          }
        }
        groups.push({ phase, cur, prev: prevDays, w, pw, note, curSpan: span(cur), prevSpan: span(prevDays), curEvents: phase === "sale" ? eventsFor(cur) : [], prevEvents: phase === "sale" ? eventsFor(prevDays) : [], change: (k) => change(w, pw, k) });
      }
      const outside = rangeOf(a, b).length - all.length;
      // days when a sale went live or ended: neither BAU nor sale, so they sit out of both
      const mixed = all.filter((d) => phaseOf(d) === "mixed");
      /* Every picked day, sale, BAU or transition, against every day of the
         comparison period: the default view, the one that ties to a Shopify
         report for the same dates. BAU / Sale are the like-for-like views. */
      let allGroup = null;
      if (all.length) {
        const prev = compareDays([a, b], cmp, "all");
        const w = windowOf(all), pw = prev && prev.length ? windowOf(prev) : null;
        let note = null;
        if (cmp.mode !== "none" && !pw) note = "There are no days with data in the comparison period.";
        else if (pw && cmp.mode !== "match" && pw.days < Math.max(1, Math.round(w.days / 2))) note = `Only ${pw.days} day${pw.days === 1 ? "" : "s"} in the comparison period against ${w.days}; changes use per-day averages.`;
        allGroup = { phase: "all", cur: all, prev, w, pw, note, curSpan: span(all), prevSpan: span(prev), curEvents: eventsFor(all), prevEvents: eventsFor(prev), change: (k) => change(w, pw, k) };
      }
      return { groups, all, outside, mixed, w: windowOf(all), allGroup };
    }

    // ------------------------------------------------------------- presets
    function sales() {
      return runsOf("sale").slice(-4).reverse();
    }
    function presets() {
      const L = last, out = [];
      const mtd = monthStart(L), lmEnd = addDays(mtd, -1), lmStart = monthStart(lmEnd);
      const y = +L.slice(0, 4), m = +L.slice(5, 7);
      const qStart = `${y}-${String(Math.floor((m - 1) / 3) * 3 + 1).padStart(2, "0")}-01`;
      const lqEnd = addDays(qStart, -1), lqStart = `${lqEnd.slice(0, 4)}-${String(Math.floor((+lqEnd.slice(5, 7) - 1) / 3) * 3 + 1).padStart(2, "0")}-01`;
      const quick = (id, label, from, to) => out.push({ id, label, from, to, kind: "quick" });
      quick("yesterday", "Yesterday (D-1)", L, L);
      for (const n of [7, 14, 30, 90]) quick("last" + n, `Last ${n} days`, addDays(L, -(n - 1)), L);
      quick("mtd", "Month to date", mtd, L);
      quick("lastmonth", "Last month", lmStart, lmEnd);
      quick("qtd", "Quarter to date", qStart, L);
      quick("lastq", "Last quarter", lqStart, lqEnd);
      const lab = (s) => new Date(s + "T00:00:00Z").toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
      const span2 = (a, b) => (a === b ? lab(a) : lab(a) + " – " + lab(b));
      const hr = (iso) => { const h = +iso.slice(11, 13) % 24; return h === 0 ? "midnight" : `${h % 12 || 12} ${h < 12 ? "am" : "pm"}`; }; // "2026-10-22T19:00" -> "7 pm"
      const count = (a, b, ph) => rangeOf(a, b).filter((d) => phaseOf(d) === ph).length;
      // sales: found from the hour-by-hour orders, newest first. A sale goes live in the evening,
      // so it runs from that day to the day it ended.
      const events = (D.events || []).slice().reverse().slice(0, 8);
      if (events.length) {
        for (const e of events) {
          const a = e.start.slice(0, 10), b = e.end.slice(0, 10);
          out.push({ id: "sale:" + a, kind: "sale", label: span2(a, b), from: a, to: b,
            sub: `${hr(e.start)} → ${hr(e.end)} · ${count(a, b, "sale")} full sale days · ${e.uplift == null ? "from the team calendar" : e.uplift + "× normal orders"}` });
        }
      } else {
        for (const r of sales().slice(0, 8)) out.push({ id: "sale:" + r[0], kind: "sale", label: span2(r[0], r[r.length - 1]), from: r[0], to: r[r.length - 1], sub: `${r.length} sale days` });
      }
      // BAU: the stretches between sales that are long enough to read
      for (const r of runsOf("bau").filter((r) => r.length >= 3).slice(-6).reverse()) {
        out.push({ id: "bau:" + r[0], kind: "bau", label: span2(r[0], r[r.length - 1]), from: r[0], to: r[r.length - 1], sub: `${r.length} BAU days` });
      }
      return out.map((p) => ({ ...p, from: p.from < first ? first : p.from }));
    }

    return {
      first, last, N, dates, FIELDS,
      phaseOf, noteOf, hasAll, windowOf, change, compare, presets, derive, inData, isRate: (k) => RATE_FIELDS.has(k),
      addDays, diffDays, rangeOf, shiftMonths, monthStart, daysInMonth, iso, toMs, runsOf,
    };
  }

  /* App vs Web (sales channel), applied before the view: the store's
     numbers (Shopify's Orders and Total sales, orders, GMV, new and repeat)
     read from their channel's own fields. App orders are the ones the app
     tags; Shopify records no app sessions and spend is not split by channel,
     so in an App view those fields are blank with the reason, and in the Web
     view spend (and so ROAS and CPS) is blank too. Never mixed or added. */
  const CH_BASES = ["sh_orders", "sh_sales", "orders", "gmv", "new_orders", "repeat_orders", "new_gmv", "repeat_gmv"];
  const CH_SPEND = /spend|_value$|revenue|reach|impressions|clicks|^roas|mer$/;
  const CHANNEL_WHY = {
    app: "Not tracked for the app — Shopify records no app sessions, funnel or app-only spend: this needs the app's own analytics",
    web: "Not split by app vs web — spend is not split between app and web: ROAS and spend show in the All view",
  };
  function applyChannel(D, channel) {
    if (!channel || channel === "all") return D;
    const app = channel.startsWith("app"), why = CHANNEL_WHY[app ? "app" : "web"];
    const n = D.dates.length, values = {}, na = {};
    const reasons = D.reasons.concat([why, "this page was built before the App vs Web split: it fills in on the next refresh"]);
    const wi = reasons.length - 2, old = reasons.length - 1;
    const bases = new Set(CH_BASES), chField = new RegExp(`_(${["app_ios", "app_android", "app", "web"].join("|")})$`);
    for (const k of D.fields) {
      if (bases.has(k)) {
        const src = `${k}_${channel}`;
        values[k] = D.values[src] || new Array(n).fill(null);
        na[k] = D.values[src] ? D.na[src] || {} : { "*": old };
        continue;
      }
      if (chField.test(k) || (!app && !CH_SPEND.test(k))) { values[k] = D.values[k]; na[k] = D.na[k] || {}; continue; }
      values[k] = new Array(n).fill(null); na[k] = { "*": wi };
    }
    return { ...D, values, na, reasons, channel };
  }
  root.createRangeEngine = (D, mode, channel) => createEngine(applyMode(applyChannel(D, channel), mode));
  if (typeof module !== "undefined" && module.exports) module.exports = (D, mode, channel) => createEngine(applyMode(applyChannel(D, channel), mode));
})(typeof window !== "undefined" ? window : globalThis);
