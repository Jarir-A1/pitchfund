"use client";

import { ClipboardList } from "lucide-react";
import { Card, CardBody, CardHeader, IconTile } from "@/components/ui/card";
import { EmptyState, Notice, Skeleton } from "@/components/ui/feedback";
import { errorMessage } from "@/lib/api";
import { num, pct } from "@/lib/format";
import { useRubric } from "@/lib/queries/participant";

export function RubricCard({ cid }: { cid: string }) {
  const query = useRubric(cid);
  const rubric = query.data?.rubric;
  const criteria = rubric && rubric.status === "confirmed" ? [...rubric.criteria].sort((a, b) => a.position - b.position) : [];
  const totalWeight = criteria.reduce((s, c) => s + c.weight, 0);

  return (
    <Card>
      <CardHeader
        title="What you are marked on"
        description={rubric?.source_filename ? `Straight from ${rubric.source_filename}` : "Your lecturer's rubric"}
        icon={<IconTile tone="primary"><ClipboardList /></IconTile>}
      />
      <CardBody className="space-y-3">
        {query.isLoading && (
          <>
            <Skeleton className="h-12" />
            <Skeleton className="h-12" />
            <Skeleton className="h-12" />
          </>
        )}
        {query.isError && <Notice tone="danger" title="We could not load the rubric">{errorMessage(query.error)}</Notice>}
        {query.data && criteria.length === 0 && (
          <EmptyState compact icon={ClipboardList} title="The rubric is not published yet">
            Your lecturer has not confirmed it. It will appear here.
          </EmptyState>
        )}
        {criteria.length > 0 && (
          <ul className="space-y-2">
            {criteria.map((c) => (
              <li key={c.id}>
                <details className="group rounded-[var(--r)] border border-line">
                  <summary className="flex cursor-pointer list-none items-start gap-3 px-3 py-2.5 [&::-webkit-details-marker]:hidden">
                    <span className="min-w-0 flex-1">
                      <span className="block text-[13.5px] font-medium">{c.title}</span>
                      <span className="text-[12.5px] text-fg-muted">
                        Up to <span className="num">{num(c.max_score)}</span> marks
                        {totalWeight > 0 && <> · <span className="num">{pct(c.weight, totalWeight)}</span> of the total</>}
                      </span>
                    </span>
                    <span className="mt-0.5 text-[12px] text-fg-subtle group-open:hidden">Read</span>
                    <span className="mt-0.5 hidden text-[12px] text-fg-subtle group-open:inline">Hide</span>
                  </summary>
                  <div className="space-y-2 border-t border-line px-3 py-2.5">
                    <p className="quote whitespace-pre-line text-[13.5px] text-fg">{c.descriptor}</p>
                  </div>
                </details>
              </li>
            ))}
          </ul>
        )}
      </CardBody>
    </Card>
  );
}
