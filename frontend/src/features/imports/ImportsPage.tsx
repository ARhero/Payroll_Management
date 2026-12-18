import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Download, Upload } from 'lucide-react';
import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';

import {
  Badge,
  Button,
  Card,
  CardHeader,
  EmptyState,
  ErrorMessage,
  Field,
  Input,
  PageHeader,
  Select,
  Spinner,
  statusTone,
  Table,
  Td,
  Th,
} from '@/components/ui';
import { api, downloadFile, type Paginated } from '@/lib/api';
import { formatDate } from '@/lib/format';
import type { ImportJob } from '@/lib/types';

export function ImportsPage() {
  const queryClient = useQueryClient();
  const [searchParams] = useSearchParams();
  const [kind, setKind] = useState(searchParams.get('kind') ?? 'employees');
  const kinds = useQuery({
    queryKey: ['import-kinds'],
    queryFn: () => api<{ kind: string; title: string }[]>('/imports/kinds/'),
  });
  const jobs = useQuery({
    queryKey: ['imports'],
    queryFn: () => api<Paginated<ImportJob>>('/imports/'),
    refetchInterval: (q) =>
      q.state.data?.results.some((j) => j.status === 'queued' || j.status === 'running')
        ? 2000
        : false,
  });
  const upload = useMutation({
    mutationFn: (form: FormData) => api<ImportJob>('/imports/', { method: 'POST', form }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['imports'] }),
  });
  const errorFile = async (id: string) => {
    const { url } = await api<{ url: string }>(`/imports/${id}/error-file/`);
    window.open(url, '_blank', 'noopener');
  };

  return (
    <>
      <PageHeader
        title="Bulk import"
        description="Download the Excel template, fill it in, and upload. Rows with problems are skipped and listed in an error report."
      />
      <Card className="mb-6">
        <CardHeader title="Upload" />
        <form
          className="grid gap-4 p-4 sm:grid-cols-[1fr_2fr_auto_auto] sm:items-end"
          onSubmit={(e) => {
            e.preventDefault();
            const form = new FormData(e.currentTarget);
            upload.mutate(form, { onSuccess: () => (e.target as HTMLFormElement).reset() });
          }}
        >
          <Field label="Import type">
            {(p) => (
              <Select {...p} name="kind" value={kind} onChange={(e) => setKind(e.target.value)}>
                {kinds.data?.map((k) => (
                  <option key={k.kind} value={k.kind}>
                    {k.title}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label="File (.xlsx or .csv)">
            {(p) => (
              <Input
                {...p}
                type="file"
                name="file"
                accept=".xlsx,.csv"
                required
                className="py-1.5"
              />
            )}
          </Field>
          <Button
            type="button"
            variant="secondary"
            onClick={() =>
              void downloadFile(`/imports/templates/${kind}/`, `${kind}-template.xlsx`)
            }
          >
            <Download className="size-4" aria-hidden /> Template
          </Button>
          <Button type="submit" loading={upload.isPending}>
            <Upload className="size-4" aria-hidden /> Upload
          </Button>
          {upload.error && (
            <div className="sm:col-span-4">
              <ErrorMessage error={upload.error} />
            </div>
          )}
        </form>
      </Card>
      <Card>
        <CardHeader title="Recent imports" />
        {jobs.isLoading ? (
          <Spinner />
        ) : !jobs.data?.results.length ? (
          <EmptyState title="No imports yet" />
        ) : (
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>File</Th>
                <Th>Type</Th>
                <Th>Uploaded</Th>
                <Th>Status</Th>
                <Th>Rows</Th>
                <Th />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {jobs.data.results.map((j) => (
                <tr key={j.public_id}>
                  <Td className="max-w-56 truncate">{j.original_name}</Td>
                  <Td>{j.kind}</Td>
                  <Td>{formatDate(j.created_at)}</Td>
                  <Td>
                    <Badge tone={statusTone(j.status)}>{j.status?.replaceAll('_', ' ')}</Badge>
                    {j.message && (
                      <p className="mt-1 max-w-72 whitespace-normal text-xs text-slate-500">
                        {j.message}
                      </p>
                    )}
                  </Td>
                  <Td>
                    {j.success_rows} ok
                    {j.error_rows ? (
                      <span className="text-red-700"> · {j.error_rows} errors</span>
                    ) : null}
                  </Td>
                  <Td className="text-right">
                    {j.has_error_file && (
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => void errorFile(j.public_id)}
                      >
                        Error report
                      </Button>
                    )}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Card>
    </>
  );
}
