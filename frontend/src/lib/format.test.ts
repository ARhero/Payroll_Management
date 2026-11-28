import { describe, expect, it } from 'vitest';

import { formatDate, formatDateTime, formatFY, formatINR, formatINRCompact } from './format';

describe('formatINR', () => {
  it('uses lakh/crore grouping', () => {
    expect(formatINR('12345678.5')).toBe('₹1,23,45,678.50');
    expect(formatINR(150000, { whole: true })).toBe('₹1,50,000');
  });

  it('shows a dash for missing values', () => {
    expect(formatINR(null)).toBe('—');
    expect(formatINR('')).toBe('—');
    expect(formatINR('abc')).toBe('—');
  });
});

describe('formatINRCompact', () => {
  it('uses L and Cr', () => {
    expect(formatINRCompact(125000)).toBe('₹1.25 L');
    expect(formatINRCompact('34000000')).toBe('₹3.4 Cr');
    expect(formatINRCompact(9999)).toBe('₹9,999');
  });
});

describe('formatDate', () => {
  it('formats ISO dates as DD-MM-YYYY without timezone shift', () => {
    expect(formatDate('2026-04-01')).toBe('01-04-2026');
  });

  it('formats timestamps in Asia/Kolkata', () => {
    // 20:00 UTC on 31 March is 01:30 IST on 1 April
    expect(formatDate('2026-03-31T20:00:00Z')).toBe('01-04-2026');
  });

  it('handles empty and invalid input', () => {
    expect(formatDate(null)).toBe('—');
    expect(formatDate('not a date')).toBe('—');
  });
});

describe('formatFY', () => {
  it('labels financial years', () => {
    expect(formatFY(2026)).toBe('FY 2026-27');
    expect(formatFY(2099)).toBe('FY 2099-00');
  });
});

describe('formatDateTime', () => {
  it('shows IST date and 24-hour time', () => {
    expect(formatDateTime('2026-03-31T20:05:00Z')).toBe('01-04-2026 01:35');
    expect(formatDateTime(null)).toBe('—');
  });
});
