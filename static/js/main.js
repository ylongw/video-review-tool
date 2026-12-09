/** Application bootstrap, two-page History router (/ vs /covers), collapsible rails, share dialog, and shortcuts. */

import { initThemeToggle, initToolbarAccessibility, installDialogLightDismissFallback } from "./a11y.js";
import { $, apiJson, copyText, showToast } from "./api.js";
import { CommentsPanel } from "./comments-panel.js";
import { CoverStudioView } from "./cover-view.js";
import { closePinPopover, isPinPopoverOpen, setPopoverActions } from "./pin-canvas.js";
import { VideoStudioView } from "./video-view.js";

const appState = {
  route: "video", // "video" | "covers"
  projects: [],
  info: null,
};

const studioShell = $("studioShell");
const drawerBackdrop = $("drawerBackdrop");

// Install progressive accessibility & dialog fallbacks
installDialogLightDismissFallback($("copyFallbackDialog"));
installDialogLightDismissFallback($("lightboxDialog"));
installDialogLightDismissFallback($("shareDialog"));
initToolbarAccessibility($("videoToolbar"));
initToolbarAccessibility($("coverToolbar"));
initThemeToggle($("themeToggleBtn"));

// Shared right-rail comments controller delegating to active page view
let videoView = null;
let coverView = null;

function activeView() {
  return appState.route === "covers" ? coverView : videoView;
}

const comments = new CommentsPanel({
  onJumpNote: (note) => activeView().jumpToNote(note),
  onDeleteNote: (id) => activeView().deleteNote(id),
  onSubmitNote: (text) => activeView().submitNote(text),
  onLockTime: () => videoView.lockCurrentTime(),
  onPickSpot: () => videoView.setPinMode(true, { pauseVideo: true, toast: true }),
  onClearDraftPin: () => {
    activeView().setDraftPin(null);
    showToast("已清除当前画面选点");
  },
  onInputFocus: () => {
    if (appState.route === "video") videoView.handleInputFocus();
  },
});

setPopoverActions({
  onFocusList: (nid) => activeView().highlightNote(nid, { scrollList: true }),
  onDelete: (nid) => activeView().deleteNote(nid),
});

function closeMobileDrawer() {
  studioShell.classList.remove("drawer-open");
  drawerBackdrop.hidden = true;
}

function renderActiveLeftRail() {
  const filter = $("projectFilter").value || "";
  if (appState.route === "covers") {
    coverView.renderLeftRail(appState.projects, filter);
  } else {
    videoView.renderLeftRail(appState.projects, filter);
  }
}

function updateCoverCountBadge() {
  const totalCovers = appState.projects.reduce((acc, p) => acc + (p.covers?.length || 0), 0);
  const badge = $("navCoverCount");
  if (totalCovers > 0) {
    badge.hidden = false;
    badge.textContent = String(totalCovers);
  } else {
    badge.hidden = true;
  }
}

videoView = new VideoStudioView({
  comments,
  onMetaUpdated: () => renderActiveLeftRail(),
  onCloseDrawer: closeMobileDrawer,
});

coverView = new CoverStudioView({
  comments,
  onMetaUpdated: () => renderActiveLeftRail(),
  onCloseDrawer: closeMobileDrawer,
});

// Inspector top tabs (批注 vs 质检 & EDL)
document.querySelectorAll(".insp-tab").forEach((tab) => {
  tab.addEventListener("click", () => comments.activateInspectorTab(tab.dataset.insp));
});

// Collapsible Left & Right Rails (desktop toggle >= 1280px, slide-over drawer < 1280px)
function toggleLeftRail() {
  const isDrawerMode = window.matchMedia("(max-width: 1279px)").matches;
  if (isDrawerMode) {
    const open = studioShell.classList.toggle("drawer-open");
    drawerBackdrop.hidden = !open;
    $("leftRailToggle").setAttribute("aria-expanded", String(open));
  } else {
    const collapsed = studioShell.classList.toggle("left-collapsed");
    $("leftRailToggle").setAttribute("aria-expanded", String(!collapsed));
    requestAnimationFrame(() => activeView().pinCanvas.syncBounds());
  }
}

// Keep initial aria-expanded accurate for iPad/medium viewports where left rail starts as a closed drawer
if (window.matchMedia("(max-width: 1279px)").matches) {
  $("leftRailToggle").setAttribute("aria-expanded", "false");
}

function toggleRightRail() {
  const collapsed = studioShell.classList.toggle("right-collapsed");
  $("rightRailToggle").setAttribute("aria-expanded", String(!collapsed));
  requestAnimationFrame(() => activeView().pinCanvas.syncBounds());
}

