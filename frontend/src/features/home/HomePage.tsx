import { useQuery } from '@tanstack/react-query';
import { CheckSquare, Network, User, Users } from 'lucide-react';
import { Link } from 'react-router-dom';

import { useAuth } from '@/app/auth';
import { Card, PageHeader } from '@/components/ui';
import { api, type Paginated } from '@/lib/api';
import type { ApprovalRequest, EmployeeListItem } from '@/lib/types';

import { CelebrationsCard, MyAssetsCard } from '../engagement/AssetsPolicies';
import { MyOnboardingCard } from '../lifecycle/LifecyclePages';

function Tile({
  to,
  icon: Icon,
  label,
  value,
}: {
  to: string;
  icon: typeof User;
  label: string;
  value?: string | number;
}) {
  return (
    <Link
      to={to}
      className="block rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500"
    >
      <Card className="flex items-center gap-4 p-4 transition-colors hover:border-indigo-300">
        <span className="flex size-10 items-center justify-center rounded-md bg-indigo-50 text-indigo-700">
          <Icon className="size-5" aria-hidden />
        </span>
        <div>
          <p className="text-sm text-slate-600">{label}</p>
          {value !== undefined && <p className="text-xl font-semibold text-slate-900">{value}</p>}
        </div>
      </Card>
    </Link>
  );
}

export function HomePage() {
  const { me, can } = useAuth();
  const inbox = useQuery({
    queryKey: ['approvals', 'inbox'],
    queryFn: () => api<Paginated<ApprovalRequest>>('/approvals/', { query: { box: 'inbox' } }),
  });
  const headcount = useQuery({
    queryKey: ['employees', 'headcount'],
    queryFn: () =>
      api<Paginated<EmployeeListItem>>('/employees/', {
        query: { page_size: 1, status: 'active,probation,notice' },
      }),
    enabled: can('employee.view', 'team'),
  });
  const first =
    me?.user.full_name?.split(' ')[0] || me?.employee?.full_name.split(' ')[0] || 'there';

  return (
    <>
      <PageHeader
        title={`Hello, ${first}`}
        description={me?.company ? `You are working in ${me.company.name}.` : undefined}
      />
      {me?.employee && (
        <div className="mb-4">
          <MyOnboardingCard />
        </div>
      )}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Tile
          to="/approvals"
          icon={CheckSquare}
          label="Waiting for your approval"
          value={inbox.data?.count ?? '…'}
        />
        {me?.employee && <Tile to="/me/profile" icon={User} label="My profile" />}
        {can('employee.view', 'team') && (
          <Tile
            to="/admin/employees"
            icon={Users}
            label={can('employee.view', 'company') ? 'Headcount' : 'My team'}
            value={headcount.data?.count ?? '…'}
          />
        )}
        {can('org_chart.view') && <Tile to="/org-chart" icon={Network} label="Org chart" />}
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <CelebrationsCard />
        {me?.employee && <MyAssetsCard />}
      </div>
    </>
  );
}
