import { expect, type Page, test } from '@playwright/test';

/**
 * Onboard an employee → run payroll → payslip → exit with full & final settlement.
 *
 * Runs against `seed_demo --open-last-month`: the last completed month has no locked attendance
 * and no payroll yet. Everything happens through the UI except entering the new joiner's
 * attendance, which goes through the attendance API the way a biometric device or import would.
 * Demo logins come from seed_demo (local test data only).
 */
const PASSWORD = process.env.E2E_PASSWORD ?? 'Demo@Pass2026';
const HR = process.env.E2E_HR ?? 'harish.gowda@kalingatech.demo';
const PAYROLL = process.env.E2E_PAYROLL ?? 'siddharth.rao@kalingatech.demo';

const now = new Date();
const first = new Date(Date.UTC(now.getFullYear(), now.getMonth() - 1, 1));
const last = new Date(Date.UTC(now.getFullYear(), now.getMonth(), 0));
const iso = (d: Date) => d.toISOString().slice(0, 10);
const MONTH = iso(first).slice(0, 7); // YYYY-MM
const MONTH_LABEL = new Intl.DateTimeFormat('en-IN', {
  month: 'long',
  year: 'numeric',
  timeZone: 'UTC',
}).format(first);
const suffix = Date.now().toString(36).slice(-5);
const FIRST_NAME = 'Esha';
const LAST_NAME = `Endtoend${suffix}`;
const FULL_NAME = `${FIRST_NAME} ${LAST_NAME}`;

async function signIn(page: Page, email: string) {
  await page.goto('/login');
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: /^Hello,/ })).toBeVisible();
}

async function signOut(page: Page) {
  await page.getByRole('button', { name: 'Sign out' }).click();
  await expect(page).toHaveURL(/\/login/);
}

async function selectFirstOption(page: Page, label: string) {
  // required fields carry a trailing asterisk in their accessible name
  const select = page.getByRole('combobox', { name: new RegExp(`^${label}( \\*)?$`) });
  const value = await select.locator('option:not([value=""])').first().getAttribute('value');
  await select.selectOption(value!);
}

