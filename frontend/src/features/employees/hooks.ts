import { useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import { api, type Paginated } from '@/lib/api';
import type {
  Branch,
  CostCentre,
  Department,
  Designation,
  EmployeeListItem,
  Grade,
  State,
} from '@/lib/types';

export function useMasters() {
  const opts = { staleTime: 5 * 60_000 };
  const branches = useQuery({
    queryKey: ['branches', 'all'],
    queryFn: () => api<Branch[]>('/branches/', { query: { all: true } }),
    ...opts,
  });
  const departments = useQuery({
    queryKey: ['departments', 'all'],
    queryFn: () => api<Department[]>('/departments/', { query: { all: true } }),
    ...opts,
  });
  const designations = useQuery({
    queryKey: ['designations', 'all'],
    queryFn: () => api<Designation[]>('/designations/', { query: { all: true } }),
    ...opts,
  });
  const grades = useQuery({
    queryKey: ['grades', 'all'],
    queryFn: () => api<Grade[]>('/grades/', { query: { all: true } }),
    ...opts,
  });
  const costCentres = useQuery({
    queryKey: ['cost-centres', 'all'],
    queryFn: () => api<CostCentre[]>('/cost-centres/', { query: { all: true } }),
    ...opts,
  });
  return {
    branches: branches.data ?? [],
    departments: departments.data ?? [],
    designations: designations.data ?? [],
    grades: grades.data ?? [],
    costCentres: costCentres.data ?? [],
    isLoading: branches.isLoading || departments.isLoading || designations.isLoading,
  };
}

export function useStates() {
  return useQuery({
    queryKey: ['states'],
    queryFn: () => api<State[]>('/states/'),
    staleTime: Infinity,
  });
}

export function useDebounced<T>(value: T, ms = 300) {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setDebounced(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return debounced;
}

export function useEmployeeSearch(q: string) {
  const term = useDebounced(q);
  return useQuery({
    queryKey: ['employees', 'search', term],
    queryFn: () =>
      api<Paginated<EmployeeListItem>>('/employees/', {
        query: { q: term, page_size: 20, status: 'active,probation,notice' },
      }),
    enabled: term.length >= 2,
  });
}
