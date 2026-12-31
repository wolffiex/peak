// Thermostats card. The server sends both thermostats as HTML with the state
// that Home Assistant has confirmed. Changes show at once, and stay shown until
// Home Assistant confirms them.
//
// Home Assistant replies to a command once Nest has accepted it, which takes up
// to 20 seconds after several target changes because it spaces them out. Nest
// then pushes the new state, normally within seconds.

import { postForHtml } from "./post";

type Value = number | number[] | string;

interface Change {
  value: Value;
  unsent: boolean;
  // Replaces a value that was sent. Home Assistant may still show the state
  // from before that one, so a match soon after sending proves nothing.
  replaces: boolean;
  repliedAt: number; // 0 while waiting for the server
}

interface Thermostat {
  changes: Map<string, Change>; // by action
  sending: boolean;
  tapTimer: number; // set while the target is being tapped
}

const REFRESH_MS = 60_000;
const WAITING_REFRESH_MS = 2_000;
const TAP_PAUSE_MS = 1_000; // plus and minus taps this close send one value
const CONFIRM_MS = 30_000; // from the reply
const REPLACED_MS = 8_000; // for the push of a replaced value to arrive
const SETTLE_MS = 15_000; // targets and heating status can follow a change

const TARGET_ACTIONS = ["heat_target", "cool_target", "range"];

const same = (a: unknown, b: unknown) =>
  JSON.stringify(a) === JSON.stringify(b);

