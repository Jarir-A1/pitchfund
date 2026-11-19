"use client";

import { ArrowRight, History, Scale, Undo2, Wallet } from "lucide-react";
import Link from "next/link";
import { Crumbs } from "@/components/shell/crumbs";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader, IconTile } from "@/components/ui/card";
import { Meter, Stat, StatRow, TableWrap, Table, Td, Th, Tr } from "@/components/ui/data";
import { EmptyState, Notice, Skeleton } from "@/components/ui/feedback";
import { TeamMark } from "@/components/ui/identity";
import { PageHeader } from "@/components/ui/page";
import { errorMessage } from "@/lib/api";
import { dateTime, money, pct } from "@/lib/format";
import { base, useCampaign, useWallet, type MyWallet, type Role } from "@/lib/queries/participant";
import { pluralize } from "@/lib/utils";
import { useWithdraw } from "./use-withdraw";

function Completion({ w }: { w: MyWallet }) {
  return (
    <Card>
      <CardHeader
        title="Your wallet counts once you back enough teams"
        description="Spreading your money across several teams keeps the funding signal fair."
        actions={w.complete ? <Badge tone="success">Complete</Badge> : <Badge tone="warning">Not yet</Badge>}
      />
      <CardBody className="space-y-2">
        <Meter value={w.distinct_teams} max={Math.max(w.min_required, 1)} tone={w.complete ? "funding" : "primary"} label="Teams backed so far" />
        <p className="text-[13.5px] text-fg-muted">
          {w.complete ? (
            <>You have backed {pluralize(w.distinct_teams, "team")}. That meets the minimum of {w.min_required}.</>
          ) : (
            <>
              You have backed <span className="num font-medium text-fg">{w.distinct_teams}</span> of the{" "}
              <span className="num font-medium text-fg">{w.min_required}</span> teams you need. Back{" "}
              <span className="num font-medium text-fg">{w.remaining_to_complete}</span> more to complete your wallet.
            </>
          )}
        </p>
      </CardBody>
    </Card>
  );
}

