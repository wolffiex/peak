// Heat Tape card. Every change needs an OK in a browser dialog first.

import { postForHtml } from "./post";

const REFRESH_MS = 60_000;

export function initializeHeatTape(card: HTMLElement, note: HTMLElement): void {
  let sending = false;
  let version = 0; // goes up when a refresh already on its way becomes outdated

  function showNote(text: string, isError = false): void {
    note.textContent = text;
    note.classList.toggle("text-red-700", isError);
  }

  async function refresh(): Promise<void> {
    if (sending || document.hidden) return;
    const mine = ++version;
    try {
      const response = await fetch("heat-tape");
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const html = await response.text();
      if (mine === version) card.innerHTML = html;
    } catch (error) {
      console.error("Failed to load the heat tape:", error);
      if (mine === version) card.textContent = "Offline";
    }
  }

  card.addEventListener("click", async (event) => {
    const button = (event.target as Element).closest<HTMLButtonElement>(
      "[data-heat-tape-set]",
    );
    const state = button?.dataset.heatTapeSet;
    if (!button || !state || sending) return;
    if (!window.confirm(`Turn the heat tape ${state.toUpperCase()}?`)) return;

    sending = true;
    version++;
    button.disabled = true;
    showNote("Waiting for the heat tape…");
    let failure = "";
    try {
      card.innerHTML = await postForHtml(
        "heat-tape",
        { state },
        "The heat tape could not be changed.",
      );
    } catch (error) {
      failure =
        error instanceof TypeError
          ? "Can't reach the server."
          : (error as Error).message;
    }
    sending = false;
    showNote(failure, failure !== "");
    if (failure) refresh();
  });

  document.addEventListener("visibilitychange", refresh);
  setInterval(refresh, REFRESH_MS);
  refresh();
}