$("leftRailToggle").addEventListener("click", toggleLeftRail);
$("leftRailClose").addEventListener("click", closeMobileDrawer);
drawerBackdrop.addEventListener("click", closeMobileDrawer);
$("rightRailToggle").addEventListener("click", toggleRightRail);

// Two-Page History Router (/ for Cinema Video Studio, /covers for Dedicated Cover Studio)
async function switchRoute(route, { pushHistory = true, targetRel = null } = {}) {
  closePinPopover();
  appState.route = route === "covers" ? "covers" : "video";
  const isCovers = appState.route === "covers";

  if (isCovers) videoView.pauseIfPlaying();

  $("videoPage").hidden = isCovers;
  $("coverPage").hidden = !isCovers;

  if (isCovers) {
    $("navCoverLink").setAttribute("aria-current", "page");
    $("navVideoLink").removeAttribute("aria-current");
    $("leftRailTitle").textContent = "封面画廊";
    $("projectFilter").placeholder = "搜索项目或封面…";
  } else {
    $("navVideoLink").setAttribute("aria-current", "page");
    $("navCoverLink").removeAttribute("aria-current");
    $("leftRailTitle").textContent = "视频项目";
    $("projectFilter").placeholder = "搜索项目或版本…";
  }

  comments.setMode(isCovers ? "cover" : "video");
  renderActiveLeftRail();

  if (isCovers) {
    // Pick requested cover, or current video project's cover, or first project with covers
    let pickedProj = null;
    let pickedCov = null;
    const want = targetRel || coverView.cover?.rel || null;
    if (want) {
      for (const p of appState.projects) {
        const hit = (p.covers || []).find((c) => c.rel === want);
        if (hit) {
          pickedProj = p;
          pickedCov = hit;
          break;
        }
      }
    }
    if (!pickedProj && videoView.project?.covers?.length) {
      pickedProj = videoView.project;
      pickedCov = pickedProj.covers[0];
    }
    if (!pickedProj) {
      pickedProj = appState.projects.find((p) => p.covers?.length) || null;
      pickedCov = pickedProj?.covers[0] || null;
    }

    if (pickedProj && pickedCov) {
      const nextUrl = `/covers?c=${encodeURIComponent(pickedCov.rel)}`;
      if (pushHistory) window.history.pushState({ route: "covers" }, "", nextUrl);
      await coverView.select(pickedProj, pickedCov, { updateUrl: !pushHistory });
    } else {
      if (pushHistory) window.history.pushState({ route: "covers" }, "", "/covers");
      $("covProjectName").textContent = "暂无封面";
      $("covTitle").textContent = "项目目录内暂未发现封面图";
      comments.render([], null);
    }
  } else {
    let pickedProj = null;
    let pickedVid = null;
    const want = targetRel || videoView.video?.rel || null;
    if (want) {
      for (const p of appState.projects) {
        const hit = (p.videos || []).find((v) => v.rel === want);
        if (hit) {
          pickedProj = p;
          pickedVid = hit;
          break;
        }
      }
    }
    if (!pickedProj && coverView.project?.videos?.length) {
      pickedProj = coverView.project;
      pickedVid = pickedProj.videos[0];
    }
    if (!pickedProj) {
      pickedProj = appState.projects.find((p) => p.videos?.length) || null;
      pickedVid = pickedProj?.videos[0] || null;
    }

    if (pickedProj && pickedVid) {
      const nextUrl = `/?v=${encodeURIComponent(pickedVid.rel)}`;
      if (pushHistory) window.history.pushState({ route: "video" }, "", nextUrl);
      await videoView.select(pickedProj, pickedVid, { preserveTime: false, updateUrl: !pushHistory });
    } else {
      if (pushHistory) window.history.pushState({ route: "video" }, "", "/");
      $("vidProjectName").textContent = "暂无视频";
      $("vidTitle").textContent = "项目目录内暂未发现视频";
      comments.render([], null);
    }
  }
}

document.querySelectorAll("[data-route]").forEach((link) => {
  link.addEventListener("click", (e) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    const target = link.dataset.route;
    if (target === appState.route) return;
    switchRoute(target, { pushHistory: true });
  });
});

window.addEventListener("popstate", () => {
  const url = new URL(window.location.href);
  const isCov = url.pathname.startsWith("/covers") || url.searchParams.has("c");
  switchRoute(isCov ? "covers" : "video", {
    pushHistory: false,
    targetRel: isCov ? url.searchParams.get("c") : url.searchParams.get("v"),
  });
});

