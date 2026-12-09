/** Dedicated Figma-style Cover Review Studio controller (route: /covers). */

import { $, apiJson, copyText, detectDeviceLabel, encodeRelPath, formatPinShort, showToast } from "./api.js";
import { closePinPopover, openPinPopover, PinCanvas } from "./pin-canvas.js";

export class CoverStudioView {
  constructor({ comments, onMetaUpdated, onCloseDrawer }) {
    this.comments = comments;
    this.onMetaUpdated = onMetaUpdated;
    this.onCloseDrawer = onCloseDrawer;

    this.stageBox = $("coverStageBox");
    this.coverImg = $("coverImg");
    this.scrollViewport = $("coverScrollViewport");

    this.project = null;
    this.cover = null;
    this.notes = [];
    this.draftPin = null;
    this.activeNoteId = null;
    this.zoomMode = "fit"; // "fit" | "1" | "1.5"

    this.pinCanvas = new PinCanvas({
      stageBox: this.stageBox,
      mediaEl: this.coverImg,
      pinLayer: $("coverPinLayer"),
      scrollContainer: this.scrollViewport,
      isVideo: false,
      getIntrinsicSize: () => ({
        w: this.coverImg.naturalWidth || this.cover?.width || 0,
        h: this.coverImg.naturalHeight || this.cover?.height || 0,
      }),
      onPlacePin: (pt) => {
        this.setDraftPin(pt);
        this.comments.focusInput();
        showToast(`已选中封面坐标 ${formatPinShort(pt)}`);
      },
      onSelectPin: (note) => {
        this.highlightNote(note.id, { scrollList: true });
      },
    });
    // Cover Studio is always armed for direct click-to-pin
    this.pinCanvas.setArmed(true);

    this._bindControls();
  }

