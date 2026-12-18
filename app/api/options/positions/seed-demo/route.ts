import { PYTHON_API } from "@/lib/constants";
import { NextResponse } from "next/server";

export async function POST() {
  try {
    const res = await fetch(`${PYTHON_API}/api/options/positions/seed-demo`, {
      method: "POST",
      signal: AbortSignal.timeout(15_000),
    });
    // The refusal travels as it is: the screen shows the reason.
    return NextResponse.json(await res.json(), { status: res.status });
  } catch (e) {
    return NextResponse.json({ error: String(e) }, { status: 502 });
  }
}
