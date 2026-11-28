import { useId, useState } from 'react';

import { Input } from '@/components/ui';
import type { Ref } from '@/lib/types';

import { useEmployeeSearch } from './hooks';

/** Type-ahead employee selector (searches by name, code or email). */
export function EmployeePicker({
  id,
  value,
  onChange,
  placeholder = 'Search by name or code…',
  ...aria
}: {
  id?: string;
  value: Ref | null;
  onChange: (value: Ref | null) => void;
  placeholder?: string;
  'aria-invalid'?: boolean;
  'aria-describedby'?: string;
}) {
  const [q, setQ] = useState('');
  const [open, setOpen] = useState(false);
  const listId = useId();
  const { data, isFetching } = useEmployeeSearch(q);
  const results = data?.results ?? [];

  if (value && !open) {
    return (
      <div className="flex h-10 items-center justify-between rounded-md border border-slate-300 bg-white px-3 text-sm">
        <span>{value.name}</span>
        <button
          type="button"
          className="text-indigo-700 hover:underline"
          onClick={() => {
            onChange(null);
            setOpen(true);
          }}
        >
          Change
        </button>
      </div>
    );
  }
  return (
    <div className="relative">
      <Input
        id={id}
        role="combobox"
        aria-expanded={open && results.length > 0}
        aria-controls={listId}
        aria-autocomplete="list"
        value={q}
        placeholder={placeholder}
        onChange={(e) => {
          setQ(e.target.value);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        {...aria}
      />
      {open && q.length >= 2 && (
        <ul
          id={listId}
          role="listbox"
          className="absolute z-20 mt-1 max-h-60 w-full overflow-auto rounded-md border border-slate-200 bg-white py-1 shadow-lg"
        >
          {isFetching && <li className="px-3 py-2 text-sm text-slate-500">Searching…</li>}
          {!isFetching && results.length === 0 && (
            <li className="px-3 py-2 text-sm text-slate-500">No matches</li>
          )}
          {results.map((e) => (
            <li key={e.public_id} role="option" aria-selected={false}>
              <button
                type="button"
                className="w-full px-3 py-2 text-left text-sm hover:bg-indigo-50"
                onClick={() => {
                  onChange({ public_id: e.public_id, name: e.full_name });
                  setQ('');
                  setOpen(false);
                }}
              >
                <span className="font-medium">{e.full_name}</span>{' '}
                <span className="text-slate-500">
                  {e.employee_code} · {e.designation?.name}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
