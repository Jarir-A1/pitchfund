"use client";

import { ArrowLeft, BookOpen, Coins, ExternalLink, FileText, Presentation, TrendingUp, Undo2, Video } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Crumbs } from "@/components/shell/crumbs";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader, IconTile } from "@/components/ui/card";
import { CapMeter, KeyValue, Stat } from "@/components/ui/data";
import { Drawer } from "@/components/ui/dialog";
import { Notice, Skeleton } from "@/components/ui/feedback";
import { TeamMark } from "@/components/ui/identity";
import { PageHeader, Split } from "@/components/ui/page";
import { errorMessage } from "@/lib/api";
import { money, num, relative } from "@/lib/format";
import { base, useCampaign, usePitch, useProposal, useWallet, type PitchPageData, type Role } from "@/lib/queries/participant";
import { pluralize } from "@/lib/utils";
import { InvestDialog } from "./invest-dialog";
import { useWithdraw } from "./use-withdraw";

function ProposalDrawer({ tid, open, onOpenChange }: { tid: string; open: boolean; onOpenChange: (o: boolean) => void }) {
  const proposal = useProposal(tid, open);
  return (
    <Drawer
      open={open}
      onOpenChange={onOpenChange}
      title="Full proposal"
      description={proposal.data ? `${proposal.data.display_name}, version ${proposal.data.version_no}, ${num(proposal.data.word_count)} words` : undefined}
      icon={<FileText className="size-4 text-fg-muted" />}
    >
      {proposal.isLoading && (
        <div className="space-y-2" aria-busy="true">
          {Array.from({ length: 8 }).map((_, i) => (
            <Skeleton key={i} className="h-4 w-full" />
          ))}
        </div>
      )}
      {proposal.isError && (
        <Notice tone="danger" title="We could not open the proposal">
          {errorMessage(proposal.error)}
        </Notice>
      )}
      {proposal.data && (
        <>
          <p className="mb-3 text-[12.5px] text-fg-subtle">This is the text the AI Judge reads. Layout and images are left out.</p>
          <div className="whitespace-pre-wrap text-[13.5px] leading-relaxed text-fg">{proposal.data.text}</div>
        </>
      )}
    </Drawer>
  );
}

function PositionCard({ cid, pitch }: { cid: string; pitch: PitchPageData }) {
  const position = pitch.position!;
  const { withdraw, pending, pendingId } = useWithdraw(cid);
  const wallet = useWallet(cid);
  const entries = (wallet.data?.entries ?? []).filter((e) => e.team_id === pitch.team_id && e.entry_type === "INVEST" && e.can_withdraw && !e.reversed);

  return (
    <Card>
      <CardHeader title="Your position" icon={<IconTile tone="funding"><Coins /></IconTile>} />
      <CardBody className="space-y-4">
        <div className="grid grid-cols-2 gap-4">
          <Stat size="sm" label="You put in" value={money(position.invested)} tone={position.invested > 0 ? "funding" : "default"} />
          <Stat size="sm" label="Wallet left" value={money(position.wallet_left)} />
        </div>
        <div>
          <div className="mb-1.5 flex justify-between text-[12px] text-fg-muted">
            <span>Your share of the cap</span>
            <span className="num">
              {money(position.invested)} of {money(position.cap)}
            </span>
          </div>
          <CapMeter current={position.invested} cap={position.cap} />
        </div>
        {entries.length > 0 && (
          <div>
            <h3 className="mb-1.5 text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">Withdraw an investment</h3>
            <ul className="divide-y divide-line rounded-[var(--r)] border border-line">
              {entries.map((e) => (
                <li key={e.id} className="flex items-center justify-between gap-3 px-3 py-2 text-[13px]">
                  <span>
                    <span className="num font-medium">{money(e.amount)}</span>
                    <span className="ml-2 text-fg-subtle">{relative(e.created_at)}</span>
                  </span>
                  <Button
                    size="sm"
                    variant="secondary"
                    icon={<Undo2 />}
                    loading={pending && pendingId === e.id}
                    disabled={pending}
                    onClick={() => withdraw({ id: e.id, display_name: pitch.display_name, amount: e.amount })}
                  >
                    Withdraw
                  </Button>
                </li>
              ))}
            </ul>
          </div>
        )}
      </CardBody>
    </Card>
  );
}

