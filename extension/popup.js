const QUALITY_LABELS = {
  highest: "Самое высокое",
  normal: "Нормально",
  low: "Низкое",
};

const FORMAT_LABELS = {
  mp4: "Видео MP4",
  mp3: "Звук MP3",
};

async function refresh() {
  const settings = await chrome.runtime.sendMessage({ type: "get-settings" });
  document.getElementById("quality-value").textContent =
    QUALITY_LABELS[settings.quality] || settings.quality;
  document.getElementById("format-value").textContent =
    FORMAT_LABELS[settings.format] || settings.format;

  const host = await chrome.runtime.sendMessage({ type: "ping-host" });
  const status = document.getElementById("host-status");
  status.textContent = host.message;
  status.dataset.ready = host.ready ? "true" : "false";
}

document.getElementById("open-options").addEventListener("click", () => {
  chrome.runtime.openOptionsPage();
});

refresh();
