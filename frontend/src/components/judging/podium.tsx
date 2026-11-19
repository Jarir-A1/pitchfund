import { Coins, Trophy } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { money, num } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { ResultsOut } from "@/lib/queries/judging";

type Entry = ResultsOut["podium"][number];

const STYLE: Record<string, { label: string; height: string; box: string; badge: "award" | "silver" | "bronze" }> = {
  "1st": { label: "1st place", height: "min-h-[148px]", box: "border-award-line bg-award-soft", badge: "award" },
  "2nd": { label: "2nd place", height: "min-h-[120px]", box: "border-line bg-silver-soft", badge: "silver" },
  "3rd": { label: "3rd place", height: "min-h-[104px]", box: "border-line bg-bronze-soft", badge: "bronze" },
};

function Step({ entry }: { entry: Entry }) {
  const s = STYLE[entry.award];
  return (
    <li className={cn("flex flex-col justify-end rounded-[var(--r-lg)] border p-4", s.height, s.box)}>
      <Badge tone={s.badge} icon={<Trophy />} className="self-start">
        {s.label}
      </Badge>
      <p className="mt-2 text-[15px] font-semibold leading-snug">{entry.display_name}</p>
      <p className="num mt-0.5 text-[12.5px] text-fg-muted">
        {entry.composite_score !== null && entry.composite_score !== undefined ? `Score ${num(entry.composite_score * 100, 1)}` : null}
        {entry.funding_total !== null && entry.funding_total !== undefined ? `${entry.composite_score != null ? " · " : ""}${money(entry.funding_total)} raised` : null}
      </p>
    </li>
  );
}

/** Published podium: 2nd, 1st, 3rd (left to right) and the funding prize beside it. */
export function Podium({ podium }: { podium: ResultsOut["podium"] }) {
  const by = (a: string) => podium.find((p) => p.award === a);
  const order = ["2nd", "1st", "3rd"].map(by).filter(Boolean) as Entry[];
  const prize = by("funding_prize");
  return (
    <Card>
      <CardHeader icon={<Trophy className="size-4 text-award" />} title="Published awards" description="This is what students and investors see." />
      <CardBody className="space-y-4">
        {order.length === 0 ? (
          <p className="text-[13.5px] text-fg-muted">No awards were given.</p>
        ) : (
          <ol className="grid grid-cols-1 items-end gap-3 sm:grid-cols-3" aria-label="Podium">
            {order.map((e) => (
              <Step key={e.award} entry={e} />
            ))}
          </ol>
        )}
        {prize && (
          <div className="flex items-center gap-3 rounded-[var(--r-lg)] border border-funding-line bg-funding-soft px-4 py-3">
            <Coins className="size-5 text-funding" aria-hidden />
            <div className="min-w-0">
              <div className="text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">Funding prize</div>
              <div className="text-[14.5px] font-semibold">{prize.display_name}</div>
            </div>
            {prize.funding_total != null && <span className="num ml-auto text-[14px] font-semibold text-funding">{money(prize.funding_total)}</span>}
          </div>
        )}
      </CardBody>
    </Card>
  );
}
