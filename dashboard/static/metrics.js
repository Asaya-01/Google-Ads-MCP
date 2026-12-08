/* The metric registry: one place for every metric's name, definition, format,
   which way is good and which tab owns it. Every KPI card, table header and
   tooltip reads from here, so a metric has one name and one format on every
   tab. Inlined into app.html inside the dashboard closure; also loadable in
   Node for the tests (module.exports at the bottom).

   format: currency | count | percent | ratio | pp
   dir:    higher (up is good) | lower (up is bad) | neutral (grey arrows)
   field:  the range engine's field for this metric, where it is one
   base:   what a change is measured against for the "base too small" rule:
           "orders" (comparison orders), "spend" (the metric's own comparison
           value), or none */
const METRICS = {
  // ---------------------------------------------------------------- sales
  total_sales: { label: "Total sales", field: "gmv", format: "currency", dir: "higher", home: "overview", base: "orders",
    def: "Shopify Total sales: gross sales minus discounts and returns, plus shipping and taxes, on valid orders (tests, ASAYASS and ASAYAINF left out). Returns count on the day they are processed, so past days can move slightly.",
    formula: "Shopify Sales report · Total sales", source: "Shopify" },
  orders: { label: "Orders", field: "orders", format: "count", dir: "higher", home: "overview", base: "orders",
    def: "Shopify's Orders: every order placed on the day, cancelled ones included, as in Shopify's Sales report. Tests, ASAYASS and ASAYAINF are left out.",
    formula: "Shopify Sales report · Orders", source: "Shopify" },
  aov: { label: "AOV", field: "aov", format: "currency", dir: "higher", home: "overview", base: "orders",
    def: "Average order value: Total sales ÷ Orders, both from Shopify's Sales report.", formula: "Total sales ÷ Orders", source: "Shopify" },
  // ---------------------------------------------------------------- spend and return
  perf_spend: { label: "Performance spend", field: "perf_all_spend", format: "currency", dir: "neutral", home: "marketing", base: "spend",
    def: "Spend on sales campaigns on every channel: Meta and Google sales campaigns, Reddit performance, CRM (flows + broadcasts) and affiliates. Awareness, Reach and Reddit traffic spend are never in it.",
    formula: "Meta perf + Google perf + Reddit + CRM + affiliates", source: "Meta API, Google Ads API, spend sheets" },
  blended_roas: { label: "Blended ROAS", field: "roas", format: "ratio", dir: "higher", home: "marketing", base: "orders",
    def: "Shopify Total sales ÷ Performance spend. One store-level return on every performance rupee; awareness and Reach spend are never in it.",
    formula: "Total sales ÷ Performance spend", source: "Shopify, spend sources" },
  meta_platform_roas: { label: "Meta Platform ROAS", field: "meta_sales_roas", format: "ratio", dir: "higher", home: "marketing", base: "spend", baseField: "meta_perf_spend", scoped: true,
    def: "Purchase value Meta attributes to its sales campaigns ÷ their spend. Platforms over-attribute, so platform totals add up to more than Shopify's.",
    formula: "Meta purchase value ÷ Meta sales-campaign spend", source: "Meta API" },
  google_platform_roas: { label: "Google Platform ROAS", field: "google_sales_roas", format: "ratio", dir: "higher", home: "marketing", base: "spend", baseField: "google_perf_spend", scoped: true,
    def: "Conversion value Google Ads attributes to its sales campaigns ÷ their spend. Brand Search, Brand PMax and Non-brand PMax are split in the tree below.",
    formula: "Google conversion value ÷ Google sales-campaign spend", source: "Google Ads API" },
  cps: { label: "CPS", field: "cps", format: "currency2", dir: "lower", home: "marketing", base: "spend", baseField: "perf_all_spend",
    def: "Cost per session: Performance spend ÷ all store sessions.", formula: "Performance spend ÷ Sessions", source: "Spend sources, Shopify" },
  cpp: { label: "Cost per purchase", format: "currency", dir: "lower", home: "marketing", base: "spend", scoped: true,
    def: "Ad spend ÷ the purchases the platforms report (Meta purchases + Google conversions), on the campaigns in view.",
    formula: "Meta + Google spend ÷ platform purchases", source: "Meta API, Google Ads API" },
  meta_spend: { label: "Meta spend", field: "meta_spend", format: "currency", dir: "neutral", home: "marketing", base: "spend", scoped: true,
    def: "Meta spend on the campaigns in view (sales campaigns in Performance).", formula: "Meta API", source: "Meta API" },
  google_spend: { label: "Google spend", field: "google_spend", format: "currency", dir: "neutral", home: "marketing", base: "spend", scoped: true,
    def: "Google Ads spend on the campaigns in view (sales campaigns in Performance).", formula: "Google Ads API", source: "Google Ads API" },
  channel_spend: { label: "Spend", format: "currency", dir: "neutral", home: "marketing", base: "spend", scoped: true,
    def: "What the channel cost on the campaigns in view: Meta and Google from their APIs, affiliate, CRM and Reddit from the spend sheets (estimated for days the sheets have not reached yet).",
    formula: "Spend per channel", source: "Meta API, Google Ads API, spend sheets" },
  lc_sessions: { label: "Sessions", format: "count", dir: "neutral", home: "marketing", base: "orders",
    def: "Shopify sessions credited to the channel by the visit's UTM.", formula: "Shopify sessions by UTM", source: "Shopify" },
  lc_orders: { label: "Orders (last click)", format: "count", dir: "higher", home: "marketing", base: "orders",
    def: "Valid orders placed (not cancelled), credited to the channel by the UTM GoKwik recorded for the visit that converted. Orders with no GoKwik record are \"Not in GoKwik\".",
    formula: "Orders placed by last-click UTM", source: "Shopify orders, GoKwik" },
  lc_sales: { label: "Sales (last click)", format: "currency", dir: "higher", home: "marketing", base: "orders",
    def: "Order value of those orders as placed. Channel rows plus cancellations, returns and edits add up to Shopify's Total sales, the headline.",
    formula: "Σ order total of orders placed, by last-click UTM", source: "Shopify orders, GoKwik" },
  platform_revenue: { label: "Platform revenue", format: "currency", dir: "higher", home: "marketing", base: "spend",
    def: "Revenue the platform credits to itself (Meta purchase value, Google conversion value, the CRM and affiliate sheets). Platforms over-attribute: their totals add up to more than Shopify's.",
    formula: "Reported by each platform", source: "Meta API, Google Ads API, sheets" },
  platform_roas: { label: "Platform ROAS", format: "ratio", dir: "higher", home: "marketing", base: "spend",
    def: "Platform revenue ÷ spend, on sales campaigns. What the platform claims, not Shopify.", formula: "Platform revenue ÷ Spend", source: "Platforms" },
  platform_purchases: { label: "Platform purchases", format: "count", dir: "higher", home: "marketing", base: "spend",
    def: "Purchases the platform credits to itself.", formula: "Reported by each platform", source: "Meta API, Google Ads API" },
  // ---------------------------------------------------------------- funnel
  sessions: { label: "Sessions", field: "sessions", format: "count", dir: "neutral", home: "funnel", base: "orders",
    def: "All Shopify store sessions.", formula: "Shopify sessions", source: "Shopify" },
  perf_sessions: { label: "Perf sessions", field: "perf_sessions", format: "count", dir: "neutral", home: "funnel", base: "orders",
    def: "Sessions from the team's performance sources: a paid, affiliate or CRM source with a UTM campaign, not awareness.", formula: "Shopify sessions by UTM, the team's rule", source: "Shopify" },
  atc: { label: "ATC", field: "atc", format: "count", dir: "higher", home: "funnel", base: "orders",
    def: "Sessions with an add to cart.", formula: "Shopify sessions with cart additions", source: "Shopify" },
  ic: { label: "Checkout started", short: "IC", field: "ic", format: "count", dir: "higher", home: "funnel", base: "orders",
    def: "Checkouts started (initiated checkout), from GoKwik.", formula: "GoKwik checkout started", source: "GoKwik" },
  atc_rate: { label: "Sessions → ATC", field: "atc_rate", format: "percent", dir: "higher", home: "funnel", base: "orders",
    def: "Share of sessions that added to cart.", formula: "ATC ÷ Sessions", source: "Shopify" },
  cpnc: { label: "Cost per new customer", short: "CAC", field: "cpnc", format: "currency", dir: "lower", home: "overview", base: "orders",
    def: "Performance spend (every channel, sales campaigns only) ÷ new customers: orders that were a customer's first valid order ever (not test, cancelled, sample or influencer; orders with a Shopify customer ID). The same new-customer rule as the Retention tab's New orders.",
    formula: "Performance spend ÷ first-time customers' orders", source: "Spend sources, Shopify orders (BigQuery)" },
  perf_atc_rate: { label: "Perf ATC rate", format: "percent", dir: "higher", home: "funnel", base: "orders",
    def: "Share of Performance sessions that added to cart: the same sessions as Perf Sessions (the team's paid, affiliate and CRM sources with a UTM campaign; awareness and Reach left out). Unlike the blended rate, it does not move when awareness traffic swings.",
    formula: "Perf sessions with an add-to-cart ÷ Perf Sessions", source: "Shopify" },
  order_value_placed: { label: "Order value placed", format: "currency", dir: "higher", home: "overview", base: "orders",
    def: "The order totals of orders created in the period, before any return, cancellation or edit processed later. Unlike Total sales, a return landing today (e.g. from Uniware) does not pull it down. Never called gross sales: Shopify's gross sales is sales before discounts.",
    formula: "Σ order totals of orders created (Shopify Total sales without sales reversals)", source: "Shopify" },
  gk_conv_tagged: { label: "GoKwik conversion (tagged)", format: "percent", dir: "higher", home: "funnel", base: "orders",
    def: "Orders ÷ checkouts started in GoKwik, for checkouts with a UTM source (direct left out).", formula: "Sessions converted ÷ Checkout started, UTM source not direct", source: "GoKwik" },
  gk_method_to_order: { label: "Method selected → order", format: "percent", dir: "higher", home: "funnel", base: "orders",
    def: "Share of GoKwik checkouts with a payment method chosen that became an order: where payment failures show.", formula: "Sessions converted ÷ Payment method selected", source: "GoKwik" },
  gk_payment_to_method: { label: "Payment step → method", format: "percent", dir: "higher", home: "funnel", base: "orders",
    def: "Share of GoKwik checkouts that reached the payment step and chose a method.", formula: "Payment method selected ÷ Payment step reached", source: "GoKwik" },
  atc_to_ic: { label: "ATC → IC", field: "atc_to_ic", format: "percent", dir: "higher", home: "funnel", base: "orders",
    def: "Share of add-to-cart sessions that started checkout.", formula: "Checkout started ÷ ATC", source: "Shopify, GoKwik" },
  ic_to_order: { label: "IC → Order", field: "ic_to_order", format: "percent", dir: "higher", home: "funnel", base: "orders",
    def: "Orders per checkout started.", formula: "Orders ÷ Checkout started", source: "Shopify, GoKwik" },
  cvr: { label: "CVR", field: "cvr", format: "percent", dir: "higher", home: "funnel", base: "orders",
    def: "Conversion rate: Orders ÷ all Sessions.", formula: "Orders ÷ Sessions", source: "Shopify" },
  perf_cvr: { label: "Perf CVR", field: "perf_cvr", format: "percent", dir: "higher", home: "funnel", base: "orders",
    def: "Orders ÷ Perf sessions.", formula: "Orders ÷ Perf sessions", source: "Shopify" },
  // ---------------------------------------------------------------- products
  units: { label: "Units", format: "count", dir: "higher", home: "products", base: "orders",
    def: "Units bought, with freebies, merch, books and gummies left out. Valid orders only: not test, not cancelled, not ASAYASS or ASAYAINF.",
    formula: "Σ quantity of kept lines", source: "Shopify orders (BigQuery)" },
  product_revenue: { label: "Product revenue", format: "currency", dir: "higher", home: "products", base: "orders",
    def: "Item sales of the orders placed (line total sales of kept lines). Unlike Total sales it does not take off cancellations or returns, so it does not equal the headline.",
    formula: "Σ line total sales of kept lines", source: "Shopify orders (BigQuery)" },
  items_per_order: { label: "Items per order", format: "decimal", dir: "higher", home: "products", base: "orders",
    def: "Kept items ÷ valid orders: freebies, merch, books and gummies are not items; tests, cancelled orders, ASAYASS and ASAYAINF are not orders.",
    formula: "Kept units ÷ valid orders", source: "Shopify orders (BigQuery)" },
  basket_products: { label: "Basket size", format: "count", dir: "neutral", home: "products", base: "orders",
    def: "How many products an order holds. Each kept order line counts its quantity × the products in one unit: a combo counts the products inside it (Target & Fade Duo 2, Even-tone Body Trio 3, a 4-step set 4), a pack of 2 counts 2, a single SKU 1. Freebies, merch, books and gummies count 0. Tests, cancelled orders, ASAYASS and ASAYAINF are not orders.",
    formula: "Σ kept lines (quantity × products per unit)", source: "Shopify orders (BigQuery) + combo contents (config basket.combo_products) + pack sizes (Shopify catalog)" },
  multi_item_share: { label: "Multi-item orders", format: "percent", dir: "higher", home: "products", base: "orders",
    def: "Share of valid orders with two or more kept items.", formula: "Orders with 2+ items ÷ valid orders", source: "Shopify orders (BigQuery)" },
  landed_discount: { label: "Landed discount", format: "percent", dir: "lower", home: "products", base: "orders",
    def: "How far below MRP the units sold: 1 − revenue ÷ MRP value, on units with a Shopify compare-at price. Today's MRP is used for past dates.",
    formula: "1 − revenue ÷ (MRP × units)", source: "Shopify orders, Shopify catalog" },
  // ---------------------------------------------------------------- retention
  new_share: { label: "New-customer share", field: "new_share", format: "percent", dir: "higher", home: "retention", base: "orders",
    def: "Share of orders that were a customer's first valid order (orders with a customer ID).", formula: "New ÷ (new + repeat) orders", source: "Shopify orders (BigQuery)" },
  new_orders: { label: "New-customer orders", short: "New orders", field: "new_orders", format: "count", dir: "higher", home: "retention", base: "orders",
    def: "Orders that were a customer's first valid order.", formula: "Rank 1 of a customer's valid orders", source: "Shopify orders (BigQuery)" },
  repeat_orders: { label: "Repeat orders", field: "repeat_orders", format: "count", dir: "higher", home: "retention", base: "orders",
    def: "Orders by customers who had ordered before.", formula: "Rank 2+ of a customer's valid orders", source: "Shopify orders (BigQuery)" },
  // ---------------------------------------------------------------- Meta view (platform data)
  /* mv: how the Meta view works the metric out from summed bases at any
     level: num, or num ÷ den (× mul). Ratios are never averaged. */
  m_spend: { label: "Spend", format: "currency", dir: "neutral", home: "marketing", base: "spend", mv: { num: "spend" }, def: "Meta spend on the ads in view.", formula: "Σ spend", source: "Meta API" },
  m_impr: { label: "Impressions", format: "count", dir: "neutral", home: "marketing", base: "spend", mv: { num: "impr" }, def: "Times the ads were shown.", formula: "Σ impressions", source: "Meta API" },
  m_reach: { label: "Reach", format: "count", dir: "neutral", home: "marketing", base: "spend", def: "Unique people reached in the period. It cannot be added up from days or rows, so it is asked of Meta for each period and selection; across both accounts it is an upper bound.", formula: "Meta unique reach", source: "Meta API" },
  m_freq: { label: "Frequency", format: "decimal", dir: "neutral", home: "marketing", base: "spend", def: "Impressions per person reached. Above 3 on performance ads is a creative-fatigue risk.", formula: "Impressions ÷ Reach", source: "Meta API" },
  m_cpm: { label: "CPM", format: "currency", dir: "lower", home: "marketing", base: "spend", mv: { num: "spend", den: "impr", mul: 1000 }, def: "Cost per 1,000 impressions.", formula: "Spend ÷ Impressions × 1,000", source: "Meta API" },
  m_link: { label: "Link clicks", format: "count", dir: "higher", home: "marketing", base: "spend", mv: { num: "link" }, def: "Clicks on the ad's link (not all clicks).", formula: "Σ link clicks", source: "Meta API" },
  m_ctr: { label: "CTR (link)", format: "percent", dir: "higher", home: "marketing", base: "spend", mv: { num: "link", den: "impr" }, def: "Link clicks per impression.", formula: "Link clicks ÷ Impressions", source: "Meta API" },
  m_cpc: { label: "CPC (link)", format: "currency2", dir: "lower", home: "marketing", base: "spend", mv: { num: "spend", den: "link" }, def: "Cost per link click.", formula: "Spend ÷ Link clicks", source: "Meta API" },
  m_lpv: { label: "Landing page views", short: "LPV", format: "count", dir: "higher", home: "marketing", base: "spend", mv: { num: "lpv" }, def: "Clicks that loaded the landing page.", formula: "Σ landing page views", source: "Meta API" },
  m_lpv_rate: { label: "LPV rate", format: "percent", dir: "higher", home: "marketing", base: "spend", mv: { num: "lpv", den: "link" }, def: "Landing page views per link click: a drop means people click but the page does not load (slow page, bounce before load).", formula: "LPV ÷ Link clicks", source: "Meta API" },
  m_cplpv: { label: "Cost per LPV", format: "currency2", dir: "lower", home: "marketing", base: "spend", mv: { num: "spend", den: "lpv" }, def: "Spend per landing page view (the sheet's CPLV).", formula: "Spend ÷ LPV", source: "Meta API" },
  m_atc: { label: "Add to carts", short: "ATC", format: "count", dir: "higher", home: "marketing", base: "spend", mv: { num: "atc" }, def: "Add-to-cart events Meta attributes to the ads (one action type, so never double counted). Attributed with view-through, so it can exceed LPV.", formula: "Σ add to cart", source: "Meta API" },
  m_atc_rate: { label: "ATC rate", format: "percent", dir: "higher", home: "marketing", base: "spend", mv: { num: "atc", den: "lpv" }, def: "Add to carts per landing page view.", formula: "ATC ÷ LPV", source: "Meta API" },
  m_cpatc: { label: "Cost per ATC", format: "currency2", dir: "lower", home: "marketing", base: "spend", mv: { num: "spend", den: "atc" }, def: "Spend per add to cart.", formula: "Spend ÷ ATC", source: "Meta API" },
  m_purch: { label: "Purchases", format: "count", dir: "higher", home: "marketing", base: "spend", mv: { num: "purch" }, def: "Purchases Meta attributes to the ads (platform data, each ad set's own attribution).", formula: "Σ purchases", source: "Meta API" },
  m_purch_rate: { label: "Purchase rate", format: "percent", dir: "higher", home: "marketing", base: "spend", mv: { num: "purch", den: "link" }, def: "Purchases per link click (the sheet's Conv%).", formula: "Purchases ÷ Link clicks", source: "Meta API" },
  m_purch_from_atc: { label: "Purchase rate from ATC", format: "percent", dir: "higher", home: "marketing", base: "spend", mv: { num: "purch", den: "atc" }, def: "Purchases per add to cart.", formula: "Purchases ÷ ATC", source: "Meta API" },
  m_cpp: { label: "Cost per purchase", format: "currency", dir: "lower", home: "marketing", base: "spend", mv: { num: "spend", den: "purch" }, def: "Spend per purchase Meta reports. Not acquisition cost: Meta's purchases include repeat buyers.", formula: "Spend ÷ Purchases", source: "Meta API" },
  m_rev: { label: "Platform revenue", format: "currency", dir: "higher", home: "marketing", base: "spend", mv: { num: "rev" }, def: "Purchase value Meta credits to the ads. Platforms over-attribute: this adds up to more than Shopify.", formula: "Σ purchase value", source: "Meta API" },
  m_roas: { label: "Platform ROAS", format: "ratio", dir: "higher", home: "marketing", base: "spend", mv: { num: "rev", den: "spend" }, def: "Platform revenue ÷ spend: what Meta claims, not Shopify.", formula: "Platform revenue ÷ Spend", source: "Meta API" },
  m_aov: { label: "AOV (platform)", format: "currency", dir: "higher", home: "marketing", base: "spend", mv: { num: "rev", den: "purch" }, def: "Platform revenue per platform purchase.", formula: "Platform revenue ÷ Purchases", source: "Meta API" },
  m_v3s: { label: "3-second plays", format: "count", dir: "higher", home: "marketing", base: "spend", mv: { num: "v3s" }, def: "Video plays of at least 3 seconds.", formula: "Σ 3-second plays", source: "Meta API" },
  m_hook: { label: "Hook rate", format: "percent", dir: "higher", home: "marketing", base: "spend", mv: { num: "v3s", den: "impr" }, def: "3-second plays per impression: how often the opening stops the scroll (video ads).", formula: "3-second plays ÷ Impressions", source: "Meta API" },
  // ---------------------------------------------------------------- Google view (platform data)
  /* gv: how the Google view works the metric out from summed bases at any
     level (num, or num ÷ den × mul); "isn" marks a Search impression-share
     metric, "vid" a video metric (shown as "—" where the report has none). */
  g_cost: { label: "Cost", format: "currency", dir: "neutral", home: "marketing", base: "spend", gv: { num: "cost" }, def: "Google Ads cost of the campaigns in view.", formula: "Σ cost", source: "Google Ads API" },
  g_impr: { label: "Impressions", short: "Impr.", format: "count", dir: "neutral", home: "marketing", base: "spend", gv: { num: "impr" }, def: "Times the ads were shown.", formula: "Σ impressions", source: "Google Ads API" },
  g_clicks: { label: "Clicks", format: "count", dir: "higher", home: "marketing", base: "spend", gv: { num: "clicks" }, def: "Clicks on the ads.", formula: "Σ clicks", source: "Google Ads API" },
  g_ctr: { label: "CTR", format: "percent", dir: "higher", home: "marketing", base: "spend", gv: { num: "clicks", den: "impr" }, def: "Clicks per impression.", formula: "Clicks ÷ Impressions", source: "Google Ads API" },
  g_cpc: { label: "CPC", format: "currency2", dir: "lower", home: "marketing", base: "spend", gv: { num: "cost", den: "clicks" }, def: "Cost per click.", formula: "Cost ÷ Clicks", source: "Google Ads API" },
  g_cpm: { label: "CPM", format: "currency", dir: "lower", home: "marketing", base: "spend", gv: { num: "cost", den: "impr", mul: 1000 }, def: "Cost per 1,000 impressions (secondary for Search, primary for video).", formula: "Cost ÷ Impressions × 1,000", source: "Google Ads API" },
  g_conv: { label: "Conversions", short: "Conv.", format: "count", dir: "higher", home: "marketing", base: "spend", gv: { num: "conv" }, def: "Purchases Google attributes to the ads: the purchase conversion action only (never All conversions, never add-to-cart). Data-driven attribution, so they can be fractional; by click date.", formula: "Σ conversions, purchase action", source: "Google Ads API" },
  g_value: { label: "Platform conv. value", short: "Conv. value", format: "currency", dir: "higher", home: "marketing", base: "spend", gv: { num: "value" }, def: "Purchase value Google credits to the ads (purchase action only). Platforms over-attribute: this adds up to more than Shopify.", formula: "Σ conversion value, purchase action", source: "Google Ads API" },
  g_roas: { label: "Platform ROAS", short: "ROAS", format: "ratio", dir: "higher", home: "marketing", base: "spend", gv: { num: "value", den: "cost" }, def: "Platform conv. value ÷ cost: what Google claims, not Shopify. Never shown for Awareness.", formula: "Platform conv. value ÷ Cost", source: "Google Ads API" },
  g_cvr: { label: "Conv. rate", format: "percent", dir: "higher", home: "marketing", base: "spend", gv: { num: "conv", den: "clicks" }, def: "Conversions per click (the sheet's Conv%).", formula: "Conversions ÷ Clicks", source: "Google Ads API" },
  g_cpa: { label: "CPA", format: "currency", dir: "lower", home: "marketing", base: "spend", gv: { num: "cost", den: "conv" }, def: "Cost per conversion. Not acquisition cost (the sheet's \"CAC\"): Google's conversions include repeat buyers.", formula: "Cost ÷ Conversions", source: "Google Ads API" },
  g_aov: { label: "AOV (platform)", short: "AOV", format: "currency", dir: "higher", home: "marketing", base: "spend", gv: { num: "value", den: "conv" }, def: "Platform conv. value per conversion.", formula: "Platform conv. value ÷ Conversions", source: "Google Ads API" },
  g_oconv: { label: "Add to carts (bid goal)", short: "ATC", format: "count", dir: "higher", home: "marketing", base: "spend", gv: { num: "oconv" }, def: "Conversions of actions other than purchase that a campaign bids on (today: an awareness Demand Gen campaign's add-to-cart). Kept apart from Conversions.", formula: "Σ conversions, other actions", source: "Google Ads API" },
  g_is: { label: "Search impr. share", short: "Impr. share", format: "percent", dir: "higher", home: "marketing", base: "spend", gv: { num: "isimpr", den: "elig", isn: true }, def: "Impressions ÷ the impressions the ads were eligible for (Search only). Google reports under 10% as 10%.", formula: "Σ impressions ÷ Σ eligible impressions", source: "Google Ads API" },
  g_abs: { label: "Abs. top impr. share", short: "Abs. top IS", format: "percent", dir: "higher", home: "marketing", base: "spend", gv: { num: "abs", den: "elig", isn: true }, def: "Share of eligible impressions shown in the very first position: Brand Search's key defence metric.", formula: "Σ abs.-top impressions ÷ Σ eligible impressions", source: "Google Ads API" },
  g_top: { label: "Top impr. share", format: "percent", dir: "higher", home: "marketing", base: "spend", gv: { num: "top", den: "elig", isn: true }, def: "Share of eligible impressions shown above the organic results.", formula: "Σ top impressions ÷ Σ eligible impressions", source: "Google Ads API" },
  g_lost_rank: { label: "Lost IS (rank)", format: "percent", dir: "lower", home: "marketing", base: "spend", gv: { num: "lrank", den: "elig", isn: true }, def: "Share of eligible impressions lost to ad rank (bid, quality).", formula: "Σ impressions lost to rank ÷ Σ eligible impressions", source: "Google Ads API" },
  g_lost_budget: { label: "Lost IS (budget)", format: "percent", dir: "lower", home: "marketing", base: "spend", gv: { num: "lbudget", den: "elig", isn: true }, def: "Share of eligible impressions lost because the budget ran out (campaign level only).", formula: "Σ impressions lost to budget ÷ Σ eligible impressions", source: "Google Ads API" },
  g_views: { label: "Views", format: "count", dir: "higher", home: "marketing", base: "spend", gv: { num: "views", vid: true }, def: "TrueView video views.", formula: "Σ TrueView views", source: "Google Ads API" },
  g_view_rate: { label: "View rate", format: "percent", dir: "higher", home: "marketing", base: "spend", gv: { num: "views", den: "impr", vid: true }, def: "Views per impression (video).", formula: "Views ÷ Impressions", source: "Google Ads API" },
  g_cpv: { label: "CPV", format: "currency2", dir: "lower", home: "marketing", base: "spend", gv: { num: "cost", den: "views", vid: true }, def: "Cost per view (video).", formula: "Cost ÷ Views", source: "Google Ads API" },
  g_q25: { label: "Watched 25%", format: "percent", dir: "higher", home: "marketing", base: "spend", gv: { num: "q25", den: "impr", vid: true }, def: "Share of impressions where the video played to 25%.", formula: "Σ 25% plays ÷ Impressions", source: "Google Ads API" },
  g_q50: { label: "Watched 50%", format: "percent", dir: "higher", home: "marketing", base: "spend", gv: { num: "q50", den: "impr", vid: true }, def: "Share of impressions where the video played to 50%.", formula: "Σ 50% plays ÷ Impressions", source: "Google Ads API" },
  g_q75: { label: "Watched 75%", format: "percent", dir: "higher", home: "marketing", base: "spend", gv: { num: "q75", den: "impr", vid: true }, def: "Share of impressions where the video played to 75%.", formula: "Σ 75% plays ÷ Impressions", source: "Google Ads API" },
  g_q100: { label: "Watched 100%", format: "percent", dir: "higher", home: "marketing", base: "spend", gv: { num: "q100", den: "impr", vid: true }, def: "Share of impressions where the video played to the end (watch-through).", formula: "Σ 100% plays ÷ Impressions", source: "Google Ads API" },
  g_reach: { label: "Reach", format: "count", dir: "neutral", home: "marketing", base: "spend", def: "Unique users reached in the period, asked of Google for each period and selection (it cannot be added up from days); across campaigns an upper bound.", formula: "Google unique users", source: "Google Ads API" },
  g_freq: { label: "Avg. frequency", format: "decimal", dir: "neutral", home: "marketing", base: "spend", def: "Impressions per unique user.", formula: "Impressions ÷ Reach", source: "Google Ads API" },
  g_leak: { label: "Brand-term share of non-brand conv. value", short: "Brand leakage", format: "percent", dir: "lower", home: "marketing", base: "spend", def: "Share of non-brand conversion value that came from searches containing a brand term (the brand name and its misspellings; product names are not brand terms). From PMax search insights and Search search terms. Above 10% non-brand ROAS is inflated by brand demand.", formula: "Brand-term conv. value ÷ conv. value with a known query", source: "Google Ads API" },
  // ---------------------------------------------------------------- CRO (Cooee on-site tracking; differs from Shopify, see Data health)
  cro_rpv: { label: "RPV", format: "currency2", dir: "higher", home: "cro", base: "orders", def: "Revenue per visitor: Cooee revenue ÷ distinct visitors for exactly these dates (asked of Cooee for the range: visitors do not add up across days).", formula: "Revenue ÷ unique visitors", source: "Cooee" },
  cro_rps: { label: "Revenue per session", short: "RPS", format: "currency2", dir: "higher", home: "cro", base: "orders", def: "Cooee revenue ÷ Cooee sessions. Adds up across days, so it is the per-row and daily measure.", formula: "Revenue ÷ sessions", source: "Cooee" },
  cro_cvr: { label: "CVR (Cooee)", format: "percent", dir: "higher", home: "cro", base: "orders", def: "Sessions with an order ÷ sessions, by Cooee's on-site tracking. Not the store CVR on Funnel (Shopify).", formula: "Sessions with order ÷ sessions", source: "Cooee" },
  aw_rel_index: { label: "Relative index", format: "ratio", dir: "higher", home: "awareness", base: "orders", def: "A geo's sales against its own 12-week baseline, divided by the rest of India's sales against theirs. 1.08 = the geo grew 8% more than the rest. 'Clean' leaves out geos with other awareness media that week. Read it with share: share can rise only because other geos fell.", formula: "(geo week ÷ geo 12-week baseline) ÷ (rest week ÷ rest 12-week baseline)", source: "Maplemonk sales (geo-trackable channels)" },
  aw_share: { label: "Share of India", format: "percent", dir: "neutral", home: "awareness", base: "orders", def: "The geo's share of geo-trackable sales (website, Amazon 3P, Flipkart, Myntra, quick commerce, CRED). Never read alone: see the relative index.", formula: "Geo sales ÷ India geo-trackable sales", source: "Maplemonk sales" },
  aw_mde: { label: "MDE", format: "percent", dir: "lower", home: "awareness", base: "orders", def: "Minimum detectable effect: the smallest lift a geo test of that length can detect with 80% power at alpha 0.1, from GeoLift's power simulation on the geo's history.", formula: "Smallest effect size with power ≥ 0.8", source: "GeoLift job" },
  aw_iroas: { label: "iROAS", format: "ratio", dir: "higher", home: "awareness", base: "orders", def: "Incremental sales from a geo test ÷ media spend in the test window. A floor: Nykaa, Amazon 1P and B2B carry no location, so their share of any lift is not counted.", formula: "GeoLift incremental ÷ spend", source: "GeoLift job + test config" },
  cro_atc_rate: { label: "ATC rate", format: "percent", dir: "higher", home: "cro", base: "orders", def: "Sessions with an add to cart ÷ sessions (Cooee).", formula: "Sessions with ATC ÷ sessions", source: "Cooee" },
  cro_bounce: { label: "Single-page sessions", short: "Bounce", format: "percent", dir: "lower", home: "cro", base: "orders", def: "Cooee's bounce rate: sessions that viewed one page. A visitor who lands on a product page, adds to cart and pays in the GoKwik pop-up is one page too, so read it with ATC rate, never alone.", formula: "Bounced sessions ÷ sessions", source: "Cooee" },
  cro_high_share: { label: "High-intent share", format: "percent", dir: "neutral", home: "cro", base: "orders", def: "Share of sessions Cooee rates HIGH intent (how close the session came to buying).", formula: "HIGH sessions ÷ sessions", source: "Cooee" },
  cro_high_cvr: { label: "High-intent CVR", format: "percent", dir: "higher", home: "cro", base: "orders", def: "HIGH-intent sessions with an order ÷ HIGH-intent sessions.", formula: "HIGH sessions with order ÷ HIGH sessions", source: "Cooee" },
  cro_view_to_cart: { label: "View → cart", format: "percent", dir: "higher", home: "cro", base: "orders", def: "Add to carts ÷ product views (product page views and variant switches). Above 100% means the product is mostly added from collection pages or widgets, not its own page.", formula: "ATC ÷ views", source: "Cooee" },
  cro_removal_rate: { label: "Removal rate", format: "percent", dir: "lower", home: "cro", base: "orders", def: "Removals from cart ÷ add to carts.", formula: "Removals ÷ ATC", source: "Cooee" },
  cro_widget_ctr: { label: "Widget CTR", format: "percent", dir: "higher", home: "cro", base: "spend", def: "Clicks and form submits ÷ impressions of a Cooee widget.", formula: "Clicks ÷ impressions", source: "Cooee" },
  cro_dismissal: { label: "Dismissal rate", format: "percent", dir: "lower", home: "cro", base: "spend", def: "Dismissals ÷ impressions of a Cooee widget.", formula: "Dismissals ÷ impressions", source: "Cooee" },
  cro_opv: { label: "Orders per visitor", format: "percent", dir: "higher", home: "cro", base: "orders", def: "Experiment arm's orders ÷ its unique visitors, since launch (Cooee's lifetime arm stats).", formula: "Orders ÷ visitors", source: "Cooee" },
};

