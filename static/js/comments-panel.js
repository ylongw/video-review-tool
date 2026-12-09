/** Shared right-rail Figma Comments Panel + AI-ready structured export for both Video and Cover views. */

import { $, copyText, fmtTime, formatPinFull, formatPinShort, showToast } from "./api.js";

export class CommentsPanel {
  constructor({ onJumpNote, onDeleteNote, onSubmitNote, onLockTime, onPickSpot, onClearDraftPin, onInputFocus }) {
    this.onJumpNote = onJumpNote;
    this.onDeleteNote = onDeleteNote;
    this.onSubmitNote = onSubmitNote;
    this.onLockTime = onLockTime;
    this.onPickSpot = onPickSpot;
    this.onClearDraftPin = onClearDraftPin;
    this.onInputFocus = onInputFocus;

    this.mode = "video"; // "video" | "cover"
    this.notes = [];
    this.activeNoteId = null;
    this.contextMeta = null;

    this._bindEvents();
  }

  _bindEvents() {
    $("pinTimeBtn").addEventListener("click", () => this.onLockTime?.());
    $("pickSpotBtn").addEventListener("click", () => this.onPickSpot?.());
    $("clearDraftPinBtn").addEventListener("click", () => this.onClearDraftPin?.());
    $("noteInput").addEventListener("focus", () => this.onInputFocus?.());

    $("noteInput").addEventListener("keydown", (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
        e.preventDefault();
        $("noteForm").requestSubmit();
      }
    });

    $("noteForm").addEventListener("submit", (e) => {
      e.preventDefault();
      const text = $("noteInput").value.trim();
      if (!text) return;
      this.onSubmitNote?.(text);
    });

