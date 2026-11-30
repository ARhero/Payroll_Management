import { useQuery } from '@tanstack/react-query';
import {
  Bell,
  Building2,
  CalendarCheck,
  CalendarDays,
  CalendarRange,
  Clock,
  Lock,
  IndianRupee,
  Wallet,
  Briefcase,
  UserPlus,
  ArrowLeftRight,
  UserMinus,
  FileText,
  MessagesSquare,
  DoorOpen,
  Receipt,
  Percent,
  ShieldCheck,
  ClipboardList,
  Landmark,
  Settings2,
  Umbrella,
  CheckSquare,
  FileSpreadsheet,
  History,
  Home,
  LogOut,
  Menu,
  Network,
  Shield,
  User,
  Users,
  X,
  Laptop,
  ScrollText,
  LifeBuoy,
  GraduationCap,
  Plane,
  Target,
  BarChart3,
  Megaphone,
  type LucideIcon,
} from 'lucide-react';
import { useState } from 'react';
import { Link, NavLink, Outlet, useNavigate } from 'react-router-dom';

import { Select } from '@/components/ui';
import { api } from '@/lib/api';
import { cn } from '@/lib/cn';

import { useAuth } from './auth';
import { GlobalSearch } from './GlobalSearch';

type NavItem = {
  to: string;
  label: string;
  icon: LucideIcon;
  perm?: string;
  scope?: string;
  employeeOnly?: boolean;
};