export function WalletView({ cid, role }: { cid: string; role: Role }) {
  const campaign = useCampaign(cid);
  const query = useWallet(cid);
  const { withdraw, pending, pendingId } = useWithdraw(cid);
  const root = base(role, cid);
  const investor = role === "investor";
  const title = investor ? "My portfolio" : "My wallet";
  const crumbs = [{ label: campaign.data?.title ?? "Campaign" }, { label: title }];

  if (query.isLoading) {
    return (
      <div aria-busy="true">
        <Crumbs items={crumbs} />
        <Skeleton className="mb-6 h-8 w-56" />
        <Skeleton className="mb-5 h-28" />
        <Skeleton className="mb-5 h-32" />
        <Skeleton className="h-64" />
      </div>
    );
  }
  if (query.isError || !query.data) {
    return (
      <>
        <Crumbs items={crumbs} />
        <PageHeader title={title} />
        <Notice
          tone="danger"
          title={`We could not load your ${investor ? "portfolio" : "wallet"}`}
          action={
            <Button size="sm" variant="secondary" onClick={() => query.refetch()}>
              Try again
            </Button>
          }
        >
          {errorMessage(query.error)}
        </Notice>
      </>
    );
  }

  const w = query.data;
  const largest = [...w.holdings].sort((a, b) => b.amount - a.amount)[0];
  const largestShare = largest && w.invested > 0 ? largest.amount / w.invested : 0;
  const concentrated = w.holdings.length > 0 && w.invested > 0 && (largestShare > 0.5 || w.holdings.length < w.min_required);

  return (
    <div className="space-y-5">
      <Crumbs items={crumbs} />
      <PageHeader
        title={title}
        description={
          investor
            ? "Where your virtual dollars are placed, and how close each position is to the cap."
            : "Your virtual dollars, the teams you have backed, and everything you have done."
        }
        actions={
          <Button asChild icon={<ArrowRight />}>
            <Link href={`${root}/browse`}>Browse teams</Link>
          </Button>
        }
        className="mb-1"
      />

      {w.revoked && (
        <Notice tone="danger" title="Your wallet was withdrawn by the lecturer">
          You cannot invest any more. Ask your lecturer if you think this is a mistake.
        </Notice>
      )}
      {!w.can_invest && !w.revoked && w.invest_note && (
        <Notice tone="info" title="Investing is closed for now">
          {w.invest_note}
        </Notice>
      )}

      <Card>
        <CardBody>
          <StatRow>
            <Stat label={investor ? "Allocated" : "Opening balance"} value={money(w.opening)} />
            <Stat label="Invested" value={money(w.invested)} hint={w.opening ? `${pct(w.invested, w.opening)} of the total` : undefined} />
            <Stat label={investor ? "Remaining" : "In your wallet"} value={money(w.balance)} tone="funding" flashKey={w.balance} />
            <Stat label="Teams at cap" value={String(w.teams_at_cap)} hint={`Cap ${money(w.cap)} per team`} />
          </StatRow>
        </CardBody>
      </Card>

      <Completion w={w} />

      {investor && concentrated && (
        <Notice tone="warning" title="Your money is concentrated">
          {largest && largestShare > 0.5
            ? `${pct(largest.amount, w.invested)} of what you have invested is in ${largest.display_name}. `
            : `You are backing ${pluralize(w.holdings.length, "team")}. `}
          {w.holdings.length < w.min_required
            ? `Spreading across at least ${w.min_required} teams makes your wallet count and lowers your risk.`
            : "Your wallet already counts. Backing more teams would spread your risk further."}
        </Notice>
      )}
      {investor && !concentrated && w.holdings.length > 0 && (
        <Notice tone="success" title="Your positions are spread out">
          Your largest position is {pct(largest.amount, w.invested)} of what you have invested.
        </Notice>
      )}

      <Card>
        <CardHeader
          title={investor ? "Holdings" : "Where your money went"}
          description={`Each bar is your position against the ${money(w.cap)} cap for one team.`}
          icon={<IconTile tone="funding"><Wallet /></IconTile>}
        />
        {w.holdings.length === 0 ? (
          <EmptyState
            icon={Wallet}
            title="You have not backed a team yet"
            action={
              <Button asChild>
                <Link href={`${root}/browse`}>Browse teams</Link>
              </Button>
            }
          >
            Read a few pitches, then put some of your virtual dollars into the ones you believe in.
          </EmptyState>
        ) : (
          <ul className="divide-y divide-line">
            {w.holdings.map((h) => (
              <li key={h.team_id} className="grid gap-3 px-4 py-3.5 sm:grid-cols-[minmax(0,1fr)_minmax(180px,260px)] sm:items-center sm:px-5">
                <div className="flex min-w-0 items-center gap-3">
                  <TeamMark name={h.display_name} code={h.code} colorIndex={h.color_index} anonymised={campaign.data?.anonymised_display} />
                  <div className="min-w-0">
                    {h.listed ? (
                      <Link href={`${root}/teams/${h.team_id}`} className="block truncate text-[14px] font-medium hover:underline">
                        {h.display_name}
                      </Link>
                    ) : (
                      <span className="block truncate text-[14px] font-medium">{h.display_name}</span>
                    )}
                    <p className="truncate text-[12.5px] text-fg-muted">{h.listed ? h.idea : "No longer listed"}</p>
                  </div>
                </div>
                <div>
                  <Meter value={h.amount} max={Math.max(w.cap, 1)} tone={h.at_cap ? "warning" : "funding"} size="sm" label={`Your position in ${h.display_name}`} />
                  <div className="mt-1.5 flex items-center justify-between text-[12.5px]">
                    <span className="num font-medium">{money(h.amount)}</span>
                    <span className="text-fg-muted">{h.at_cap ? "At cap" : `${money(h.cap_left)} room left`}</span>
                  </div>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card>
        <CardHeader
          title="History"
          description="Newest first. Click a team to open its pitch."
          icon={<IconTile><History /></IconTile>}
        />
        {w.entries.length === 0 ? (
          <EmptyState compact title="Nothing here yet">Your investments and withdrawals will be listed here.</EmptyState>
        ) : (
          <TableWrap>
            <Table>
              <thead>
                <tr>
                  <Th>When</Th>
                  <Th>Team</Th>
                  <Th>What happened</Th>
                  <Th numeric>Amount</Th>
                  <Th>
                    <span className="sr-only">Actions</span>
                  </Th>
                </tr>
              </thead>
              <tbody>
                {w.entries.map((e) => {
                  const reversal = e.entry_type === "REVERSAL";
                  return (
                    <Tr key={e.id}>
                      <Td className="whitespace-nowrap text-fg-muted">{dateTime(e.created_at)}</Td>
                      <Td>
                        {e.listed ? (
                          <Link href={`${root}/teams/${e.team_id}`} className="font-medium hover:underline">
                            {e.display_name}
                          </Link>
                        ) : (
                          <span className="font-medium">{e.display_name}</span>
                        )}
                      </Td>
                      <Td>
                        {reversal ? (
                          <Badge>{e.note ? "Refunded" : "Withdrawn"}</Badge>
                        ) : e.reversed ? (
                          <Badge tone="neutral">Invested, then withdrawn</Badge>
                        ) : (
                          <Badge tone="funding">Invested</Badge>
                        )}
                        {e.note && <span className="ml-2 text-[12.5px] text-fg-muted">{e.note}</span>}
                      </Td>
                      <Td numeric className={reversal ? "text-fg-muted" : "text-funding"}>
                        {reversal ? `+${money(Math.abs(e.amount))}` : `-${money(Math.abs(e.amount))}`}
                      </Td>
                      <Td className="text-right">
                        {e.can_withdraw && (
                          <Button
                            size="sm"
                            variant="secondary"
                            icon={<Undo2 />}
                            loading={pending && pendingId === e.id}
                            disabled={pending}
                            onClick={() => withdraw({ id: e.id, display_name: e.display_name, amount: e.amount })}
                          >
                            Withdraw
                          </Button>
                        )}
                      </Td>
                    </Tr>
                  );
                })}
              </tbody>
            </Table>
          </TableWrap>
        )}
      </Card>

      {investor && (
        <Notice tone="info" icon={Scale} title="Why the cap exists">
          No one can put more than {money(w.cap)} into a single team. The cap stops one backer from deciding the result alone, and it keeps the
          funding signal a fair measure of what many people believe.
        </Notice>
      )}
    </div>
  );
}
