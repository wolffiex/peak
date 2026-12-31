// Movie time button. The server does the work and replies once it's confirmed.

import { postForHtml } from "./post";

export function initializeMovieTime(
  button: HTMLButtonElement,
  note: HTMLElement,
  refreshCards: () => void,
): void {
  button.addEventListener("click", async () => {
    button.disabled = true;
    note.textContent = "Setting up…";
    note.classList.remove("text-red-700");
    try {
      await postForHtml("movie-time", {}, "Movie time didn't work.");
      note.textContent = "Enjoy the movie.";
    } catch (error) {
      note.textContent =
        error instanceof TypeError
          ? "Can't reach the server."
          : (error as Error).message;
      note.classList.add("text-red-700");
    }
    button.disabled = false;
    refreshCards();
  });
}
