"use client";

import { ArrowRight, EyeOff, Search, Users } from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody } from "@/components/ui/card";
import { Meter, Stat, StatRow } from "@/components/ui/data";
import { EmptyState, Notice, Skeleton } from "@/components/ui/feedback";
import { Input, Segmented, Select } from "@/components/ui/field";
import { TeamMark } from "@/components/ui/identity";
import { errorMessage } from "@/lib/api";
import { money, num } from "@/lib/format";
import { base, usePitches, type BrowseFilter, type PitchBrowse, type PitchBrowseCard, type Role, type SortKey } from "@/lib/queries/participant";
import { pluralize } from "@/lib/utils";

/** The pitches route refuses a longer search (q, max_length=100). */
const SEARCH_MAX = 100;

export function PitchCard({
  card,
  href,
  scaleMax,
  totalsVisible,
}: {
  card: PitchBrowseCard;
  href: string;
  /** Largest team total on the page, so the meters are comparable. */
  scaleMax: number;
  totalsVisible: boolean;
}) {
  return (
    <Card className="relative flex w-full flex-col transition-colors duration-150 focus-within:border-primary hover:border-line-strong">
      <CardBody className="flex flex-1 flex-col gap-3">
        <div className="flex items-start gap-3">
          <TeamMark name={card.display_name} code={card.code} colorIndex={card.color_index} anonymised={card.anonymised} size="md" />
          <div className="min-w-0 flex-1">
            <h3 className="truncate text-[15px] font-semibold leading-tight">
              <Link href={href} className="after:absolute after:inset-0 focus-visible:outline-none">
                {card.display_name}
              </Link>
            </h3>
            <p className="mt-0.5 line-clamp-2 text-[13px] text-fg-muted">{card.idea}</p>
          </div>
        </div>

        {(card.is_mine || card.my_investment > 0 || card.at_cap || card.low_visibility) && (
          <div className="flex flex-wrap gap-1.5">
            {card.is_mine && <Badge tone="primary">Your team</Badge>}
            {card.my_investment > 0 && <Badge tone="funding">Backed</Badge>}
            {card.at_cap && <Badge tone="warning">At cap</Badge>}
            {card.low_visibility && (
              <Badge tone="neutral" icon={<EyeOff />}>
                Low visibility
              </Badge>
            )}
          </div>
        )}

        <p className="line-clamp-3 text-[13.5px] leading-relaxed text-fg">{card.summary || "This team has not written a summary yet."}</p>

        <div className="mt-auto space-y-2 pt-1">
          {card.funding ? (
            <div>
              <Meter value={card.funding.total} max={Math.max(scaleMax, 1)} tone="funding" size="sm" label={`Funding for ${card.display_name}`} />
              <div className="mt-1.5 flex justify-between text-[12.5px]">
                <span className="num font-medium text-funding">{money(card.funding.total)}</span>
                <span className="text-fg-muted">{pluralize(card.funding.backers, "backer")}</span>
              </div>
            </div>
          ) : (
            !totalsVisible && (
              <p className="flex items-center gap-1.5 text-[12.5px] text-fg-subtle">
                <EyeOff className="size-3.5" aria-hidden /> Funding totals are hidden for now.
              </p>
            )
          )}
          {card.my_investment > 0 && (
            <p className="text-[12.5px] text-fg-muted">
              You put in <span className="num font-medium text-fg">{money(card.my_investment)}</span>
            </p>
          )}
        </div>
      </CardBody>
      <div className="flex items-center justify-between border-t border-line px-4 py-2.5 sm:px-5">
        <span className="text-[12.5px] text-fg-subtle">{card.has_video ? "Video included" : "No video yet"}</span>
        <span className="inline-flex items-center gap-1 text-[13px] font-medium text-link">
          View pitch <ArrowRight className="size-3.5" aria-hidden />
        </span>
      </div>
    </Card>
  );
}

