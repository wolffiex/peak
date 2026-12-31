import { initializeHeatTape } from "./heat_tape";
import { initializeHotTub } from "./hot_tub";
import { initializeMovieTime } from "./movie_time";
import { initializeThermostats } from "./thermostats";

interface StreamBlock extends HTMLElement {
  dataset: {
    stream: string;
  };
}

globalThis.updateControl = async (entityId: string, currentState: string) => {
  try {
    const newState = currentState === "on" ? "off" : "on";
    const response = await fetch("controls", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        entity_id: entityId,
        state: newState,
      }),
    });
    const html = await response.text();

    // Update the controls section with new state
    const controlsTarget = document.querySelector<HTMLElement>(
      "[data-controls-target]",
    );
    if (controlsTarget) {
      controlsTarget.innerHTML = html;
    }
  } catch (error) {
    console.error("Failed to update control:", error);
  }
};

async function injectControls(target: HTMLElement): Promise<void> {
  try {
    const response = await fetch("controls");
    const html = await response.text();
    target.innerHTML = html;
  } catch (error) {
    console.error("Failed to load controls:", error);
  }
}

function initializeStream(block: StreamBlock): void {
  const context = block.dataset.stream;
  const eventSource = new EventSource(`stream/${context}`);
  const content = block.querySelector(".content");

  if (!content) return;

  eventSource.onmessage = function (event: MessageEvent) {
    block.querySelector(".animate-pulse")?.remove();
    const lines = event.data.split("\n");
    content.innerHTML += lines
      .map((line) => `<span>${line}</span>`)
      .join("<br>");
  };

  eventSource.onerror = function () {
    eventSource.close();
  };
}

// Initialize stream-based content
document
  .querySelectorAll<StreamBlock>("[data-stream]")
  .forEach(initializeStream);

// Initialize HTML content blocks
console.log("Looking for data-html elements");
const htmlBlocks = document.querySelectorAll<HTMLElement>("[data-html]");
console.log(`Found ${htmlBlocks.length} data-html elements`);

htmlBlocks.forEach((block) => {
  const contentUrl = block.dataset.html;
  console.log(`Processing block with data-html=${contentUrl}`);
  if (!contentUrl) return;

  const content = block.querySelector(".content");
  if (!content) {
    console.log("No .content element found in the block");
    return;
  }

  console.log(`Fetching content from ${contentUrl}`);
  fetch(contentUrl)
    .then((response) => response.text())
    .then((html) => {
      console.log(`Received ${html.length} characters of HTML`);
      block.querySelector(".animate-pulse")?.remove();
      content.innerHTML = html;
    })
    .catch((error) => {
      console.error(`Failed to fetch ${contentUrl}:`, error);
      content.innerHTML = `<span>Error loading content</span>`;
    });
});

// Initialize controls
const controlsTarget = document.querySelector<HTMLElement>(
  "[data-controls-target]",
);
if (controlsTarget) {
  injectControls(controlsTarget);
}

// Initialize the heat tape card
const tapeTarget = document.querySelector<HTMLElement>(
  "[data-heat-tape-content]",
);
const tapeNote = document.querySelector<HTMLElement>("[data-heat-tape-note]");
if (tapeTarget && tapeNote) {
  initializeHeatTape(tapeTarget, tapeNote);
}

// Initialize the hot tub card
const tubTarget = document.querySelector<HTMLElement>("[data-tub-content]");
const tubNote = document.querySelector<HTMLElement>("[data-tub-note]");
if (tubTarget && tubNote) {
  initializeHotTub(tubTarget, tubNote);
}

// Initialize the thermostats card
const thermostatsTarget = document.querySelector<HTMLElement>(
  "[data-thermostats-content]",
);
const thermostatsNote = document.querySelector<HTMLElement>(
  "[data-thermostats-note]",
);
let refreshThermostats = () => {};
if (thermostatsTarget && thermostatsNote) {
  refreshThermostats = initializeThermostats(
    thermostatsTarget,
    thermostatsNote,
  );
}

// Initialize the movie time button
const movieButton =
  document.querySelector<HTMLButtonElement>("[data-movie-time]");
const movieNote = document.querySelector<HTMLElement>("[data-movie-time-note]");
if (movieButton && movieNote) {
  initializeMovieTime(movieButton, movieNote, () => {
    if (controlsTarget) injectControls(controlsTarget);
    refreshThermostats();
  });
}
