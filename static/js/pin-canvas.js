/** Reusable letterbox-safe Figma Spatial Pin Canvas + shared top-layer Pin Popover. */

import { $, computeRegionLabel, formatPinFull, formatPinShort } from "./api.js";

const pinPopover = $("pinPopover");
const SUPPORTS_POPOVER =
  Boolean(pinPopover) && Object.hasOwn(HTMLElement.prototype, "popover") && typeof pinPopover.showPopover === "function";
const SUPPORTS_ANCHOR = CSS.supports("position-area: block-start") && CSS.supports("anchor-name: --a");

let popoverAnchorEl = null;
let popoverHideTimer = null;
let popoverHandlers = { onFocusList: null, onDelete: null };

export function setPopoverActions({ onFocusList, onDelete }) {
  popoverHandlers = { onFocusList, onDelete };
}

export function isPinPopoverOpen() {
  if (!pinPopover) return false;
  if (SUPPORTS_POPOVER) {
    try {
      return pinPopover.matches(":popover-open");
    } catch (_) {
      return false;
    }
  }
  return pinPopover.classList.contains("fallback-open");
}

function clearAnchor() {
  if (popoverAnchorEl) {
    popoverAnchorEl.style.removeProperty("anchor-name");
    popoverAnchorEl = null;
  }
}

export function closePinPopover() {
  clearTimeout(popoverHideTimer);
  clearAnchor();
  if (!pinPopover) return;
  if (SUPPORTS_POPOVER) {
    if (isPinPopoverOpen()) {
      try {
        pinPopover.hidePopover();
      } catch (_) {}
    }
  } else {
    pinPopover.classList.remove("fallback-open");
  }
}

