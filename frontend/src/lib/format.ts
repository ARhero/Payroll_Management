/**
 * The only place money, numbers and dates are formatted for display.
 * Indian conventions: ₹, lakh/crore digit grouping, DD-MM-YYYY, Asia/Kolkata.
 */

const TIME_ZONE = 'Asia/Kolkata';

const inrFormatter = new Intl.NumberFormat('en-IN', {
  style: 'currency',
  currency: 'INR',
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

const inrWholeFormatter = new Intl.NumberFormat('en-IN', {
  style: 'currency',
  currency: 'INR',
  minimumFractionDigits: 0,
  maximumFractionDigits: 0,
});

/**
 * Money arrives from the API as a decimal string (DRF COERCE_DECIMAL_TO_STRING).
 * Format it without doing arithmetic on it.
 */
export function formatINR(amount: string | number | null | undefined, opts?: { whole?: boolean }) {
  if (amount === null || amount === undefined || amount === '') return '—';
  const value = typeof amount === 'string' ? Number(amount) : amount;
  if (!Number.isFinite(value)) return '—';
  return (opts?.whole ? inrWholeFormatter : inrFormatter).format(value);
}

/** Compact Indian units for dashboards: 1.25 L, 3.4 Cr. */
export function formatINRCompact(amount: string | number) {
  const value = typeof amount === 'string' ? Number(amount) : amount;
  const abs = Math.abs(value);
  const sign = value < 0 ? '-' : '';
  if (abs >= 1e7) return `${sign}₹${trim(abs / 1e7)} Cr`;
  if (abs >= 1e5) return `${sign}₹${trim(abs / 1e5)} L`;
  return formatINR(value, { whole: true });
}

function trim(n: number) {
  return n.toFixed(2).replace(/\.?0+$/, '');
}

/** ISO date (YYYY-MM-DD) or Date → DD-MM-YYYY. ISO dates are not shifted by time zone. */
export function formatDate(value: string | Date | null | undefined) {
  if (!value) return '—';
  if (typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value)) {
    const [y, m, d] = value.split('-');
    return `${d}-${m}-${y}`;
  }
  const date = typeof value === 'string' ? new Date(value) : value;
  if (Number.isNaN(date.getTime())) return '—';
  const parts = new Intl.DateTimeFormat('en-IN', {
    timeZone: TIME_ZONE,
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
  }).formatToParts(date);
  const get = (t: string) => parts.find((p) => p.type === t)?.value ?? '';
  return `${get('day')}-${get('month')}-${get('year')}`;
}

/** Timestamp → DD-MM-YYYY HH:mm in Asia/Kolkata (24-hour). */
export function formatDateTime(value: string | Date | null | undefined) {
  if (!value) return '—';
  const date = typeof value === 'string' ? new Date(value) : value;
  if (Number.isNaN(date.getTime())) return '—';
  const parts = new Intl.DateTimeFormat('en-IN', {
    timeZone: TIME_ZONE,
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(date);
  const get = (t: string) => parts.find((p) => p.type === t)?.value ?? '';
  return `${get('day')}-${get('month')}-${get('year')} ${get('hour')}:${get('minute')}`;
}

/** Financial year label for a fy_start_year: 2026 → "FY 2026-27". */
export function formatFY(fyStartYear: number) {
  return `FY ${fyStartYear}-${String((fyStartYear + 1) % 100).padStart(2, '0')}`;
}

/** Timestamp → HH:mm in Asia/Kolkata (24-hour). */
export function formatTime(value: string | Date | null | undefined) {
  if (!value) return '—';
  const date = typeof value === 'string' ? new Date(value) : value;
  if (Number.isNaN(date.getTime())) return '—';
  return new Intl.DateTimeFormat('en-IN', {
    timeZone: TIME_ZONE,
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).format(date);
}

/** Minutes → "7h 05m". */
export function formatMinutes(minutes: number | null | undefined) {
  if (!minutes) return '—';
  return `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, '0')}m`;
}

/** Decimal day counts from the API ("1.50") → "1.5"; whole numbers without decimals. */
export function formatDays(value: string | number | null | undefined) {
  if (value === null || value === undefined || value === '') return '—';
  const n = typeof value === 'string' ? Number(value) : value;
  return Number.isFinite(n) ? String(Math.round(n * 100) / 100) : '—';
}

/** "2026-11" → "November 2026" */
export function formatMonth(value: string) {
  const [y, m] = value.split('-').map(Number);
  if (!y || !m) return value;
  return new Intl.DateTimeFormat('en-IN', {
    month: 'long',
    year: 'numeric',
    timeZone: TIME_ZONE,
  }).format(new Date(Date.UTC(y, m - 1, 15)));
}
