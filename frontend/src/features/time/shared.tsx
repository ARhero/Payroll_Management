import { ChevronLeft, ChevronRight } from 'lucide-react';

import { Button, Input } from '@/components/ui';
import { cn } from '@/lib/cn';
import { formatMonth } from '@/lib/format';

export type DayStatus = 'P' | 'A' | 'HD' | 'WO' | 'H' | 'L' | 'LOP' | 'NA';

export const STATUS: Record<DayStatus, { label: string; cell: string; dot: string }> = {
  P: { label: 'Present', cell: 'bg-emerald-50 text-emerald-800', dot: 'bg-emerald-500' },
  A: { label: 'Absent', cell: 'bg-red-50 text-red-800', dot: 'bg-red-500' },
  HD: { label: 'Half day', cell: 'bg-amber-50 text-amber-800', dot: 'bg-amber-500' },
  WO: { label: 'Weekly off', cell: 'bg-slate-100 text-slate-600', dot: 'bg-slate-400' },
  H: { label: 'Holiday', cell: 'bg-violet-50 text-violet-800', dot: 'bg-violet-500' },
  L: { label: 'Leave', cell: 'bg-sky-50 text-sky-800', dot: 'bg-sky-500' },
  LOP: { label: 'Unpaid leave', cell: 'bg-orange-50 text-orange-800', dot: 'bg-orange-500' },
  NA: { label: 'Not employed', cell: 'bg-white text-slate-300', dot: 'bg-slate-200' },
};

export function statusMeta(status: string | undefined) {
  return STATUS[(status as DayStatus) ?? 'NA'] ?? STATUS.NA;
}

export function currentMonth() {
  const now = new Date();
  const ist = new Date(now.getTime() + (now.getTimezoneOffset() + 330) * 60_000);
  return `${ist.getFullYear()}-${String(ist.getMonth() + 1).padStart(2, '0')}`;
}

export function todayIso() {
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata' }).format(new Date());
}

export function shiftMonth(month: string, delta: number) {
  const [y, m] = month.split('-').map(Number) as [number, number];
  const d = new Date(Date.UTC(y, m - 1 + delta, 1));
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, '0')}`;
}

export function MonthPicker({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <div className="flex items-center gap-1">
      <Button
        size="sm"
        variant="ghost"
        onClick={() => onChange(shiftMonth(value, -1))}
        aria-label="Previous month"
      >
        <ChevronLeft className="size-4" />
      </Button>
      <span className="min-w-36 text-center text-sm font-medium" aria-live="polite">
        {formatMonth(value)}
      </span>
      <Button
        size="sm"
        variant="ghost"
        onClick={() => onChange(shiftMonth(value, 1))}
        aria-label="Next month"
      >
        <ChevronRight className="size-4" />
      </Button>
      <Input
        type="month"
        aria-label="Choose month"
        className="h-8 w-40"
        value={value}
        onChange={(e) => e.target.value && onChange(e.target.value)}
      />
    </div>
  );
}

export function StatusLegend({ className }: { className?: string }) {
  return (
    <ul
      className={cn('flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-600', className)}
      aria-label="Legend"
    >
      {(Object.keys(STATUS) as DayStatus[])
        .filter((s) => s !== 'NA')
        .map((s) => (
          <li key={s} className="flex items-center gap-1.5">
            <span className={cn('size-2.5 rounded-full', STATUS[s].dot)} aria-hidden />
            <span className="font-mono">{s}</span> {STATUS[s].label}
          </li>
        ))}
    </ul>
  );
}

export const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

/** Monday-first weekday index (0 = Monday) of an ISO date. */
export function weekdayIndex(iso: string) {
  const [y, m, d] = iso.split('-').map(Number) as [number, number, number];
  return (new Date(Date.UTC(y, m - 1, d)).getUTCDay() + 6) % 7;
}