test('onboard → payroll → payslip → exit with full & final', async ({ page }) => {
  let employeeId = '';

  await test.step('HR onboards a new employee', async () => {
    await signIn(page, HR);
    await page.goto('/admin/employees/new');
    await page.getByRole('textbox', { name: 'First name' }).fill(FIRST_NAME);
    await page.getByRole('textbox', { name: 'Last name' }).fill(LAST_NAME);
    await page.getByLabel('Gender').selectOption('female');
    await page.getByLabel('Date of birth').fill('1996-06-15');
    await page.getByLabel('Date of joining').fill(iso(first));
    await page.getByRole('textbox', { name: 'Work email' }).fill(`esha.${suffix}@kalingatech.demo`);
    await selectFirstOption(page, 'Branch');
    await selectFirstOption(page, 'Department');
    await selectFirstOption(page, 'Designation');
    await page.getByRole('button', { name: 'Create employee' }).click();
    await expect(page).toHaveURL(/\/admin\/employees\/[0-9a-f-]{36}$/);
    employeeId = page.url().split('/').pop()!;
    await expect(page.getByRole('heading', { name: new RegExp(FULL_NAME) })).toBeVisible();
  });

  await test.step('HR enters attendance for the new joiner (as a device or import would)', async () => {
    const refresh = await page.request.post('/api/v1/auth/refresh/', {
      headers: { 'X-Refresh': '1' },
    });
    expect(refresh.ok()).toBeTruthy();
    const { access } = (await refresh.json()) as { access: string };
    const company = await page.evaluate(() => localStorage.getItem('payrolls.company'));
    const headers = {
      Authorization: `Bearer ${access}`,
      ...(company ? { 'X-Company-Id': company } : {}),
    };
    for (let d = new Date(first); d <= last; d.setUTCDate(d.getUTCDate() + 1)) {
      if (d.getUTCDay() === 0) continue; // Sundays stay weekly offs
      const res = await page.request.post('/api/v1/attendance/days/', {
        headers,
        data: { employee: employeeId, work_date: iso(d), status: 'P', remarks: 'end-to-end test' },
      });
      expect(res.ok(), await res.text()).toBeTruthy();
    }
  });

  await test.step('Payroll admin assigns a salary', async () => {
    await signOut(page);
    await signIn(page, PAYROLL);
    await page.goto(`/admin/employees/${employeeId}`);
    await page.getByRole('tab', { name: 'Salary' }).click();
    await page.getByRole('button', { name: 'Assign salary' }).click();
    await selectFirstOption(page, 'Salary structure');
    await page.getByLabel('Annual CTC (₹)').fill('480000');
    await page.getByLabel('Effective from').fill(iso(first));
    await page.getByRole('button', { name: 'Save salary' }).click();
    await expect(page.getByText('Salary history')).toBeVisible();
  });

  await test.step('Payroll admin locks attendance for the month', async () => {
    await page.goto('/time/lock');
    await page.getByRole('textbox', { name: 'Choose month' }).fill(MONTH);
    await expect(page.getByText(MONTH_LABEL, { exact: true }).first()).toBeVisible();
    const lockAnyway = page.getByRole('button', { name: 'Lock anyway' });
    if (await lockAnyway.isVisible()) await lockAnyway.click();
    else await page.getByRole('button', { name: `Lock ${MONTH_LABEL}` }).click();
    await expect(page.getByText('locked', { exact: true }).first()).toBeVisible();
  });

  await test.step('Payroll admin runs, reviews and locks payroll', async () => {
    await page.goto('/payroll/runs');
    await page.getByRole('button', { name: 'New run' }).click();
    await page.getByLabel('Month').fill(MONTH);
    await page.getByRole('button', { name: 'Create' }).click();
    await expect(page).toHaveURL(/\/payroll\/runs\/[0-9a-f-]{36}$/);
    await page.getByRole('button', { name: 'Process' }).click();
    await page.getByRole('button', { name: 'Mark reviewed' }).click({ timeout: 120_000 });
    await page.getByRole('button', { name: 'Lock & publish payslips' }).click();
    await expect(page.getByRole('button', { name: 'Mark as paid' })).toBeVisible({
      timeout: 60_000,
    });
  });

  await test.step('The new joiner has a payslip with pay for the month', async () => {
    await page.getByLabel('Search employees').fill(LAST_NAME);
    await page.getByRole('button', { name: FULL_NAME }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog.getByText(/^Paid days (\d+) of \1$/)).toBeVisible(); // full month
    await expect(dialog.getByText(/^Net ₹[1-9]/)).toBeVisible();
    const download = page.waitForEvent('popup').catch(() => null);
    await dialog.getByRole('button', { name: 'Payslip' }).click();
    const popup = await download;
    if (popup) {
      await popup.waitForLoadState();
      await popup.close();
    }
    await page.keyboard.press('Escape');
    await signOut(page);
  });

  await test.step('HR records the exit and settles full & final', async () => {
    await signIn(page, HR);
    await page.goto('/exits');
    await page.getByRole('button', { name: 'Record exit' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByRole('combobox', { name: /^Employee/ }).fill(LAST_NAME);
    await page.getByRole('option').filter({ hasText: LAST_NAME }).click();
    await dialog.getByLabel('Type').selectOption('contract_end');
    await dialog.getByLabel('Resignation / notice date').fill(iso(first));
    await dialog.getByLabel('Last working day').fill(iso(last));
    await dialog.getByLabel('Reason').fill('End-to-end test');
    await dialog.getByRole('button', { name: 'Save' }).click();
    await expect(dialog).toBeHidden();
    await page
      .getByRole('link', { name: new RegExp(FULL_NAME) })
      .first()
      .click();
    await expect(page.getByRole('heading', { name: new RegExp(FULL_NAME) })).toBeVisible();

    // clear every clearance item
    const statuses = page.getByLabel(/^Status of /);
    const count = await statuses.count();
    for (let i = 0; i < count; i++) {
      const row = statuses.nth(i).locator('xpath=ancestor::form');
      await statuses.nth(i).selectOption('cleared');
      await row.getByRole('button', { name: 'Save' }).click();
      await expect(statuses.nth(i)).toHaveValue('cleared');
    }

    await page.getByRole('button', { name: 'Calculate settlement' }).click();
    await page.getByRole('button', { name: 'Approve' }).click();
    await page.getByLabel('Paid on').fill(iso(new Date()));
    await page.getByLabel('Payment reference').fill(`NEFT-E2E-${suffix}`);
    await page.getByRole('button', { name: 'Mark paid & issue letters' }).click();
    await expect(page.getByText('paid', { exact: true }).first()).toBeVisible();
  });
});