const NAV: { section: string; items: NavItem[] }[] = [
  {
    section: 'Me',
    items: [
      { to: '/', label: 'Home', icon: Home },
      { to: '/me/profile', label: 'My profile', icon: User, employeeOnly: true },
      { to: '/me/attendance', label: 'My attendance', icon: Clock, employeeOnly: true },
      { to: '/me/leave', label: 'My leave', icon: Umbrella, employeeOnly: true },
      { to: '/me/pay', label: 'My pay', icon: Wallet, employeeOnly: true },
      { to: '/me/tax', label: 'My tax', icon: Receipt, employeeOnly: true },
      {
        to: '/me/interviews',
        label: 'My interviews',
        icon: MessagesSquare,
        perm: 'employee.view',
        scope: 'team',
      },
      { to: '/me/exit', label: 'Resignation', icon: DoorOpen, employeeOnly: true },
      { to: '/me/performance', label: 'Performance', icon: Target, employeeOnly: true },
      { to: '/me/training', label: 'My training', icon: GraduationCap, employeeOnly: true },
      { to: '/me/travel', label: 'My travel', icon: Plane, employeeOnly: true },
      { to: '/me/helpdesk', label: 'Helpdesk', icon: LifeBuoy, employeeOnly: true },
      { to: '/me/policies', label: 'Policies', icon: ScrollText, employeeOnly: true },
      { to: '/approvals', label: 'Approvals', icon: CheckSquare },
    ],
  },
  {
    section: 'People',
    items: [
      {
        to: '/admin/employees',
        label: 'Employees',
        icon: Users,
        perm: 'employee.view',
        scope: 'team',
      },
      { to: '/org-chart', label: 'Org chart', icon: Network, perm: 'org_chart.view' },
      { to: '/admin/imports', label: 'Bulk import', icon: FileSpreadsheet, perm: 'import.create' },
      {
        to: '/recruitment',
        label: 'Recruitment',
        icon: Briefcase,
        perm: 'recruitment.view',
        scope: 'company',
      },
      {
        to: '/onboarding',
        label: 'Onboarding',
        icon: UserPlus,
        perm: 'onboarding.view',
        scope: 'team',
      },
      {
        to: '/transfers',
        label: 'Transfers',
        icon: ArrowLeftRight,
        perm: 'job_history.create',
        scope: 'company',
      },
      { to: '/exits', label: 'Exits', icon: UserMinus, perm: 'exit.view', scope: 'team' },
    ],
  },
  {
    section: 'Workplace',
    items: [
      {
        to: '/performance/cycles',
        label: 'Appraisal cycles',
        icon: Target,
        perm: 'performance.view',
        scope: 'company',
      },
      {
        to: '/training',
        label: 'Training',
        icon: GraduationCap,
        perm: 'training.edit',
        scope: 'company',
      },
      { to: '/travel', label: 'Travel', icon: Plane, perm: 'travel.edit', scope: 'company' },
      {
        to: '/helpdesk',
        label: 'Helpdesk',
        icon: LifeBuoy,
        perm: 'helpdesk.view',
        scope: 'company',
      },
      { to: '/reports', label: 'Reports', icon: BarChart3, perm: 'report.view', scope: 'team' },
      {
        to: '/admin/announcements',
        label: 'Announcements',
        icon: Megaphone,
        perm: 'policy.edit',
        scope: 'company',
      },
      { to: '/assets', label: 'Assets', icon: Laptop, perm: 'asset.view', scope: 'company' },
      {
        to: '/admin/policies',
        label: 'Policies',
        icon: ScrollText,
        perm: 'policy.edit',
        scope: 'company',
      },
    ],
  },
  {
    section: 'Time',
    items: [
      {
        to: '/time/register',
        label: 'Attendance register',
        icon: CalendarDays,
        perm: 'attendance.view',
        scope: 'team',
      },
      {
        to: '/time/team-leave',
        label: 'Team leave',
        icon: CalendarRange,
        perm: 'leave.view',
        scope: 'team',
      },
      { to: '/time/lock', label: 'Attendance lock', icon: Lock, perm: 'attendance.lock' },
    ],
  },
  {
    section: 'Payroll',
    items: [
      {
        to: '/payroll/runs',
        label: 'Payroll runs',
        icon: IndianRupee,
        perm: 'payroll.view',
        scope: 'company',
      },
      {
        to: '/payroll/inputs',
        label: 'Payroll inputs',
        icon: ClipboardList,
        perm: 'payroll.view',
        scope: 'company',
      },
      {
        to: '/payroll/tax',
        label: 'Income tax',
        icon: Percent,
        perm: 'tax.view',
        scope: 'company',
      },
      {
        to: '/payroll/compliance',
        label: 'Compliance',
        icon: ShieldCheck,
        perm: 'compliance.view',
        scope: 'company',
      },
    ],
  },
  {
    section: 'Settings',
    items: [
      { to: '/admin/org', label: 'Organisation', icon: Building2, perm: 'org.edit' },
      {
        to: '/admin/time',
        label: 'Time & attendance',
        icon: Settings2,
        perm: 'attendance.edit',
        scope: 'company',
      },
      {
        to: '/admin/leave',
        label: 'Leave settings',
        icon: CalendarCheck,
        perm: 'leave.edit',
        scope: 'company',
      },
      {
        to: '/admin/payroll',
        label: 'Payroll setup',
        icon: Landmark,
        perm: 'payroll.view',
        scope: 'company',
      },
      {
        to: '/admin/letters',
        label: 'Letters',
        icon: FileText,
        perm: 'letter.edit',
        scope: 'company',
      },
      { to: '/admin/access', label: 'Users & roles', icon: Shield, perm: 'user.view' },
      { to: '/admin/audit', label: 'Audit log', icon: History, perm: 'audit.view' },
    ],
  },
];

function UnreadBell() {
  const { data } = useQuery({
    queryKey: ['notifications', 'unread-count'],
    queryFn: () => api<{ count: number }>('/notifications/unread-count/'),
    refetchInterval: 60_000,
  });
  const count = data?.count ?? 0;
  return (
    <Link
      to="/notifications"
      className="relative rounded-md p-2 text-slate-600 hover:bg-slate-100"
      aria-label={count ? `Notifications, ${count} unread` : 'Notifications'}
    >
      <Bell className="size-5" />
      {count > 0 && (
        <span className="absolute -right-0.5 -top-0.5 min-w-5 rounded-full bg-red-600 px-1 text-center text-[11px] font-semibold leading-5 text-white">
          {count > 99 ? '99+' : count}
        </span>
      )}
    </Link>
  );
}