// What the colours and the "base too small" rule use (config.json "display" overrides these).
/* Why each headline metric matters: one line, shown with its definition, so
   every number says what it is for and what a move in it means. */
const METRIC_WHY = {
  total_sales: "The top line every plan is set against. Read it with Orders and AOV: the same sales can come from more buyers or bigger baskets, and they need different fixes.",
  orders: "The count of buying decisions. Orders move with traffic × conversion; if orders fall while sessions hold, the site or the offer is converting worse.",
  aov: "Revenue per order. It moves with bundles, offers and discount depth: a rise from bundles is healthy, a rise because cheap single-unit orders fell away is not.",
  cvr: "How well the site turns visits into orders. It falls when cheap or awareness traffic rises, so read it with Perf CVR before blaming the site.",
  perf_cvr: "Conversion of the paid, affiliate and CRM sessions only: the traffic that is bought to convert. A drop here is a real selling problem, not a traffic-mix effect.",
  atc_rate: "The first sign of intent. A fall usually points at the landing page, the offer or the traffic quality, hours before orders show it.",
  atc_to_ic: "Carts that start checkout. A drop points at the cart, shipping cost or offer messaging rather than the ads.",
  ic_to_order: "Checkouts that pay. A drop points at checkout itself: payment failures, COD rules or GoKwik changes.",
  cpnc: "What it costs to win one new customer. Read it with ROAS: ROAS can look healthy on repeat buyers while acquisition gets dearer; rising CAC with flat ROAS means growth is leaning on existing customers.",
  blended_roas: "Store-level return on every performance rupee, using Shopify's sales, not platform claims. The number that decides whether to scale spend.",
  perf_spend: "What the store paid to bring buyers in. Spend is neither good nor bad on its own: judge it with ROAS and CPS.",
  cps: "Cost of one session. Rising CPS with flat CVR means paying more for the same buyers: an auction or creative problem.",
  cpp: "Ad spend per platform-reported purchase. Lower is better; platforms count generously, so compare it over time, not with Shopify orders.",
  sessions: "Store visits from every source. More visits only help if they convert: read it with CVR and the Perf share.",
  perf_sessions: "Visits the team paid or worked for (ads, affiliates, CRM). Their share of all sessions shows how much growth is bought.",
  meta_platform_roas: "What Meta claims for its sales campaigns. Use it to rank Meta campaigns against each other, not to judge Meta against the store.",
  google_platform_roas: "What Google claims for its sales campaigns. Same rule: compare Google campaigns with each other; the store-level truth is Blended ROAS.",
};
for (const [k, v] of Object.entries(METRIC_WHY)) if (METRICS[k]) METRICS[k].why = v;

