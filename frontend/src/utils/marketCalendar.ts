/** NYSE trading calendar, 2026-2028. All dates and times are New York time.
 *  Source: https://www.nyse.com/trade/hours-calendars
 *  Add the next year's dates when NYSE publishes them. */

const HOLIDAYS = new Set([
  "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25",
  "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25",
  "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31",
  "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
  "2028-01-17", "2028-02-21", "2028-04-14", "2028-05-29", "2028-06-19",
  "2028-07-04", "2028-09-04", "2028-11-23", "2028-12-25",
]);

// The regular session ends at 1:00 PM and after-hours at 5:00 PM.
const EARLY_CLOSES = new Set([
  "2026-11-27", "2026-12-24", "2027-11-26", "2028-07-03", "2028-11-24",
]);

// Minutes since midnight
export const PRE_OPEN = 4 * 60;
export const OPEN = 9 * 60 + 30;

/** "YYYY-MM-DD" of a moment, as a calendar date in New York. */
export function nyDate(ms: number): string {
  return new Date(ms).toLocaleDateString("en-CA", { timeZone: "America/New_York" });
}

/** Whether the exchange trades at all on a "YYYY-MM-DD" date. */
export function isTradingDay(date: string): boolean {
  const day = new Date(`${date}T00:00:00Z`).getUTCDay(); // 0 Sunday, 6 Saturday
  return day !== 0 && day !== 6 && !HOLIDAYS.has(date);
}

export function sessionEnds(date: string): { close: number; afterHoursEnd: number } {
  return EARLY_CLOSES.has(date)
    ? { close: 13 * 60, afterHoursEnd: 17 * 60 }
    : { close: 16 * 60, afterHoursEnd: 20 * 60 };
}

/** True only during the regular session. */
export function isMarketOpen(now: Date = new Date()): boolean {
  const date = nyDate(now.getTime());
  if (!isTradingDay(date)) return false;
  const [hour, minute] = now
    .toLocaleTimeString("en-GB", { timeZone: "America/New_York", hour: "2-digit", minute: "2-digit" })
    .split(":")
    .map(Number);
  const minutes = hour * 60 + minute;
  return minutes >= OPEN && minutes < sessionEnds(date).close;
}
