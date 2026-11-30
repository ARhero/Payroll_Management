import { useQuery } from '@tanstack/react-query';
import { Search } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';

import { api } from '@/lib/api';

type Hit = { key: string; label: string; detail: string; to: string; group: string };
type Results = {
  employees: {
    public_id: string;
    name: string;
    employee_code: string;
    designation: string;
    department: string;
  }[];
  candidates: { public_id: string; name: string; email: string }[];
  tickets: { public_id: string; number: string; subject: string; status: string }[];
};

function useDebounced(value: string, ms: number) {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

/** Header search: people in your scope, candidates and helpdesk tickets. Ctrl+K focuses it. */
export function GlobalSearch() {
  const [q, setQ] = useState('');
  const [open, setOpen] = useState(false);
  const [index, setIndex] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const navigate = useNavigate();
  const listId = useId();
  const term = useDebounced(q.trim(), 250);
  const { data } = useQuery({
    queryKey: ['search', term],
    queryFn: () => api<Results>('/search/', { query: { q: term } }),
    enabled: term.length >= 2,
    staleTime: 30_000,
  });

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        input.current?.focus();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const hits: Hit[] =
    term.length < 2 || !data
      ? []
      : [
          ...(data.employees ?? []).map((e) => ({
            key: `e${e.public_id}`,
            label: e.name,
            detail: `${e.employee_code} · ${e.designation} · ${e.department}`,
            to: `/admin/employees/${e.public_id}`,
            group: 'People',
          })),
          ...(data.candidates ?? []).map((c) => ({
            key: `c${c.public_id}`,
            label: c.name,
            detail: c.email,
            to: `/recruitment?candidate=${c.public_id}`,
            group: 'Candidates',
          })),
          ...(data.tickets ?? []).map((t) => ({
            key: `t${t.public_id}`,
            label: `${t.number} · ${t.subject}`,
            detail: t.status.replace('_', ' '),
            to: `/helpdesk/${t.public_id}`,
            group: 'Helpdesk',
          })),
        ];

  const go = (hit: Hit) => {
    navigate(hit.to);
    setOpen(false);
    setQ('');
  };

  return (
    <div className="relative hidden w-72 md:block">
      <Search
        className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-slate-400"
        aria-hidden
      />
      <input
        ref={input}
        type="search"
        role="combobox"
        aria-label="Search people, candidates and tickets"
        aria-expanded={open && hits.length > 0}
        aria-controls={listId}
        aria-activedescendant={open && hits[index] ? `${listId}-${index}` : undefined}
        placeholder="Search (Ctrl+K)"
        value={q}
        onChange={(e) => {
          setQ(e.target.value);
          setOpen(true);
          setIndex(0);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setTimeout(() => setOpen(false), 150)}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown') {
            e.preventDefault();
            setIndex((i) => Math.min(i + 1, hits.length - 1));
          } else if (e.key === 'ArrowUp') {
            e.preventDefault();
            setIndex((i) => Math.max(i - 1, 0));
          } else if (e.key === 'Enter' && hits[index]) {
            e.preventDefault();
            go(hits[index]);
          } else if (e.key === 'Escape') {
            setOpen(false);
          }
        }}
        className="h-9 w-full rounded-md border border-slate-300 bg-white pl-8 pr-2 text-sm focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-200"
      />
      {open && term.length >= 2 && (
        <ul
          id={listId}
          role="listbox"
          className="absolute z-30 mt-1 max-h-96 w-96 overflow-auto rounded-md border border-slate-200 bg-white py-1 text-sm shadow-lg"
        >
          {!hits.length ? (
            <li className="px-3 py-2 text-slate-500">{data ? 'No matches' : 'Searching…'}</li>
          ) : (
            hits.map((h, i) => (
              <li
                key={h.key}
                id={`${listId}-${i}`}
                role="option"
                aria-selected={i === index}
                onMouseDown={(e) => {
                  e.preventDefault();
                  go(h);
                }}
                onMouseEnter={() => setIndex(i)}
                className={
                  i === index
                    ? 'cursor-pointer bg-indigo-50 px-3 py-1.5'
                    : 'cursor-pointer px-3 py-1.5'
                }
              >
                <span className="mr-2 text-xs uppercase text-slate-400">{h.group}</span>
                {h.label}
                <span className="block text-xs text-slate-500">{h.detail}</span>
              </li>
            ))
          )}
        </ul>
      )}
    </div>
  );
}
