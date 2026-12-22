  /* ---------------------------------------------------------------- phones
     Touch screens and small screens (styles in mobile.css):
     1. the header slides away while scrolling down and returns on scroll up;
     2. a tap on an "i" note, or on a value whose reason is in its hover text,
        opens that text in a sheet at the bottom (there is no hover on touch);
     3. the current tab is scrolled into view in the sideways tab strip. */
  (function mobile() {
    const phone = window.matchMedia("(max-width: 640px)"), touch = window.matchMedia("(hover: none)");
    const bar = document.querySelector(".bar");
    // 1. header
    let lastY = window.scrollY, ticking = false;
    const popOpen = () => !!document.querySelector(".rg-pop:not([hidden]), .live-pop:not([hidden])") || (bar && bar.contains(document.activeElement));
    const onScroll = () => {
      ticking = false;
      if (!bar) return;
      const y = window.scrollY, dy = y - lastY;
      if (!phone.matches || y < 80 || popOpen()) bar.classList.remove("m-hide");
      else if (dy > 6) bar.classList.add("m-hide");
      else if (dy < -6) bar.classList.remove("m-hide");
      if (Math.abs(dy) > 6 || y < 80) lastY = y;
    };
    window.addEventListener("scroll", () => { if (!ticking) { ticking = true; requestAnimationFrame(onScroll); } }, { passive: true });
    phone.addEventListener?.("change", onScroll);

    // 2. tap for the hidden text
    let sheet = null;
    const close = () => { if (sheet) sheet.hidden = true; };
    const open = (text) => {
      if (!sheet) {
        sheet = document.createElement("div");
        sheet.className = "m-sheet"; sheet.setAttribute("role", "status"); sheet.hidden = true;
        sheet.innerHTML = '<span></span><button type="button" aria-label="Close">×</button>';
        sheet.querySelector("button").addEventListener("click", close);
        document.body.appendChild(sheet);
      }
      sheet.querySelector("span").textContent = text;
      sheet.hidden = false;
    };
    document.addEventListener("click", (e) => {
      if (!touch.matches) return;
      if (sheet && sheet.contains(e.target)) return;
      const tip = e.target.closest(".tip[data-tip]");
      if (tip) { e.preventDefault(); e.stopPropagation(); open(tip.dataset.tip); return; }
      // a value or reason that only says more on hover; links, buttons and
      // rows that do something on click keep doing it
      const t = e.target.closest("#main [title], .bar [title]");
      if (t && t.hasAttribute("data-opens")) { close(); return; } // the tap already opens its details
      const acts = e.target.closest("a, button, select, input, label, summary, [data-open], [data-awgeo], tr[data-k], .clickable");
      if (t && !acts && t.title && t.title.length > 2) { open(t.title); return; }
      close();
    }, true);
    window.addEventListener("hashchange", close);

    // 3. the current tab in view
    const showTab = () => {
      const a = document.querySelector('nav.tabs a[aria-current="page"]');
      if (a && phone.matches) a.scrollIntoView({ block: "nearest", inline: "center" });
      if (bar) bar.classList.remove("m-hide");
    };
    window.addEventListener("hashchange", () => setTimeout(showTab, 50));
    setTimeout(showTab, 300);
  })();