export function PitchPage({ cid, tid, role }: { cid: string; tid: string; role: Role }) {
  const campaign = useCampaign(cid);
  const query = usePitch(tid);
  const [investOpen, setInvestOpen] = useState(false);
  const [proposalOpen, setProposalOpen] = useState(false);
  const root = base(role, cid);

  if (query.isLoading) {
    return (
      <div aria-busy="true">
        <Crumbs items={[{ label: "Browse teams", href: `${root}/browse` }, { label: "Pitch" }]} />
        <Skeleton className="mb-2 h-7 w-72" />
        <Skeleton className="mb-6 h-4 w-96 max-w-full" />
        <div className="grid gap-5 lg:grid-cols-[1fr_340px]">
          <Skeleton className="h-72" />
          <Skeleton className="h-72" />
        </div>
      </div>
    );
  }
  if (query.isError || !query.data) {
    return (
      <>
        <Crumbs items={[{ label: "Browse teams", href: `${root}/browse` }, { label: "Pitch" }]} />
        <Notice
          tone="danger"
          title="We could not open this pitch"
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

  const p = query.data;
  const position = p.position;
  const canInvest = !!position?.can_invest;
  const status = campaign.data?.status ?? p.campaign_status;

  const main = (
    <>
      <Card>
        <CardHeader title="About this idea" />
        <CardBody className="space-y-4">
          {p.summary ? (
            <p className="whitespace-pre-wrap text-[14px] leading-relaxed text-fg">{p.summary}</p>
          ) : (
            <p className="text-[13.5px] text-fg-muted">This team has not written a summary yet.</p>
          )}
          {p.highlights.length > 0 && (
            <div>
              <h3 className="mb-2 text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">Highlights</h3>
              <ul className="space-y-2">
                {p.highlights.map((h, i) => (
                  <li key={i} className="flex gap-2.5 text-[13.5px] leading-relaxed">
                    <span className="num mt-px inline-flex size-5 shrink-0 items-center justify-center rounded-full bg-surface-3 text-[11.5px] font-medium text-fg-muted">
                      {i + 1}
                    </span>
                    <span>{h}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </CardBody>
      </Card>

      <Card>
        <CardHeader title="Pitch materials" icon={<IconTile><Video /></IconTile>} />
        <CardBody className="space-y-4">
          {p.embed_url ? (
            <div className="aspect-video w-full overflow-hidden rounded-[var(--r)] border border-line bg-sunken">
              <iframe
                src={p.embed_url}
                title={`Pitch video from ${p.display_name}`}
                className="size-full"
                loading="lazy"
                allow="accelerometer; encrypted-media; gyroscope; picture-in-picture; fullscreen"
                allowFullScreen
                referrerPolicy="strict-origin-when-cross-origin"
              />
            </div>
          ) : p.video_url ? (
            <Button asChild variant="secondary" icon={<ExternalLink />}>
              <a href={p.video_url} target="_blank" rel="noopener noreferrer">
                Watch the pitch video
              </a>
            </Button>
          ) : (
            <p className="text-[13.5px] text-fg-muted">This team has not added a video.</p>
          )}

          <div className="flex flex-wrap gap-2">
            {p.proposal_available ? (
              <Button variant="secondary" icon={<BookOpen />} onClick={() => setProposalOpen(true)}>
                Read the full proposal
              </Button>
            ) : null}
            {p.slides_available && p.submission_id && (
              <Button asChild variant="secondary" icon={<Presentation />}>
                <a href={`/api/files/submission/${p.submission_id}/slides`} target="_blank" rel="noopener noreferrer">
                  Open the slides
                </a>
              </Button>
            )}
          </div>
          {!p.proposal_available && p.proposal_note && <p className="text-[13px] text-fg-muted">{p.proposal_note}</p>}
          {p.proposal_available && (
            <p className="text-[12.5px] text-fg-subtle">
              Version {p.proposal_version}, {num(p.proposal_word_count)} words.
            </p>
          )}
        </CardBody>
      </Card>

      {p.members ? (
        <Card>
          <CardHeader title="Team members" />
          <CardBody>
            <ul className="divide-y divide-line">
              {p.members.map((m) => (
                <li key={m.name} className="flex items-center justify-between gap-3 py-2 text-[13.5px] first:pt-0 last:pb-0">
                  <span className="font-medium">{m.name}</span>
                  <span className="flex items-center gap-2 text-fg-muted">
                    {m.is_lead && <Badge>Lead</Badge>}
                    {m.email && <span className="hidden sm:inline">{m.email}</span>}
                  </span>
                </li>
              ))}
            </ul>
          </CardBody>
        </Card>
      ) : (
        <Notice tone="neutral" title="Team members are hidden">
          Names are kept private in this campaign so pitches are judged on their ideas.
        </Notice>
      )}
    </>
  );

  const aside = (
    <>
      <Card>
        <CardHeader title="Funding" icon={<IconTile tone="funding"><TrendingUp /></IconTile>} />
        <CardBody className="space-y-4">
          {p.totals_visible && p.funding ? (
            <div className="grid grid-cols-2 gap-4">
              <Stat label="Raised" value={money(p.funding.total)} tone="funding" flashKey={p.funding.total} />
              <Stat label="Backers" value={num(p.funding.backers)} flashKey={p.funding.backers} />
            </div>
          ) : (
            <p className="text-[13.5px] text-fg-muted">Funding totals are hidden for now.</p>
          )}
          <p className="text-[12.5px] text-fg-subtle">{p.funding_note}</p>

          {p.is_mine ? (
            <Notice tone="primary" title="This is your team's pitch">
              You cannot invest in your own team. {role === "student" && "Edit the pitch from your project room."}
            </Notice>
          ) : position ? (
            canInvest ? (
              <Button block icon={<Coins />} onClick={() => setInvestOpen(true)}>
                {position.invested > 0 ? "Add to your investment" : "Invest in this team"}
              </Button>
            ) : (
              <Notice tone={position.reason_code === "CAP_REACHED" ? "warning" : "neutral"} title="You cannot invest right now">
                {position.reason ?? "Investing is not open."}
              </Notice>
            )
          ) : null}
        </CardBody>
      </Card>

      {position && !p.is_mine && <PositionCard cid={cid} pitch={p} />}

      {p.backers_visible && p.backers && (
        <Card>
          <CardHeader title="Who backed this team" description={pluralize(p.backers.length, "backer")} />
          <CardBody>
            {p.backers.length === 0 ? (
              <p className="text-[13.5px] text-fg-muted">Nobody has backed this team yet.</p>
            ) : (
              <KeyValue
                dense
                items={p.backers.map((b) => ({
                  label: (
                    <span>
                      {b.name} <span className="text-fg-subtle">({b.kind})</span>
                    </span>
                  ),
                  value: <span className="num font-medium">{money(b.amount)}</span>,
                }))}
              />
            )}
          </CardBody>
        </Card>
      )}

      {p.low_visibility && p.is_mine && (
        <Notice tone="warning" title="Low visibility is on">
          External investors do not see your pitch. Classmates and your lecturer still do.
          {campaign.data?.external_investors_enabled === false &&
            " This campaign has no external investors, so this only matters if your lecturer invites them."}
        </Notice>
      )}
    </>
  );

  return (
    <div>
      <Crumbs items={[{ label: "Browse teams", href: `${root}/browse` }, { label: p.display_name }]} />
      <div className="mb-4">
        <Button asChild variant="ghost" size="sm" icon={<ArrowLeft />} className="-ml-2.5">
          <Link href={`${root}/browse`}>All teams</Link>
        </Button>
      </div>
      <PageHeader
        eyebrow={
          <>
            <Badge tone={status === "funding" ? "funding" : "neutral"} live={status === "funding"}>
              {status === "funding" ? "Funding open" : (campaign.data?.status_label ?? status)}
            </Badge>
            {p.is_mine && <Badge tone="primary">Your team</Badge>}
          </>
        }
        title={
          <span className="flex items-center gap-3">
            <TeamMark name={p.display_name} code={p.code} colorIndex={p.color_index} anonymised={p.anonymised} size="lg" />
            <span className="min-w-0">{p.display_name}</span>
          </span>
        }
        description={p.idea}
      />
      <Split main={main} aside={aside} reverseOnMobile />
      <ProposalDrawer tid={tid} open={proposalOpen} onOpenChange={setProposalOpen} />
      {position && <InvestDialog open={investOpen} onOpenChange={setInvestOpen} cid={cid} pitch={p} />}
    </div>
  );
}
