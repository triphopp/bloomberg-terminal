/**
 * The JSON events of a `text/event-stream` answer, one by one. A frame may be
 * split anywhere between two chunks — inside a line, inside a Thai character —
 * so bytes are decoded as one stream and only whole lines are read.
 */
export async function* sseJson<T>(body: ReadableStream<Uint8Array>): AsyncGenerator<T> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let rest = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      rest += done ? decoder.decode() : decoder.decode(value, { stream: true });
      const lines = rest.split("\n");
      rest = done ? "" : (lines.pop() ?? "");
      for (const line of lines) {
        if (!line.startsWith("data:")) continue;
        let event: T;
        try {
          event = JSON.parse(line.slice(5)) as T;
        } catch {
          continue; // a keep-alive or a sentinel such as [DONE]
        }
        yield event;
      }
      if (done) return;
    }
  } finally {
    // The reader stopped early: let the server stop too.
    await reader.cancel().catch(() => {});
  }
}
