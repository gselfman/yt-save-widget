const BUTTON_ID = "yt-save-widget-root";
let lastVideoUrl = null;
let lastStatus = { text: "", kind: "", busy: false };

function currentVideoUrl() {
  const url = new URL(location.href);
  if (url.pathname === "/watch" && url.searchParams.get("v")) {
    return `https://www.youtube.com/watch?v=${url.searchParams.get("v")}`;
  }
  const shorts = url.pathname.match(/^\/shorts\/([A-Za-z0-9_-]{11})/);
  if (shorts) {
    return `https://www.youtube.com/shorts/${shorts[1]}`;
  }
  return null;
}

function isWatchPage() {
  return location.pathname === "/watch";
}

function isShortsPage() {
  return location.pathname.startsWith("/shorts/");
}

function findMountPoint() {
  if (isWatchPage()) {
    return (
      document.querySelector("ytd-watch-metadata #actions") ||
      document.querySelector("#above-the-fold #actions")
    );
  }
  if (isShortsPage()) {
    return (
      document.querySelector("ytd-reel-video-renderer[is-active] #actions") ||
      document.querySelector("ytd-reel-video-renderer-cow[is-active] #actions") ||
      document.querySelector("ytd-shorts reel-action-bar-view-model") ||
      document.querySelector("reel-action-bar-view-model") ||
      document.querySelector("ytd-reel-video-renderer #actions") ||
      document.querySelector("ytd-reel-video-renderer-cow #actions") ||
      document.querySelector("ytd-shorts #actions") ||
      document.querySelector("#shorts-container #actions")
    );
  }
  return null;
}

function setStatus(root, text, kind) {
  lastStatus.text = text || "";
  lastStatus.kind = kind || "";
  if (!root) return;
  const status = root.querySelector(".yt-save-status");
  if (status.textContent !== lastStatus.text) status.textContent = lastStatus.text;
  if (status.dataset.kind !== lastStatus.kind) status.dataset.kind = lastStatus.kind;
}

function setBusy(root, busy) {
  lastStatus.busy = busy;
  if (!root) return;
  const button = root.querySelector(".yt-save-button");
  const label = busy ? "Скачивание…" : "Скачать ролик";
  if (button.disabled !== busy) button.disabled = busy;
  if (button.textContent !== label) button.textContent = label;
}

function applyLastStatus(root) {
  setBusy(root, lastStatus.busy);
  setStatus(root, lastStatus.text, lastStatus.kind);
}

function ensureWidget() {
  const videoUrl = currentVideoUrl();
  const existing = document.getElementById(BUTTON_ID);
  if (!videoUrl) {
    if (existing) existing.remove();
    lastVideoUrl = null;
    lastStatus = { text: "", kind: "", busy: false };
    return;
  }
  if (lastVideoUrl && lastVideoUrl !== videoUrl) {
    lastStatus = { text: "", kind: "", busy: false };
  }
  lastVideoUrl = videoUrl;
  const mode = isShortsPage() ? "shorts" : "watch";
  if (existing && existing.isConnected) {
    if (existing.dataset.mode !== mode) existing.dataset.mode = mode;
    applyLastStatus(existing);
    if (lastStatus.busy || downloadStartedAt) {
      startPolling();
      syncDownloadState();
    }
    return;
  }

  const mount = findMountPoint();
  if (!mount) return;

  const root = document.createElement("div");
  root.id = BUTTON_ID;
  root.innerHTML = `
    <button type="button" class="yt-save-button">Скачать ролик</button>
    <div class="yt-save-status" aria-live="polite"></div>
  `;
  root.querySelector(".yt-save-button").addEventListener("click", onDownloadClick);
  root.dataset.mode = mode;
  mount.appendChild(root);
  applyLastStatus(root);
  if (lastStatus.busy || downloadStartedAt) {
    startPolling();
    syncDownloadState();
  }
}

async function onDownloadClick(event) {
  const root = event.currentTarget.closest("#" + BUTTON_ID);
  const url = currentVideoUrl();
  if (!root || !url) return;
  downloadStartedAt = Date.now();
  setBusy(root, true);
  setStatus(root, "Подготовка", "info");
  try {
    const response = await chrome.runtime.sendMessage({ type: "start-download", url });
    if (!response || !response.ok) {
      setBusy(root, false);
      setStatus(root, (response && response.message) || "Не удалось начать скачивание.", "error");
      return;
    }
    startPolling();
  } catch (_err) {
    setBusy(root, false);
    setStatus(root, "Расширение недоступно. Обновите страницу.", "error");
  }
}

let downloadStartedAt = 0;

let pollTimer = 0;

function startPolling() {
  if (pollTimer) return;
  pollTimer = setInterval(async () => {
    await syncDownloadState();
    if (!lastStatus.busy) {
      clearInterval(pollTimer);
      pollTimer = 0;
    }
  }, 700);
}

function applyDownloadMessage(message) {
  if (!message) return;
  const terminal = message.type === "download-done" || message.type === "download-error";
  if (downloadStartedAt && message.ts && message.ts < downloadStartedAt) return;
  if (downloadStartedAt && !message.ts && !terminal) return;
  const root = document.getElementById(BUTTON_ID);
  if (message.type === "download-progress") {
    setBusy(root, true);
    setStatus(root, message.message || "Скачивание…", "info");
  }
  if (message.type === "download-done") {
    setBusy(root, false);
    setStatus(root, `Готово: ${message.filename || "файл сохранён"}`, "ok");
  }
  if (message.type === "download-error") {
    setBusy(root, false);
    setStatus(root, message.message || "Ошибка скачивания.", "error");
  }
}

chrome.runtime.onMessage.addListener((message) => {
  applyDownloadMessage(message);
});

async function syncDownloadState() {
  try {
    const state = await chrome.runtime.sendMessage({ type: "get-download-state" });
    if (!state) return;
    if (!downloadStartedAt) {
      if (state.type !== "download-progress") return;
      downloadStartedAt = state.ts || Date.now();
      startPolling();
    }
    applyDownloadMessage(state);
  } catch (_err) {
    /* background may be waking up */
  }
}

let ensureTimer = 0;
function scheduleEnsure() {
  if (ensureTimer) return;
  ensureTimer = setTimeout(() => {
    ensureTimer = 0;
    ensureWidget();
  }, 200);
}

const observer = new MutationObserver(() => scheduleEnsure());
observer.observe(document.documentElement, { childList: true, subtree: true });
document.addEventListener("yt-navigate-finish", () => {
  ensureWidget();
});
ensureWidget();
syncDownloadState();
startPolling();
