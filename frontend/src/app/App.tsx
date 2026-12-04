import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router-dom';

import { Spinner } from '@/components/ui';
import { AccessPage, AuditPage, NotificationsPage } from '@/features/admin/AdminPages';
import { ApprovalsPage } from '@/features/approvals/ApprovalsPage';
import { ForgotPasswordPage, LoginPage, ResetPasswordPage } from '@/features/auth/LoginPage';
import { SignupPage, SignupVerifyPage } from '@/features/auth/SignupPage';
import { EmployeeCreatePage } from '@/features/employees/EmployeeCreatePage';
import { EmployeeDetailPage } from '@/features/employees/EmployeeDetailPage';
import { EmployeeListPage } from '@/features/employees/EmployeeListPage';
import { MyProfilePage } from '@/features/ess/MyProfilePage';
import { HomePage } from '@/features/home/HomePage';
import { ImportsPage } from '@/features/imports/ImportsPage';
import { OrgChartPage } from '@/features/org/OrgChartPage';
import { OrgMastersPage } from '@/features/org/OrgMastersPage';
import { SecurityPage } from '@/features/settings/SecurityPage';
import { LeaveSettingsPage } from '@/features/time/LeaveSettingsPage';
import { MyAttendancePage } from '@/features/time/MyAttendancePage';
import { MyLeavePage } from '@/features/time/MyLeavePage';
import { AttendanceLockPage, RegisterPage, TeamLeavePage } from '@/features/time/TeamPages';
import { CompliancePage } from '@/features/compliance/CompliancePage';
import { LettersPage } from '@/features/letters/LettersPage';
import {
  ExitDetailPage,
  ExitsPage,
  MyExitPage,
  OnboardingPage,
  TransfersPage,
} from '@/features/lifecycle/LifecyclePages';
import {
  CareersPage,
  MyInterviewsPage,
  OfferResponsePage,
  OpeningsPage,
  PipelinePage,
} from '@/features/recruitment/RecruitmentPages';
import { InputsPage } from '@/features/payroll/InputsPage';
import { MyPayPage } from '@/features/payroll/MyPayPage';
import { RunDetailPage } from '@/features/payroll/RunDetailPage';
import { RunsPage } from '@/features/payroll/RunsPage';
import { SetupPage } from '@/features/payroll/SetupPage';
import { MyTaxPage } from '@/features/tax/MyTaxPage';
import { TaxAdminPage } from '@/features/tax/TaxAdminPage';
import { TimeSettingsPage } from '@/features/time/TimeSettingsPage';
import { AnnouncementsPage } from '@/features/engagement/Announcements';
import { ReportPage, ReportsPage } from '@/features/reports/ReportsPages';
import {
  AssetsPage,
  MyPoliciesPage,
  PoliciesAdminPage,
} from '@/features/engagement/AssetsPolicies';
import {
  HelpdeskQueuePage,
  MyTicketPage,
  MyTicketsPage,
  TicketPage,
} from '@/features/engagement/Helpdesk';
import {
  MyTrainingPage,
  MyTravelPage,
  TrainingAdminPage,
  TravelAdminPage,
} from '@/features/engagement/TrainingTravel';
import {
  AppraisalPage,
  CyclePage,
  CyclesPage,
  MyAppraisalsPage,
} from '@/features/performance/PerformancePages';
import { ApiError } from '@/lib/api';

import { AuthProvider, useAuth } from './auth';
import { Layout } from './Layout';

export function makeQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2,
        refetchOnWindowFocus: false,
        staleTime: 30_000,
      },
    },
  });
}

