import { Badge } from "@/components/ui/badge";
import { Table, TableWrap, Td, Th, Tr } from "@/components/ui/data";
import { num } from "@/lib/format";
import type { EvaluationSummary } from "@/lib/queries/judging";
import { Section } from "./parts";

type Row = {
  model: string;
  window: number;
  overlap: number;
  mode: string;
  recall_at_1: number;
  recall_at_3: number;
  mrr: number;
  text_share_at_3: number;
  chunks_per_proposal: number;
};

const MODE: Record<string, string> = { vector: "Vector", lexical: "Keyword", hybrid: "Hybrid" };

export function RetrievalSection({ summary }: { summary: EvaluationSummary }) {
  const bench = summary.retrieval_benchmark as { rows?: Row[]; best?: Row; queries?: number; embedding_ms_per_chunk?: Record<string, number> } | null;
  const rows = bench?.rows ?? [];
  const best = bench?.best;
  const same = (r: Row) => best && r.model === best.model && r.window === best.window && r.overlap === best.overlap && r.mode === best.mode;

  return (
    <Section
      title="Retrieval benchmark"
      description="Before the Judge scores a criterion, PitchFund finds the most relevant parts of the proposal. This compares ways of finding them."
    >
      {rows.length === 0 ? (
        <p className="text-[13.5px] text-fg-muted">The benchmark has not been run yet. Run it from the backend and its results appear here.</p>
      ) : (
        <>
          <TableWrap className="rounded-[var(--r-lg)] border border-line">
            <Table>
              <caption className="sr-only">Retrieval quality for each model, chunk size and search mode</caption>
              <thead>
                <tr>
                  <Th>Model</Th>
                  <Th>Mode</Th>
                  <Th numeric>Chunk size</Th>
                  <Th numeric>Overlap</Th>
                  <Th numeric>Recall at 1</Th>
                  <Th numeric>Recall at 3</Th>
                  <Th numeric>MRR</Th>
                  <Th numeric>Text share at 3</Th>
                  <Th numeric>Chunks per proposal</Th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <Tr key={i} selected={!!same(r)}>
                    <Td className="max-w-[240px] truncate" title={r.model}>
                      {r.model === "-" ? <span className="text-fg-subtle">None</span> : r.model}
                    </Td>
                    <Td>
                      {MODE[r.mode] ?? r.mode}
                      {same(r) && (
                        <Badge tone="primary" className="ml-2">
                          Best
                        </Badge>
                      )}
                    </Td>
                    <Td numeric>{r.window}</Td>
                    <Td numeric>{r.overlap}</Td>
                    <Td numeric>{num(r.recall_at_1, 3)}</Td>
                    <Td numeric>{num(r.recall_at_3, 3)}</Td>
                    <Td numeric>{num(r.mrr, 3)}</Td>
                    <Td numeric>{num(r.text_share_at_3, 3)}</Td>
                    <Td numeric>{num(r.chunks_per_proposal, 1)}</Td>
                  </Tr>
                ))}
              </tbody>
            </Table>
          </TableWrap>
          <p className="text-[12.5px] text-fg-subtle">
            {bench?.queries ?? 0} test queries. Recall at 3 is how often the right passage is among the top three results. MRR rewards putting it first. Text share at 3 is how much of the proposal the top three results cover, so lower means a tighter search.
            {bench?.embedding_ms_per_chunk && ` Embedding time per chunk: ${Object.entries(bench.embedding_ms_per_chunk).map(([m, ms]) => `${m.split("/").pop()} ${num(ms, 1)} ms`).join(", ")}.`}
          </p>
        </>
      )}
    </Section>
  );
}
