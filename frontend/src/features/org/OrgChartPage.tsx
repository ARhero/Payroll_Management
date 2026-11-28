import { useQuery } from '@tanstack/react-query';
import { toPng } from 'html-to-image';
import { ChevronDown, ChevronRight, ImageDown } from 'lucide-react';
import { useMemo, useRef, useState } from 'react';

import { Button, Card, ErrorMessage, Input, PageHeader, Spinner } from '@/components/ui';
import { api } from '@/lib/api';
import { cn } from '@/lib/cn';
import type { OrgNode } from '@/lib/types';

type TreeNode = OrgNode & { children: TreeNode[] };

export function buildTree(nodes: OrgNode[]): TreeNode[] {
  const byId = new Map<string, TreeNode>(nodes.map((n) => [n.id, { ...n, children: [] }]));
  const roots: TreeNode[] = [];
  for (const node of byId.values()) {
    const parent = node.manager_id ? byId.get(node.manager_id) : undefined;
    if (parent) parent.children.push(node);
    else roots.push(node);
  }
  const sort = (list: TreeNode[]) => {
    list.sort((a, b) => b.children.length - a.children.length || a.name.localeCompare(b.name));
    list.forEach((n) => sort(n.children));
  };
  sort(roots);
  return roots;
}

/** Ids of every ancestor of nodes matching `q`, so matches are visible. */
function ancestorsOfMatches(
  nodes: OrgNode[],
  q: string,
): { matches: Set<string>; expand: Set<string> } {
  const matches = new Set<string>();
  const expand = new Set<string>();
  if (q.length < 2) return { matches, expand };
  const term = q.toLowerCase();
  const byId = new Map(nodes.map((n) => [n.id, n]));
  for (const n of nodes) {
    if (`${n.name} ${n.employee_code} ${n.designation}`.toLowerCase().includes(term)) {
      matches.add(n.id);
      let p = n.manager_id ? byId.get(n.manager_id) : undefined;
      while (p) {
        expand.add(p.id);
        p = p.manager_id ? byId.get(p.manager_id) : undefined;
      }
    }
  }
  return { matches, expand };
}

function NodeView({
  node,
  expanded,
  toggle,
  matches,
}: {
  node: TreeNode;
  expanded: Set<string>;
  toggle: (id: string) => void;
  matches: Set<string>;
}) {
  const open = expanded.has(node.id);
  return (
    <li
      role="treeitem"
      aria-expanded={node.children.length ? open : undefined}
      aria-selected={matches.has(node.id)}
    >
      <div
        className={cn(
          'flex items-center gap-2 rounded-md border bg-white px-3 py-2 shadow-sm',
          matches.has(node.id) ? 'border-indigo-500 ring-2 ring-indigo-200' : 'border-slate-200',
        )}
      >
        {node.children.length > 0 ? (
          <button
            type="button"
            onClick={() => toggle(node.id)}
            className="rounded p-0.5 text-slate-500 hover:bg-slate-100"
            aria-label={`${open ? 'Collapse' : 'Expand'} ${node.name}`}
          >
            {open ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
          </button>
        ) : (
          <span className="w-5" aria-hidden />
        )}
        <span
          className="flex size-8 shrink-0 items-center justify-center rounded-full bg-indigo-100 text-xs font-semibold text-indigo-700"
          aria-hidden
        >
          {node.name
            .split(' ')
            .map((p) => p[0])
            .slice(0, 2)
            .join('')}
        </span>
        <div className="min-w-0">
          <p className="truncate text-sm font-medium text-slate-900">{node.name}</p>
          <p className="truncate text-xs text-slate-500">
            {node.designation} · {node.department}
          </p>
        </div>
        {node.direct_reports > 0 && (
          <span className="ml-auto rounded-full bg-slate-100 px-2 text-xs text-slate-600">
            {node.direct_reports}
          </span>
        )}
      </div>
      {open && node.children.length > 0 && (
        <ul role="group" className="ml-6 mt-2 space-y-2 border-l border-slate-200 pl-4">
          {node.children.map((c) => (
            <NodeView key={c.id} node={c} expanded={expanded} toggle={toggle} matches={matches} />
          ))}
        </ul>
      )}
    </li>
  );
}

export function OrgChartPage() {
  const { data, isLoading, error } = useQuery({
    queryKey: ['org-chart'],
    queryFn: () => api<OrgNode[]>('/org-chart/'),
  });
  const [q, setQ] = useState('');
  const [manual, setManual] = useState<Set<string> | null>(null);
  const chartRef = useRef<HTMLDivElement>(null);
  const nodes = useMemo(() => data ?? [], [data]);
  const tree = useMemo(() => buildTree(nodes), [nodes]);
  const { matches, expand } = useMemo(() => ancestorsOfMatches(nodes, q), [nodes, q]);
  const defaultExpanded = useMemo(() => new Set(tree.map((r) => r.id)), [tree]);
  const expanded = useMemo(
    () => new Set([...(manual ?? defaultExpanded), ...expand]),
    [manual, defaultExpanded, expand],
  );

  const toggle = (id: string) => {
    const next = new Set(expanded);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setManual(next);
  };

  const exportPng = async () => {
    if (!chartRef.current) return;
    const dataUrl = await toPng(chartRef.current, { backgroundColor: '#f8fafc', pixelRatio: 2 });
    const a = document.createElement('a');
    a.href = dataUrl;
    a.download = 'org-chart.png';
    a.click();
  };

  return (
    <>
      <PageHeader
        title="Org chart"
        description={`${nodes.length} people, built from reporting managers.`}
        actions={
          <>
            <Button variant="secondary" onClick={() => setManual(new Set(nodes.map((n) => n.id)))}>
              Expand all
            </Button>
            <Button variant="secondary" onClick={() => setManual(new Set())}>
              Collapse all
            </Button>
            <Button variant="secondary" onClick={() => void exportPng()}>
              <ImageDown className="size-4" aria-hidden /> Export PNG
            </Button>
          </>
        }
      />
      <Card className="p-4">
        <Input
          aria-label="Search people"
          placeholder="Search name, code or designation"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          className="mb-4 max-w-md"
        />
        {q.length >= 2 && (
          <p className="mb-3 text-sm text-slate-600">
            {matches.size} match{matches.size === 1 ? '' : 'es'}
          </p>
        )}
        {isLoading ? (
          <Spinner />
        ) : error ? (
          <ErrorMessage error={error} />
        ) : (
          <div ref={chartRef} className="overflow-x-auto p-2">
            <ul role="tree" aria-label="Organisation chart" className="space-y-2">
              {tree.map((root) => (
                <NodeView
                  key={root.id}
                  node={root}
                  expanded={expanded}
                  toggle={toggle}
                  matches={matches}
                />
              ))}
            </ul>
          </div>
        )}
      </Card>
    </>
  );
}
