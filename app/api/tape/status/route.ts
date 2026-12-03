import { tapeGet } from "../proxy";

// OPT → TAPE: is the time-and-sales recorder running, on this machine or another (backend/tape_store.py).
export async function GET() {
  return tapeGet("/api/tape/status");
}