function WalletStrip({ data }: { data: PitchBrowse }) {
  const w = data.wallet;
  if (!w) return null;
  return (
    <Card>
      <CardBody className="grid gap-5 lg:grid-cols-[1fr_minmax(260px,360px)] lg:items-center">
        <StatRow>
          <Stat label="In your wallet" value={money(w.balance)} tone="funding" />
          <Stat label="Invested" value={money(w.invested)} />
          <Stat label="Teams backed" value={`${w.distinct_teams} of ${w.min_required}`} hint={w.complete ? "Wallet complete" : undefined} />
        </StatRow>
        <div>
          <Meter value={w.distinct_teams} max={Math.max(w.min_required, 1)} tone={w.complete ? "funding" : "primary"} label="Teams backed so far" />
          <p className="mt-1.5 text-[12.5px] text-fg-muted">
            {w.complete
              ? "You have backed enough teams. Your wallet counts."
              : `Back at least ${pluralize(w.min_required, "team")} to complete your wallet. ${w.min_required - w.distinct_teams} to go.`}
          </p>
        </div>
      </CardBody>
    </Card>
  );
}

export function PitchGrid({ cid, role }: { cid: string; role: Role }) {
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<BrowseFilter>("all");
  const [sort, setSort] = useState<SortKey | "">("");

  useEffect(() => {
    const t = setTimeout(() => setQ(search.trim().slice(0, SEARCH_MAX)), 250);
    return () => clearTimeout(t);
  }, [search]);

  const query = usePitches(cid, { q, filter, sort });
  const data = query.data;

  const scaleMax = useMemo(() => Math.max(0, ...(data?.teams ?? []).map((t) => t.funding?.total ?? 0)), [data]);
  const filtering = q !== "" || filter !== "all";

  // The search and filter bar stays mounted while loading and after an error, so the viewer can change the search.
  const filters = (
    <div className="flex flex-col gap-3 lg:flex-row lg:items-center">
      <div className="lg:w-80">
        <Input
          type="search"
          placeholder="Search ideas and summaries"
          aria-label="Search pitches"
          leading={<Search />}
          maxLength={SEARCH_MAX}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>
      <Segmented
        label="Filter pitches"
        value={filter}
        onChange={setFilter}
        options={[
          { value: "all", label: "All" },
          { value: "backed", label: "Backed" },
          { value: "not_backed", label: "Not yet" },
        ]}
      />
      {data && (
        <div className="flex items-center gap-2 lg:ml-auto">
          <label htmlFor="pitch-sort" className="text-[13px] text-fg-muted">
            Sort by
          </label>
          <Select id="pitch-sort" className="w-48" value={sort || data.sort} onChange={(e) => setSort(e.target.value as SortKey)}>
            {data.sort_options.map((o) => (
              <option key={o.key} value={o.key}>
                {o.label}
              </option>
            ))}
          </Select>
        </div>
      )}
    </div>
  );

  return (
    <div className="space-y-5" aria-busy={query.isLoading || undefined}>
      {data ? <WalletStrip data={data} /> : query.isLoading ? <Skeleton className="h-24" /> : null}

      {data && !data.can_invest && data.invest_note && (
        <Notice tone="info" title="Investing is not open to you right now">
          {data.invest_note}
        </Notice>
      )}

      {filters}

      {query.isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-56" />
          ))}
        </div>
      ) : query.isError || !data ? (
        <Notice
          tone="danger"
          title="We could not load the pitches"
          action={
            <Button size="sm" variant="secondary" onClick={() => query.refetch()}>
              Try again
            </Button>
          }
        >
          {errorMessage(query.error)}
        </Notice>
      ) : (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2 text-[13px] text-fg-muted" aria-live="polite">
            <span>
              Showing <span className="num font-medium text-fg">{num(data.teams.length)}</span> of {num(data.total_teams)} teams
            </span>
            <span>{data.funding_note}</span>
          </div>
          {data.sort_note && <Notice tone="neutral">{data.sort_note}</Notice>}

          {data.teams.length === 0 ? (
            <Card>
              <EmptyState
                icon={Users}
                title={filtering ? "No pitches match" : "No pitches to show yet"}
                action={
                  filtering ? (
                    <Button
                      variant="secondary"
                      onClick={() => {
                        setSearch("");
                        setFilter("all");
                      }}
                    >
                      Clear search and filter
                    </Button>
                  ) : undefined
                }
              >
                {filtering ? "Try a different word, or show every team again." : "Pitches appear here as soon as teams write their idea."}
              </EmptyState>
            </Card>
          ) : (
            <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
              {data.teams.map((t) => (
                <li key={t.team_id} className="flex">
                  <PitchCard card={t} href={`${base(role, cid)}/teams/${t.team_id}`} scaleMax={scaleMax} totalsVisible={data.totals_visible} />
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  );
}
