import { ShieldCheck } from "lucide-react";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Stat } from "@/components/ui/data";
import { Notice } from "@/components/ui/feedback";
import { num } from "@/lib/format";
import type { JudgingOverview } from "@/lib/queries/judging";

export function TrustCard({ trust }: { trust: NonNullable<JudgingOverview["trust"]> }) {
  return (
    <Card>
      <CardHeader
        icon={<ShieldCheck className="size-4 text-success" />}
        title="Trust checks"
        description="How well the AI's quotations held up when the database re-checked them."
      />
      <CardBody className="space-y-4">
        <div className="grid grid-cols-2 gap-x-4 gap-y-4">
          <Stat size="sm" label="Passed first time" value={trust.first_attempt_pass_rate === null ? "—" : `${num(trust.first_attempt_pass_rate * 100)}%`} hint="Quotes that matched on the first attempt" />
          <Stat size="sm" label="Verified" value={num(trust.verified)} tone="funding" hint="Scores with matching quotes" />
          <Stat size="sm" label="Escalated" value={num(trust.escalated)} tone={trust.escalated ? "danger" : "default"} hint={`${num(trust.unresolved_escalations)} still to mark`} />
          <Stat size="sm" label="Citations checked" value={num(trust.citations_checked)} hint={`${num(trust.total_attempts)} attempts in total`} />
        </div>
        {trust.unresolved_escalations > 0 && (
          <Notice tone="warning" title="Some criteria need your mark">
            The AI could not find a verifiable quotation for {trust.unresolved_escalations} {trust.unresolved_escalations === 1 ? "criterion" : "criteria"}. Open a team and use Mark manually before you publish.
          </Notice>
        )}
      </CardBody>
    </Card>
  );
}
