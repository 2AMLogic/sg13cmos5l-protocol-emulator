// Workers Static Assets can return the entire MP3 even for byte ranges.
// One local object URL lets the browser seek to any bar on those responses.
(async () => {
  const player = $("player");
  const clip = player.dataset.recording;
  const audio = $("sound");
  mountPlayer(null, true);

  async function load() {
    player.setAttribute("aria-busy", "true");
    $("stamp").textContent = "Loading recording…";
    $("play-error").replaceChildren();
    $("memory").inert = true;
    for (const control of player.querySelectorAll("button, input, select")) control.disabled = true;
    try {
      const response = await fetch(clip, {mode: "same-origin", credentials: "omit"});
      if (!response.ok) throw new Error("Recording unavailable");
      const blob = await response.blob();
      if (!blob.size || !blob.type.startsWith("audio/")) throw new Error("Unexpected recording");
      audio.src = URL.createObjectURL(blob);
      $("stamp").textContent = "Bar 1 / 30  ·  0:00 / 2:00";
      for (const control of player.querySelectorAll("button, input, select")) control.disabled = false;
      $("memory").inert = false;
    } catch {
      const retry = document.createElement("button");
      retry.textContent = "Retry";
      retry.onclick = load;
      $("stamp").textContent = "";
      $("play-error").replaceChildren("Couldn’t load the recording. ", retry);
      $("memory").inert = false;
    } finally {
      player.removeAttribute("aria-busy");
    }
  }
  await load();
})();
