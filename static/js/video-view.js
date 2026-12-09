/** Dedicated Cinema Video Review Studio controller (route: /). */

import { $, apiJson, detectDeviceLabel, encodeRelPath, fmtTime, formatPinShort, showToast } from "./api.js";
import { closePinPopover, openPinPopover, PinCanvas } from "./pin-canvas.js";

export class VideoStudioView {
  constructor({ comments, onMetaUpdated, onCloseDrawer }) {
    this.comments = comments;
    this.onMetaUpdated = onMetaUpdated;
    this.onCloseDrawer = onCloseDrawer;

    this.player = $("player");
    this.project = null;
    this.video = null;
    this.notes = [];
    this.draftPin = null;
    this.activeNoteId = null;
    this.pinnedTime = 0;
    this.pinMode = false;
    this.showAllPins = false;
    this.useProxy = false;
    this.proxyPollTimer = null;

    this.pinCanvas = new PinCanvas({
      stageBox: $("videoStageBox"),
      mediaEl: this.player,
      pinLayer: $("videoPinLayer"),
      isVideo: true,
      getIntrinsicSize: () => ({
        w: this.player.videoWidth || this.video?.width || 1920,
        h: this.player.videoHeight || this.video?.height || 1080,
      }),
      onPlacePin: (pt) => {
        if (!this.player.paused) this.player.pause();
        this.pinnedTime = this.player.currentTime || 0;
        this.comments.setPinnedTime(this.pinnedTime);
        this.setDraftPin(pt);
        this.comments.focusInput();
        showToast(`已打点 ${formatPinShort(pt)}`);
      },
      onSelectPin: (note) => {
        if (typeof note.time_s === "number") {
          this.player.currentTime = note.time_s;
          this.player.pause();
        }
        this.highlightNote(note.id, { scrollList: true });
      },
    });

    this._bindControls();
  }