const METRIC_RULES = { flat_below: 0.02, min_orders: 20, min_spend: 5000 };

const mDef = (id) => METRICS[id] || { label: id, format: "count", dir: "neutral" };

// ------------------------------------------------------------ one formatter
const M_INT = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
function mCompactInr(v) {
  const a = Math.abs(v), s = v < 0 ? "−" : "";
  const sig = (x) => (x >= 100 ? x.toFixed(0) : x >= 10 ? x.toFixed(1) : x.toFixed(2));
  if (a >= 1e7) return `${s}₹${sig(a / 1e7)}Cr`;
  if (a >= 1e5) return `${s}₹${sig(a / 1e5)}L`;
  if (a >= 1e3) return `${s}₹${sig(a / 1e3)}K`;
  return `${s}₹${M_INT.format(a)}`;
}
/* The one number formatter. compact: cards (₹12.3L); tables use full (₹12,34,567). */
function mFormat(format, v, compact) {
  if (v === null || v === undefined || Number.isNaN(v) || !Number.isFinite(v)) return null;
  switch (format) {
    case "currency": return compact ? mCompactInr(v) : (v < 0 ? "−₹" : "₹") + M_INT.format(Math.abs(v));
    case "currency2": return (v < 0 ? "−₹" : "₹") + Math.abs(v).toFixed(2);
    case "count": return M_INT.format(v);
    case "decimal": return v.toFixed(2);
    case "decimal1": return v.toFixed(1); // Google conversions at keyword and search-term level
    case "percent": return (v * 100).toFixed(Math.abs(v) < 0.01 && v !== 0 ? 2 : 1) + "%"; // 0.46%, not 0.5%
    case "ratio": return v.toFixed(2) + "x";
    case "pp": return (v >= 0 ? "+" : "−") + Math.abs(v * 100).toFixed(1) + " pp";
    default: return String(v);
  }
}
const mVal = (id, v, compact) => mFormat(mDef(id).format, v, compact);