function RequireAuth({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const location = useLocation();
  if (status === 'loading') return <Spinner label="Signing you in" />;
  if (status === 'anonymous')
    return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  return <>{children}</>;
}

function RequirePermission({
  code,
  scope,
  children,
}: {
  code: string;
  scope?: string;
  children: ReactNode;
}) {
  const { can } = useAuth();
  if (!can(code, scope)) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-8 text-center">
        <p className="font-medium">You don’t have access to this page.</p>
        <p className="mt-1 text-sm text-slate-500">
          Ask your HR or company admin if you think you should.
        </p>
      </div>
    );
  }
  return <>{children}</>;
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/forgot-password" element={<ForgotPasswordPage />} />
      <Route path="/signup" element={<SignupPage />} />
      <Route path="/signup/verify" element={<SignupVerifyPage />} />
      <Route path="/reset-password" element={<ResetPasswordPage />} />
      <Route path="/careers/:companyId" element={<CareersPage />} />
      <Route path="/offer/:token" element={<OfferResponsePage />} />
      <Route
        element={
          <RequireAuth>
            <Layout />
          </RequireAuth>
        }
      >
        <Route index element={<HomePage />} />
        <Route path="me/profile" element={<MyProfilePage />} />
        <Route path="me/attendance" element={<MyAttendancePage />} />
        <Route path="me/leave" element={<MyLeavePage />} />
        <Route path="me/pay" element={<MyPayPage />} />
        <Route path="me/tax" element={<MyTaxPage />} />
        <Route path="me/exit" element={<MyExitPage />} />
        <Route path="me/interviews" element={<MyInterviewsPage />} />
        <Route
          path="recruitment"
          element={
            <RequirePermission code="recruitment.view" scope="company">
              <OpeningsPage />
            </RequirePermission>
          }
        />
        <Route
          path="recruitment/:id"
          element={
            <RequirePermission code="recruitment.view" scope="company">
              <PipelinePage />
            </RequirePermission>
          }
        />
        <Route
          path="onboarding"
          element={
            <RequirePermission code="onboarding.view" scope="team">
              <OnboardingPage />
            </RequirePermission>
          }
        />
        <Route
          path="transfers"
          element={
            <RequirePermission code="job_history.view" scope="team">
              <TransfersPage />
            </RequirePermission>
          }
        />
        <Route
          path="exits"
          element={
            <RequirePermission code="exit.view" scope="team">
              <ExitsPage />
            </RequirePermission>
          }
        />
        <Route
          path="exits/:id"
          element={
            <RequirePermission code="exit.view" scope="team">
              <ExitDetailPage />
            </RequirePermission>
          }
        />
        <Route
          path="admin/letters"
          element={
            <RequirePermission code="letter.view" scope="company">
              <LettersPage />
            </RequirePermission>
          }
        />
        <Route
          path="payroll/compliance"
          element={
            <RequirePermission code="compliance.view" scope="company">
              <CompliancePage />
            </RequirePermission>
          }
        />
        <Route
          path="payroll/tax"
          element={
            <RequirePermission code="tax.view" scope="company">
              <TaxAdminPage />
            </RequirePermission>
          }
        />
        <Route
          path="payroll/runs"
          element={
            <RequirePermission code="payroll.view" scope="company">
              <RunsPage />
            </RequirePermission>
          }
        />
        <Route
          path="payroll/runs/:id"
          element={
            <RequirePermission code="payroll.view" scope="company">
              <RunDetailPage />
            </RequirePermission>
          }
        />
        <Route path="payroll/inputs" element={<InputsPage />} />
        <Route
          path="admin/payroll"
          element={
            <RequirePermission code="payroll.view" scope="company">
              <SetupPage />
            </RequirePermission>
          }
        />
        <Route
          path="time/register"
          element={
            <RequirePermission code="attendance.view" scope="team">
              <RegisterPage />
            </RequirePermission>
          }
        />
        <Route
          path="time/team-leave"
          element={
            <RequirePermission code="leave.view" scope="team">
              <TeamLeavePage />
            </RequirePermission>
          }
        />
        <Route
          path="time/lock"
          element={
            <RequirePermission code="attendance.lock">
              <AttendanceLockPage />
            </RequirePermission>
          }
        />
        <Route
          path="admin/time"
          element={
            <RequirePermission code="attendance.edit" scope="company">
              <TimeSettingsPage />
            </RequirePermission>
          }
        />
        <Route
          path="admin/leave"
          element={
            <RequirePermission code="leave.edit" scope="company">
              <LeaveSettingsPage />
            </RequirePermission>
          }
        />
        <Route path="me/policies" element={<MyPoliciesPage />} />
        <Route path="me/helpdesk" element={<MyTicketsPage />} />
        <Route path="me/helpdesk/:id" element={<MyTicketPage />} />
        <Route path="me/training" element={<MyTrainingPage />} />
        <Route path="me/travel" element={<MyTravelPage />} />
        <Route path="me/performance" element={<MyAppraisalsPage />} />
        <Route path="performance/appraisals/:id" element={<AppraisalPage />} />
        <Route
          path="performance/cycles"
          element={
            <RequirePermission code="performance.view" scope="company">
              <CyclesPage />
            </RequirePermission>
          }
        />
        <Route
          path="performance/cycles/:id"
          element={
            <RequirePermission code="performance.view" scope="company">
              <CyclePage />
            </RequirePermission>
          }
        />
        <Route
          path="assets"
          element={
            <RequirePermission code="asset.view" scope="company">
              <AssetsPage />
            </RequirePermission>
          }
        />
        <Route
          path="admin/policies"
          element={
            <RequirePermission code="policy.edit" scope="company">
              <PoliciesAdminPage />
            </RequirePermission>
          }
        />
        <Route
          path="helpdesk"
          element={
            <RequirePermission code="helpdesk.view" scope="company">
              <HelpdeskQueuePage />
            </RequirePermission>
          }
        />
        <Route
          path="helpdesk/:id"
          element={
            <RequirePermission code="helpdesk.view" scope="company">
              <TicketPage />
            </RequirePermission>
          }
        />
        <Route
          path="training"
          element={
            <RequirePermission code="training.view" scope="team">
              <TrainingAdminPage />
            </RequirePermission>
          }
        />
        <Route
          path="travel"
          element={
            <RequirePermission code="travel.view" scope="team">
              <TravelAdminPage />
            </RequirePermission>
          }
        />
        <Route
          path="reports"
          element={
            <RequirePermission code="report.view" scope="team">
              <ReportsPage />
            </RequirePermission>
          }
        />
        <Route
          path="reports/:code"
          element={
            <RequirePermission code="report.view" scope="team">
              <ReportPage />
            </RequirePermission>
          }
        />
        <Route
          path="admin/announcements"
          element={
            <RequirePermission code="policy.edit" scope="company">
              <AnnouncementsPage />
            </RequirePermission>
          }
        />
        <Route path="approvals" element={<ApprovalsPage />} />
        <Route path="notifications" element={<NotificationsPage />} />
        <Route path="settings/security" element={<SecurityPage />} />
        <Route
          path="org-chart"
          element={
            <RequirePermission code="org_chart.view">
              <OrgChartPage />
            </RequirePermission>
          }
        />
        <Route
          path="admin/employees"
          element={
            <RequirePermission code="employee.view" scope="team">
              <EmployeeListPage />
            </RequirePermission>
          }
        />
        <Route
          path="admin/employees/new"
          element={
            <RequirePermission code="employee.create">
              <EmployeeCreatePage />
            </RequirePermission>
          }
        />
        <Route
          path="admin/employees/:id"
          element={
            <RequirePermission code="employee.view">
              <EmployeeDetailPage />
            </RequirePermission>
          }
        />
        <Route
          path="admin/org"
          element={
            <RequirePermission code="org.edit">
              <OrgMastersPage />
            </RequirePermission>
          }
        />
        <Route
          path="admin/imports"
          element={
            <RequirePermission code="import.create">
              <ImportsPage />
            </RequirePermission>
          }
        />
        <Route
          path="admin/access"
          element={
            <RequirePermission code="user.view">
              <AccessPage />
            </RequirePermission>
          }
        />
        <Route
          path="admin/audit"
          element={
            <RequirePermission code="audit.view">
              <AuditPage />
            </RequirePermission>
          }
        />
        <Route path="*" element={<p className="text-slate-600">Page not found.</p>} />
      </Route>
    </Routes>
  );
}

const queryClient = makeQueryClient();

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AuthProvider>
          <AppRoutes />
        </AuthProvider>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
