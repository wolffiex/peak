// Hot Tub card. The server sends the card as HTML with the state that Home
// Assistant has confirmed. Changes show at once, and stay shown until Home
// Assistant confirms them, which can take one of its 60-second polls.

type Value = number | string;

interface Change {
  value: Value;
  deadline: number; // when to stop waiting; Infinity until the server replies
}

const REFRESH_MS = 60_000;
const WAITING_REFRESH_MS = 3_000;
const CONFIRM_MS = 90_000;
const TAP_PAUSE_MS = 800; // plus and minus taps this close send one value
const CONFIRM_TAP_MS = 4_000;
const DOUBLE_TAP_MS = 500; // too fast to be a deliberate second tap

export function initializeHotTub(card: HTMLElement, note: HTMLElement): void {
  const offlineHtml = card.innerHTML;
  const changes = new Map<string, Change>();
  const sending = new Set<string>();
  let error = "";
  let targetTimer = 0;
  let refreshTimer = 0;
  let armedAt = 0; // first tap on the clean button
  let armedTimer = 0;
  let pressing = false;
  let outdated = false; // an update was skipped during a tap
  let version = 0; // goes up when a refresh already on its way becomes outdated

  const find = <T extends HTMLElement>(selector: string) =>
    card.querySelector<T>(selector);
  const isOnline = () =>
    find("[data-tub-online]")?.dataset.tubOnline === "true";
  const confirmed = (): Record<string, Value | null> =>
    JSON.parse(find("[data-tub-confirmed]")?.dataset.tubConfirmed || "{}");

  function show(action: string, value: Value): void {
    if (action === "target") {
      const label = find("[data-tub-target]");
      if (label) label.textContent = `${value}°F`;
      card
        .querySelectorAll<HTMLButtonElement>("[data-tub-step]")
        .forEach((button) => {
          const room = Number(button.dataset.limit) - Number(value);
          button.disabled = room * Number(button.dataset.tubStep) <= 0;
        });
    } else if (action === "lights") {
      find("#tub-lights")?.setAttribute("aria-checked", String(value === "on"));
    } else if (action === "clean") {
      const button = find<HTMLButtonElement>("#tub-clean");
      if (!button) return;
      button.disabled = true;
      button.textContent = value === "start" ? "Starting…" : "Stopping…";
    } else {
      card
        .querySelectorAll<HTMLElement>(`[data-tub-action="${action}"]`)
        .forEach((button) =>
          button.setAttribute(
            "aria-pressed",
            String(button.dataset.tubValue === value),
          ),
        );
    }
  }

  function showNote(): void {
    const text = error || (changes.size ? "Waiting for the tub…" : "");
    if (note.textContent !== text) note.textContent = text;
    note.classList.toggle("text-red-700", error !== "");
  }

  // Drop changes that are confirmed or overdue, and show the others
  function showChanges(): void {
    const state = confirmed();
    for (const [action, change] of changes) {
      const settled = !sending.has(action) && change.deadline !== Infinity;
      if (settled && state[action] === change.value) {
        changes.delete(action);
      } else if (Date.now() > change.deadline) {
        changes.delete(action);
        error = "The tub did not confirm the change.";
      } else {
        show(action, change.value);
      }
    }
    showNote();
  }

  function render(html: string): void {
    // Don't replace a button in the middle of a tap; the next refresh will do
    outdated = pressing || armedAt > 0;
    if (outdated) return;
    const focusedId = card.contains(document.activeElement)
      ? document.activeElement?.id
      : "";
    card.innerHTML = html;
    if (!isOnline()) {
      window.clearTimeout(targetTimer);
      targetTimer = 0;
      changes.clear();
    }
    showChanges();
    if (focusedId) {
      document.getElementById(focusedId)?.focus({ preventScroll: true });
    }
  }

  function renderOffline(): void {
    render(offlineHtml);
    const state = find("[data-tub-state]");
    if (state && !isOnline()) state.textContent = "Tub offline";
  }

  function scheduleRefresh(): void {
    window.clearTimeout(refreshTimer);
    if (document.hidden) return;
    if (changes.size || outdated || find("[data-tub-settling]")) {
      refreshTimer = window.setTimeout(refresh, WAITING_REFRESH_MS);
    } else {
      refreshTimer = window.setTimeout(() => {
        error = "";
        void refresh();
      }, REFRESH_MS);
    }
  }

  async function refresh(): Promise<void> {
    window.clearTimeout(refreshTimer);
    const started = version;
    try {
      const response = await fetch("hot-tub", {
        signal: AbortSignal.timeout(15_000),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const html = await response.text();
      if (started === version) render(html);
    } catch (e) {
      console.error("Failed to load the hot tub:", e);
      if (started === version) renderOffline();
    }
    scheduleRefresh();
  }

  async function post(action: string, value: Value): Promise<string> {
    const response = await fetch("hot-tub", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, value }),
      keepalive: true, // finish even if the page is closed
    });
    if (response.ok) return response.text();
    const detail = (await response.json().catch(() => null))?.detail;
    throw new Error(
      typeof detail === "string" ? detail : "Couldn't change the tub.",
    );
  }

  // Send an action's latest value, one request at a time
  async function send(action: string): Promise<void> {
    if (sending.has(action)) return;
    sending.add(action);
    let html = "";
    let sent: Value | undefined;
    for (;;) {
      const change = changes.get(action);
      if (!change || change.value === sent) break;
      if (action === "target" && targetTimer) break; // still tapping
      sent = change.value;
      try {
        html = await post(action, sent);
        if (action === "clean") changes.delete(action);
        else if (change.value === sent) {
          change.deadline = Date.now() + CONFIRM_MS;
        }
      } catch (e) {
        html = "";
        error = e instanceof Error ? e.message : String(e);
        if (changes.get(action)?.value === sent) changes.delete(action);
      }
    }
    sending.delete(action);
    version++;
    if (html) render(html);
    else await refresh();
    scheduleRefresh();
  }

  function change(action: string, value: Value): void {
    version++;
    error = "";
    const current = changes.get(action);
    if (current) {
      current.value = value;
      current.deadline = Infinity;
    } else {
      changes.set(action, { value, deadline: Infinity });
    }
    show(action, value);
    showNote();
  }

  function sendTarget(): void {
    window.clearTimeout(targetTimer);
    targetTimer = 0;
    void send("target");
  }

  function disarm(): void {
    window.clearTimeout(armedTimer);
    armedAt = 0;
    const button = find('[data-tub-clean="start"]');
    if (button) button.textContent = "Start clean cycle";
  }

  // Starting runs the jets, so it takes a second tap
  function tapClean(button: HTMLElement): void {
    const value = button.dataset.tubClean as string;
    if (value === "start") {
      if (!armedAt) {
        armedAt = Date.now();
        armedTimer = window.setTimeout(disarm, CONFIRM_TAP_MS);
        button.textContent = "Tap again to start";
        return;
      }
      if (Date.now() - armedAt < DOUBLE_TAP_MS) return;
      disarm();
    }
    change("clean", value);
    void send("clean");
  }

  card.addEventListener("click", (event) => {
    const button = (event.target as Element).closest("button");
    if (!button || button.disabled) return;
    const { tubStep, tubAction, tubValue, tubClean } = button.dataset;
    if (tubClean) {
      tapClean(button);
    } else if (tubStep) {
      const from = changes.get("target")?.value ?? confirmed().target;
      change("target", Number(from) + Number(tubStep));
      window.clearTimeout(targetTimer);
      targetTimer = window.setTimeout(sendTarget, TAP_PAUSE_MS);
    } else if (tubAction) {
      const isOn = button.getAttribute("aria-checked") === "true";
      change(tubAction, tubValue ?? (isOn ? "off" : "on"));
      void send(tubAction);
    }
  });

  card.addEventListener("pointerdown", () => (pressing = true));
  for (const type of ["pointerup", "pointercancel"]) {
    // Wait for the click that follows
    window.addEventListener(type, () =>
      window.setTimeout(() => (pressing = false)),
    );
  }

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) void refresh();
    else window.clearTimeout(refreshTimer);
  });
  window.addEventListener("pagehide", () => {
    if (targetTimer) sendTarget();
  });

  void refresh();
}