export function initializeThermostats(
  card: HTMLElement,
  note: HTMLElement,
): () => void {
  const offlineHtml = card.innerHTML;
  const thermostats = new Map<string, Thermostat>();
  let error = "";
  let refreshTimer = 0;
  let settlingUntil = 0;
  let pressing = false;
  let outdated = false; // an update was skipped during a tap
  let version = 0; // goes up when a refresh already on its way becomes outdated

  const sections = () =>
    card.querySelectorAll<HTMLElement>("[data-thermostat]");
  const section = (key: string) =>
    card.querySelector<HTMLElement>(`[data-thermostat="${key}"]`);
  const confirmed = (key: string): Record<string, Value | null> =>
    JSON.parse(section(key)?.dataset.confirmed || "{}");

  for (const { dataset } of sections()) {
    thermostats.set(dataset.thermostat as string, {
      changes: new Map(),
      sending: false,
      tapTimer: 0,
    });
  }

  // The target action of the current mode, and its value with any change
  function target(key: string): { action: string; values: number[] } | null {
    const state = confirmed(key);
    const action = TARGET_ACTIONS.find((name) => state[name] != null);
    if (!action) return null;
    const value = thermostats.get(key)?.changes.get(action)?.value;
    return { action, values: [value ?? state[action]].flat() as number[] };
  }

  function canStep(
    { dataset }: HTMLElement,
    values: number[],
    part: number,
    step: number,
  ): boolean {
    const gap = Number(dataset.gap);
    const lowest = part === 1 ? values[0] + gap : Number(dataset.min);
    const highest =
      part === 0 && values.length === 2 ? values[1] - gap : Number(dataset.max);
    const value = values[part] + step;
    return step < 0 ? value >= lowest : value <= highest;
  }

  // Show a thermostat with its changes
  function show(key: string): void {
    const block = section(key);
    const changes = thermostats.get(key)?.changes;
    if (!block || !changes) return;

    const mode = changes.get("mode")?.value ?? confirmed(key).mode;
    block
      .querySelectorAll<HTMLButtonElement>("[data-action]")
      .forEach((button) => {
        if (button.dataset.action === "mode") {
          const pressed = button.dataset.value === mode;
          button.setAttribute("aria-pressed", String(pressed));
        } else {
          button.disabled = changes.has("eco");
        }
      });

    const current = target(key);
    if (!current) return;
    block.querySelectorAll("[data-target]").forEach((label, part) => {
      label.textContent = `${current.values[part]}°F`;
    });
    // The targets change with the mode, so wait for the new ones
    const locked = changes.has("mode") || changes.has("eco");
    block
      .querySelectorAll<HTMLButtonElement>("[data-step]")
      .forEach((button) => {
        const { part, step } = button.dataset;
        button.disabled =
          locked || !canStep(block, current.values, Number(part), Number(step));
      });
  }

  const isWaiting = () =>
    [...thermostats.values()].some(({ changes }) => changes.size > 0);

  function showNote(): void {
    const text = error || (isWaiting() ? "Waiting for Nest…" : "");
    if (note.textContent !== text) note.textContent = text;
    note.classList.toggle("text-red-700", error !== "");
  }

  function clearTapTimer(thermostat: Thermostat): void {
    window.clearTimeout(thermostat.tapTimer);
    thermostat.tapTimer = 0;
  }

  // Drop changes that are confirmed, overdue or no longer possible
  function settle(key: string, thermostat: Thermostat): void {
    const { changes } = thermostat;
    const block = section(key);
    if (block?.dataset.online !== "true") {
      clearTapTimer(thermostat);
      changes.clear();
      return;
    }
    const state = confirmed(key);
    for (const [action, change] of changes) {
      const waited = change.repliedAt ? Date.now() - change.repliedAt : 0;
      if (state[action] == null) {
        changes.delete(action); // the mode has changed
      } else if (
        change.repliedAt &&
        same(state[action], change.value) &&
        (!change.replaces || waited > REPLACED_MS)
      ) {
        changes.delete(action);
        settlingUntil = Date.now() + SETTLE_MS;
      } else if (waited > CONFIRM_MS) {
        changes.delete(action);
        error = `${block.dataset.name} did not confirm the change.`;
      }
    }
  }

  function render(html: string): void {
    // Don't replace a button in the middle of a tap; the next refresh will do
    outdated = pressing;
    if (outdated) return;
    const focusedId = card.contains(document.activeElement)
      ? document.activeElement?.id
      : "";
    card.innerHTML = html;
    for (const [key, thermostat] of thermostats) {
      settle(key, thermostat);
      show(key);
    }
    showNote();
    if (focusedId) {
      document.getElementById(focusedId)?.focus({ preventScroll: true });
    }
  }

  function renderOffline(): void {
    render(offlineHtml);
    if (outdated) return;
    card
      .querySelectorAll("[data-status]")
      .forEach((status) => (status.textContent = "Offline"));
  }

  function scheduleRefresh(): void {
    window.clearTimeout(refreshTimer);
    if (document.hidden) return;
    if (isWaiting() || outdated || Date.now() < settlingUntil) {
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
      const response = await fetch("thermostats", {
        signal: AbortSignal.timeout(15_000),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const html = await response.text();
      if (started === version) render(html);
    } catch (e) {
      console.error("Failed to load the thermostats:", e);
      if (started === version) renderOffline();
    }
    scheduleRefresh();
  }

  // Whether a change differs from what the thermostat is, or was last sent
  const isNeeded = (key: string, action: string, change: Change) =>
    change.replaces || !same(change.value, confirmed(key)[action]);

  const post = (key: string, action: string, value: Value) =>
    postForHtml(
      "thermostats",
      { thermostat: key, action, value },
      "Couldn't change the thermostat.",
    );

  // Send a thermostat's changes in order, one request at a time
  async function send(key: string): Promise<void> {
    const thermostat = thermostats.get(key);
    if (!thermostat || thermostat.sending) return;
    const { changes } = thermostat;
    thermostat.sending = true;
    let html = "";
    for (;;) {
      const next = [...changes].find(
        ([action, { unsent }]) =>
          unsent && !(thermostat.tapTimer && TARGET_ACTIONS.includes(action)),
      );
      if (!next) break;
      const [action, change] = next;
      if (!isNeeded(key, action, change)) {
        changes.delete(action); // tapped back to where it was
        continue;
      }
      change.unsent = false;
      try {
        html = await post(key, action, change.value);
        if (!change.unsent) change.repliedAt = Date.now();
      } catch (e) {
        html = "";
        error = e instanceof Error ? e.message : String(e);
        if (!change.unsent) changes.delete(action);
      }
    }
    thermostat.sending = false;
    version++;
    if (html) render(html);
    else await refresh();
    scheduleRefresh();
  }

  function change(key: string, action: string, value: Value): void {
    const changes = thermostats.get(key)?.changes;
    if (!changes) return;
    version++;
    error = "";
    const earlier = changes.get(action);
    const replaces = !!earlier && (earlier.replaces || !earlier.unsent);
    // Keep the object: send() may be waiting for a reply about it
    changes.set(
      action,
      Object.assign(earlier ?? {}, {
        value,
        unsent: true,
        replaces,
        repliedAt: 0,
      }),
    );
    show(key);
    showNote();
  }

  card.addEventListener("click", (event) => {
    const button = (event.target as Element).closest("button");
    const block = button?.closest<HTMLElement>("[data-thermostat]");
    if (!button || button.disabled || !block) return;
    const key = block.dataset.thermostat as string;
    const thermostat = thermostats.get(key) as Thermostat;
    const { action, value, step, part } = button.dataset;
    clearTapTimer(thermostat);
    if (step) {
      const current = target(key);
      if (!current) return;
      const values = [...current.values];
      values[Number(part)] += Number(step);
      change(key, current.action, values.length === 2 ? values : values[0]);
      thermostat.tapTimer = window.setTimeout(() => {
        thermostat.tapTimer = 0;
        void send(key);
      }, TAP_PAUSE_MS);
    } else if (action && value) {
      if (button.getAttribute("aria-pressed") !== "true") {
        change(key, action, value);
      }
      void send(key);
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
    if (!document.hidden) {
      void refresh();
      return;
    }
    window.clearTimeout(refreshTimer);
    // A phone may pause the page now, and would send these much later
    for (const [key, thermostat] of thermostats) {
      if (!thermostat.tapTimer) continue;
      clearTapTimer(thermostat);
      void send(key);
    }
  });
  window.addEventListener("pagehide", () => {
    // Replies won't be handled any more, so send everything now
    for (const [key, thermostat] of thermostats) {
      clearTapTimer(thermostat);
      for (const [action, change] of thermostat.changes) {
        if (change.unsent && isNeeded(key, action, change)) {
          void post(key, action, change.value).catch(() => {});
        }
      }
      thermostat.changes.clear();
    }
  });

  void refresh();
  return () => void refresh();
}
