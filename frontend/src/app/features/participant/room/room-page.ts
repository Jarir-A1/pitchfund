import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, input, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { LucideArrowRight, LucideUsers } from '@lucide/angular';
import { errorMessage } from '../../../core/api';
import { closingState, money, num } from '../../../core/format';
import { injectPitch, injectRoom, injectSubmission, type CampaignDetail, type SubmissionView, type TeamRoom } from '../../../core/queries/participant';
import { pluralize } from '../../../core/utils';
import { injectCrumbs } from '../../../shell/shell-state';
import { Badge, StatusBadge } from '../../../ui/badge';
import { Button } from '../../../ui/button';
import { Card, CardBody } from '../../../ui/card';
import { Stat, StatRow } from '../../../ui/data';
import { EmptyState, Notice, Skeleton, type NoticeTone } from '../../../ui/feedback';
import { TeamMark } from '../../../ui/identity';
import { PageHeader, Split } from '../../../ui/page';
import { injectParticipantCampaign } from '../campaign-layout';
import { CoachPanel } from './coach-panel';
import { PitchEditor } from './pitch-editor';
import { FundingCard, LifecycleTimeline, RoomRubricCard, TeamCard } from './side-cards';
import { SubmissionCard } from './submission-card';

/** One sentence that says what the team should do now. */
function nextStep(campaign: CampaignDetail, room: TeamRoom, sub: SubmissionView | undefined): { title: string; text: string; tone: NoticeTone } {
  const proposal = sub?.current?.proposal ?? null;
  const status = campaign.status;
  if (status === 'draft') return { tone: 'neutral', title: 'Your lecturer is still setting up', text: 'You will be able to upload your work when the campaign opens.' };
  if (status === 'open' || status === 'funding') {
    if (!proposal) return { tone: 'primary', title: 'Upload your proposal', text: 'The Pitch Coach and the AI Judge both read it. You can replace it as often as you like.' };
    if (proposal.status === 'processing') return { tone: 'info', title: 'We are checking your proposal', text: 'This takes a moment. The page updates by itself.' };
    if (proposal.status === 'failed') return { tone: 'warning', title: 'Your proposal could not be read', text: proposal.error ?? 'Upload it again, or export it as a PDF.' };
    if (!room.pitch.summary.trim()) return { tone: 'primary', title: 'Write your pitch card', text: 'Investors read your idea and summary before anything else.' };
    if (!sub?.current?.video) return { tone: 'primary', title: 'Add a video link', text: 'A short video helps backers understand your idea quickly.' };
    if (status === 'open') {
      return { tone: 'success', title: 'You are ready for funding', text: 'Run the Pitch Coach on your draft, then wait for the funding window. You can still improve your work.' };
    }
    return { tone: 'success', title: 'Funding is open', text: 'Back other teams with your virtual dollars, and keep polishing your pitch.' };
  }
  if (status === 'locked') return { tone: 'neutral', title: 'Your submission is locked', text: 'The AI Judge is reading the proposals. Nothing more to do right now.' };
  if (status === 'review') return { tone: 'neutral', title: 'Your lecturer is reviewing', text: 'They are checking the evidence behind every score.' };
  if (status === 'archived' && !campaign.timeline.published_at) {
    return { tone: 'neutral', title: 'The campaign is archived', text: 'This campaign was closed without published results.' };
  }
  return { tone: 'success', title: 'Results are out', text: 'Open the results page to see your scorecard.' };
}

