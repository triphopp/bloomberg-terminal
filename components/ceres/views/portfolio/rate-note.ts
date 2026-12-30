/** What PORT says when THB ↔ USD was not converted at a live rate. Null while it was. */
export function rateNote(
  summary: {
    thb_per_usd: number;
    thb_per_usd_status?: "live" | "last" | "assumed";
    thb_per_usd_as_of?: string | null;
  } | null
): string | null {
  if (!summary || !summary.thb_per_usd_status || summary.thb_per_usd_status === "live") return null;
  const rate = `1 USD = ฿${summary.thb_per_usd.toFixed(2)}`;
  if (summary.thb_per_usd_status === "assumed")
    return `No exchange rate available · every USD ↔ THB figure uses an assumed ${rate}, not a market rate`;
  const day = summary.thb_per_usd_as_of
    ? new Date(`${summary.thb_per_usd_as_of}T00:00:00Z`).toLocaleDateString("en-GB", {
        day: "numeric",
        month: "short",
        year: "numeric",
        timeZone: "UTC",
      })
    : "an earlier day";
  return `Live exchange rate not available · USD ↔ THB figures use the rate of ${day}, ${rate}`;
}

/** Baht in the currency on screen; null when that needs a rate nobody has sent yet.
 *  Never a rate written into the page: a made-up one looks like a reading. */
export function thbOnScreen(
  thb: number,
  display: "THB" | "USD",
  thbPerUsd: number | null | undefined
): number | null {
  if (display === "THB") return thb;
  return thbPerUsd ? thb / thbPerUsd : null;
}