function positionPopover(anchorEl) {
  if (!pinPopover || !anchorEl) return;
  if (SUPPORTS_ANCHOR) {
    clearAnchor();
    popoverAnchorEl = anchorEl;
    anchorEl.style.setProperty("anchor-name", "--active-pin");
    pinPopover.dataset.anchored = "css";
    pinPopover.style.top = "";
    pinPopover.style.left = "";
    return;
  }
  popoverAnchorEl = anchorEl;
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

export function openPinPopover(note, idx, anchorEl, { showTime = false } = {}) {
  if (!pinPopover || !note?.pin || !anchorEl) return;
  clearTimeout(popoverHideTimer);
  $("popPinIndex").textContent = `#${idx + 1}`;
  const timeEl = $("popPinTime");
  if (showTime && note.timecode) {
    timeEl.hidden = false;
    timeEl.textContent = note.timecode;
  } else {
    timeEl.hidden = true;
  }
  $("popPinCoords").textContent = formatPinFull(note.pin);
  $("popPinText").textContent = note.text;
  $("popPinMeta").textContent = `${note.created_at || ""}${note.device ? ` · ${note.device}` : ""}`;
  pinPopover.dataset.noteId = note.id;

  if (SUPPORTS_ANCHOR) positionPopover(anchorEl);
  if (SUPPORTS_POPOVER) {
    if (!isPinPopoverOpen()) {
      try {
        pinPopover.showPopover();
      } catch (_) {}
    }
  } else {
    pinPopover.classList.add("fallback-open");
  }
  if (!SUPPORTS_ANCHOR) requestAnimationFrame(() => positionPopover(anchorEl));
}

if (pinPopover) {
  pinPopover.addEventListener("pointerenter", () => clearTimeout(popoverHideTimer));
  pinPopover.addEventListener("pointerleave", (e) => {
    if (e.pointerType !== "mouse") return;
    popoverHideTimer = setTimeout(() => closePinPopover(), 220);
  });
  pinPopover.addEventListener("toggle", (e) => {
    if (e.newState === "closed") clearAnchor();
  });
  $("popFocusListBtn")?.addEventListener("click", () => {
    const nid = pinPopover.dataset.noteId;
    closePinPopover();
    if (nid && popoverHandlers.onFocusList) popoverHandlers.onFocusList(nid);
  });
  $("popDeleteBtn")?.addEventListener("click", () => {
    const nid = pinPopover.dataset.noteId;
    closePinPopover();
    if (nid && popoverHandlers.onDelete) popoverHandlers.onDelete(nid);
  });
}

export class PinCanvas {
  constructor({
    stageBox,
    mediaEl,
    pinLayer,
    scrollContainer = null,
    isVideo = false,
    getIntrinsicSize,
    onPlacePin,
    onSelectPin,
  }) {
    this.stageBox = stageBox;
    this.mediaEl = mediaEl;
    this.pinLayer = pinLayer;
    this.clickCanvas = pinLayer.querySelector(".pin-click-canvas");
    this.crosshairChip = pinLayer.querySelector(".pin-crosshair-chip");
    this.markersRoot = pinLayer.querySelector(".pin-markers");
    this.isVideo = isVideo;
    this.getIntrinsicSize = getIntrinsicSize;
    this.onPlacePin = onPlacePin;
    this.onSelectPin = onSelectPin;

    this.notes = [];
    this.draftPin = null;
    this.activeNoteId = null;
    this.showAllPins = !isVideo;
    this.markerNodes = new Map(); // noteId -> { el, note, idx }
    this._hoverRaf = 0;
    this._lastHover = null;

    this._ro = new ResizeObserver(() => this.syncBounds());
    this._ro.observe(stageBox);
    this._ro.observe(mediaEl);
    window.addEventListener("resize", () => this.syncBounds());
    if (scrollContainer) {
      scrollContainer.addEventListener("scroll", () => this.syncBounds(), { passive: true });
    }

    this._bindPointerEvents();
  }

  setArmed(armed) {
    this.stageBox.classList.toggle("pin-armed", Boolean(armed));
    if (!armed) this.crosshairChip.hidden = true;
  }

  syncBounds() {
    if (this.stageBox.closest("[hidden]")) return;
    const stageRect = this.stageBox.getBoundingClientRect();
    const elRect = this.mediaEl.getBoundingClientRect();
    const { w: natW, h: natH } = this.getIntrinsicSize();
    if (!elRect.width || !elRect.height || !natW || !natH) {
      this.pinLayer.style.width = "0px";
      this.pinLayer.style.height = "0px";
      return;
    }

    const scale = Math.min(elRect.width / natW, elRect.height / natH);
    const rw = natW * scale;
    const rh = natH * scale;
    const left = elRect.left - stageRect.left + (elRect.width - rw) / 2;
    const top = elRect.top - stageRect.top + (elRect.height - rh) / 2;

    this.pinLayer.style.left = `${left}px`;
    this.pinLayer.style.top = `${top}px`;
    this.pinLayer.style.width = `${rw}px`;
    this.pinLayer.style.height = `${rh}px`;

    if (isPinPopoverOpen() && popoverAnchorEl && this.markersRoot.contains(popoverAnchorEl)) {
      positionPopover(popoverAnchorEl);
    }
  }

  _pointFromClient(clientX, clientY) {
    const rect = this.pinLayer.getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    const rx = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    const ry = Math.max(0, Math.min(1, (clientY - rect.top) / rect.height));
    const { w: mediaW, h: mediaH } = this.getIntrinsicSize();
    const xPct = Number((rx * 100).toFixed(1));
    const yPct = Number((ry * 100).toFixed(1));
    return {
      x_pct: xPct,
      y_pct: yPct,
      px_x: mediaW > 0 ? Math.round(rx * mediaW) : 0,
      px_y: mediaH > 0 ? Math.round(ry * mediaH) : 0,
      media_w: mediaW,
      media_h: mediaH,
      region: computeRegionLabel(xPct, yPct),
    };
  }

  _bindPointerEvents() {
    this.clickCanvas.addEventListener("pointermove", (e) => {
      if (e.pointerType !== "mouse" || !this.stageBox.classList.contains("pin-armed")) return;
      this._lastHover = { x: e.clientX, y: e.clientY };
      if (this._hoverRaf) return;
      this._hoverRaf = requestAnimationFrame(() => {
        this._hoverRaf = 0;
        if (!this._lastHover) return;
        const pt = this._pointFromClient(this._lastHover.x, this._lastHover.y);
        if (!pt) return;
        this.crosshairChip.hidden = false;
        this.crosshairChip.textContent = formatPinShort(pt);
      });
    });

    this.clickCanvas.addEventListener("pointerleave", () => {
      this._lastHover = null;
      this.crosshairChip.hidden = true;
    });

    this.clickCanvas.addEventListener("click", (e) => {
      if (!this.stageBox.classList.contains("pin-armed")) return;
      const pt = this._pointFromClient(e.clientX, e.clientY);
      if (!pt) return;
      closePinPopover();
      this.onPlacePin?.(pt);
    });
  }

  /** Rebuild DOM pins ONLY when notes list or draft pin changes (zero churn on video playback). */
  setData({ notes, draftPin, activeNoteId, showAllPins, currentTime = 0 }) {
    this.notes = notes || [];
    this.draftPin = draftPin || null;
    this.activeNoteId = activeNoteId || null;
    if (typeof showAllPins === "boolean") this.showAllPins = showAllPins;

    this.markersRoot.textContent = "";
    this.markerNodes.clear();

    this.notes.forEach((n, idx) => {
      if (!n.pin) return;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "pin-marker";
      btn.dataset.noteId = n.id;
      btn.style.left = `${n.pin.x_pct}%`;
      btn.style.top = `${n.pin.y_pct}%`;
      if (n.pin.y_pct < 12) btn.dataset.flipY = "true";
      if (n.pin.x_pct > 88) btn.dataset.flipX = "true";
      btn.textContent = String(idx + 1);
      const timePart = this.isVideo && n.timecode ? `${n.timecode} · ` : "";
      btn.setAttribute("aria-label", `批注 #${idx + 1} · ${timePart}${formatPinShort(n.pin)}：${n.text}`);

      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        this.onSelectPin?.(n, idx, btn);
        openPinPopover(n, idx, btn, { showTime: this.isVideo });
      });
      btn.addEventListener("pointerenter", (e) => {
        if (e.pointerType !== "mouse") return;
        openPinPopover(n, idx, btn, { showTime: this.isVideo });
      });
      btn.addEventListener("pointerleave", (e) => {
        if (e.pointerType !== "mouse") return;
        popoverHideTimer = setTimeout(() => closePinPopover(), 260);
      });

      this.markersRoot.appendChild(btn);
      this.markerNodes.set(n.id, { el: btn, note: n, idx });
    });

    if (this.draftPin) {
      const draft = document.createElement("div");
      draft.className = "pin-draft";
      draft.setAttribute("aria-hidden", "true");
      draft.style.left = `${this.draftPin.x_pct}%`;
      draft.style.top = `${this.draftPin.y_pct}%`;
      if (this.draftPin.y_pct < 12) draft.dataset.flipY = "true";
      if (this.draftPin.x_pct > 88) draft.dataset.flipX = "true";
      draft.textContent = "+";
      this.markersRoot.appendChild(draft);
    }

    this.syncTimeVisibility(currentTime);
  }

  /** Fast O(N) class-toggle pass safe to call on every timeupdate without touching DOM structure. */
  syncTimeVisibility(currentTime = 0) {
    for (const { el, note } of this.markerNodes.values()) {
      const isActive = this.activeNoteId === note.id;
      const nearTime = !this.isVideo || Math.abs((Number(note.time_s) || 0) - currentTime) <= 1.5;
      const visible = !this.isVideo || this.showAllPins || nearTime || isActive;
      el.classList.toggle("is-hidden", !visible);
      el.classList.toggle("is-dimmed", this.isVideo && !nearTime && !isActive);
      el.classList.toggle("is-highlighted", isActive);
    }
  }

  pulsePin(noteId) {
    const entry = this.markerNodes.get(noteId);
    if (!entry) return null;
    entry.el.classList.remove("pulse");
    void entry.el.offsetWidth;
    entry.el.classList.add("pulse");
    return entry;
  }
}