    $("copyNotesBtn").addEventListener("click", () => this.copyAllForAI());
  }

  setMode(mode) {
    this.mode = mode;
    const isVideo = mode === "video";
    $("pinTimeBtn").hidden = !isVideo;
    $("pickSpotBtn").hidden = !isVideo;
    $("pauseOnFocusWrap").hidden = !isVideo;
    $("inspTab-assets").hidden = !isVideo;
    if (!isVideo) {
      this.activateInspectorTab("notes");
    }
    $("commentsHint").textContent = isVideo ? "按时间码排序 · 支持画面像素坐标" : "按落点顺序 · 点击封面直接标注";
    $("noteInput").placeholder = isVideo
      ? "输入修改意见（可先点「画面打点」选像素，Cmd+Enter 保存）…"
      : "输入封面修改意见（点击左侧封面任意位置落点，Cmd+Enter 保存）…";
  }

  activateInspectorTab(tabKey) {
    document.querySelectorAll(".insp-tab").forEach((t) => {
      const active = t.dataset.insp === tabKey;
      t.classList.toggle("active", active);
      t.setAttribute("aria-selected", String(active));
    });
    document.querySelectorAll(".insp-panel").forEach((p) => {
      p.hidden = p.id !== `inspPanel-${tabKey}`;
    });
  }

  setPinnedTime(sec) {
    $("pinnedTime").textContent = fmtTime(sec);
  }

  setDraftPin(pin) {
    const badge = $("draftPinBadge");
    if (pin) {
      badge.hidden = false;
      $("draftPinText").textContent = formatPinShort(pin);
    } else {
      badge.hidden = true;
      $("draftPinText").textContent = "";
    }
  }

  clearInput() {
    $("noteInput").value = "";
  }

  focusInput() {
    $("noteInput").focus({ preventScroll: true });
  }

  setActiveNote(noteId, { scrollIntoView = false } = {}) {
    this.activeNoteId = noteId;
    document.querySelectorAll(".note-card").forEach((el) => {
      const hit = el.dataset.noteId === noteId;
      el.classList.toggle("active-note", hit);
      if (hit && scrollIntoView) el.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
  }

  render(notes, contextMeta) {
    this.notes = notes || [];
    this.contextMeta = contextMeta || null;
    const count = String(this.notes.length);
    $("notesBadge").textContent = count;
    $("topbarNotesBadge").textContent = count;

    const ol = $("notesList");
    ol.textContent = "";

    if (!this.notes.length) {
      const li = document.createElement("li");
      li.className = "note-empty";
      li.textContent =
        this.mode === "cover"
          ? "这张封面还没有批注。\n直接在左侧封面点击任意位置即可落点记录像素坐标。"
          : "当前版本还没有批注。\n按 C 或点「📍 画面打点」即可在画面任意像素位置打点批注。";
      ol.appendChild(li);
      return;
    }

    this.notes.forEach((n, idx) => {
      const li = document.createElement("li");
      li.className = "note-card" + (this.activeNoteId === n.id ? " active-note" : "");
      li.dataset.noteId = n.id;

      const head = document.createElement("div");
      head.className = "note-card-head";

      const badges = document.createElement("div");
      badges.className = "note-card-badges";

      const num = document.createElement("span");
      num.className = "pin-num-pill" + (n.pin ? "" : " no-pin");
      num.textContent = `#${idx + 1}`;
      badges.appendChild(num);

      const jumpBtn = document.createElement("button");
      jumpBtn.type = "button";
      jumpBtn.className = "note-jump-btn";
      jumpBtn.textContent = this.mode === "video" ? n.timecode || fmtTime(n.time_s) : n.pin ? formatPinShort(n.pin) : "整图";
      jumpBtn.title = this.mode === "video" ? "跳转时间点并高亮图钉" : "高亮封面图钉";
      jumpBtn.addEventListener("click", () => this.onJumpNote?.(n, idx));
      badges.appendChild(jumpBtn);

      if (n.pin && this.mode === "video") {
        const coord = document.createElement("code");
        coord.className = "coord-code";
        coord.textContent = formatPinShort(n.pin);
        badges.appendChild(coord);
      }

      head.appendChild(badges);

      const del = document.createElement("button");
      del.type = "button";
      del.className = "note-del-btn";
      del.textContent = "删除";
      del.setAttribute("aria-label", `删除批注 #${idx + 1}`);
      del.addEventListener("click", () => this.onDeleteNote?.(n.id));
      head.appendChild(del);

      const text = document.createElement("p");
      text.className = "note-text";
      text.textContent = n.text;

      const foot = document.createElement("div");
      foot.className = "note-foot";
      const meta = document.createElement("span");
      meta.className = "muted-xs";
      meta.textContent = `${n.created_at || ""}${n.device ? ` · ${n.device}` : ""}`;
      foot.appendChild(meta);

      if (n.pin && this.mode === "cover") {
        const pct = document.createElement("span");
        pct.className = "muted-xs";
        pct.textContent = `${Number(n.pin.x_pct).toFixed(1)}%, ${Number(n.pin.y_pct).toFixed(1)}%`;
        foot.appendChild(pct);
      }

      li.appendChild(head);
      li.appendChild(text);
      li.appendChild(foot);
      ol.appendChild(li);
    });
  }

  copyAllForAI() {
    if (!this.notes.length || !this.contextMeta) {
      showToast("当前内容还没有批注");
      return;
    }
    const { projectId, label, fileName, width, height } = this.contextMeta;
    const resTag = width && height ? ` · ${width}×${height}` : "";
    let header = "";
    let body = "";
    if (this.mode === "cover") {
      header = `封面审阅反馈（${projectId} / ${label} · ${fileName}${resTag}）：\n`;
      body = this.notes
        .map((n, i) => `${i + 1}. ${n.pin ? `${formatPinFull(n.pin)} ` : ""}${n.text}`)
        .join("\n");
    } else {
      header = `视频审片反馈（${projectId} / ${label} · ${fileName}${resTag}）：\n`;
      body = this.notes
        .map((n, i) => {
          const tc = n.timecode || fmtTime(n.time_s);
          const pinPart = n.pin ? ` ${formatPinFull(n.pin)}` : "";
          return `${i + 1}. [${tc}]${pinPart} ${n.text}`;
        })
        .join("\n");
    }
    copyText(header + body, "已复制带像素坐标的全部批注，可直接粘贴给 AI");
  }
}
