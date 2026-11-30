import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Download, FileSpreadsheet, FileText, Play, Save, Trash2 } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';

import {
  Badge,
  Button,
  Card,
  CardHeader,
  Dialog,
  EmptyState,
  ErrorMessage,
  Field,
  Input,
  PageHeader,
  Select,
  Spinner,
  Table,
  Td,
  Th,
} from '@/components/ui';
import { api, type Paginated } from '@/lib/api';
import { formatDate, formatDateTime, formatDays, formatFY, formatINR } from '@/lib/format';

import { openUrl } from '../engagement/AssetsPolicies';

export type ColumnSpec = {
  key: string;
  label: string;
  type: string;
  sensitive: boolean;
  default?: boolean;
};
type FilterSpec = {
  key: string;
  label: string;
  type: 'month' | 'date' | 'year' | 'fy' | 'choice' | 'branch' | 'department';
  required: boolean;
  choices: { value: string; label: string }[];
  default: string | null;
};
type ReportDef = {
  code: string;
  title: string;
  category: string;
  description: string;
  columns: ColumnSpec[];
  filters: FilterSpec[];
};
type Catalogue = { reports: ReportDef[]; can_export: boolean };
type Saved = {
  public_id: string;
  name: string;
  report_code: string;
  columns: string[];
  filters: Record<string, string>;
  is_shared: boolean;
  mine: boolean;
  updated_at: string;
};
type ExportJob = {
  public_id: string;
  report_code: string;
  title: string;
  format: 'xlsx' | 'pdf';
  status: 'queued' | 'running' | 'done' | 'failed';
  row_count: number;
  error: string;
  created_at: string;
};
type RunResult = {
  columns: ColumnSpec[];
  all_columns: ColumnSpec[];
  rows: Record<string, string | number | null>[];
  total_rows: number;
  truncated: boolean;
  totals: Record<string, string | number> | null;
  notes: string[];
};
type OrgRow = { public_id: string; name: string };

/** Display a report cell by column type: ₹ with lakh grouping, DD-MM-YYYY, days. */
export function cellText(value: unknown, type: string): string {
  if (value === null || value === undefined || value === '') return '';
  if (type === 'money') return formatINR(value as string);
  if (type === 'date') return formatDate(value as string);
  if (type === 'days') return formatDays(value as string);
  if (type === 'percent') return `${String(value)}%`;
  return String(value);
}

const RIGHT = new Set(['money', 'number', 'days', 'percent']);

function currentFY() {
  const now = new Date();
  return now.getMonth() >= 3 ? now.getFullYear() : now.getFullYear() - 1;
}

