/** Progressive modern-web accessibility helpers: dialog light-dismiss, toolbar roving tabindex, tooltips, theme toggle. */

export function installDialogLightDismissFallback(dialog) {
  if (!dialog || "closedBy" in HTMLDialogElement.prototype) return;
  dialog.addEventListener("click", (event) => {
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    const inside =
      rect.top <= event.clientY &&
      event.clientY <= rect.top + rect.height &&
      rect.left <= event.clientX &&
      event.clientX <= rect.left + rect.width;
    if (!inside) dialog.close();
  });
}

function visibleToolbarItems(bar) {
  return Array.from(bar.querySelectorAll("button, a[href], select")).filter(
    (el) => !el.hidden && !el.closest("[hidden]") && el.offsetParent !== null
  );
}

export function initToolbarAccessibility(bar) {
  if (!bar) return;

  // Roving-tabindex fallback ONLY when native `focusgroup` is unsupported
  if (!("focusGroup" in HTMLElement.prototype)) {
    const syncStops = () => {
      const items = visibleToolbarItems(bar);
      if (!items.length) return;
      const hasZero = items.some((el) => el.tabIndex === 0);
      items.forEach((el, idx) => {
        if (!hasZero) el.tabIndex = idx === 0 ? 0 : -1;
        else if (el.tabIndex !== 0) el.tabIndex = -1;
      });
    };
    syncStops();

    bar.addEventListener("focusin", ({ target }) => {
      const items = visibleToolbarItems(bar);
      if (!items.includes(target)) return;
      items.forEach((el) => {
        el.tabIndex = el === target ? 0 : -1;
      });
    });

    bar.addEventListener("keydown", (e) => {
      const items = visibleToolbarItems(bar);
      const idx = items.indexOf(document.activeElement);
      if (idx === -1) return;
      const rtl = getComputedStyle(bar).direction === "rtl";
      let nextIdx = null;
      if (e.key === "ArrowRight") nextIdx = (idx + (rtl ? -1 : 1) + items.length) % items.length;
      else if (e.key === "ArrowLeft") nextIdx = (idx + (rtl ? 1 : -1) + items.length) % items.length;
      else if (e.key === "Home") nextIdx = 0;
      else if (e.key === "End") nextIdx = items.length - 1;
      if (nextIdx === null) return;
      e.preventDefault();
      items[nextIdx].focus();
    });
  }

  // Upgrade native `title` tooltips to `popover="hint"` + `interestfor` ONLY where both + anchor positioning work
  if ("interestForElement" in HTMLButtonElement.prototype && CSS.supports("position-area", "block-end")) {
    bar.querySelectorAll("button[title]").forEach((btn, i) => {
      const tipText = btn.title.trim();
      const name = (btn.getAttribute("aria-label") || btn.textContent || "").trim();
      if (!tipText || tipText === name) return;
      const tip = document.createElement("div");
      tip.id = `${bar.id || "tb"}-tip-${i}`;
      tip.className = "toolbar-tip";
      tip.setAttribute("popover", "hint");
      tip.setAttribute("role", "tooltip");
      tip.textContent = tipText;
      btn.setAttribute("interestfor", tip.id);
      if (!btn.hasAttribute("aria-describedby")) {
        btn.setAttribute("aria-describedby", tip.id);
      }
      btn.removeAttribute("title");
      document.body.append(tip);
    });
  }
}

/** Two-state dark mode toggle (System vs Opposite literal) backed by <meta name="color-scheme"> and localStorage. */
export function initThemeToggle(buttonEl) {
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (!buttonEl || !meta) return;

  const getSystemScheme = () => (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");

  const getStored = () => {
    try {
      const v = localStorage.getItem("color-scheme");
      return v === "dark" || v === "light" ? v : null;
    } catch (_) {
      return null;
    }
  };

  const apply = (stored) => {
    meta.content = stored ?? "light dark";
  };

  buttonEl.addEventListener("click", () => {
    const rendered = getStored() ?? getSystemScheme();
    const target = rendered === "dark" ? "light" : "dark";
    const sys = getSystemScheme();
    const nextStored = target === sys ? null : target;
    try {
      if (nextStored === null) localStorage.removeItem("color-scheme");
      else localStorage.setItem("color-scheme", nextStored);
    } catch (_) {}
    apply(nextStored);
  });

  window.addEventListener("storage", (e) => {
    if (e.key === "color-scheme") apply(getStored());
  });
}