// ------------------------------------------------------------ deltas
/* A change, coloured by the metric's direction. Grey when it barely moved or
   the metric is neutral; "n/m" (not meaningful) when the comparison base is
   too small, so "+468%" on three orders never shows. */
function mDeltaHtml(id, change, opts = {}) {
  if (opts.small) return '<span class="flat nm" title="Base too small to compare: under ' + (mDef(id).base === "spend" ? "₹" + M_INT.format(METRIC_RULES.min_spend) + " spend" : METRIC_RULES.min_orders + " orders") + ' in the comparison">n/m</span>';
  if (change === null || change === undefined || !Number.isFinite(change)) return '<span class="flat">–</span>';
  const d = Math.abs(change) < 0.0005 ? 0 : change;
  const dir = opts.dir || mDef(id).dir;
  const arrow = d > 0 ? "▲" : d < 0 ? "▼" : "";
  const txt = (d > 0 ? "+" : d < 0 ? "−" : "") + Math.abs(d * 100).toFixed(1) + "%";
  let cls = "flat";
  if (dir !== "neutral" && Math.abs(d) >= METRIC_RULES.flat_below) {
    const good = dir === "higher" ? d > 0 : d < 0;
    cls = good ? "up" : "down";
  }
  return `<span class="${cls}">${arrow} ${txt}</span>`;
}
/* A share or rate moved in percentage points (Δ mix, share of orders). */
function mPpHtml(diff, dir = "neutral") {
  if (diff === null || diff === undefined || !Number.isFinite(diff)) return '<span class="flat">–</span>';
  const d = Math.abs(diff) < 0.00005 ? 0 : diff;
  const cls = dir === "neutral" || d === 0 ? "flat" : (dir === "higher" ? d > 0 : d < 0) ? "up" : "down";
  return `<span class="${cls}">${mFormat("pp", d)}</span>`;
}
/* The absolute change between two values of one metric, in its own unit:
   percentage points for rates, "x" for ratios, ₹ or a count otherwise. */
