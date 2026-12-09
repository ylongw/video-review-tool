/** API client, clipboard fallback (HTTPS + HTTP LAN Safari), toast announcer, and coordinate formatters. */

export const $ = (id) => document.getElementById(id);

export function encodeRelPath(rel) {
  return String(rel || "")
    .split("/")
    .map(encodeURIComponent)
    .join("/");
}

export async function apiJson(url, opts) {
  const r = await fetch(url, opts);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
  return data;
}

export function fmtTime(sec) {
  const s = Math.max(0, Number(sec) || 0);
  const m = Math.floor(s / 60);
  const rem = s - m * 60;
  return `${String(m).padStart(2, "0")}:${rem.toFixed(1).padStart(4, "0")}`;
}

export function computeRegionLabel(xPct, yPct) {
  const col = xPct < 33.34 ? 0 : xPct <= 66.66 ? 1 : 2;
  const row = yPct < 33.34 ? 0 : yPct <= 66.66 ? 1 : 2;
  const grid = [
    ["左上", "顶部居中", "右上"],
    ["左侧居中", "画面中央", "右侧居中"],
    ["左下", "底部居中", "右下"],
  ];
  return grid[row][col];
}

export function formatPinShort(pin) {
  if (!pin) return "";
  const px = `@(${pin.px_x}, ${pin.px_y})`;
  return pin.region ? `${px} · ${pin.region}` : px;
}

export function formatPinFull(pin) {
  if (!pin) return "";
  const pct = `${Number(pin.x_pct).toFixed(1)}%, ${Number(pin.y_pct).toFixed(1)}%`;
  return `@(${pin.px_x}, ${pin.px_y}) [${pct}${pin.region ? ` · ${pin.region}` : ""}]`;
}

export function detectDeviceLabel() {
  const ua = navigator.userAgent;
  if (/iPad|Macintosh.*Mobile/.test(ua) || (navigator.maxTouchPoints > 1 && /Mac/.test(ua))) return "iPad";
  if (/iPhone/.test(ua)) return "iPhone";
  return "Mac/Web";
}

let toastTimer = null;
let lastToastMsg = "";

export function showToast(msg) {
  const el = $("toast");
  if (!el) return;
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

function legacyCopy(text) {
  const prevFocus = document.activeElement;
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
    prevFocus?.focus?.({ preventScroll: true });
  }
}

function openCopyFallback(text) {
  const dlg = $("copyFallbackDialog");
  const ta = $("copyFallbackText");
  if (!dlg || !ta) return;
  ta.value = text;
  dlg.showModal();
  ta.focus();
  ta.select();
  ta.setSelectionRange(0, text.length);
}

export function copyText(text, okMsg) {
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
