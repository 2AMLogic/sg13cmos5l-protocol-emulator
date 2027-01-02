export const DEFAULT_NS_PER_SECOND = 20000;
export const SPEEDS = [0.25, 0.5, 1, 2, 4, 8, 16, 64, 256];
const WATCHABLE_SECONDS = 60;

// The slowest speed from x1 up that plays the whole log within a minute.
export function startSpeed(duration) {
  return SPEEDS.find((speed) => speed >= 1 && duration <= DEFAULT_NS_PER_SECOND * speed * WATCHABLE_SECONDS) ?? SPEEDS.at(-1);
}

export function createPlayback({ duration, nsPerSecond = DEFAULT_NS_PER_SECOND, onChange = () => {} }) {
  let time = 0;
  let playing = false;
  let speed = 1;
  let previous = null;
  const clamp = (value) => Math.max(0, Math.min(duration, value));
  const notify = () => onChange(time);
  return {
    get time() {
      return time;
    },
    get playing() {
      return playing;
    },
    get speed() {
      return speed;
    },
    get nsPerSecond() {
      return nsPerSecond;
    },
    get duration() {
      return duration;
    },
    play() {
      if (time >= duration) time = 0;
      previous = null;
      playing = true;
      notify();
    },
    pause() {
      playing = false;
      previous = null;
      notify();
    },
    toggle() {
      if (playing) this.pause();
      else this.play();
    },
    seek(value) {
      time = clamp(value);
      previous = null;
      notify();
    },
    setSpeed(value) {
      speed = SPEEDS.includes(value) ? value : 1;
    },
    tick(nowMs) {
      if (!playing) return false;
      if (previous !== null) {
        time = clamp(time + ((nowMs - previous) / 1000) * nsPerSecond * speed);
        if (time >= duration) playing = false;
        notify();
      }
      previous = nowMs;
      return true;
    },
  };
}
