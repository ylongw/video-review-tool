(() => {
  const $ = (id) => document.getElementById(id);

  const state = {
    projects: [],
    currentProject: null,
    mode: "video", // "video" | "cover"
    currentVideo: null,
    currentCover: null,
    useProxy: false,
    pinnedTime: 0,
    pinMode: false,
    showAllPins: false,
    coverZoom: false,
    draftPin: null, // { x_pct, y_pct, px_x, px_y, media_w, media_h, region }
    activeNoteId: null,
    notes: [],
    info: null,
    proxyPollTimer: null,
    popoverAnchorEl: null,
    popoverHideTimer: null,
  };

  const player = $("player");
  const coverImg = $("coverImg");
  const mediaStage = $("mediaStage");
  const videoWrap = $("videoWrap");
  const coverWrap = $("coverWrap");
  const pinLayer = $("pinLayer");
  const pinClickCanvas = $("pinClickCanvas");
  const pinCrosshairChip = $("pinCrosshairChip");
  const pinMarkers = $("pinMarkers");
  const pinModeBanner = $("pinModeBanner");
  const pinPopover = $("pinPopover");
  const sidebar = $("sidebar");
  const stageToolbar = $("stageToolbar");
  const lightboxDialog = $("lightboxDialog");
  const shareDialog = $("shareDialog");
  const copyFallbackDialog = $("copyFallbackDialog");

  const SUPPORTS_POPOVER = Object.hasOwn(HTMLElement.prototype, "popover") && typeof pinPopover.showPopover === "function";
  const SUPPORTS_ANCHOR = CSS.supports("position-area: block-start") && CSS.supports("anchor-name: --a");

  // --- Mandatory Safari light-dismiss fallback for <dialog closedby="any"> ---
  function installDialogLightDismissFallback(dialog) {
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
  installDialogLightDismissFallback(lightboxDialog);
  installDialogLightDismissFallback(shareDialog);
  installDialogLightDismissFallback(copyFallbackDialog);

  // --- Toolbar roving-tabindex fallback when native `focusgroup` is unsupported ---
  function getVisibleToolbarItems(bar) {
    return Array.from(bar.querySelectorAll("button, a[href]")).filter(
      (el) => !el.hidden && !el.closest("[hidden]") && el.offsetParent !== null
    );
  }

  function syncToolbarTabStops() {
    if ("focusGroup" in HTMLElement.prototype) return;
    const items = getVisibleToolbarItems(stageToolbar);
    if (!items.length) return;
    const hasZero = items.some((el) => el.tabIndex === 0);
    items.forEach((el, idx) => {
      if (!hasZero) el.tabIndex = idx === 0 ? 0 : -1;
      else if (el.tabIndex !== 0) el.tabIndex = -1;
    });
  }

  if (!("focusGroup" in HTMLElement.prototype)) {
    stageToolbar.addEventListener("focusin", ({ target }) => {
      const items = getVisibleToolbarItems(stageToolbar);
      if (!items.includes(target)) return;
      items.forEach((el) => {
        el.tabIndex = el === target ? 0 : -1;
      });
    });

    stageToolbar.addEventListener("keydown", (e) => {
      const items = getVisibleToolbarItems(stageToolbar);
      const idx = items.indexOf(document.activeElement);
      if (idx === -1) return;
      const rtl = getComputedStyle(stageToolbar).direction === "rtl";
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

  // --- Progressive upgrade for toolbar `title` tooltips where interestfor + anchor positioning are both supported ---
  if ("interestForElement" in HTMLButtonElement.prototype && CSS.supports("position-area", "block-end")) {
    stageToolbar.querySelectorAll("button[title]").forEach((btn, i) => {
      const tipText = btn.title.trim();
      const accessibleName = (btn.getAttribute("aria-label") || btn.textContent || "").trim();
      if (!tipText || tipText === accessibleName) return;
      const tip = document.createElement("div");
      tip.id = `toolbar-tip-${i}`;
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

  // --- Clipboard helper (HTTPS Async Clipboard API + HTTP LAN iPad Safari synchronous fallback + modal) ---
  function legacyCopy(text) {
    const previousFocus = document.activeElement;
    const field = Object.assign(document.createElement("textarea"), { value: text });
    field.setAttribute("readonly", "");
    field.style.cssText = "position:fixed;inset-block-start:0;inset-inline-start:0;opacity:0;font-size:16px;";
    document.body.append(field);
    field.focus({ preventScroll: true });
    field.select();
    field.setSelectionRange(0, text.length);
    try {
      return document.execCommand("copy");
    } catch (_) {
      return false;
    } finally {
      field.remove();
      previousFocus?.focus?.({ preventScroll: true });
    }
  }

  function openCopyFallback(text) {
    const ta = $("copyFallbackText");
    ta.value = text;
    copyFallbackDialog.showModal();
    ta.focus();
    ta.select();
    ta.setSelectionRange(0, text.length);
  }

  function copyText(text, okMsg) {
    if (window.isSecureContext && navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(text).then(
        () => showToast(okMsg),
        () => {
          if (legacyCopy(text)) showToast(okMsg);
          else openCopyFallback(text);
        }
      );
      return;
    }
    if (legacyCopy(text)) showToast(okMsg);
    else openCopyFallback(text);
  }

  // --- Formatting & spatial helpers ---
  function fmtTime(sec) {
    const s = Math.max(0, Number(sec) || 0);
    const m = Math.floor(s / 60);
    const rem = s - m * 60;
    return `${String(m).padStart(2, "0")}:${rem.toFixed(1).padStart(4, "0")}`;
  }

  function computeRegionLabel(xPct, yPct) {
    const col = xPct < 33.34 ? 0 : xPct <= 66.66 ? 1 : 2;
    const row = yPct < 33.34 ? 0 : yPct <= 66.66 ? 1 : 2;
    const grid = [
      ["左上", "顶部居中", "右上"],
      ["左侧居中", "画面中央", "右侧居中"],
      ["左下", "底部居中", "右下"],
    ];
    return grid[row][col];
  }

  function formatPinShort(pin) {
    if (!pin) return "";
    const px = `@(${pin.px_x}, ${pin.px_y})`;
    return pin.region ? `${px} · ${pin.region}` : px;
  }

  function formatPinFull(pin) {
    if (!pin) return "";
    const pct = `${Number(pin.x_pct).toFixed(1)}%, ${Number(pin.y_pct).toFixed(1)}%`;
    return `@(${pin.px_x}, ${pin.px_y}) [${pct}${pin.region ? ` · ${pin.region}` : ""}]`;
  }

  function getActiveAsset() {
    return state.mode === "cover" ? state.currentCover : state.currentVideo;
  }

  function getIntrinsicMediaSize() {
    if (state.mode === "cover") {
      const w = coverImg.naturalWidth || state.currentCover?.width || 0;
      const h = coverImg.naturalHeight || state.currentCover?.height || 0;
      return { w, h };
    }
    const w = player.videoWidth || state.currentVideo?.width || 1920;
    const h = player.videoHeight || state.currentVideo?.height || 1080;
    return { w, h };
  }

  function encodeRelPath(rel) {
    return rel.split("/").map(encodeURIComponent).join("/");
  }

  async function apiJson(url, opts) {
    const r = await fetch(url, opts);
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
    return data;
  }

  let toastTimer = null;
  let lastToastMsg = "";
  function showToast(msg) {
    const el = $("toast");
    clearTimeout(toastTimer);
    let out = msg;
    if (out === lastToastMsg) out += "\u00A0";
    lastToastMsg = out;
    el.textContent = "";
    el.classList.add("visible");
    requestAnimationFrame(() => {
      el.textContent = out;
    });
    toastTimer = setTimeout(() => {
      el.classList.remove("visible");
      el.textContent = "";
    }, 2400);
  }

  // --- Exact letterbox-safe media bounds calculation for #pinLayer ---
  function computeRenderedMediaBounds() {
    const stageRect = mediaStage.getBoundingClientRect();
    const { w: natW, h: natH } = getIntrinsicMediaSize();
    const el = state.mode === "cover" ? coverImg : player;
    const elRect = el.getBoundingClientRect();

    if (!elRect.width || !elRect.height || !natW || !natH) {
      return { left: 0, top: 0, width: 0, height: 0 };
    }

    const scale = Math.min(elRect.width / natW, elRect.height / natH);
    const rw = natW * scale;
    const rh = natH * scale;
    const offsetX = (elRect.width - rw) / 2;
    const offsetY = (elRect.height - rh) / 2;

    return {
      left: elRect.left - stageRect.left + offsetX,
      top: elRect.top - stageRect.top + offsetY,
      width: rw,
      height: rh,
    };
  }

  function syncPinLayerBounds() {
    const b = computeRenderedMediaBounds();
    pinLayer.style.left = `${b.left}px`;
    pinLayer.style.top = `${b.top}px`;
    pinLayer.style.width = `${b.width}px`;
    pinLayer.style.height = `${b.height}px`;
    if (isPopoverOpen() && state.popoverAnchorEl) {
      positionPopover(state.popoverAnchorEl);
    }
  }

  const stageRO = new ResizeObserver(() => syncPinLayerBounds());
  stageRO.observe(mediaStage);
  stageRO.observe(player);
  stageRO.observe(coverImg);
  window.addEventListener("resize", syncPinLayerBounds);
  coverWrap.addEventListener("scroll", syncPinLayerBounds, { passive: true });
  player.addEventListener("loadedmetadata", syncPinLayerBounds);
  player.addEventListener("resize", syncPinLayerBounds);
  coverImg.addEventListener("load", () => {
    syncPinLayerBounds();
    renderCanvasPins();
  });

  // --- Pin Mode & Draft Pin UI ---
  function updatePinArmingState() {
    const armed = state.mode === "cover" || (state.mode === "video" && state.pinMode && player.paused);
    mediaStage.classList.toggle("pin-armed", armed);
    $("pinModeBtn").setAttribute("aria-pressed", String(state.pinMode));
    $("showAllPinsBtn").setAttribute("aria-pressed", String(state.showAllPins));
    $("coverFitBtn").setAttribute("aria-pressed", String(state.coverZoom));

    if (state.mode === "video" && state.pinMode) {
      pinModeBanner.hidden = false;
      $("pinModeBannerText").textContent = player.paused
        ? "打点模式已开启 · 点击画面任意位置标注精确像素坐标（按 Esc 退出）"
        : "播放中 · 暂停后即可直接点击画面任意位置打点";
    } else {
      pinModeBanner.hidden = true;
    }
    if (!armed) {
      pinCrosshairChip.hidden = true;
    }
  }

  function setPinMode(enabled, { pauseVideo = true, focusNotice = false } = {}) {
    state.pinMode = Boolean(enabled);
    if (state.mode === "video" && state.pinMode && pauseVideo && !player.paused) {
      player.pause();
    }
    if (!state.pinMode && state.mode === "video") {
      clearDraftPin();
    }
    updatePinArmingState();
    syncPinLayerBounds();
    if (focusNotice && state.pinMode) {
      showToast("已开启画面打点：点击画面任意位置即可标注像素坐标");
    }
  }

  function setDraftPin(pin) {
    state.draftPin = pin;
    const badge = $("draftPinBadge");
    if (pin) {
      badge.hidden = false;
      $("draftPinText").textContent = formatPinFull(pin);
    } else {
      badge.hidden = true;
      $("draftPinText").textContent = "";
    }
    renderCanvasPins();
  }

  function clearDraftPin() {
    setDraftPin(null);
  }

  function pointFromClientEvent(clientX, clientY) {
    const rect = pinLayer.getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    const rx = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    const ry = Math.max(0, Math.min(1, (clientY - rect.top) / rect.height));
    const { w: mediaW, h: mediaH } = getIntrinsicMediaSize();
    const xPct = Number((rx * 100).toFixed(1));
    const yPct = Number((ry * 100).toFixed(1));
    const pxX = mediaW > 0 ? Math.round(rx * mediaW) : 0;
    const pxY = mediaH > 0 ? Math.round(ry * mediaH) : 0;
    return {
      x_pct: xPct,
      y_pct: yPct,
      px_x: pxX,
      px_y: pxY,
      media_w: mediaW,
      media_h: mediaH,
      region: computeRegionLabel(xPct, yPct),
    };
  }

  pinClickCanvas.addEventListener("pointermove", (e) => {
    if (e.pointerType !== "mouse" || !mediaStage.classList.contains("pin-armed")) return;
    const pt = pointFromClientEvent(e.clientX, e.clientY);
    if (!pt) return;
    pinCrosshairChip.hidden = false;
    pinCrosshairChip.textContent = formatPinShort(pt);
  });

  pinClickCanvas.addEventListener("pointerleave", () => {
    pinCrosshairChip.hidden = true;
  });

  pinClickCanvas.addEventListener("click", (e) => {
    if (!mediaStage.classList.contains("pin-armed")) return;
    const pt = pointFromClientEvent(e.clientX, e.clientY);
    if (!pt) return;
    closePinPopover();

    if (state.mode === "video") {
      if (!player.paused) player.pause();
      state.pinnedTime = player.currentTime || 0;
      $("pinnedTime").textContent = fmtTime(state.pinnedTime);
    }

    setDraftPin(pt);
    $("noteInput").focus({ preventScroll: true });
    showToast(`已选中坐标 ${formatPinShort(pt)}`);
  });

  // --- Pin Preview Popover (Top-layer Popover + CSS Anchor Positioning / JS fallback) ---
  function isPopoverOpen() {
    if (SUPPORTS_POPOVER) {
      try {
        return pinPopover.matches(":popover-open");
      } catch (_) {
        return false;
      }
    }
    return pinPopover.classList.contains("fallback-open");
  }

  function clearAnchorElement() {
    if (state.popoverAnchorEl) {
      state.popoverAnchorEl.style.removeProperty("anchor-name");
      state.popoverAnchorEl = null;
    }
  }

  function closePinPopover() {
    clearTimeout(state.popoverHideTimer);
    clearAnchorElement();
    if (SUPPORTS_POPOVER) {
      if (isPopoverOpen()) {
        try {
          pinPopover.hidePopover();
        } catch (_) {}
      }
    } else {
      pinPopover.classList.remove("fallback-open");
    }
  }

  function positionPopover(anchorEl) {
    if (SUPPORTS_ANCHOR) {
      clearAnchorElement();
      state.popoverAnchorEl = anchorEl;
      anchorEl.style.setProperty("anchor-name", "--active-pin");
      pinPopover.dataset.anchored = "css";
      pinPopover.style.top = "";
      pinPopover.style.left = "";
      return;
    }

    state.popoverAnchorEl = anchorEl;
    pinPopover.dataset.anchored = "js";
    const a = anchorEl.getBoundingClientRect();
    const p = pinPopover.getBoundingClientRect();
    const pad = 10;
    const aboveTop = a.top - p.height - 10;
    const belowTop = a.bottom + 10;
    const top = aboveTop >= pad ? aboveTop : Math.min(window.innerHeight - p.height - pad, belowTop);
    const idealLeft = a.left + a.width / 2 - p.width / 2;
    const left = Math.max(pad, Math.min(window.innerWidth - p.width - pad, idealLeft));
    pinPopover.style.top = `${Math.round(top)}px`;
    pinPopover.style.left = `${Math.round(left)}px`;
  }

  function openPinPopover(note, idx, anchorEl) {
    clearTimeout(state.popoverHideTimer);
    $("popPinIndex").textContent = `#${idx + 1}`;
    const timeEl = $("popPinTime");
    if (state.mode === "video" && note.timecode) {
      timeEl.hidden = false;
      timeEl.textContent = note.timecode;
    } else {
      timeEl.hidden = true;
    }
    $("popPinCoords").textContent = formatPinFull(note.pin);
    $("popPinText").textContent = note.text;
    $("popPinMeta").textContent = `${note.created_at || ""}${note.device ? ` · ${note.device}` : ""}`;
    pinPopover.dataset.noteId = note.id;

    if (SUPPORTS_ANCHOR) {
      positionPopover(anchorEl);
    }

    if (SUPPORTS_POPOVER) {
      if (!isPopoverOpen()) {
        try {
          pinPopover.showPopover();
        } catch (_) {}
      }
    } else {
      pinPopover.classList.add("fallback-open");
    }

    if (!SUPPORTS_ANCHOR) {
      requestAnimationFrame(() => positionPopover(anchorEl));
    }
  }

  pinPopover.addEventListener("pointerenter", () => clearTimeout(state.popoverHideTimer));
  pinPopover.addEventListener("pointerleave", (e) => {
    if (e.pointerType !== "mouse") return;
    state.popoverHideTimer = setTimeout(() => closePinPopover(), 220);
  });
  pinPopover.addEventListener("toggle", (e) => {
    if (e.newState === "closed") clearAnchorElement();
  });

  $("popFocusListBtn").addEventListener("click", () => {
    const nid = pinPopover.dataset.noteId;
    closePinPopover();
    const row = document.querySelector(`.note-item[data-note-id="${CSS.escape(nid || "")}"]`);
    if (row) {
      row.scrollIntoView({ behavior: "smooth", block: "center" });
      highlightNote(nid);
    }
  });

  $("popDeleteBtn").addEventListener("click", async () => {
    const nid = pinPopover.dataset.noteId;
    closePinPopover();
    if (nid) await deleteNoteById(nid);
  });

  // --- Render Spatial Pins on Canvas ---
  function renderCanvasPins() {
    pinMarkers.textContent = "";
    const curTime = player.currentTime || 0;

    state.notes.forEach((n, idx) => {
      if (!n.pin) return;
      const isActiveNote = state.activeNoteId === n.id;
      const nearTime = state.mode === "cover" || Math.abs((Number(n.time_s) || 0) - curTime) <= 1.5;

      if (state.mode === "video" && !state.showAllPins && !nearTime && !isActiveNote) {
        return;
      }

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "pin-marker";
      if (state.mode === "video" && !nearTime && !isActiveNote) btn.classList.add("dimmed");
      if (isActiveNote) btn.classList.add("highlighted");
      btn.dataset.noteId = n.id;
      btn.style.left = `${n.pin.x_pct}%`;
      btn.style.top = `${n.pin.y_pct}%`;
      if (n.pin.y_pct < 12) btn.dataset.flipY = "true";
      if (n.pin.x_pct > 88) btn.dataset.flipX = "true";
      btn.textContent = String(idx + 1);

      const timePart = state.mode === "video" && n.timecode ? `${n.timecode} · ` : "";
      btn.setAttribute("aria-label", `批注 #${idx + 1} · ${timePart}${formatPinShort(n.pin)}：${n.text}`);

      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        if (state.mode === "video" && typeof n.time_s === "number") {
          player.currentTime = n.time_s;
          player.pause();
        }
        highlightNote(n.id, { pulse: true });
        openPinPopover(n, idx, btn);
      });

      btn.addEventListener("pointerenter", (e) => {
        if (e.pointerType !== "mouse") return;
        openPinPopover(n, idx, btn);
      });

      btn.addEventListener("pointerleave", (e) => {
        if (e.pointerType !== "mouse") return;
        state.popoverHideTimer = setTimeout(() => closePinPopover(), 260);
      });

      pinMarkers.appendChild(btn);
    });

    if (state.draftPin) {
      const draft = document.createElement("div");
      draft.className = "pin-draft";
      draft.setAttribute("aria-hidden", "true");
      draft.style.left = `${state.draftPin.x_pct}%`;
      draft.style.top = `${state.draftPin.y_pct}%`;
      if (state.draftPin.y_pct < 12) draft.dataset.flipY = "true";
      if (state.draftPin.x_pct > 88) draft.dataset.flipX = "true";
      draft.textContent = "+";
      pinMarkers.appendChild(draft);
    }
  }

  function highlightNote(noteId, { pulse = false } = {}) {
    state.activeNoteId = noteId;
    document.querySelectorAll(".note-item").forEach((el) => {
      el.classList.toggle("active-note", el.dataset.noteId === noteId);
    });
    renderCanvasPins();
    if (pulse) {
      const pinEl = pinMarkers.querySelector(`.pin-marker[data-note-id="${CSS.escape(noteId)}"]`);
      if (pinEl) {
        pinEl.classList.add("pulse");
        setTimeout(() => pinEl.classList.remove("pulse"), 450);
      }
    }
  }

  // --- Mode Switching Helpers ---
  function applyModeVisibility() {
    const isVideo = state.mode === "video";
    videoWrap.hidden = !isVideo;
    coverWrap.hidden = isVideo;
    mediaStage.classList.toggle("mode-cover", !isVideo);
    mediaStage.classList.toggle("cover-zoom", !isVideo && state.coverZoom);

    document.querySelectorAll("[data-mode-only='video']").forEach((el) => {
      el.hidden = !isVideo;
    });
    document.querySelectorAll("[data-mode-only='cover']").forEach((el) => {
      el.hidden = isVideo;
    });

    $("modeBadge").textContent = isVideo ? "视频审阅" : "封面审阅";
    $("notesTabLabel").textContent = isVideo ? "画面 & 时间点批注" : "封面像素打点批注";
    $("noteInput").placeholder = isVideo
      ? "输入修改意见（可先点「画面打点」在画面选点，如：右上角参数条底边去掉）…"
      : "输入封面修改意见（点击上方封面任意位置选点，如：主标题字重再粗一点 / 阴影减淡）…";

    updatePinArmingState();
    syncToolbarTabStops();
  }

  // --- Sidebar & Quick Switcher Rendering ---
  function renderProjectList() {
    const list = $("projectList");
    const q = $("projectFilter").value.trim().toLowerCase();
    list.textContent = "";

    const filtered = state.projects.filter((p) => {
      if (!q) return true;
      return (
        p.id.toLowerCase().includes(q) ||
        p.videos.some((v) => v.name.toLowerCase().includes(q) || v.version_label.toLowerCase().includes(q)) ||
        (p.covers || []).some((c) => c.name.toLowerCase().includes(q) || (c.short_label || "").toLowerCase().includes(q))
      );
    });

    if (!filtered.length) {
      const empty = document.createElement("p");
      empty.className = "proj-meta";
      empty.textContent = "没有匹配的项目、视频或封面";
      list.appendChild(empty);
      return;
    }

    for (const proj of filtered) {
      const card = document.createElement("div");
      card.className = "proj-card";

      const title = document.createElement("div");
      title.className = "proj-title";
      title.textContent = proj.id;
      card.appendChild(title);

      const meta = document.createElement("div");
      meta.className = "proj-meta";
      const coverCount = (proj.covers || []).length;
      meta.textContent = `${proj.videos.length} 个视频${coverCount ? ` · ${coverCount} 张封面` : ""} · ${proj.latest_mtime_iso}`;
      card.appendChild(meta);

      if (proj.videos.length) {
        const vLbl = document.createElement("div");
        vLbl.className = "proj-group-label";
        vLbl.textContent = "视频版本";
        card.appendChild(vLbl);

        const vers = document.createElement("div");
        vers.className = "proj-versions";
        for (const v of proj.videos) {
          const isCur = state.mode === "video" && state.currentVideo?.rel === v.rel;
          const b = document.createElement("button");
          b.type = "button";
          b.className = "ver-btn" + (isCur ? " active" : "");
          if (isCur) b.setAttribute("aria-current", "true");
          b.textContent = v.notes_count ? `${v.version_label} (${v.notes_count})` : v.version_label;
          b.addEventListener("click", () => {
            selectVideo(proj, v, { preserveTime: false });
            closeDrawer();
          });
          vers.appendChild(b);
        }
        card.appendChild(vers);
      }

      if (coverCount) {
        const cLbl = document.createElement("div");
        cLbl.className = "proj-group-label";
        cLbl.textContent = "封面审阅";
        card.appendChild(cLbl);

        const covs = document.createElement("div");
        covs.className = "proj-versions";
        for (const c of proj.covers) {
          const isCur = state.mode === "cover" && state.currentCover?.rel === c.rel;
          const b = document.createElement("button");
          b.type = "button";
          b.className = "ver-btn cover-pill" + (isCur ? " active" : "");
          if (isCur) b.setAttribute("aria-current", "true");
          const label = c.short_label || c.name;
          b.textContent = c.notes_count ? `🖼 ${label} (${c.notes_count})` : `🖼 ${label}`;
          b.title = `${c.name} (${c.width}×${c.height})`;
          b.addEventListener("click", () => {
            selectCover(proj, c);
            closeDrawer();
          });
          covs.appendChild(b);
        }
        card.appendChild(covs);
      }

      list.appendChild(card);
    }
  }

  function renderAssetSwitcher() {
    const wrap = $("assetSwitcher");
    wrap.textContent = "";
    const proj = state.currentProject;
    if (!proj) return;

    if (proj.videos.length) {
      const vg = document.createElement("div");
      vg.className = "switcher-group";
      vg.setAttribute("role", "group");
      vg.setAttribute("aria-label", "视频版本切换（保持当前播放时间）");
      for (const v of proj.videos) {
        const isCur = state.mode === "video" && state.currentVideo?.rel === v.rel;
        const b = document.createElement("button");
        b.type = "button";
        b.className = "ver-btn" + (isCur ? " active" : "");
        if (isCur) b.setAttribute("aria-current", "true");
        b.textContent = v.notes_count ? `${v.version_label} (${v.notes_count})` : v.version_label;
        b.title = "点击切换视频版本（保持当前时间点，方便 A/B 对比）";
        b.addEventListener("click", () => {
          if (isCur) return;
          selectVideo(proj, v, { preserveTime: state.mode === "video" });
        });
        vg.appendChild(b);
      }
      wrap.appendChild(vg);
    }

    if (proj.videos.length && (proj.covers || []).length) {
      const sep = document.createElement("span");
      sep.className = "switcher-sep";
      sep.setAttribute("aria-hidden", "true");
      wrap.appendChild(sep);
    }

    if ((proj.covers || []).length) {
      const cg = document.createElement("div");
      cg.className = "switcher-group";
      cg.setAttribute("role", "group");
      cg.setAttribute("aria-label", "封面图切换");
      for (const c of proj.covers) {
        const isCur = state.mode === "cover" && state.currentCover?.rel === c.rel;
        const b = document.createElement("button");
        b.type = "button";
        b.className = "ver-btn cover-pill" + (isCur ? " active" : "");
        if (isCur) b.setAttribute("aria-current", "true");
        const label = c.short_label || c.name;
        b.textContent = c.notes_count ? `🖼 ${label} (${c.notes_count})` : `🖼 ${label}`;
        b.title = `审阅封面：${c.name}`;
        b.addEventListener("click", () => {
          if (isCur) return;
          selectCover(proj, c);
        });
        cg.appendChild(b);
      }
      wrap.appendChild(cg);
    }
  }

  function renderMetaStripForVideo(v) {
    const strip = $("metaStrip");
    strip.textContent = "";
    const items = [
      `${v.width}×${v.height}`,
      v.fps ? `${v.fps} fps` : null,
      v.duration_s ? fmtTime(v.duration_s) : null,
      `${v.size_mib} MiB`,
      v.video_mbps ? `${v.video_mbps} Mbps` : null,
      v.loudness ? `响度 ${v.loudness}` : null,
      v.true_peak ? `峰值 ${v.true_peak}` : null,
      v.decode_ok === true ? "QC 通过" : null,
    ].filter(Boolean);
    for (const txt of items) {
      const s = document.createElement("span");
      s.className = "pill";
      s.textContent = txt;
      strip.appendChild(s);
    }
  }

  function renderMetaStripForCover(c) {
    const strip = $("metaStrip");
    strip.textContent = "";
    const items = [
      c.width && c.height ? `${c.width}×${c.height} px` : null,
      c.aspect ? `画幅 ${c.aspect}` : null,
      c.size_kib ? `${c.size_kib} KiB` : null,
      c.group_label ? `目录 ${c.group}` : null,
      c.mtime_iso ? `更新 ${c.mtime_iso}` : null,
    ].filter(Boolean);
    for (const txt of items) {
      const s = document.createElement("span");
      s.className = "pill";
      s.textContent = txt;
      strip.appendChild(s);
    }
  }

  function updateProxyButton() {
    const btn = $("proxyToggleBtn");
    const v = state.currentVideo;
    if (!v) return;
    btn.setAttribute("aria-pressed", String(state.useProxy));
    if (state.useProxy) {
      btn.textContent = v.proxy_size_mib ? `1080p 代理 (${v.proxy_size_mib}M)` : "1080p 流畅代理";
    } else {
      btn.textContent = `原画直播 (${v.size_mib}M)`;
    }
  }

  function loadMediaSource(v, resumeTime = 0, autoPlay = false) {
    const srcUrl = `/media/${encodeRelPath(v.rel)}${state.useProxy ? "?proxy=1" : ""}`;
    if (v.width && v.height) {
      player.style.aspectRatio = `${v.width} / ${v.height}`;
    }
    const wasPlaying = autoPlay || (!player.paused && player.currentTime > 0);
    player.src = srcUrl;
    player.load();
    const onLoaded = () => {
      player.removeEventListener("loadedmetadata", onLoaded);
      if (resumeTime > 0 && Number.isFinite(player.duration)) {
        player.currentTime = Math.min(resumeTime, Math.max(0, player.duration - 0.1));
      }
      $("timeDur").textContent = fmtTime(player.duration || v.duration_s);
      syncPinLayerBounds();
      renderCanvasPins();
      if (wasPlaying) {
        player.play().catch(() => {});
      }
    };
    player.addEventListener("loadedmetadata", onLoaded);
  }

  // --- Select Video / Select Cover ---
  async function selectVideo(proj, v, { preserveTime = false } = {}) {
    clearTimeout(state.proxyPollTimer);
    closePinPopover();
    const keepTime = preserveTime && state.mode === "video" ? player.currentTime : 0;
    const wasPlaying = preserveTime && state.mode === "video" && !player.paused;

    state.mode = "video";
    state.currentProject = proj;
    state.currentVideo = v;
    state.currentCover = null;
    state.activeNoteId = null;
    state.draftPin = null;
    $("draftPinBadge").hidden = true;

    if (state.useProxy && !v.proxy_ready) {
      state.useProxy = false;
    }

    $("currentProject").textContent = proj.id;
    $("currentTitle").textContent = `${v.version_label} · ${v.name}`;
    document.title = `${v.version_label} · ${proj.id} | 视频审核工具`;
    $("downloadLink").href = `/media/${encodeRelPath(v.rel)}?download=1`;
    $("downloadLink").setAttribute("download", v.name);

    const url = new URL(window.location.href);
    url.searchParams.set("v", v.rel);
    url.searchParams.delete("c");
    window.history.replaceState(null, "", url.toString());

    applyModeVisibility();
    renderProjectList();
    renderAssetSwitcher();
    renderMetaStripForVideo(v);
    updateProxyButton();
    loadMediaSource(v, keepTime, wasPlaying);

    state.pinnedTime = keepTime;
    $("pinnedTime").textContent = fmtTime(keepTime);

    await Promise.all([loadNotes(v.rel), loadGallery(proj, v), loadDocs(v)]);
    syncPinLayerBounds();
  }

  async function selectCover(proj, c) {
    clearTimeout(state.proxyPollTimer);
    closePinPopover();
    if (!player.paused) player.pause();

    state.mode = "cover";
    state.currentProject = proj;
    state.currentCover = c;
    state.activeNoteId = null;
    state.draftPin = null;
    state.coverZoom = false;
    $("draftPinBadge").hidden = true;

    $("currentProject").textContent = proj.id;
    $("currentTitle").textContent = `${c.short_label || "封面"} · ${c.name}`;
    document.title = `封面 ${c.short_label || ""} · ${proj.id} | 视频审核工具`;
    $("downloadLink").href = `/media/${encodeRelPath(c.rel)}?download=1`;
    $("downloadLink").setAttribute("download", c.name);

    const url = new URL(window.location.href);
    url.searchParams.set("c", c.rel);
    url.searchParams.delete("v");
    window.history.replaceState(null, "", url.toString());

    coverImg.alt = `${proj.id} 封面 ${c.name}`;
    coverImg.src = `/media/${encodeRelPath(c.rel)}`;

    applyModeVisibility();
    renderProjectList();
    renderAssetSwitcher();
    renderMetaStripForCover(c);

    // Ensure Notes tab is visible if user was on video-only EDL/Report
    const activeTab = document.querySelector(".tab[aria-selected='true']")?.dataset.tab;
    if (activeTab === "edl" || activeTab === "report") {
      activateTab("notes");
    }

    await Promise.all([loadNotes(c.rel), loadGallery(proj, state.currentVideo)]);
    requestAnimationFrame(() => syncPinLayerBounds());
  }

  // --- Notes CRUD ---
  async function loadNotes(relPath) {
    try {
      const data = await apiJson(`/api/notes?path=${encodeURIComponent(relPath)}`);
      state.notes = data.notes || [];
    } catch (_) {
      state.notes = [];
    }
    renderNotes();
    renderCanvasPins();
  }

  async function deleteNoteById(noteId) {
    const asset = getActiveAsset();
    if (!asset) return;
    try {
      const res = await apiJson(
        `/api/notes?path=${encodeURIComponent(asset.rel)}&id=${encodeURIComponent(noteId)}`,
        { method: "DELETE" }
      );
      state.notes = res.notes || [];
      asset.notes_count = state.notes.length;
      if (state.activeNoteId === noteId) state.activeNoteId = null;
      renderNotes();
      renderCanvasPins();
      renderProjectList();
      renderAssetSwitcher();
      showToast("已删除批注");
    } catch (err) {
      showToast(`删除失败: ${err.message}`);
    }
  }

  function renderNotes() {
    const ol = $("notesList");
    ol.textContent = "";
    $("notesBadge").textContent = String(state.notes.length);

    if (!state.notes.length) {
      const li = document.createElement("li");
      li.className = "proj-meta";
      li.textContent =
        state.mode === "cover"
          ? "这张封面还没有批注。点击上方封面任意位置落点，即可记录带精确像素坐标的修改建议。"
          : "当前版本还没有批注。点击「📍 画面打点」(快捷键 C) 后点选画面任意位置，或直接点「锁定时间」记录修改意见。";
      ol.appendChild(li);
      return;
    }

    state.notes.forEach((n, idx) => {
      const li = document.createElement("li");
      li.className = "note-item" + (state.activeNoteId === n.id ? " active-note" : "");
      li.dataset.noteId = n.id;

      const anchorCol = document.createElement("div");
      anchorCol.className = "note-anchor-col";

      const badge = document.createElement("span");
      badge.className = "pin-num-pill" + (n.pin ? "" : " no-pin");
      badge.textContent = `#${idx + 1}`;
      anchorCol.appendChild(badge);

      const jumpBtn = document.createElement("button");
      jumpBtn.type = "button";
      jumpBtn.className = "note-jump-btn";
      if (state.mode === "video") {
        jumpBtn.textContent = n.timecode || fmtTime(n.time_s);
        jumpBtn.title = n.pin ? "跳转到该时间点并高亮画面图钉" : "跳转到该时间点";
        jumpBtn.addEventListener("click", () => {
          player.currentTime = Number(n.time_s) || 0;
          player.pause();
          highlightNote(n.id, { pulse: true });
          const pinBtn = pinMarkers.querySelector(`.pin-marker[data-note-id="${CSS.escape(n.id)}"]`);
          if (pinBtn) openPinPopover(n, idx, pinBtn);
        });
      } else {
        jumpBtn.textContent = n.pin ? formatPinShort(n.pin) : "整图";
        jumpBtn.title = "高亮封面上的图钉位置";
        jumpBtn.addEventListener("click", () => {
          highlightNote(n.id, { pulse: true });
          const pinBtn = pinMarkers.querySelector(`.pin-marker[data-note-id="${CSS.escape(n.id)}"]`);
          if (pinBtn) openPinPopover(n, idx, pinBtn);
        });
      }
      anchorCol.appendChild(jumpBtn);

      const body = document.createElement("div");
      body.className = "note-body";

      if (n.pin && state.mode === "video") {
        const chips = document.createElement("div");
        chips.className = "note-meta-chips";
        const coord = document.createElement("code");
        coord.className = "coord-code";
        coord.textContent = `📍 ${formatPinFull(n.pin)}`;
        chips.appendChild(coord);
        body.appendChild(chips);
      } else if (n.pin && state.mode === "cover") {
        const chips = document.createElement("div");
        chips.className = "note-meta-chips";
        const coord = document.createElement("code");
        coord.className = "coord-code";
        coord.textContent = `📍 ${formatPinFull(n.pin)}`;
        chips.appendChild(coord);
        body.appendChild(chips);
      }

      const p = document.createElement("p");
      p.className = "note-text";
      p.textContent = n.text;
      body.appendChild(p);

      const sub = document.createElement("div");
      sub.className = "note-sub";
      sub.textContent = `${n.created_at || ""}${n.device ? ` · ${n.device}` : ""}`;
      body.appendChild(sub);

      const del = document.createElement("button");
      del.type = "button";
      del.className = "btn danger compact";
      del.textContent = "删除";
      del.setAttribute("aria-label", `删除批注 #${idx + 1}`);
      del.addEventListener("click", () => deleteNoteById(n.id));

      li.appendChild(anchorCol);
      li.appendChild(body);
      li.appendChild(del);
      ol.appendChild(li);
    });
  }

  // --- Gallery & Docs ---
  async function loadGallery(proj, v) {
    const grid = $("qcGallery");
    grid.textContent = "";
    const cards = [];

    for (const c of proj.covers || []) {
      cards.push({
        type: "cover",
        cover: c,
        label: `封面 (${c.short_label || c.group_label}) · ${c.name}`,
        rel: c.rel,
        badge: c.notes_count ? `${c.notes_count} 条批注` : "点此打点审阅",
      });
    }
    if (v) {
      for (const i of v.qc_images || []) {
        cards.push({
          type: "qc",
          label: `QC · ${i.name}`,
          rel: i.rel,
          badge: "查看大图",
        });
      }
    }

    if (!cards.length) {
      const p = document.createElement("p");
      p.className = "proj-meta";
      p.textContent = "该项目暂无 QC 拼板或封面图";
      grid.appendChild(p);
      return;
    }

    for (const item of cards) {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "thumb-card";
      const img = document.createElement("img");
      img.src = `/media/${encodeRelPath(item.rel)}`;
      img.alt = item.label;
      img.loading = "lazy";

      const lbl = document.createElement("span");
      lbl.className = "thumb-label";
      const txt = document.createElement("span");
      txt.textContent = item.label;
      const pill = document.createElement("span");
      pill.className = "pill subtle";
      pill.textContent = item.badge;
      lbl.appendChild(txt);
      lbl.appendChild(pill);

      card.appendChild(img);
      card.appendChild(lbl);
      card.addEventListener("click", () => {
        if (item.type === "cover") {
          selectCover(proj, item.cover);
          activateTab("notes");
          mediaStage.scrollIntoView({ behavior: "smooth", block: "start" });
        } else {
          $("lightboxTitle").textContent = item.label;
          $("lightboxImg").src = img.src;
          $("lightboxImg").alt = item.label;
          lightboxDialog.showModal();
        }
      });
      grid.appendChild(card);
    }
  }

  async function loadDocs(v) {
    const docs = v?.docs || {};
    const edlEl = $("edlContent");
    const repEl = $("reportContent");
    edlEl.textContent = "加载中…";
    repEl.textContent = "加载中…";

    if (docs["edl.md"]) {
      apiJson(`/api/doc?path=${encodeURIComponent(docs["edl.md"])}`)
        .then((d) => {
          edlEl.textContent = d.content;
        })
        .catch(() => {
          edlEl.textContent = "无法读取 EDL";
        });
    } else {
      edlEl.textContent = "该版本暂无 edl.md";
    }

    const parts = [];
    for (const key of ["report.md", "specs.md", "publish_copy.md"]) {
      if (docs[key]) {
        try {
          const d = await apiJson(`/api/doc?path=${encodeURIComponent(docs[key])}`);
          parts.push(`=== ${key} ===\n\n${d.content.trim()}`);
        } catch (_) {}
      }
    }
    repEl.textContent = parts.length ? parts.join("\n\n") : "该版本暂无质检报告或规格文件";
  }

  // --- Player & Toolbar Events ---
  player.addEventListener("timeupdate", () => {
    $("timeNow").textContent = fmtTime(player.currentTime);
    if (state.mode === "video") renderCanvasPins();
  });
  player.addEventListener("seeked", () => {
    $("timeNow").textContent = fmtTime(player.currentTime);
    if (state.mode === "video") renderCanvasPins();
  });
  player.addEventListener("play", () => {
    $("playPauseBtn").textContent = "暂停";
    closePinPopover();
    updatePinArmingState();
  });
  player.addEventListener("pause", () => {
    $("playPauseBtn").textContent = "播放";
    updatePinArmingState();
  });

  $("playPauseBtn").addEventListener("click", () => {
    if (player.paused) player.play().catch(() => {});
    else player.pause();
  });

  document.querySelectorAll("[data-seek]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const delta = Number(btn.dataset.seek);
      player.currentTime = Math.max(0, Math.min(player.duration || 1e9, player.currentTime + delta));
    });
  });

  document.querySelectorAll("[data-frame]").forEach((btn) => {
    btn.addEventListener("click", () => {
      player.pause();
      const fpsStr = state.currentVideo?.fps || "60";
      let fps = 60;
      if (fpsStr.includes("/")) {
        const [a, b] = fpsStr.split("/").map(Number);
        if (a && b) fps = a / b;
      } else if (Number(fpsStr)) {
        fps = Number(fpsStr);
      }
      const step = Number(btn.dataset.frame) / fps;
      player.currentTime = Math.max(0, Math.min(player.duration || 1e9, player.currentTime + step));
    });
  });

  document.querySelectorAll("[data-rate]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const rate = Number(btn.dataset.rate);
      player.playbackRate = rate;
      document.querySelectorAll("[data-rate]").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
    });
  });

  $("pinModeBtn").addEventListener("click", () => {
    setPinMode(!state.pinMode, { pauseVideo: true, focusNotice: true });
  });

  $("pickSpotBtn").addEventListener("click", () => {
    setPinMode(true, { pauseVideo: true, focusNotice: true });
    mediaStage.scrollIntoView({ behavior: "smooth", block: "nearest" });
  });

  $("showAllPinsBtn").addEventListener("click", () => {
    state.showAllPins = !state.showAllPins;
    updatePinArmingState();
    renderCanvasPins();
  });

  $("coverFitBtn").addEventListener("click", () => {
    state.coverZoom = !state.coverZoom;
    mediaStage.classList.toggle("cover-zoom", state.coverZoom);
    $("coverFitBtn").setAttribute("aria-pressed", String(state.coverZoom));
    requestAnimationFrame(() => syncPinLayerBounds());
  });

  $("clearDraftPinBtn").addEventListener("click", () => {
    clearDraftPin();
    showToast("已清除当前画面选点");
  });

  // --- 1080p Proxy Toggle ---
  $("proxyToggleBtn").addEventListener("click", async () => {
    const v = state.currentVideo;
    if (!v || state.mode !== "video") return;
    if (state.useProxy) {
      state.useProxy = false;
      updateProxyButton();
      loadMediaSource(v, player.currentTime, !player.paused);
      showToast("已切换回原画直播");
      return;
    }

    const btn = $("proxyToggleBtn");
    btn.textContent = "正在生成 1080p 代理…";
    try {
      const st = await apiJson("/api/proxy", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: v.rel }),
      });
      if (st.status === "ready") {
        v.proxy_ready = true;
        v.proxy_size_mib = st.size_mib;
        state.useProxy = true;
        updateProxyButton();
        loadMediaSource(v, player.currentTime, !player.paused);
        showToast("已切换至 1080p 流畅代理");
      } else {
        pollProxy(v);
      }
    } catch (e) {
      showToast(`代理生成失败: ${e.message}`);
      updateProxyButton();
    }
  });

  function pollProxy(v) {
    clearTimeout(state.proxyPollTimer);
    state.proxyPollTimer = setTimeout(async () => {
      if (state.mode !== "video" || !state.currentVideo || state.currentVideo.rel !== v.rel) return;
      try {
        const st = await apiJson(`/api/proxy?path=${encodeURIComponent(v.rel)}`);
        if (st.status === "ready") {
          v.proxy_ready = true;
          v.proxy_size_mib = st.size_mib;
          state.useProxy = true;
          updateProxyButton();
          loadMediaSource(v, player.currentTime, !player.paused);
          showToast(`1080p 代理已就绪 (${st.size_mib} MiB)`);
        } else if (st.status === "error") {
          showToast(`代理失败: ${st.error}`);
          updateProxyButton();
        } else {
          pollProxy(v);
        }
      } catch (_) {
        updateProxyButton();
      }
    }, 1500);
  }

  // --- Notes Form Submission & AI Export ---
  $("pinTimeBtn").addEventListener("click", () => {
    state.pinnedTime = player.currentTime || 0;
    $("pinnedTime").textContent = fmtTime(state.pinnedTime);
    if ($("pauseOnFocus").checked) player.pause();
    $("noteInput").focus();
  });

  $("noteInput").addEventListener("focus", () => {
    if (state.mode !== "video") return;
    state.pinnedTime = player.currentTime || 0;
    $("pinnedTime").textContent = fmtTime(state.pinnedTime);
    if ($("pauseOnFocus").checked && !player.paused) player.pause();
  });

  $("noteInput").addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      $("noteForm").requestSubmit();
    }
  });

  $("noteForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const asset = getActiveAsset();
    const txt = $("noteInput").value.trim();
    if (!asset || !txt) return;

    const ua = navigator.userAgent;
    const dev =
      /iPad|Macintosh.*Mobile/.test(ua) || (navigator.maxTouchPoints > 1 && /Mac/.test(ua))
        ? "iPad"
        : /iPhone/.test(ua)
        ? "iPhone"
        : "Mac/Web";

    const payload = {
      path: asset.rel,
      text: txt,
      device: dev,
    };
    if (state.mode === "video") {
      payload.time_s = state.pinnedTime;
    }
    if (state.draftPin) {
      payload.pin = state.draftPin;
    }

    try {
      const res = await apiJson("/api/notes", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      state.notes = res.notes || [];
      asset.notes_count = state.notes.length;
      state.activeNoteId = res.note?.id || null;
      $("noteInput").value = "";
      clearDraftPin();
      renderNotes();
      renderCanvasPins();
      renderProjectList();
      renderAssetSwitcher();
      const coordToast = res.note?.pin ? ` ${formatPinShort(res.note.pin)}` : "";
      const timeToast = state.mode === "video" ? `${fmtTime(state.pinnedTime)}` : "封面";
      showToast(`已记录 ${timeToast}${coordToast} 批注`);
    } catch (err) {
      showToast(`保存失败: ${err.message}`);
    }
  });

  $("copyNotesBtn").addEventListener("click", () => {
    const asset = getActiveAsset();
    if (!asset || !state.notes.length) {
      showToast("当前内容还没有批注");
      return;
    }
    const { w, h } = getIntrinsicMediaSize();
    const resTag = w && h ? ` · ${w}×${h}` : "";
    let header = "";
    let body = "";

    if (state.mode === "cover") {
      header = `封面审阅反馈（${state.currentProject.id} / ${asset.short_label || asset.group_label} · ${asset.name}${resTag}）：\n`;
      body = state.notes
        .map((n, i) => {
          const pinPart = n.pin ? `${formatPinFull(n.pin)} ` : "";
          return `${i + 1}. ${pinPart}${n.text}`;
        })
        .join("\n");
    } else {
      header = `视频审片反馈（${state.currentProject.id} / ${asset.version_label} · ${asset.name}${resTag}）：\n`;
      body = state.notes
        .map((n, i) => {
          const tc = n.timecode || fmtTime(n.time_s);
          const pinPart = n.pin ? ` ${formatPinFull(n.pin)}` : "";
          return `${i + 1}. [${tc}]${pinPart} ${n.text}`;
        })
        .join("\n");
    }
    copyText(header + body, "已复制带像素坐标的全部批注，可直接粘贴给 AI");
  });

  $("copyLinkBtn").addEventListener("click", () => {
    copyText(window.location.href, "已复制当前审阅直链");
  });

  // --- Tabs ---
  function activateTab(target) {
    document.querySelectorAll(".tab").forEach((t) => {
      const active = t.dataset.tab === target;
      t.classList.toggle("active", active);
      t.setAttribute("aria-selected", String(active));
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.hidden = p.id !== `tab-${target}`;
    });
  }

  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => activateTab(tab.dataset.tab));
  });

  // --- Drawer & Share Dialog ---
  function closeDrawer() {
    sidebar.classList.remove("open");
    $("menuToggle").setAttribute("aria-expanded", "false");
  }
  $("menuToggle").addEventListener("click", () => {
    const open = sidebar.classList.toggle("open");
    $("menuToggle").setAttribute("aria-expanded", String(open));
  });
  $("sidebarClose").addEventListener("click", closeDrawer);

  $("shareBtn").addEventListener("click", () => {
    const ul = $("addressList");
    ul.textContent = "";
    const info = state.info;
    let q = "/";
    if (state.mode === "cover" && state.currentCover) {
      q = `/?c=${encodeURIComponent(state.currentCover.rel)}`;
    } else if (state.currentVideo) {
      q = `/?v=${encodeURIComponent(state.currentVideo.rel)}`;
    }

    const urls = [];
    if (info) {
      urls.push({ label: "局域网 Bonjour（推荐，IP 变化也能用）", url: `http://${info.local_hostname}:${info.port}${q}` });
      for (const a of info.addresses || []) {
        const tag = a.kind === "tailscale" ? "Tailscale 外网组网" : `局域网 IP (${a.interface})`;
        urls.push({ label: tag, url: `http://${a.ip}:${info.port}${q}` });
      }
    }
    for (const item of urls) {
      const li = document.createElement("li");
      li.className = "address-row";
      const left = document.createElement("div");
      const lbl = document.createElement("div");
      lbl.className = "proj-meta";
      lbl.textContent = item.label;
      const code = document.createElement("code");
      code.textContent = item.url;
      left.appendChild(lbl);
      left.appendChild(code);

      const cp = document.createElement("button");
      cp.type = "button";
      cp.className = "btn secondary";
      cp.textContent = "复制";
      cp.addEventListener("click", () => copyText(item.url, "已复制地址"));

      li.appendChild(left);
      li.appendChild(cp);
      ul.appendChild(li);
    }
    shareDialog.showModal();
  });

  $("projectFilter").addEventListener("input", renderProjectList);
  $("refreshBtn").addEventListener("click", () => boot(true));

  // --- Keyboard shortcuts (Mac & iPad external keyboard) ---
  document.addEventListener("keydown", (e) => {
    if (["INPUT", "TEXTAREA"].includes(document.activeElement?.tagName)) return;
    if (document.querySelector("dialog[open]")) return;

    if (e.key === "Escape") {
      if (isPopoverOpen()) {
        closePinPopover();
      } else if (state.draftPin) {
        clearDraftPin();
      } else if (state.mode === "video" && state.pinMode) {
        setPinMode(false, { pauseVideo: false });
      }
      return;
    }

    if (state.mode !== "video") return;
    const inToolbar = stageToolbar.contains(document.activeElement);

    if (e.code === "Space" && !inToolbar) {
      e.preventDefault();
      if (player.paused) player.play().catch(() => {});
      else player.pause();
    } else if (e.key === "ArrowLeft" && !inToolbar) {
      e.preventDefault();
      player.currentTime = Math.max(0, player.currentTime - (e.shiftKey ? 5 : 1));
    } else if (e.key === "ArrowRight" && !inToolbar) {
      e.preventDefault();
      player.currentTime = Math.min(player.duration || 1e9, player.currentTime + (e.shiftKey ? 5 : 1));
    } else if (e.key.toLowerCase() === "c") {
      e.preventDefault();
      setPinMode(!state.pinMode, { pauseVideo: true, focusNotice: true });
    } else if (e.key.toLowerCase() === "m") {
      e.preventDefault();
      $("pinTimeBtn").click();
    }
  });

  // --- Boot & Deep-Link Resolution (?v=... or ?c=...) ---
  async function boot(isRefresh = false) {
    try {
      const [info, data] = await Promise.all([apiJson("/api/info"), apiJson("/api/projects")]);
      state.info = info;
      state.projects = data.projects || [];
      const lanIp = (info.addresses || []).find((a) => a.kind === "lan")?.ip;
      $("serverBadge").textContent = lanIp ? `LAN · ${lanIp}:${info.port}` : `${info.local_hostname}:${info.port}`;

      const params = new URL(window.location.href).searchParams;
      const wantCover = params.get("c") || (state.mode === "cover" ? state.currentCover?.rel : null);
      const wantVideo = params.get("v") || (state.mode === "video" ? state.currentVideo?.rel : null);

      let pickedProj = null;
      let pickedVideo = null;
      let pickedCover = null;

      if (wantCover) {
        for (const p of state.projects) {
          const hit = (p.covers || []).find((c) => c.rel === wantCover);
          if (hit) {
            pickedProj = p;
            pickedCover = hit;
            break;
          }
        }
      }
      if (!pickedProj && wantVideo) {
        for (const p of state.projects) {
          const hit = p.videos.find((v) => v.rel === wantVideo);
          if (hit) {
            pickedProj = p;
            pickedVideo = hit;
            break;
          }
        }
      }
      if (!pickedProj && state.projects.length) {
        pickedProj = state.projects[0];
        pickedVideo = pickedProj.videos[0] || null;
        if (!pickedVideo) pickedCover = (pickedProj.covers || [])[0] || null;
      }

      renderProjectList();
      if (isRefresh && getActiveAsset()) {
        renderAssetSwitcher();
        showToast("已刷新项目与封面列表");
        return;
      }
      if (pickedProj && pickedCover) {
        await selectCover(pickedProj, pickedCover);
      } else if (pickedProj && pickedVideo) {
        await selectVideo(pickedProj, pickedVideo);
      } else {
        $("currentTitle").textContent = "暂无可审阅的视频或封面";
      }
    } catch (e) {
      $("serverBadge").textContent = "连接失败";
      showToast(`加载失败: ${e.message}`);
    }
  }

  boot(false);
})();