// Cross-device Share Dialog
$("shareBtn").addEventListener("click", () => {
  const ul = $("addressList");
  ul.textContent = "";
  const info = appState.info;
  const suffix = window.location.pathname + window.location.search;
  const urls = [];
  if (info) {
    urls.push({ label: "局域网 Bonjour（推荐，IP 变也能用）", url: `http://${info.local_hostname}:${info.port}${suffix}` });
    for (const a of info.addresses || []) {
      const tag = a.kind === "tailscale" ? "Tailscale 外网组网" : `局域网 IP (${a.interface})`;
      urls.push({ label: tag, url: `http://${a.ip}:${info.port}${suffix}` });
    }
  }
  for (const item of urls) {
    const li = document.createElement("li");
    li.className = "address-row";
    const left = document.createElement("div");
    const lbl = document.createElement("div");
    lbl.className = "muted-xs";
    lbl.textContent = item.label;
    const code = document.createElement("code");
    code.textContent = item.url;
    left.appendChild(lbl);
    left.appendChild(code);

    const cp = document.createElement("button");
    cp.type = "button";
    cp.className = "btn secondary compact";
    cp.textContent = "复制";
    cp.addEventListener("click", () => copyText(item.url, "已复制跨设备地址"));

    li.appendChild(left);
    li.appendChild(cp);
    ul.appendChild(li);
  }
  $("shareDialog").showModal();
});

$("projectFilter").addEventListener("input", renderActiveLeftRail);
$("refreshBtn").addEventListener("click", () => boot(true));

// Global Keyboard Shortcuts (Mac & iPad external keyboard)
document.addEventListener("keydown", (e) => {
  if (["INPUT", "TEXTAREA"].includes(document.activeElement?.tagName)) return;
  if (document.querySelector("dialog[open]")) return;

  if (e.key === "Escape") {
    if (isPinPopoverOpen()) closePinPopover();
    else if (activeView().draftPin) activeView().setDraftPin(null);
    else if (appState.route === "video" && videoView.pinMode) videoView.setPinMode(false, { pauseVideo: false });
    return;
  }

  if (e.key === "[") {
    e.preventDefault();
    toggleLeftRail();
    return;
  }
  if (e.key === "]") {
    e.preventDefault();
    toggleRightRail();
    return;
  }
  if (e.key.toLowerCase() === "r" && !e.metaKey && !e.ctrlKey) {
    e.preventDefault();
    boot(true);
    return;
  }

  if (appState.route !== "video") return;
  const inToolbar = $("videoToolbar").contains(document.activeElement);
  if (e.code === "Space" && !inToolbar) {
    e.preventDefault();
    videoView.togglePlay();
  } else if (e.key === "ArrowLeft" && !inToolbar) {
    e.preventDefault();
    videoView.seekDelta(e.shiftKey ? -5 : -1);
  } else if (e.key === "ArrowRight" && !inToolbar) {
    e.preventDefault();
    videoView.seekDelta(e.shiftKey ? 5 : 1);
  } else if (e.key.toLowerCase() === "c") {
    e.preventDefault();
    videoView.setPinMode(!videoView.pinMode, { pauseVideo: true, toast: true });
  } else if (e.key.toLowerCase() === "m") {
    e.preventDefault();
    videoView.lockCurrentTime();
  }
});

async function boot(forceRefresh = false) {
  try {
    const projUrl = forceRefresh ? "/api/projects?refresh=1" : "/api/projects";
    const [info, data] = await Promise.all([apiJson("/api/info"), apiJson(projUrl)]);
    appState.info = info;
    appState.projects = data.projects || [];

    const lanIp = (info.addresses || []).find((a) => a.kind === "lan")?.ip;
    $("serverBadgeText").textContent = lanIp ? `${lanIp}:${info.port}` : `${info.local_hostname}:${info.port}`;
    updateCoverCountBadge();

    if (forceRefresh) {
      renderActiveLeftRail();
      if (appState.route === "video" && videoView.video) {
        await videoView.loadNotes();
      } else if (appState.route === "covers" && coverView.cover) {
        await coverView.loadNotes();
      }
      showToast("已刷新项目与封面列表");
      return;
    }

    const url = new URL(window.location.href);
    const wantCoverRoute = url.pathname.startsWith("/covers") || url.searchParams.has("c");
    await switchRoute(wantCoverRoute ? "covers" : "video", {
      pushHistory: false,
      targetRel: wantCoverRoute ? url.searchParams.get("c") : url.searchParams.get("v"),
    });
  } catch (e) {
    $("serverBadgeText").textContent = "连接失败";
    showToast(`加载失败: ${e.message}`);
  }
}

boot(false);
