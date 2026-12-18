async function load() {
  const settings = await chrome.runtime.sendMessage({ type: "get-settings" });
  const quality = document.querySelector(`input[name="quality"][value="${settings.quality}"]`);
  const format = document.querySelector(`input[name="format"][value="${settings.format}"]`);
  if (quality) quality.checked = true;
  if (format) format.checked = true;
}

async function save() {
  const quality = document.querySelector('input[name="quality"]:checked')?.value || "highest";
  const format = document.querySelector('input[name="format"]:checked')?.value || "mp4";
  await chrome.runtime.sendMessage({ type: "save-settings", quality, format });
  const saved = document.getElementById("saved");
  saved.hidden = false;
  setTimeout(() => {
    saved.hidden = true;
  }, 1200);
}

document.querySelectorAll("input").forEach((input) => {
  input.addEventListener("change", save);
});

load();
