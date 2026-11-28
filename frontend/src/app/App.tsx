import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query';
import { BrowserRouter, Route, Routes } from 'react-router-dom';

import { apiGet } from '@/lib/api';

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
});

type Health = { status: string; database: string };

function HomePage() {
  const health = useQuery({ queryKey: ['health'], queryFn: () => apiGet<Health>('/health/') });

  return (
    <main className="mx-auto max-w-2xl px-4 py-12">
      <h1 className="text-2xl font-semibold">Payrolls</h1>
      <p className="mt-2 text-slate-600">
        HRMS, Payroll, Compliance and Employee Self-Service. Phase 0 scaffold.
      </p>
      <section aria-label="System status" className="mt-8 rounded-lg border border-slate-200 p-4">
        <h2 className="font-medium">API status</h2>
        <p className="mt-1 text-sm" role="status">
          {health.isPending && 'Checking…'}
          {health.isError && 'API unreachable'}
          {health.data && `API ${health.data.status}, database ${health.data.database}`}
        </p>
      </section>
    </main>
  );
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<HomePage />} />
    </Routes>
  );
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AppRoutes />
      </BrowserRouter>
    </QueryClientProvider>
  );
}
