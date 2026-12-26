// Send a command and return the card's new HTML. Throws an Error with the
// server's message, or with `failure` when it gave none.
export async function postForHtml(
  url: string,
  body: object,
  failure: string,
): Promise<string> {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    keepalive: true, // finish even if the page is closed
  });
  if (response.ok) return response.text();
  const detail = (await response.json().catch(() => null))?.detail;
  throw new Error(typeof detail === "string" ? detail : failure);
}
