/** SQL timestamps without an offset are UTC, matching the backend's aware(). */
export function timestamp(value: unknown): Date {
  const raw = String(value ?? "");
  return new Date(/^\d{4}-\d\d-\d\dT\d\d:\d\d/.test(raw) && !/(?:Z|[+-]\d\d:\d\d)$/i.test(raw) ? `${raw}Z` : raw);
}
