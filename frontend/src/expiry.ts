// Expiration dates are calendar days (YYYY-MM-DD) in the account timezone; the server turns a day into
// "start of the next day" in that timezone. Pure functions so they can be tested without a browser.
const DAY = 86400000;

/** Calendar day (YYYY-MM-DD) of an instant in `tz`. */
export const dayIn = (d: Date, tz: string) => new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(d);

const parts = (ymd: string) => ymd.split("-").map(Number) as [number, number, number];
const fmt = (ms: number) => new Date(ms).toISOString().slice(0, 10);
export const addDays = (ymd: string, n: number) => { const [y, m, d] = parts(ymd); return fmt(Date.UTC(y, m - 1, d) + n * DAY); };
/** Same day next month, or the last day of that month when it does not exist (Jan 31 -> Feb 28/29). */
export const addMonth = (ymd: string) => {
  const [y, m, d] = parts(ymd), last = new Date(Date.UTC(y, m + 1, 0)).getUTCDate();
  return fmt(Date.UTC(y, m, Math.min(d, last)));
};

export const expiryPresets = (tz: string, now = new Date()) => {
  const today = dayIn(now, tz);
  return [{ label: "Tomorrow", day: addDays(today, 1) }, { label: "In 1 week", day: addDays(today, 7) }, { label: "In 1 month", day: addMonth(today) }];
};

/** The day an item is last available: expires_at is the start of the following day, so look one second back. */
export const lastDay = (iso: string, tz: string) => dayIn(new Date(Date.parse(iso) - 1000), tz);
export const shortDay = (ymd: string) => { const [y, m, d] = parts(ymd); return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString(undefined, { timeZone: "UTC", month: "short", day: "numeric" }); };
export const expiresSoon = (iso: string, now = Date.now()) => Date.parse(iso) - now <= DAY;
