import type { IntegrityReport } from "@/lib/queries/campaign";
import { money } from "@/lib/format";

type Graph = IntegrityReport["graph"];

const W = 460;
const H = 380;
const CX = W / 2;
const CY = H / 2 - 4;
const RING = 138;
const NODE = 22;

/**
 * Who invested in whom. Teams sit on a circle. An arrow runs from the investing team to the team
 * it backed, and a thicker arrow means more money. Pairs flagged as possibly reciprocal are red.
 * The table next to this graph says the same thing in words.
 */
export function FlowGraph({ graph }: { graph: Graph }) {
  const nodes = graph.nodes;
  if (nodes.length === 0) return null;
  const pos = new Map<string, { x: number; y: number }>();
  nodes.forEach((n, i) => {
    const angle = -Math.PI / 2 + (2 * Math.PI * i) / nodes.length;
    pos.set(n.team_id, { x: CX + RING * Math.cos(angle), y: CY + RING * Math.sin(angle) });
  });
  const edges = graph.edges.filter((e) => e.amount > 0 && pos.has(e.source_team_id) && pos.has(e.target_team_id));
  const max = Math.max(1, ...edges.map((e) => e.amount));
  const width = (amount: number) => 1.5 + (amount / max) * 6.5;
  const flaggedCount = edges.filter((e) => e.flagged).length;
  const label = `Money flowing between ${nodes.length} teams. ${edges.length} flows${flaggedCount ? `, ${flaggedCount} flagged as possible swaps` : ""}.`;

  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label} className="mx-auto h-auto w-full max-w-[520px]">
        <defs>
          <marker id="arrow-normal" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="4.5" markerHeight="4.5" orient="auto-start-reverse">
            <path d="M0 0 L10 5 L0 10 z" style={{ fill: "var(--fg-subtle)" }} />
          </marker>
          <marker id="arrow-flagged" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="4.5" markerHeight="4.5" orient="auto-start-reverse">
            <path d="M0 0 L10 5 L0 10 z" style={{ fill: "var(--danger)" }} />
          </marker>
        </defs>

        {edges
          .slice()
          .sort((a, b) => Number(a.flagged) - Number(b.flagged))
          .map((e) => {
            const a = pos.get(e.source_team_id)!;
            const b = pos.get(e.target_team_id)!;
            const dx = b.x - a.x;
            const dy = b.y - a.y;
            const len = Math.hypot(dx, dy) || 1;
            const ux = dx / len;
            const uy = dy / len;
            const gap = NODE + 5 + width(e.amount) * 0.9;
            const sx = a.x + ux * (NODE + 2);
            const sy = a.y + uy * (NODE + 2);
            const ex = b.x - ux * gap;
            const ey = b.y - uy * gap;
            const bend = 24;
            const mx = (sx + ex) / 2 - uy * bend;
            const my = (sy + ey) / 2 + ux * bend;
            const from = nodes.find((n) => n.team_id === e.source_team_id)!;
            const to = nodes.find((n) => n.team_id === e.target_team_id)!;
            return (
              <path
                key={`${e.source_team_id}-${e.target_team_id}`}
                d={`M${sx.toFixed(1)} ${sy.toFixed(1)} Q${mx.toFixed(1)} ${my.toFixed(1)} ${ex.toFixed(1)} ${ey.toFixed(1)}`}
                fill="none"
                strokeWidth={width(e.amount)}
                strokeLinecap="round"
                markerEnd={e.flagged ? "url(#arrow-flagged)" : "url(#arrow-normal)"}
                style={{ stroke: e.flagged ? "var(--danger)" : "var(--line-strong)", opacity: e.flagged ? 0.9 : 0.85 }}
              >
                <title>{`${from.name} to ${to.name}: ${money(e.amount)} from ${e.backers} ${e.backers === 1 ? "backer" : "backers"}${e.flagged ? " (flagged)" : ""}`}</title>
              </path>
            );
          })}

        {nodes.map((n) => {
          const p = pos.get(n.team_id)!;
          const below = p.y > CY + 1;
          return (
            <g key={n.team_id}>
              <circle cx={p.x} cy={p.y} r={NODE} style={{ fill: `var(--team-${((n.color_index % 8) + 8) % 8})`, stroke: n.flagged ? "var(--danger)" : "var(--surface)", strokeWidth: n.flagged ? 3 : 2 }} />
              <text x={p.x} y={p.y + 4} textAnchor="middle" fontSize="11.5" fontWeight="600" style={{ fill: "var(--fg-on-fill)" }}>
                {n.code}
              </text>
              <text x={p.x} y={p.y + (below ? NODE + 15 : -NODE - 8)} textAnchor="middle" fontSize="12" style={{ fill: "var(--fg)" }}>
                {n.name.length > 18 ? `${n.name.slice(0, 17)}...` : n.name}
              </text>
            </g>
          );
        })}
      </svg>
      <ul className="mt-2 flex flex-wrap items-center justify-center gap-x-5 gap-y-1 text-[12px] text-fg-muted">
        <li className="flex items-center gap-1.5">
          <span className="inline-block h-[3px] w-6 rounded-full" style={{ background: "var(--line-strong)" }} aria-hidden /> Money flowing to another team
        </li>
        <li className="flex items-center gap-1.5">
          <span className="inline-block h-[3px] w-6 rounded-full" style={{ background: "var(--danger)" }} aria-hidden /> Flagged pair
        </li>
        <li>Thicker means more money</li>
      </ul>
    </div>
  );
}
