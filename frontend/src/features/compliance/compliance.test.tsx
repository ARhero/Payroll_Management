import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { fyLabel, statusBadge } from './CompliancePage';

describe('compliance helpers', () => {
  it('labels financial years', () => {
    expect(fyLabel(2026)).toBe('2026-27');
    expect(fyLabel(2099)).toBe('2099-00');
  });

  it('shows readable status badges', () => {
    render(
      <div>
        {statusBadge('not_due')}
        {statusBadge('overdue')}
        {statusBadge('paid')}
      </div>,
    );
    expect(screen.getByText('not due')).toBeInTheDocument();
    expect(screen.getByText('overdue').className).toContain('red');
    expect(screen.getByText('paid').className).toContain('emerald');
  });
});
