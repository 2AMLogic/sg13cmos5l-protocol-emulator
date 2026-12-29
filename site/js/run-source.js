/* A run can finish before the viewer's modules or its initial recording load. */
let currentRun = null;

export function publishRun(run) {
  currentRun = run;
  window.dispatchEvent(new CustomEvent("run-source", { detail: run }));
}

// Subscribe before starting I/O. A selected run takes precedence even if the
// recording eventually fails, or the viewer subscribes after the final update.
export async function followSource(readRecording, show) {
  window.addEventListener("run-source", ({ detail }) => show(detail));
  if (currentRun) {
    show(currentRun);
    return;
  }
  let recording;
  try {
    recording = await readRecording();
  } catch (error) {
    if (!currentRun) throw error;
    return;
  }
  if (!currentRun) show(recording);
}
