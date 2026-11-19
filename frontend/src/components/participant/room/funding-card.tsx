"use client";

import { EyeOff, TrendingUp } from "lucide-react";
import { Card, CardBody, CardHeader, IconTile } from "@/components/ui/card";
import { KeyValue, Stat } from "@/components/ui/data";
import { Notice, Skeleton } from "@/components/ui/feedback";
import { errorMessage } from "@/lib/api";
import { money, num, relative } from "@/lib/format";
import { usePitch } from "@/lib/queries/participant";

/** Funding for the student's own team, honouring the campaign's visibility rules (FR17, FR18). */
export function FundingCard({ tid }: { tid: string }) {
  const query = usePitch(tid);
  const p = query.data;
  return (
    <Card>
      <CardHeader title="Funding" description="Updates the moment somebody backs you." icon={<IconTile tone="funding"><TrendingUp /></IconTile>} />
      <CardBody className="space-y-4">
        {query.isLoading && <Skeleton className="h-16" />}
        {query.isError && <Notice tone="danger" title="We could not load funding">{errorMessage(query.error)}</Notice>}
        {p && (
          <>
            {p.totals_visible && p.funding ? (
              <div className="grid grid-cols-2 gap-4">
                <Stat label="Raised" value={money(p.funding.total)} tone="funding" flashKey={p.funding.total} />
                <Stat label="Backers" value={num(p.funding.backers)} flashKey={p.funding.backers} />
              </div>
            ) : (
              <Notice tone="neutral" icon={EyeOff} title="Funding totals are hidden">
                {p.funding_note}
              </Notice>
            )}
            {p.totals_visible && <p className="text-[12.5px] text-fg-subtle">{p.funding_note}</p>}
            {p.backers_visible && p.backers && p.backers.length > 0 && (
              <div>
                <h3 className="mb-2 text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">Backers</h3>
                <KeyValue
                  dense
                  items={p.backers.map((b) => ({
                    label: (
                      <span>
                        {b.name} {b.last_at && <span className="text-fg-subtle">· {relative(b.last_at)}</span>}
                      </span>
                    ),
                    value: <span className="num font-medium">{money(b.amount)}</span>,
                  }))}
                />
              </div>
            )}
            {p.backers_visible && p.backers && p.backers.length === 0 && p.totals_visible && (
              <p className="text-[13px] text-fg-muted">Nobody has backed your team yet.</p>
            )}
            {!p.backers_visible && p.totals_visible && (p.funding?.backers ?? 0) > 0 && (
              <p className="text-[12.5px] text-fg-muted">Backers stay anonymous in this campaign. You see how many, not who.</p>
            )}
          </>
        )}
      </CardBody>
    </Card>
  );
}