function lastMonth() {
  const now = new Date();
  const d = new Date(now.getFullYear(), now.getMonth() - 1, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

export function initialFilters(r: ReportDef): Record<string, string> {
  const out: Record<string, string> = {};
  for (const f of r.filters) {
    if (f.default) out[f.key] = f.default;
    else if (f.required && f.type === 'month') out[f.key] = lastMonth();
    else if (f.required && f.type === 'fy') out[f.key] = String(currentFY());
    else if (f.required && f.type === 'year') out[f.key] = String(new Date().getFullYear());
  }
  return out;
}

// ---------------------------------------------------------------------------- list
export function ReportsPage() {
  const queryClient = useQueryClient();
  const catalogue = useQuery({ queryKey: ['reports'], queryFn: () => api<Catalogue>('/reports/') });
  const saved = useQuery({
    queryKey: ['reports-saved'],
    queryFn: () => api<Paginated<Saved>>('/reports/saved/'),
  });
  const exports = useQuery({
    queryKey: ['reports-exports'],
    queryFn: () => api<Paginated<ExportJob>>('/reports/exports/'),
    refetchInterval: (q) =>
      q.state.data?.results.some((j) => ['queued', 'running'].includes(j.status)) ? 2000 : false,
  });
  const remove = useMutation({
    mutationFn: (id: string) => api(`/reports/saved/${id}/`, { method: 'DELETE' }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['reports-saved'] }),
  });
  if (catalogue.isLoading) return <Spinner />;
  if (!catalogue.data) return <ErrorMessage error={catalogue.error} />;
  const groups = new Map<string, ReportDef[]>();
  for (const r of catalogue.data.reports)
    groups.set(r.category, [...(groups.get(r.category) ?? []), r]);
  const titles = Object.fromEntries(catalogue.data.reports.map((r) => [r.code, r.title]));
  return (
    <>
      <PageHeader
        title="Reports"
        description="Pick a report, set filters and columns, and export to Excel or PDF."
      />
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          {[...groups.entries()].map(([category, reports]) => (
            <Card key={category}>
              <CardHeader title={category} />
              <ul className="divide-y divide-slate-100">
                {reports.map((r) => (
                  <li key={r.code} className="px-4 py-3">
                    <Link
                      className="font-medium text-indigo-700 hover:underline"
                      to={`/reports/${r.code}`}
                    >
                      {r.title}
                    </Link>
                    <p className="text-sm text-slate-600">{r.description}</p>
                  </li>
                ))}
              </ul>
            </Card>
          ))}
          {!catalogue.data.reports.length && <EmptyState title="No reports available to you" />}
        </div>
        <div className="space-y-4">
          <Card>
            <CardHeader title="Saved reports" />
            {!saved.data?.results.length ? (
              <p className="p-4 text-sm text-slate-500">
                Save a report from its page to come back to the same filters and columns.
              </p>
            ) : (
              <ul className="divide-y divide-slate-100 text-sm">
                {saved.data.results.map((s) => (
                  <li
                    key={s.public_id}
                    className="flex items-center justify-between gap-2 px-4 py-2"
                  >
                    <span>
                      <Link
                        className="font-medium text-indigo-700 hover:underline"
                        to={`/reports/${s.report_code}?saved=${s.public_id}`}
                      >
                        {s.name}
                      </Link>
                      <span className="block text-xs text-slate-500">
                        {titles[s.report_code] ?? s.report_code}
                        {s.is_shared && ' · shared'}
                        {!s.mine && ' · by a colleague'}
                      </span>
                    </span>
                    {s.mine && (
                      <Button
                        size="sm"
                        variant="ghost"
                        aria-label={`Delete ${s.name}`}
                        onClick={() => {
                          if (window.confirm(`Delete "${s.name}"?`)) remove.mutate(s.public_id);
                        }}
                      >
                        <Trash2 className="size-4" aria-hidden />
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </Card>
          {catalogue.data.can_export && (
            <Card>
              <CardHeader title="My exports" />
              {!exports.data?.results.length ? (
                <p className="p-4 text-sm text-slate-500">Files you export appear here.</p>
              ) : (
                <ExportList jobs={exports.data.results} />
              )}
            </Card>
          )}
        </div>
      </div>
    </>
  );
}

function ExportList({ jobs }: { jobs: ExportJob[] }) {
  return (
    <ul className="divide-y divide-slate-100 text-sm">
      {jobs.map((j) => (
        <li key={j.public_id} className="flex items-center justify-between gap-2 px-4 py-2">
          <span>
            {j.format === 'pdf' ? (
              <FileText className="mr-1 inline size-4 text-rose-600" aria-hidden />
            ) : (
              <FileSpreadsheet className="mr-1 inline size-4 text-emerald-700" aria-hidden />
            )}
            {j.title}
            <span className="block text-xs text-slate-500">
              {formatDateTime(j.created_at)}
              {j.status === 'done' && ` · ${j.row_count} rows`}
            </span>
            {j.status === 'failed' && <span className="block text-xs text-red-700">{j.error}</span>}
          </span>
          {j.status === 'done' ? (
            <Button
              size="sm"
              variant="secondary"
              onClick={() => void openUrl(`/reports/exports/${j.public_id}/file/`)}
            >
              <Download className="size-4" aria-hidden /> Download
            </Button>
          ) : (
            <Badge tone={j.status === 'failed' ? 'red' : 'blue'}>{j.status}</Badge>
          )}
        </li>
      ))}
    </ul>
  );
}

// ---------------------------------------------------------------------------- one report
function FilterInput({
  f,
  value,
  onChange,
  branches,
  departments,
}: {
  f: FilterSpec;
  value: string;
  onChange: (v: string) => void;
  branches: OrgRow[];
  departments: OrgRow[];
}) {
  return (
    <Field label={f.label + (f.required ? '' : ' (optional)')}>
      {(p) => {
        switch (f.type) {
          case 'month':
            return (
              <Input
                {...p}
                type="month"
                value={value}
                required={f.required}
                onChange={(e) => onChange(e.target.value)}
              />
            );
          case 'date':
            return (
              <Input
                {...p}
                type="date"
                value={value}
                required={f.required}
                onChange={(e) => onChange(e.target.value)}
              />
            );
          case 'year':
            return (
              <Input
                {...p}
                type="number"
                min={2000}
                max={2100}
                value={value}
                required={f.required}
                onChange={(e) => onChange(e.target.value)}
              />
            );
          case 'fy': {
            const fy = currentFY();
            return (
              <Select {...p} value={value} onChange={(e) => onChange(e.target.value)}>
                {[fy, fy - 1, fy - 2, fy - 3].map((y) => (
                  <option key={y} value={y}>
                    {formatFY(y)}
                  </option>
                ))}
              </Select>
            );
          }
          case 'branch':
          case 'department': {
            const rows = f.type === 'branch' ? branches : departments;
            return (
              <Select {...p} value={value} onChange={(e) => onChange(e.target.value)}>
                <option value="">All</option>
                {rows.map((r) => (
                  <option key={r.public_id} value={r.public_id}>
                    {r.name}
                  </option>
                ))}
              </Select>
            );
          }
          default:
            return f.choices.length ? (
              <Select {...p} value={value} onChange={(e) => onChange(e.target.value)}>
                {!f.required && !f.default && <option value="">Any</option>}
                {f.choices.map((c) => (
                  <option key={c.value} value={c.value}>
                    {c.label}
                  </option>
                ))}
              </Select>
            ) : (
              <Input {...p} value={value} onChange={(e) => onChange(e.target.value)} />
            );
        }
      }}
    </Field>
  );
}

export function ReportPage() {
  const { code } = useParams();
  const [params] = useSearchParams();
  const savedId = params.get('saved');
  const queryClient = useQueryClient();
  const catalogue = useQuery({ queryKey: ['reports'], queryFn: () => api<Catalogue>('/reports/') });
  const saved = useQuery({
    queryKey: ['reports-saved'],
    queryFn: () => api<Paginated<Saved>>('/reports/saved/'),
    enabled: !!savedId,
  });
  const branches = useQuery({
    queryKey: ['branches', 'all'],
    queryFn: () => api<OrgRow[]>('/branches/', { query: { all: true } }),
  });
  const departments = useQuery({
    queryKey: ['departments', 'all'],
    queryFn: () => api<OrgRow[]>('/departments/', { query: { all: true } }),
  });
  const report = catalogue.data?.reports.find((r) => r.code === code);
  const savedReport = saved.data?.results.find((s) => s.public_id === savedId);
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [chosen, setChosen] = useState<string[] | null>(null);
  const [saveOpen, setSaveOpen] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);

  useEffect(() => {
    if (!report) return;
    if (savedReport) {
      setFilters({ ...initialFilters(report), ...savedReport.filters });
      setChosen(savedReport.columns.length ? savedReport.columns : null);
    } else {
      setFilters(initialFilters(report));
      setChosen(null);
    }
  }, [report, savedReport]);

  const run = useMutation({
    mutationFn: () =>
      api<RunResult>(`/reports/${code}/run/`, {
        method: 'POST',
        body: { filters, columns: chosen ?? [] },
      }),
  });
  const startExport = useMutation({
    mutationFn: (format: 'xlsx' | 'pdf') =>
      api<ExportJob>('/reports/exports/', {
        method: 'POST',
        body: { report: code, format, filters, columns: chosen ?? [] },
      }),
    onSuccess: (job) => {
      setJobId(job.public_id);
      void queryClient.invalidateQueries({ queryKey: ['reports-exports'] });
    },
  });
  const job = useQuery({
    queryKey: ['reports-export', jobId],
    queryFn: () => api<ExportJob>(`/reports/exports/${jobId}/`),
    enabled: jobId !== null,
    refetchInterval: (q) =>
      q.state.data && ['queued', 'running'].includes(q.state.data.status) ? 1500 : false,
  });
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      savedReport?.mine
        ? api<Saved>(`/reports/saved/${savedReport.public_id}/`, { method: 'PATCH', body })
        : api<Saved>('/reports/saved/', { method: 'POST', body: { ...body, report_code: code } }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['reports-saved'] });
      setSaveOpen(false);
    },
  });

  // columns to offer: the last run's full list (includes pay heads / days), else the catalogue's
  const allColumns = run.data?.all_columns ?? report?.columns ?? [];
  const selected = useMemo(() => {
    if (chosen) return new Set(chosen);
    if (run.data) return new Set(run.data.columns.map((c) => c.key));
    return new Set((report?.columns ?? []).filter((c) => c.default !== false).map((c) => c.key));
  }, [chosen, run.data, report]);

  if (catalogue.isLoading) return <Spinner />;
  if (!report)
    return <EmptyState title="Report not found">It may not be available to you.</EmptyState>;
  const toggle = (key: string) => {
    const next = allColumns
      .map((c) => c.key)
      .filter((k) => (k === key ? !selected.has(k) : selected.has(k)));
    setChosen(next);
  };
  const result = run.data;
  return (
    <>
      <PageHeader
        title={savedReport ? savedReport.name : report.title}
        description={report.description}
        actions={
          <Link className="text-sm text-indigo-700 hover:underline" to="/reports">
            All reports
          </Link>
        }
      />
      <Card className="mb-4">
        <form
          className="space-y-4 p-4"
          onSubmit={(e) => {
            e.preventDefault();
            run.mutate();
          }}
        >
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {report.filters.map((f) => (
              <FilterInput
                key={f.key}
                f={f}
                value={filters[f.key] ?? ''}
                onChange={(v) => setFilters({ ...filters, [f.key]: v })}
                branches={branches.data ?? []}
                departments={departments.data ?? []}
              />
            ))}
          </div>
          <details>
            <summary className="cursor-pointer text-sm font-medium text-slate-700">
              Columns ({selected.size} of {allColumns.length})
            </summary>
            <div className="mt-2 grid max-h-64 gap-1 overflow-y-auto sm:grid-cols-3 lg:grid-cols-5">
              {allColumns.map((c) => (
                <label key={c.key} className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    className="size-4"
                    checked={selected.has(c.key)}
                    onChange={() => toggle(c.key)}
                  />
                  {c.label}
                  {c.sensitive && <span className="text-xs text-amber-700">(PII)</span>}
                </label>
              ))}
            </div>
          </details>
          <div className="flex flex-wrap gap-2">
            <Button type="submit" loading={run.isPending}>
              <Play className="size-4" aria-hidden /> Run
            </Button>
            {catalogue.data?.can_export && (
              <>
                <Button
                  type="button"
                  variant="secondary"
                  loading={startExport.isPending && startExport.variables === 'xlsx'}
                  onClick={() => startExport.mutate('xlsx')}
                >
                  <FileSpreadsheet className="size-4" aria-hidden /> Excel
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  loading={startExport.isPending && startExport.variables === 'pdf'}
                  onClick={() => startExport.mutate('pdf')}
                >
                  <FileText className="size-4" aria-hidden /> PDF
                </Button>
              </>
            )}
            <Button type="button" variant="ghost" onClick={() => setSaveOpen(true)}>
              <Save className="size-4" aria-hidden />{' '}
              {savedReport?.mine ? 'Update saved report' : 'Save'}
            </Button>
          </div>
          <ErrorMessage error={run.error ?? startExport.error} />
          {job.data && (
            <div className="flex items-center gap-2 text-sm" role="status">
              {job.data.status === 'done' ? (
                <>
                  <span>
                    {job.data.format === 'pdf' ? 'PDF' : 'Excel file'} ready · {job.data.row_count}{' '}
                    rows
                  </span>
                  <Button
                    size="sm"
                    onClick={() => void openUrl(`/reports/exports/${job.data!.public_id}/file/`)}
                  >
                    <Download className="size-4" aria-hidden /> Download
                  </Button>
                </>
              ) : job.data.status === 'failed' ? (
                <span className="text-red-700">Export failed: {job.data.error}</span>
              ) : (
                <span className="text-slate-600">Preparing the file…</span>
              )}
            </div>
          )}
        </form>
      </Card>
      {result && <ResultTable result={result} />}
      <Dialog open={saveOpen} onClose={() => setSaveOpen(false)} title="Save report">
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            save.mutate({
              name: f.get('name'),
              is_shared: f.get('is_shared') === 'on',
              filters,
              columns: chosen ?? [],
            });
          }}
        >
          <ErrorMessage error={save.error} />
          <Field label="Name">
            {(p) => (
              <Input
                {...p}
                name="name"
                required
                defaultValue={savedReport?.mine ? savedReport.name : report.title}
              />
            )}
          </Field>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              name="is_shared"
              defaultChecked={savedReport?.is_shared}
              className="size-4"
            />{' '}
            Share with colleagues who can run this report
          </label>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setSaveOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={save.isPending}>
              Save
            </Button>
          </div>
        </form>
      </Dialog>
    </>
  );
}

export function ResultTable({ result }: { result: RunResult }) {
  const cols = result.columns;
  return (
    <Card>
      <CardHeader
        title={`${result.total_rows} row${result.total_rows === 1 ? '' : 's'}`}
        description={
          result.truncated
            ? `Showing the first ${result.rows.length}. Export to get all rows.`
            : undefined
        }
      />
      {!result.rows.length ? (
        <EmptyState title="No rows for these filters" />
      ) : (
        <div className="max-h-[70vh] overflow-auto">
          <Table>
            <thead className="sticky top-0 bg-slate-50">
              <tr>
                {cols.map((c) => (
                  <Th key={c.key} className={RIGHT.has(c.type) ? 'text-right' : undefined}>
                    {c.label}
                  </Th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {result.rows.map((row, i) => (
                <tr key={i} className="hover:bg-slate-50">
                  {cols.map((c) => (
                    <Td
                      key={c.key}
                      className={
                        RIGHT.has(c.type)
                          ? 'whitespace-nowrap text-right tabular-nums'
                          : 'whitespace-nowrap'
                      }
                    >
                      {cellText(row[c.key], c.type)}
                    </Td>
                  ))}
                </tr>
              ))}
            </tbody>
            {result.totals && (
              <tfoot className="bg-slate-50 font-semibold">
                <tr>
                  {cols.map((c, i) => (
                    <Td
                      key={c.key}
                      className={
                        RIGHT.has(c.type) ? 'whitespace-nowrap text-right tabular-nums' : undefined
                      }
                    >
                      {c.key in result.totals!
                        ? cellText(result.totals![c.key], c.type)
                        : i === 0
                          ? 'Total'
                          : ''}
                    </Td>
                  ))}
                </tr>
              </tfoot>
            )}
          </Table>
        </div>
      )}
      {result.notes.map((n) => (
        <p key={n} className="px-4 py-2 text-xs text-slate-500">
          {n}
        </p>
      ))}
    </Card>
  );
}