function mAbsDelta(id, v, p, suffix) {
  if (v == null || p == null || !Number.isFinite(v - p)) return "";
  const f = mDef(id).format, raw = v - p;
  // round first, so a change too small to show reads as zero, never as "−0.0"
  const d = f === "percent" ? Math.round(raw * 1000) / 1000 : f === "ratio" || f === "currency2" ? Math.round(raw * 100) / 100 : Math.round(raw);
  const sign = d > 0 ? "+" : d < 0 ? "−" : "";
  let t;
  if (f === "percent") t = d === 0 ? "0.0 pp" : mFormat("pp", d);
  else if (f === "ratio") t = `${sign}${Math.abs(d).toFixed(2)}x`;
  else if (f === "currency") t = sign + mCompactInr(Math.abs(d)).replace(/^−/, "");
  else if (f === "currency2") t = `${sign}₹${Math.abs(d).toFixed(2)}`;
  else if (f === "count") t = sign + M_INT.format(Math.abs(Math.round(d)));
  else return "";
  return `Δ ${t}${suffix || ""}`;
}
/* Is the comparison base too small for a change to mean anything? */
function mSmall(id, pw) {
  if (!pw) return false;
  const m = mDef(id);
  if (m.base === "orders") return pw.orders != null && pw.orders < METRIC_RULES.min_orders;
  if (m.base === "spend") { const v = pw[m.baseField || m.field]; return v != null && v < METRIC_RULES.min_spend; }
  return false;
}

