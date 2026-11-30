import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { limitText, RegimeComparison } from './MyTaxPage';
import type { Head, Projection, TaxResult } from './types';

const result = (regime: 'old' | 'new', total: string): TaxResult => ({
  regime,
  gross_salary: '1500000.00',
  exemptions: '0.00',
  standard_deduction: regime === 'new' ? '75000.00' : '50000.00',
  deductions: '0.00',
  taxable_income: '1425000.00',
  tax_on_income: total,
  rebate: '0.00',
  surcharge: '0.00',
  cess: '0.00',
  total_tax: total,
  tds_till_date: '0.00',
  balance_tax: total,
  months_remaining: 5,
  monthly_tds: '1000.00',
  lines: [],
});

describe('RegimeComparison', () => {
  it('shows both regimes, marks the chosen one and the saving', () => {
    const data: Projection = {
      fy: 2026,
      fy_label: '2026-27',
      chosen: 'new',
      default_regime: 'new',
      months_remaining: 5,
      results: { old: result('old', '210000.00'), new: result('new', '105000.00') },
    };
    render(<RegimeComparison data={data} />);
    expect(screen.getByText('your choice')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent(
      'The new regime saves ₹1,05,000 this year',
    );
    expect(screen.getAllByText('₹2,10,000')).toHaveLength(2); // tax on income and total (equal here)
  });
});

describe('limitText', () => {
  const head: Head = {
    code: 'C80D_PARENTS',
    name: 'Health insurance: parents',
    section_label: '80D',
    kind: 'deduction',
    allowed_regimes: 'old',
    group: null,
    group_limit: null,
    max_amount: '25000.00',
    senior_max_amount: '50000.00',
    senior_basis: 'parents',
    requires_proof: true,
    help_text: '',
    version: 1,
    verified_on: null,
  };
  it('describes limits, senior limits and shared group limits', () => {
    expect(limitText(head)).toBe('up to ₹25,000; ₹50,000 if parents are senior citizens');
    expect(
      limitText({ ...head, max_amount: null, senior_max_amount: null, group_limit: '150000.00' }),
    ).toBe('shares a ₹1,50,000 limit with PF');
  });
});