@Component({
  selector: 'pf-student-room-page',
  imports: [
    RouterLink,
    Badge,
    StatusBadge,
    Button,
    Card,
    CardBody,
    Stat,
    StatRow,
    EmptyState,
    Notice,
    Skeleton,
    TeamMark,
    PageHeader,
    Split,
    SubmissionCard,
    PitchEditor,
    CoachPanel,
    FundingCard,
    LifecycleTimeline,
    RoomRubricCard,
    TeamCard,
    LucideArrowRight,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (campaign.isLoading() || (tid() && room.isLoading())) {
      <div aria-busy="true">
        <pf-skeleton class="mb-2 h-8 w-72" />
        <pf-skeleton class="mb-6 h-4 w-96 max-w-full" />
        <pf-skeleton class="mb-5 h-24" />
        <div class="grid gap-5 lg:grid-cols-[1fr_340px]">
          <pf-skeleton class="h-96" />
          <pf-skeleton class="h-96" />
        </div>
      </div>
    } @else if (campaign.data() && !tid()) {
      <pf-page-header title="Project room" />
      <pf-card>
        <pf-empty-state [icon]="usersIcon" title="You are not in a team yet">
          Ask a teammate for the join code, or ask your lecturer to add you.
          <a action pfButton routerLink="/student" [queryParams]="{ join: 1 }">Join a team</a>
        </pf-empty-state>
      </pf-card>
    } @else if (campaign.data() && room.data()) {
      @let c = campaign.data()!;
      @let r = room.data()!;
      <pf-page-header [description]="r.pitch.idea || 'Write your idea in one line on the pitch card below.'">
        <pf-status-badge eyebrow [status]="c.status" />
        <pf-badge eyebrow tone="outline">{{ r.code }}</pf-badge>
        <span titleExtra class="flex items-center gap-3">
          <pf-team-mark [name]="r.name" [code]="r.code" [colorIndex]="r.color_index" size="lg" />
          <span class="min-w-0">{{ r.name }}</span>
        </span>
        <a actions pfButton variant="secondary" [routerLink]="'/student/c/' + cid() + '/browse'"><svg lucideArrowRight></svg>Browse teams</a>
      </pf-page-header>

      <pf-card class="mb-5">
        <pf-card-body>
          <pf-stat-row>
            <pf-stat label="Raised" [amount]="funding() ? funding()!.total : undefined" [value]="funding() ? null : 'Hidden'" [tone]="funding() ? 'funding' : 'default'" [flashKey]="funding()?.total" />
            <pf-stat label="Backers" [value]="funding() ? num(funding()!.backers) : 'Hidden'" [flashKey]="funding()?.backers" />
            <pf-stat label="Submitted" [value]="slots() + ' of 3'" hint="Proposal, slides, video" />
            <pf-stat [label]="closing().label" [value]="closing().value" [hint]="c.closes_at ? null : 'No closing date'" />
            <pf-stat size="sm" label="Campaign" [hint]="c.lecturer_name + ', ' + members()">
              <span value class="text-[15px]">{{ c.title }}</span>
            </pf-stat>
          </pf-stat-row>
        </pf-card-body>
      </pf-card>

      <pf-notice [tone]="step().tone" [title]="step().title" class="mb-5">{{ step().text }}</pf-notice>

      <pf-split>
        <ng-container main>
          <pf-submission-card [tid]="r.team_id" [canUpload]="r.permissions.can_upload" />
          <pf-pitch-editor [room]="r" />
          <pf-coach-panel [tid]="r.team_id" [canUse]="r.permissions.can_use_coach" />
        </ng-container>
        <ng-container aside>
          <pf-funding-card [tid]="r.team_id" />
          <pf-lifecycle-timeline [campaign]="c" />
          <pf-room-rubric-card [cid]="cid()" />
          <pf-team-card [room]="r" />
        </ng-container>
      </pf-split>
    } @else {
      <pf-notice tone="danger" title="We could not open your project room">
        {{ errorMessage(room.error() ?? campaign.error()) }}
        <button action pfButton size="sm" variant="secondary" (click)="room.isError() ? room.refetch() : campaign.refetch()">Try again</button>
      </pf-notice>
    }
  `,
})
export class StudentRoomPage {
  readonly cid = input.required<string>();
  protected readonly money = money;
  protected readonly num = num;
  protected readonly errorMessage = errorMessage;
  protected readonly usersIcon = LucideUsers;
  protected readonly campaign = injectParticipantCampaign(this.cid);
  protected readonly tid = computed(() => this.campaign.data()?.viewer.team_id ?? null);
  protected readonly room = injectRoom(this.tid);
  protected readonly sub = injectSubmission(this.tid);
  private readonly pitch = injectPitch(this.tid);

  protected readonly slots = computed(() => {
    const c = this.sub.data()?.current;
    return [c?.proposal, c?.slides, c?.video].filter(Boolean).length;
  });
  protected readonly funding = computed(() => {
    const p = this.pitch.data();
    return p?.totals_visible ? p.funding : null;
  });
  protected readonly step = computed(() => {
    const c = this.campaign.data();
    const r = this.room.data();
    return c && r ? nextStep(c, r, this.sub.data()) : { tone: 'neutral' as NoticeTone, title: '', text: '' };
  });
  /** Ticks every minute, so "Closes today" turns into "Closed" at the close time without a reload. */
  private readonly now = signal(new Date());
  protected readonly closing = computed(() => {
    const c = this.campaign.data();
    return closingState(c?.closes_at, c?.days_left, this.now());
  });
  protected readonly members = computed(() => pluralize(this.room.data()?.members.length ?? 0, 'member'));

  constructor() {
    const tick = setInterval(() => this.now.set(new Date()), 60_000);
    inject(DestroyRef).onDestroy(() => clearInterval(tick));
    injectCrumbs(() => [{ label: this.campaign.data()?.title ?? 'Campaign' }, { label: 'Project room' }]);
  }
}