// ------------------------------------------------------------ tooltips and cards
const mEsc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
/* The (i) next to a label: the registry's definition on hover or focus. */
function mTip(id, extra) {
  const m = mDef(id);
  const text = [m.def, m.formula ? `Formula: ${m.formula}.` : "", m.why ? `Why it matters: ${m.why}` : "", extra || ""].filter(Boolean).join(" ");
  return text ? `<span class="tip" tabindex="0" role="note" aria-label="${mEsc(text)}" data-tip="${mEsc(text)}">i</span>` : "";
}
/* A column header with the metric's name and its (i). */
const mHead = (id, label) => `${mEsc(label || mDef(id).label)} ${mTip(id)}`;
const M_SCOPE = { perf: "Performance", aw: "Awareness", all: "All campaigns" };
/* The KPI card: label (i) · value · change · "vs" the comparison · per day.
   Fixed height; the label never wraps. href: the tab that owns the metric. */
function kpiCard(id, o = {}) {
  const m = mDef(id), label = o.label || m.label;
  const scope = (o.est ? `<span class="chip pending" title="${mEsc(o.est)}">est.</span>` : "")
    + (o.scope ? `<span class="kpi-tag" title="Changes with the campaign view">${mEsc(M_SCOPE[o.scope] || o.scope)}</span>` : "");
  const head = `<div class="kpi-l"><span class="kpi-n">${mEsc(label)}</span>${mTip(id, o.tipExtra)}</div>`;
  let body;
  if (o.loading) body = '<div class="kpi-v na-v">…</div><div class="kpi-d"><span class="kpi-vs">asking Meta</span></div>';
  else if (o.value === null || o.value === undefined) {
    // a reason written "Short label — the full explanation" shows the label on the card and the rest on hover
    const parts = String(o.na || "").split(" — "), naText = parts.length > 1 ? mEsc(parts[0]) : `Data unavailable${o.na ? ": " + mEsc(o.na) : ""}`;
    body = `<div class="kpi-v na-v" title="${mEsc(o.na || "not available")}">—</div><div class="kpi-d"><span class="na" title="${mEsc(parts.length > 1 ? parts.slice(1).join(" — ") : o.na || "")}">${naText}</span></div>`;
  } else if (!o.loading) {
    const vs = o.prev === undefined ? "" : o.prev === null ? '<span class="kpi-vs">no comparison</span>'
      : `${mDeltaHtml(id, o.change, { small: o.small })}<span class="kpi-vs">vs ${mEsc(mVal(id, o.prev, true) ?? "n/a")}${o.vsLabel ? " " + mEsc(o.vsLabel) : ""}</span>`;
    // the absolute change beside the %: pp for rates, x for ratios, ₹ or a count otherwise
    const abs = o.small || o.abs === false || o.prev == null || o.change == null ? "" : typeof o.abs === "string" ? o.abs : mAbsDelta(id, o.value, o.prev);
    body = `<div class="kpi-v">${mEsc(mVal(id, o.value, true))}</div><div class="kpi-d">${vs}</div>${abs ? `<div class="kpi-a">${mEsc(abs)}</div>` : ""}${o.sub || scope ? `<div class="kpi-s">${o.sub ? mEsc(o.sub) : ""}${scope}</div>` : ""}`;
  }
  if (o.spark) body += `<div class="kpi-spark">${o.spark}</div>`;
  const tag = o.href ? "a" : "div";
  return `<${tag} class="kpi${o.hero ? " hero" : ""}" ${o.href ? `href="${o.href}" title="Open ${mEsc(o.hrefLabel || "its tab")}"` : ""} data-metric="${mEsc(id)}">${head}${body}</${tag}>`;
}

if (typeof module !== "undefined" && module.exports) module.exports = { METRICS, METRIC_RULES, mFormat, mDeltaHtml, mPpHtml, mSmall, kpiCard, mAbsDelta };
