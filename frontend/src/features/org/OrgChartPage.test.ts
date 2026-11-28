import { describe, expect, it } from 'vitest';

import type { OrgNode } from '@/lib/types';

import { buildTree } from './OrgChartPage';

const node = (id: string, manager_id: string | null, name = id): OrgNode => ({
  id,
  manager_id,
  name,
  employee_code: id,
  designation: 'x',
  department: 'y',
  branch: 'z',
  direct_reports: 0,
});

describe('buildTree', () => {
  it('nests reports under managers and sorts bigger teams first', () => {
    const roots = buildTree([
      node('ceo', null),
      node('a', 'ceo'),
      node('b', 'ceo'),
      node('b1', 'b'),
      node('b2', 'b'),
    ]);
    expect(roots.map((r) => r.id)).toEqual(['ceo']);
    expect(roots[0]!.children.map((c) => c.id)).toEqual(['b', 'a']);
    expect(roots[0]!.children[0]!.children.map((c) => c.id)).toEqual(['b1', 'b2']);
  });

  it('treats people whose manager is outside the list as roots', () => {
    const roots = buildTree([node('a', 'missing'), node('b', null)]);
    expect(roots.map((r) => r.id).sort()).toEqual(['a', 'b']);
  });
});