  _bindControls() {
    this.player.addEventListener("loadedmetadata", () => {
      $("timeDur").textContent = fmtTime(this.player.duration || this.video?.duration_s);
      this.pinCanvas.syncBounds();
      this.pinCanvas.syncTimeVisibility(this.player.currentTime || 0);
    });
    this.player.addEventListener("resize", () => this.pinCanvas.syncBounds());
    this.player.addEventListener("timeupdate", () => {
      $("timeNow").textContent = fmtTime(this.player.currentTime);
      this.pinCanvas.syncTimeVisibility(this.player.currentTime || 0);
    });
    this.player.addEventListener("seeked", () => {
      $("timeNow").textContent = fmtTime(this.player.currentTime);
      this.pinCanvas.syncTimeVisibility(this.player.currentTime || 0);
    });
    this.player.addEventListener("play", () => {
      $("playPauseBtn").textContent = "暂停";
      closePinPopover();
      this._syncPinModeUI();
    });
    this.player.addEventListener("pause", () => {
      $("playPauseBtn").textContent = "播放";
      this._syncPinModeUI();
    });

    $("playPauseBtn").addEventListener("click", () => this.togglePlay());

    document.querySelectorAll("#videoToolbar [data-seek]").forEach((btn) => {
      btn.addEventListener("click", () => this.seekDelta(Number(btn.dataset.seek)));
    });
    document.querySelectorAll("#videoToolbar [data-frame]").forEach((btn) => {
      btn.addEventListener("click", () => this.stepFrame(Number(btn.dataset.frame)));
    });
    $("speedSelect")?.addEventListener("change", (e) => {
      this.player.playbackRate = Number(e.target.value) || 1;
    });

    $("pinModeBtn").addEventListener("click", () => this.setPinMode(!this.pinMode, { pauseVideo: true, toast: true }));
    $("showAllPinsBtn").addEventListener("click", () => {
      this.showAllPins = !this.showAllPins;
      $("showAllPinsBtn").setAttribute("aria-pressed", String(this.showAllPins));
      this.pinCanvas.showAllPins = this.showAllPins;
      this.pinCanvas.syncTimeVisibility(this.player.currentTime || 0);
    });

    $("proxyToggleBtn").addEventListener("click", () => this._toggleProxy());

    // Inspector sub-tabs (QC / EDL / Report)
    document.querySelectorAll(".sub-seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.docview;
        document.querySelectorAll(".sub-seg-btn").forEach((b) => {
          const active = b === btn;
          b.classList.toggle("active", active);
          b.setAttribute("aria-pressed", String(active));
        });
        document.querySelectorAll(".doc-pane").forEach((p) => {
          p.hidden = p.id !== `docPane-${key}`;
        });
      });
    });
  }

  renderLeftRail(projects, filterText) {
    const list = $("leftRailList");
    list.textContent = "";
    const q = filterText.trim().toLowerCase();
    const matched = projects.filter((p) => {
      if (!p.videos?.length) return false;
      if (!q) return true;
      return (
        p.id.toLowerCase().includes(q) ||
        p.videos.some((v) => v.name.toLowerCase().includes(q) || v.version_label.toLowerCase().includes(q))
      );
    });

    if (!matched.length) {
      const empty = document.createElement("p");
      empty.className = "note-empty";
      empty.textContent = "没有匹配的视频项目";
      list.appendChild(empty);
      return;
    }

    for (const proj of matched) {
      const card = document.createElement("div");
      card.className = "proj-card";

      const title = document.createElement("div");
      title.className = "proj-title";
      title.textContent = proj.id;
      card.appendChild(title);

      const sub = document.createElement("div");
      sub.className = "proj-sub";
      sub.textContent = `${proj.videos.length} 个版本 · ${proj.latest_mtime_iso}`;
      card.appendChild(sub);

      const row = document.createElement("div");
      row.className = "ver-row";
      for (const v of proj.videos) {
        const isCur = this.video?.rel === v.rel;
        const b = document.createElement("button");
        b.type = "button";
        b.className = "ver-pill";
        if (isCur) b.setAttribute("aria-current", "true");
        b.textContent = v.notes_count ? `${v.version_label} (${v.notes_count})` : v.version_label;
        b.addEventListener("click", () => {
          this.select(proj, v, { preserveTime: false });
          this.onCloseDrawer?.();
        });
        row.appendChild(b);
      }
      card.appendChild(row);
      list.appendChild(card);
    }
  }

  _renderVersionPills() {
    const wrap = $("vidVersionPills");
    wrap.textContent = "";
    if (!this.project) return;
    for (const v of this.project.videos) {
      const isCur = this.video?.rel === v.rel;
      const b = document.createElement("button");
      b.type = "button";
      b.className = "ver-pill";
      if (isCur) b.setAttribute("aria-current", "true");
      b.textContent = v.notes_count ? `${v.version_label} (${v.notes_count})` : v.version_label;
      b.title = "点击切换版本（保持当前播放时间点 A/B 对比）";
      b.addEventListener("click", () => {
        if (isCur) return;
        this.select(this.project, v, { preserveTime: true });
      });
      wrap.appendChild(b);
    }
  }

  _renderSpecLine(v) {
    const fps = v.fps && v.fps.includes("/")
      ? (Number(v.fps.split("/")[0]) / Number(v.fps.split("/")[1])).toFixed(2).replace(/\.00$/, "")
      : v.fps;
    const parts = [
      v.width && v.height ? `${v.width}×${v.height}` : null,
      fps ? `${fps}fps` : null,
      v.size_mib ? `${v.size_mib} MiB` : null,
      v.loudness ? v.loudness : null,
    ].filter(Boolean);
    $("vidSpecText").textContent = parts.join(" · ");
  }

  _updateProxyButton() {
    const btn = $("proxyToggleBtn");
    if (!this.video) return;
    btn.setAttribute("aria-pressed", String(this.useProxy));
    btn.textContent = this.useProxy
      ? this.video.proxy_size_mib
        ? `1080p (${this.video.proxy_size_mib}M)`
        : "1080p"
      : `原画`;
  }

  _loadMedia(v, resumeTime = 0, autoPlay = false) {
    const srcUrl = `/media/${encodeRelPath(v.rel)}${this.useProxy ? "?proxy=1" : ""}`;
    const wasPlaying = autoPlay || (!this.player.paused && this.player.currentTime > 0);
    this.player.src = srcUrl;
    this.player.load();
    const onLoaded = () => {
      this.player.removeEventListener("loadedmetadata", onLoaded);
      if (resumeTime > 0 && Number.isFinite(this.player.duration)) {
        this.player.currentTime = Math.min(resumeTime, Math.max(0, this.player.duration - 0.1));
      }
      $("timeDur").textContent = fmtTime(this.player.duration || v.duration_s);
      this.pinCanvas.syncBounds();
      if (wasPlaying) this.player.play().catch(() => {});
    };
    this.player.addEventListener("loadedmetadata", onLoaded);
  }

  async select(proj, v, { preserveTime = false, updateUrl = true } = {}) {
    clearTimeout(this.proxyPollTimer);
    closePinPopover();
    const keepTime = preserveTime ? this.player.currentTime : 0;
    const wasPlaying = preserveTime && !this.player.paused;

    this.project = proj;
    this.video = v;
    this.activeNoteId = null;
    this.draftPin = null;
    this.comments.setDraftPin(null);

    if (this.useProxy && !v.proxy_ready) this.useProxy = false;

    $("vidProjectName").textContent = proj.id;
    $("vidTitle").textContent = `${v.version_label} · ${v.name}`;
    document.title = `${v.version_label} · ${proj.id} | 视频审核工具`;
    $("vidDownloadLink").href = `/media/${encodeRelPath(v.rel)}?download=1`;
    $("vidDownloadLink").setAttribute("download", v.name);

    if (updateUrl) {
      const url = new URL(window.location.origin + "/");
      url.searchParams.set("v", v.rel);
      window.history.replaceState(null, "", url.pathname + url.search);
    }

    this._renderVersionPills();
    this._renderSpecLine(v);
    this._updateProxyButton();
    this._loadMedia(v, keepTime, wasPlaying);

    this.pinnedTime = keepTime;
    this.comments.setPinnedTime(keepTime);
    this._syncPinModeUI();
    this.onMetaUpdated?.();

    await Promise.all([this.loadNotes(), this._loadQCAndDocs(v)]);
    this.pinCanvas.syncBounds();
  }

  async loadNotes() {
    if (!this.video) return;
    try {
      const data = await apiJson(`/api/notes?path=${encodeURIComponent(this.video.rel)}`);
      this.notes = data.notes || [];
    } catch (_) {
      this.notes = [];
    }
    this._renderNotesAndPins();
  }

  _contextMeta() {
    if (!this.project || !this.video) return null;
    return {
      projectId: this.project.id,
      label: this.video.version_label,
      fileName: this.video.name,
      width: this.player.videoWidth || this.video.width,
      height: this.player.videoHeight || this.video.height,
    };
  }

  _renderNotesAndPins() {
    this.comments.render(this.notes, this._contextMeta());
    this.pinCanvas.setData({
      notes: this.notes,
      draftPin: this.draftPin,
      activeNoteId: this.activeNoteId,
      showAllPins: this.showAllPins,
      currentTime: this.player.currentTime || 0,
    });
  }

  async _loadQCAndDocs(v) {
    const grid = $("qcGallery");
    grid.textContent = "";
    const imgs = v.qc_images || [];
    if (!imgs.length) {
      const p = document.createElement("p");
      p.className = "note-empty";
      p.textContent = "当前版本暂无质检拼板图";
      grid.appendChild(p);
    } else {
      for (const item of imgs) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "qc-card";
        const img = document.createElement("img");
        img.src = `/media/${encodeRelPath(item.rel)}`;
        img.alt = item.name;
        img.loading = "lazy";
        const span = document.createElement("span");
        span.textContent = item.name;
        btn.appendChild(img);
        btn.appendChild(span);
        btn.addEventListener("click", () => {
          $("lightboxTitle").textContent = item.name;
          $("lightboxImg").src = img.src;
          $("lightboxImg").alt = item.name;
          $("lightboxDialog").showModal();
        });
        grid.appendChild(btn);
      }
    }

    const docs = v.docs || {};
    const edlEl = $("edlContent");
    const repEl = $("reportContent");
    edlEl.textContent = docs["edl.md"] ? "加载中…" : "该版本暂无 edl.md";
    repEl.textContent = "加载中…";

    if (docs["edl.md"]) {
      apiJson(`/api/doc?path=${encodeURIComponent(docs["edl.md"])}`)
        .then((d) => {
          edlEl.textContent = d.content;
        })
        .catch(() => {
          edlEl.textContent = "无法读取 EDL";
        });
    }

    const parts = [];
    for (const k of ["report.md", "specs.md", "publish_copy.md"]) {
      if (docs[k]) {
        try {
          const d = await apiJson(`/api/doc?path=${encodeURIComponent(docs[k])}`);
          parts.push(`=== ${k} ===\n\n${d.content.trim()}`);
        } catch (_) {}
      }
    }
    repEl.textContent = parts.length ? parts.join("\n\n") : "该版本暂无质检报告或规格文档";
  }

  _syncPinModeUI() {
    const armed = this.pinMode && this.player.paused;
    this.pinCanvas.setArmed(armed);
    $("pinModeBtn").setAttribute("aria-pressed", String(this.pinMode));
    const banner = $("videoPinBanner");
    if (this.pinMode) {
      banner.hidden = false;
      $("videoPinBannerText").textContent = this.player.paused
        ? "画面打点已开启 · 点击画面任意像素位置打点（按 Esc 退出）"
        : "播放中 · 暂停后即可点击画面任意位置打点";
    } else {
      banner.hidden = true;
    }
  }

  setPinMode(enabled, { pauseVideo = true, toast = false } = {}) {
    this.pinMode = Boolean(enabled);
    if (this.pinMode && pauseVideo && !this.player.paused) this.player.pause();
    if (!this.pinMode) this.setDraftPin(null);
    this._syncPinModeUI();
    this.pinCanvas.syncBounds();
    if (toast && this.pinMode) showToast("已开启画面打点：点击画面任意位置即可标注像素坐标");
  }

  setDraftPin(pin) {
    this.draftPin = pin;
    this.comments.setDraftPin(pin);
    this.pinCanvas.setData({
      notes: this.notes,
      draftPin: this.draftPin,
      activeNoteId: this.activeNoteId,
      showAllPins: this.showAllPins,
      currentTime: this.player.currentTime || 0,
    });
  }

  highlightNote(noteId, { scrollList = false, pulse = false } = {}) {
    this.activeNoteId = noteId;
    this.comments.setActiveNote(noteId, { scrollIntoView: scrollList });
    this.pinCanvas.activeNoteId = noteId;
    this.pinCanvas.syncTimeVisibility(this.player.currentTime || 0);
    if (pulse) return this.pinCanvas.pulsePin(noteId);
    return null;
  }

  jumpToNote(note) {
    if (typeof note.time_s === "number") {
      this.player.currentTime = note.time_s;
      this.player.pause();
    }
    const entry = this.highlightNote(note.id, { pulse: true });
    if (entry) openPinPopover(entry.note, entry.idx, entry.el, { showTime: true });
  }

  lockCurrentTime() {
    this.pinnedTime = this.player.currentTime || 0;
    this.comments.setPinnedTime(this.pinnedTime);
    if ($("pauseOnFocus").checked && !this.player.paused) this.player.pause();
    this.comments.focusInput();
  }

  handleInputFocus() {
    this.pinnedTime = this.player.currentTime || 0;
    this.comments.setPinnedTime(this.pinnedTime);
    if ($("pauseOnFocus").checked && !this.player.paused) this.player.pause();
  }

  async submitNote(text) {
    if (!this.video) return;
    const payload = {
      path: this.video.rel,
      time_s: this.pinnedTime,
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
      this.video.notes_count = this.notes.length;
      this.activeNoteId = res.note?.id || null;
      this.draftPin = null;
      this.comments.setDraftPin(null);
      this.comments.clearInput();
      this._renderNotesAndPins();
      this._renderVersionPills();
      this.onMetaUpdated?.();
      const pinTag = res.note?.pin ? ` ${formatPinShort(res.note.pin)}` : "";
      showToast(`已记录 ${fmtTime(this.pinnedTime)}${pinTag}`);
    } catch (err) {
      showToast(`保存失败: ${err.message}`);
    }
  }

  async deleteNote(noteId) {
    if (!this.video) return;
    try {
      const res = await apiJson(
        `/api/notes?path=${encodeURIComponent(this.video.rel)}&id=${encodeURIComponent(noteId)}`,
        { method: "DELETE" }
      );
      this.notes = res.notes || [];
      this.video.notes_count = this.notes.length;
      if (this.activeNoteId === noteId) this.activeNoteId = null;
      this._renderNotesAndPins();
      this._renderVersionPills();
      this.onMetaUpdated?.();
      showToast("已删除批注");
    } catch (err) {
      showToast(`删除失败: ${err.message}`);
    }
  }

  togglePlay() {
    if (this.player.paused) this.player.play().catch(() => {});
    else this.player.pause();
  }

  seekDelta(delta) {
    this.player.currentTime = Math.max(0, Math.min(this.player.duration || 1e9, this.player.currentTime + delta));
  }

  stepFrame(dir) {
    this.player.pause();
    const fpsStr = this.video?.fps || "60";
    let fps = 60;
    if (fpsStr.includes("/")) {
      const [a, b] = fpsStr.split("/").map(Number);
      if (a && b) fps = a / b;
    } else if (Number(fpsStr)) {
      fps = Number(fpsStr);
    }
    this.seekDelta(dir / fps);
  }

  pauseIfPlaying() {
    if (!this.player.paused) this.player.pause();
  }

  async _toggleProxy() {
    const v = this.video;
    if (!v) return;
    if (this.useProxy) {
      this.useProxy = false;
      this._updateProxyButton();
      this._loadMedia(v, this.player.currentTime, !this.player.paused);
      showToast("已切换回原画直播");
      return;
    }
    const btn = $("proxyToggleBtn");
    btn.textContent = "转码中…";
    try {
      const st = await apiJson("/api/proxy", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: v.rel }),
      });
      if (st.status === "ready") {
        v.proxy_ready = true;
        v.proxy_size_mib = st.size_mib;
        this.useProxy = true;
        this._updateProxyButton();
        this._loadMedia(v, this.player.currentTime, !this.player.paused);
        showToast("已切换至 1080p 流畅代理");
      } else {
        this._pollProxy(v);
      }
    } catch (e) {
      showToast(`代理失败: ${e.message}`);
      this._updateProxyButton();
    }
  }

  _pollProxy(v) {
    clearTimeout(this.proxyPollTimer);
    this.proxyPollTimer = setTimeout(async () => {
      if (!this.video || this.video.rel !== v.rel) return;
      try {
        const st = await apiJson(`/api/proxy?path=${encodeURIComponent(v.rel)}`);
        if (st.status === "ready") {
          v.proxy_ready = true;
          v.proxy_size_mib = st.size_mib;
          this.useProxy = true;
          this._updateProxyButton();
          this._loadMedia(v, this.player.currentTime, !this.player.paused);
          showToast(`1080p 代理已就绪 (${st.size_mib} MiB)`);
        } else if (st.status === "error") {
          showToast(`代理失败: ${st.error}`);
          this._updateProxyButton();
        } else {
          this._pollProxy(v);
        }
      } catch (_) {
        this._updateProxyButton();
      }
    }, 1500);
  }
}