export function Layout() {
  const { me, can, logout, switchCompany } = useAuth();
  const [open, setOpen] = useState(false);
  const navigate = useNavigate();
  if (!me) return null;

  const sections = NAV.map((s) => ({
    ...s,
    items: s.items.filter((i) => {
      if (i.employeeOnly && !me.employee) return false;
      return !i.perm || can(i.perm, i.scope);
    }),
  })).filter((s) => s.items.length);

  const nav = (
    <nav aria-label="Main" className="space-y-6 p-4">
      {sections.map((s) => (
        <div key={s.section}>
          <p className="mb-2 px-2 text-xs font-semibold uppercase tracking-wide text-slate-400">
            {s.section}
          </p>
          <ul className="space-y-0.5">
            {s.items.map((item) => (
              <li key={item.to}>
                <NavLink
                  to={item.to}
                  end={item.to === '/'}
                  onClick={() => setOpen(false)}
                  className={({ isActive }) =>
                    cn(
                      'flex items-center gap-3 rounded-md px-2 py-2 text-sm font-medium',
                      isActive
                        ? 'bg-indigo-50 text-indigo-700'
                        : 'text-slate-700 hover:bg-slate-100',
                    )
                  }
                >
                  <item.icon className="size-4" aria-hidden />
                  {item.label}
                </NavLink>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </nav>
  );

  return (
    <div className="min-h-screen bg-slate-50">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-white focus:p-2"
      >
        Skip to content
      </a>
      <header className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b border-slate-200 bg-white px-4">
        <button
          type="button"
          className="rounded-md p-2 text-slate-600 hover:bg-slate-100 lg:hidden"
          onClick={() => setOpen(true)}
          aria-label="Open menu"
        >
          <Menu className="size-5" />
        </button>
        <Link to="/" className="font-semibold text-indigo-700">
          Payrolls
        </Link>
        {me.companies.length > 1 ? (
          <Select
            aria-label="Company"
            className="ml-2 h-9 w-auto max-w-56"
            value={me.company?.public_id ?? ''}
            onChange={(e) => void switchCompany(e.target.value)}
          >
            {me.companies.map((c) => (
              <option key={c.public_id} value={c.public_id}>
                {c.name}
              </option>
            ))}
          </Select>
        ) : (
          <span className="ml-2 hidden truncate text-sm text-slate-500 sm:inline">
            {me.company?.name}
          </span>
        )}
        <div className="ml-auto flex items-center gap-1">
          <GlobalSearch />
          <UnreadBell />
          <Link
            to="/settings/security"
            className="hidden max-w-48 truncate rounded-md px-2 py-1 text-sm text-slate-700 hover:bg-slate-100 sm:block"
          >
            {me.user.full_name || me.user.email}
          </Link>
          <button
            type="button"
            onClick={() => void logout().then(() => navigate('/login', { replace: true }))}
            className="rounded-md p-2 text-slate-600 hover:bg-slate-100"
            aria-label="Sign out"
          >
            <LogOut className="size-5" />
          </button>
        </div>
      </header>
      <div className="flex">
        <aside className="sticky top-14 hidden h-[calc(100vh-3.5rem)] w-60 shrink-0 overflow-y-auto border-r border-slate-200 bg-white lg:block">
          {nav}
        </aside>
        {open && (
          <div
            className="fixed inset-0 z-40 lg:hidden"
            role="dialog"
            aria-modal="true"
            aria-label="Menu"
          >
            <div
              className="absolute inset-0 bg-slate-900/40"
              onClick={() => setOpen(false)}
              aria-hidden
            />
            <div className="absolute inset-y-0 left-0 w-72 overflow-y-auto bg-white shadow-xl">
              <div className="flex h-14 items-center justify-between border-b border-slate-200 px-4">
                <span className="font-semibold text-indigo-700">Payrolls</span>
                <button
                  type="button"
                  onClick={() => setOpen(false)}
                  aria-label="Close menu"
                  className="rounded p-2 hover:bg-slate-100"
                >
                  <X className="size-5" />
                </button>
              </div>
              {nav}
            </div>
          </div>
        )}
        <main id="main" className="min-w-0 flex-1 px-4 py-6 sm:px-6 lg:px-8">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
