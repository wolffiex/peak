import Hls from "hls.js/light";

// Caltrans streams often drop out for a few seconds, so retry quickly at first
// and then settle at the last delay for cameras that stay down.
const RETRY_DELAYS_MS = [3_000, 5_000, 10_000, 20_000, 30_000];

// Video arrives in chunks of about 30 seconds, so a shorter pause is normal
const FROZEN_AFTER_MS = 45_000;
const FROZEN_CHECK_MS = 5_000;

const MAX_LOG_LINES = 300;
const logLines = document.querySelector<HTMLElement>("[data-stream-log]");
const logSummary = document.querySelector<HTMLElement>(
  "[data-stream-log-summary]",
);

// Newest first, in the "Stream log" panel at the top of the page
function log(message: string): void {
  console.log(`[traffic] ${message}`);
  if (!logLines) return;
  const line = document.createElement("div");
  line.textContent = `${new Date().toLocaleTimeString()}  ${message}`;
  logLines.prepend(line);
  if (logLines.childElementCount > MAX_LOG_LINES) logLines.lastChild?.remove();
}

window.addEventListener("error", (event) =>
  log(`Page error: ${event.message}`),
);

type StreamState = "off" | "loading" | "playing" | "down";

// Plays one camera's video while it is on screen and stops it when it leaves,
// so the page never downloads every stream at once.
class CameraPlayer {
  private hls: Hls | null = null;
  private retryTimer: number | undefined;
  private frozenTimer: number | undefined;
  private failures = 0;
  state: StreamState = "off";
  private readonly status: HTMLElement | null;

  constructor(private readonly video: HTMLVideoElement) {
    this.status =
      video.parentElement?.querySelector<HTMLElement>("[data-stream-status]") ??
      null;
    video.addEventListener("playing", () => {
      this.failures = 0;
      this.showStatus("");
      if (this.state !== "playing") this.setState("playing", "playing");
    });
    video.addEventListener("error", () => {
      // stop() clears the source, which can itself raise an error event
      if (video.hasAttribute("src") && !this.hls) {
        this.fail(video.error?.message || "video error");
      }
    });
  }

  start(): void {
    this.failures = 0;
    this.connect();
  }

  stop(): void {
    this.disconnect();
    this.showStatus("");
    if (this.state !== "off") this.setState("off", "off screen, stopped");
  }

  private connect(): void {
    this.disconnect();
    const url = this.video.dataset.streamUrl;
    if (!url) return;

    this.showStatus(this.failures ? "Reconnecting…" : "Loading video…");
    this.setState("loading", this.failures ? "reconnecting" : "loading");
    this.watchForFreeze();
    if (Hls.isSupported()) {
      this.hls = new Hls();
      this.hls.on(Hls.Events.ERROR, (_event, data) => {
        if (!data.fatal) return;
        const code = data.response?.code;
        this.fail(code ? `${data.details}, HTTP ${code}` : data.details);
      });
      this.hls.on(Hls.Events.MANIFEST_PARSED, () => this.play());
      this.hls.loadSource(url);
      this.hls.attachMedia(this.video);
    } else {
      // iPhone Safari plays these streams without hls.js
      this.video.src = url;
      this.play();
    }
  }

  private disconnect(): void {
    window.clearTimeout(this.retryTimer);
    window.clearInterval(this.frozenTimer);
    this.hls?.destroy();
    this.hls = null;
    this.video.removeAttribute("src");
    this.video.load(); // shows the still image again
  }

  // A stream can stop sending video without reporting an error
  private watchForFreeze(): void {
    let lastTime = this.video.currentTime;
    let lastProgress = Date.now();
    this.frozenTimer = window.setInterval(() => {
      // Browsers may pause video in background tabs
      if (document.hidden || this.video.currentTime !== lastTime) {
        lastTime = this.video.currentTime;
        lastProgress = Date.now();
      } else if (Date.now() - lastProgress > FROZEN_AFTER_MS) {
        this.fail("video froze");
      } else if (this.video.paused) {
        this.play();
      }
    }, FROZEN_CHECK_MS);
  }

  private play(): void {
    // Rejects when the camera scrolls away before playback begins
    this.video.play().catch((error: DOMException) => {
      if (error.name !== "AbortError") {
        log(`${this.name}: browser refused to play (${error.name})`);
      }
    });
  }

  private fail(reason: string): void {
    this.disconnect();
    const delay =
      RETRY_DELAYS_MS[Math.min(this.failures, RETRY_DELAYS_MS.length - 1)];
    this.failures += 1;
    this.setState("down", `${reason}; retrying in ${delay / 1000}s`);
    this.showStatus("Video unavailable, retrying…");
    this.retryTimer = window.setTimeout(() => this.connect(), delay);
  }

  private get name(): string {
    return this.video.getAttribute("aria-label") ?? "Unknown camera";
  }

  private setState(state: StreamState, message: string): void {
    this.state = state;
    log(`${this.name}: ${message}`);
    updateSummary();
  }

  private showStatus(message: string): void {
    if (!this.status) return;
    this.status.textContent = message;
    this.status.hidden = message === "";
  }
}

const players = new Map<Element, CameraPlayer>();

function updateSummary(): void {
  if (!logSummary) return;
  const states = [...players.values()].map((player) => player.state);
  const count = (state: StreamState) =>
    states.filter((value) => value === state).length;
  logSummary.textContent = `Stream log: ${count("playing")} playing, ${count("loading")} loading, ${count("down")} down`;
}

const observer = new IntersectionObserver(
  (entries) => {
    for (const entry of entries) {
      const player = players.get(entry.target);
      if (entry.isIntersecting) player?.start();
      else player?.stop();
    }
  },
  { rootMargin: "200px" },
);

const videos = [
  ...document.querySelectorAll<HTMLVideoElement>("video[data-stream-url]"),
];
const withStream = videos.filter((video) => video.dataset.streamUrl);

log(
  `${withStream.length} of ${videos.length} cameras have a video address; player: ${Hls.isSupported() ? "hls.js" : "built into browser"}`,
);
withStream.forEach((video) => {
  players.set(video, new CameraPlayer(video));
  observer.observe(video);
});
updateSummary();

if (withStream.length < videos.length) {
  const message =
    "Server is running old code and sent no video addresses. Restart it.";
  log(message);
  if (logSummary) logSummary.textContent = message;
}