  _bindControls() {
    this.coverImg.addEventListener("load", () => {
      this._applyZoom();
      this.pinCanvas.syncBounds();
      this._renderNotesAndPins();
    });

    document.querySelectorAll("#coverToolbar [data-zoom]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this.zoomMode = btn.dataset.zoom;
        document.querySelectorAll("#coverToolbar [data-zoom]").forEach((b) => {
          b.setAttribute("aria-pressed", String(b === btn));
        });
        this._applyZoom();
      });
    });

    $("covCopyLinkBtn").addEventListener("click", () => copyText(window.location.href, "已复制当前封面直链"));
  }

  _applyZoom() {
    const natW = this.coverImg.naturalWidth || this.cover?.width || 0;
    const natH = this.coverImg.naturalHeight || this.cover?.height || 0;
    if (this.zoomMode === "fit" || !natW || !natH) {
      this.stageBox.classList.remove("zoom-active");
      this.coverImg.style.width = "";
      this.coverImg.style.height = "";
    } else {
      const factor = Number(this.zoomMode) || 1;
      this.stageBox.classList.add("zoom-active");
      this.coverImg.style.width = `${Math.round(natW * factor)}px`;
      this.coverImg.style.height = `${Math.round(natH * factor)}px`;
    }
    requestAnimationFrame(() => this.pinCanvas.syncBounds());
  }

  renderLeftRail(projects, filterText) {
    const list = $("leftRailList");
    list.textContent = "";
    const q = filterText.trim().toLowerCase();
    const matched = projects.filter((p) => {
      if (!p.covers?.length) return false;
      if (!q) return true;
      return (
        p.id.toLowerCase().includes(q) ||
        p.covers.some((c) => c.name.toLowerCase().includes(q) || (c.short_label || "").toLowerCase().includes(q))
      );
    });

    if (!matched.length) {
      const empty = document.createElement("p");
      empty.className = "note-empty";
      empty.textContent = "没有匹配的封面图";
      list.appendChild(empty);
      return;
    }

    for (const proj of matched) {
      const group = document.createElement("div");
      group.className = "cover-group";

      const title = document.createElement("div");
      title.className = "cover-group-title";
      title.textContent = proj.id;
      group.appendChild(title);

      const grid = document.createElement("div");
      grid.className = "cover-thumb-grid";

      for (const c of proj.covers) {
        const isCur = this.cover?.rel === c.rel;
        const card = document.createElement("button");
        card.type = "button";
        card.className = "cover-thumb-card";
        if (isCur) card.setAttribute("aria-current", "true");
        card.title = `${c.name} (${c.width}×${c.height})`;

        const imgWrap = document.createElement("div");
        imgWrap.className = "cover-thumb-img-wrap";
        const img = document.createElement("img");
        img.src = `/media/${encodeRelPath(c.rel)}`;
        img.alt = `${proj.id} ${c.short_label || c.name}`;
        img.loading = "lazy";
        imgWrap.appendChild(img);

        const meta = document.createElement("div");
        meta.className = "cover-thumb-meta";
        const lbl = document.createElement("span");
        lbl.textContent = c.short_label || c.aspect || "封面";
        meta.appendChild(lbl);
        if (c.notes_count) {
          const cnt = document.createElement("span");
          cnt.className = "count-pill";
          cnt.textContent = String(c.notes_count);
          meta.appendChild(cnt);
        }

        card.appendChild(imgWrap);
        card.appendChild(meta);
        card.addEventListener("click", () => {
          this.select(proj, c);
          this.onCloseDrawer?.();
        });
        grid.appendChild(card);
      }

      group.appendChild(grid);
      list.appendChild(group);
    }
  }

  _renderQuickPills() {
    const wrap = $("covQuickPills");
    wrap.textContent = "";
    if (!this.project?.covers?.length) return;
    for (const c of this.project.covers) {
      const isCur = this.cover?.rel === c.rel;
      const b = document.createElement("button");
      b.type = "button";
      b.className = "ver-pill";
      if (isCur) b.setAttribute("aria-current", "true");
      const label = c.short_label || c.name;
      b.textContent = c.notes_count ? `${label} (${c.notes_count})` : label;
      b.addEventListener("click", () => {
        if (isCur) return;
        this.select(this.project, c);
      });
      wrap.appendChild(b);
    }
  }

  async select(proj, c, { updateUrl = true } = {}) {
    closePinPopover();
    this.project = proj;
    this.cover = c;
    this.activeNoteId = null;
    this.draftPin = null;
    this.zoomMode = "fit";
    document.querySelectorAll("#coverToolbar [data-zoom]").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.zoom === "fit"));
    });
    this.comments.setDraftPin(null);

    $("covProjectName").textContent = proj.id;
    $("covTitle").textContent = `${c.short_label || "封面"} · ${c.name}`;
    $("covSpecText").textContent = [
      c.width && c.height ? `${c.width}×${c.height}` : null,
      c.aspect || null,
      c.size_kib ? `${c.size_kib} KiB` : null,
    ]
      .filter(Boolean)
      .join(" · ");
    document.title = `封面 ${c.short_label || ""} · ${proj.id} | 视频审核工具`;
    $("covDownloadLink").href = `/media/${encodeRelPath(c.rel)}?download=1`;
    $("covDownloadLink").setAttribute("download", c.name);

    if (updateUrl) {
      const url = new URL(window.location.origin + "/covers");
      url.searchParams.set("c", c.rel);
      window.history.replaceState(null, "", url.pathname + url.search);
    }

    this.coverImg.alt = `${proj.id} 封面 ${c.name}`;
    this.coverImg.src = `/media/${encodeRelPath(c.rel)}`;
    this._applyZoom();
    this._renderQuickPills();
    this.onMetaUpdated?.();

    await this.loadNotes();
    requestAnimationFrame(() => this.pinCanvas.syncBounds());
  }

  async loadNotes() {
    if (!this.cover) return;
    try {
      const data = await apiJson(`/api/notes?path=${encodeURIComponent(this.cover.rel)}`);
      this.notes = data.notes || [];
    } catch (_) {
      this.notes = [];
    }
    this._renderNotesAndPins();
  }

  _contextMeta() {
    if (!this.project || !this.cover) return null;
    return {
      projectId: this.project.id,
      label: this.cover.short_label || this.cover.group_label || "封面",
      fileName: this.cover.name,
      width: this.coverImg.naturalWidth || this.cover.width,
      height: this.coverImg.naturalHeight || this.cover.height,
    };
  }

  _renderNotesAndPins() {
    this.comments.render(this.notes, this._contextMeta());
    this.pinCanvas.setData({
      notes: this.notes,
      draftPin: this.draftPin,
      activeNoteId: this.activeNoteId,
      showAllPins: true,
    });
  }

  setDraftPin(pin) {
    this.draftPin = pin;
    this.comments.setDraftPin(pin);
    this._renderNotesAndPins();
  }

  highlightNote(noteId, { scrollList = false, pulse = false } = {}) {
    this.activeNoteId = noteId;
    this.comments.setActiveNote(noteId, { scrollIntoView: scrollList });
    this.pinCanvas.activeNoteId = noteId;
    this.pinCanvas.syncTimeVisibility(0);
    if (pulse) return this.pinCanvas.pulsePin(noteId);
    return null;
  }

  jumpToNote(note) {
    const entry = this.highlightNote(note.id, { pulse: true });
    if (entry) openPinPopover(entry.note, entry.idx, entry.el, { showTime: false });
  }

  async submitNote(text) {
    if (!this.cover) return;
    const payload = {
      path: this.cover.rel,
      text,
      device: detectDeviceLabel(),
    };
    if (this.draftPin) payload.pin = this.draftPin;
    try {
      const res = await apiJson("/api/notes", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      this.notes = res.notes || [];
      this.cover.notes_count = this.notes.length;
      this.activeNoteId = res.note?.id || null;
      this.draftPin = null;
      this.comments.setDraftPin(null);
      this.comments.clearInput();
      this._renderNotesAndPins();
      this._renderQuickPills();
      this.onMetaUpdated?.();
      const pinTag = res.note?.pin ? ` ${formatPinShort(res.note.pin)}` : "";
      showToast(`已记录封面${pinTag} 批注`);
    } catch (err) {
      showToast(`保存失败: ${err.message}`);
    }
  }

  async deleteNote(noteId) {
    if (!this.cover) return;
    try {
      const res = await apiJson(
        `/api/notes?path=${encodeURIComponent(this.cover.rel)}&id=${encodeURIComponent(noteId)}`,
        { method: "DELETE" }
      );
      this.notes = res.notes || [];
      this.cover.notes_count = this.notes.length;
      if (this.activeNoteId === noteId) this.activeNoteId = null;
      this._renderNotesAndPins();
      this._renderQuickPills();
      this.onMetaUpdated?.();
      showToast("已删除批注");
    } catch (err) {
      showToast(`删除失败: ${err.message}`);
    }
  }
}
