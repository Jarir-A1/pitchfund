import { ChangeDetectionStrategy, Component, booleanAttribute, computed, inject, input, signal } from '@angular/core';
import { injectMutation, injectQuery } from '@tanstack/angular-query';
import {
  LucideDatabase,
  LucideHardDrive,
  LucideInbox,
  LucideListChecks,
  LucideMail,
  LucidePlug,
  LucideRefreshCw,
  LucideScale,
  LucideServer,
} from '@lucide/angular';
import { Api, errorMessage } from '../../core/api';
import type { components } from '../../core/api-types';
import { ClipboardService } from '../../core/clipboard';
import { dateTime, num } from '../../core/format';
import { accountKeys, type SystemStatus } from '../../core/queries/account';
import { injectCrumbs } from '../../shell/shell-state';
import { Badge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody, CardHeader, IconTile } from '../../ui/card';
import { KV } from '../../ui/data';
import { Notice, Skeleton } from '../../ui/feedback';
import { PageHeader } from '../../ui/page';

type AIRole = components['schemas']['AIRoleOut'];
type TestOut = components['schemas']['AIConnectionTestOut'];
type Outbox = components['schemas']['OutboxOut'];

const ERROR_KIND: Record<string, string> = {
  unavailable: 'The provider could not be reached.',
  config: 'The configuration is incomplete.',
  output: 'The model answered in an unexpected format.',
  timeout: 'The model took too long to answer.',
  unexpected: 'Something unexpected went wrong.',
};

@Component({
  selector: 'pf-ok',
  imports: [Badge],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'contents' },
  template: `
    @if (ok()) {
      <pf-badge tone="success" dot>{{ yes() }}</pf-badge>
    } @else {
      <pf-badge tone="danger" dot>{{ no() }}</pf-badge>
    }
  `,
})
export class Ok {
  readonly ok = input(false, { transform: booleanAttribute });
  readonly yes = input('Working');
  readonly no = input('Problem');
}

@Component({
  selector: 'pf-ai-role-card',
  imports: [Card, CardHeader, CardBody, IconTile, Badge, Button, ...KV, LucideListChecks, LucideScale, LucidePlug],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @let c = cfg();
    <pf-card>
      <pf-card-header
        [title]="isCoach() ? 'Pitch Coach model' : 'AI Judge model'"
        [description]="isCoach() ? 'Gives hints to teams while they draft.' : 'Scores proposals against the rubric with quotes.'"
      >
        <pf-icon-tile icon tone="ai">
          @if (isCoach()) {
            <svg lucideListChecks></svg>
          } @else {
            <svg lucideScale></svg>
          }
        </pf-icon-tile>
        @if (c.provider === 'offline') {
          <pf-badge actions tone="neutral">No key needed</pf-badge>
        } @else if (c.has_key) {
          <pf-badge actions tone="success">Key set</pf-badge>
        } @else {
          <pf-badge actions tone="danger">No key</pf-badge>
        }
      </pf-card-header>
      <pf-card-body class="space-y-4">
        <dl pfKv dense>
          <div pfKvItem label="Provider">{{ c.provider }}</div>
          <div pfKvItem label="Model"><span class="font-mono text-[12.5px]">{{ c.model }}</span></div>
          @if (c.fallback_model) {
            <div pfKvItem label="Fallback model"><span class="font-mono text-[12.5px]">{{ c.fallback_model }}</span></div>
          }
          <div pfKvItem label="Model family">{{ c.family }}</div>
          @if (c.effort) {
            <div pfKvItem label="Effort">{{ c.effort }}</div>
          }
          <div pfKvItem label="Parallel calls"><span class="num">{{ c.concurrency }}</span></div>
        </dl>
        <div class="flex flex-wrap items-center gap-3 border-t border-line pt-4">
          <button pfButton variant="secondary" size="sm" [loading]="test.isPending()" (click)="test.mutate()"><svg lucidePlug></svg>Test connection</button>
          <span aria-live="polite" class="min-w-0 text-[13px]">
            @if (test.isError()) {
              <span class="text-danger">{{ testError() }}</span>
            } @else if (result(); as r) {
              @if (r.ok) {
                <span class="text-success"
                  >Connected{{ r.latency_ms !== null && r.latency_ms !== undefined ? ' in ' + num(r.latency_ms) + ' ms' : '' }}.</span
                >
                @if (r.note) {
                  <span class="text-fg-muted"> {{ r.note }}</span>
                }
              } @else {
                <span class="text-danger">Failed{{ r.error_kind ? '. ' + (errorKind[r.error_kind] ?? '') : '.' }} {{ r.error }}</span>
              }
            } @else {
              <span class="text-fg-subtle">Sends one tiny request. No student data is used.</span>
            }
          </span>
        </div>
      </pf-card-body>
    </pf-card>
  `,
})
export class AIRoleCard {
  private readonly api = inject(Api);
  readonly role = input.required<'coach' | 'judge'>();
  readonly cfg = input.required<AIRole>();
  protected readonly num = num;
  protected readonly errorKind = ERROR_KIND;
  protected readonly isCoach = computed(() => this.role() === 'coach');
  protected readonly result = signal<TestOut | null>(null);
  protected readonly test = injectMutation(() => ({
    mutationFn: () => this.api.post<TestOut>('/admin/system/test-ai', { role: this.role() }),
    onSuccess: (r: TestOut) => this.result.set(r),
  }));
  protected readonly testError = computed(() => errorMessage(this.test.error()));
}

/**
 * Messages the server did not email: everything while EMAIL_BACKEND=console, and failed
 * sends otherwise. On a server without email, the administrator passes verification and
 * password-reset links on from here. Loaded only on request, because each read is audited.
 */
@Component({
  selector: 'pf-email-outbox-card',
  imports: [Card, CardHeader, CardBody, IconTile, Badge, Button, Notice, LucideInbox, LucideRefreshCw],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-card>
      <pf-card-header
        title="Email outbox"
        description="Recent invitation, verification and password-reset messages that were not sent by email."
      >
        <pf-icon-tile icon><svg lucideInbox></svg></pf-icon-tile>
        <button actions pfButton variant="secondary" size="sm" [loading]="outbox.isFetching()" (click)="load()">
          <svg lucideRefreshCw></svg>{{ requested() ? 'Refresh' : 'Show messages' }}
        </button>
      </pf-card-header>
      <pf-card-body class="space-y-3">
        @if (!requested()) {
          <p class="text-[13px] text-fg-muted">
            Use this while email is not set up: open a message and copy its link for the person. Each time you open the list it is written to
            the audit log.
          </p>
        } @else if (outbox.isError()) {
          <pf-notice tone="danger">{{ outboxError() }}</pf-notice>
        } @else if (outbox.data(); as o) {
          @if (o.messages.length === 0) {
            <p class="text-[13px] text-fg-muted">No messages yet. The list is kept in memory and empties when the server restarts.</p>
          } @else {
            <ul class="divide-y divide-line rounded-[var(--r)] border border-line">
              @for (m of o.messages; track $index) {
                <li class="flex flex-wrap items-start justify-between gap-2 px-3 py-2.5">
                  <div class="min-w-0 flex-1">
                    <div class="truncate text-[13.5px] font-medium">{{ m.subject }}</div>
                    <div class="truncate text-[12.5px] text-fg-muted">To {{ m.to }} · {{ dateTime(m.created_at) }}</div>
                    @if (m.error) {
                      <div class="mt-1"><pf-badge tone="danger">Send failed</pf-badge> <span class="text-[12px] text-fg-muted">{{ m.error }}</span></div>
                    }
                  </div>
                  @if (m.link) {
                    <button pfButton size="sm" variant="secondary" (click)="clipboard.copy(m.link, 'Link')">Copy link</button>
                  }
                </li>
              }
            </ul>
          }
        }
      </pf-card-body>
    </pf-card>
  `,
})
export class EmailOutboxCard {
  private readonly api = inject(Api);
  protected readonly clipboard = inject(ClipboardService);
  protected readonly dateTime = dateTime;
  protected readonly requested = signal(false);
  protected readonly outbox = injectQuery(() => ({
    queryKey: ['admin', 'email-outbox'],
    queryFn: () => this.api.get<Outbox>('/admin/email-outbox'),
    enabled: this.requested(),
    staleTime: Infinity,
    retry: false,
  }));
  protected readonly outboxError = computed(() => errorMessage(this.outbox.error()));

  protected load(): void {
    if (this.requested()) void this.outbox.refetch();
    else this.requested.set(true);
  }
}

@Component({
  selector: 'pf-system-page',
  imports: [
    Card,
    CardBody,
    CardHeader,
    IconTile,
    Badge,
    Button,
    ...KV,
    Notice,
    Skeleton,
    PageHeader,
    AIRoleCard,
    EmailOutboxCard,
    Ok,
    LucideDatabase,
    LucideHardDrive,
    LucideMail,
    LucideRefreshCw,
    LucideServer,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-page-header title="System health" description="How the platform is set up and whether each part is working. No campaign content is shown here.">
      <button actions pfButton variant="secondary" [loading]="sys.isFetching()" (click)="sys.refetch()"><svg lucideRefreshCw></svg>Refresh</button>
    </pf-page-header>

    @if (sys.isPending()) {
      <div class="grid gap-5 lg:grid-cols-2">
        @for (i of [0, 1, 2, 3]; track i) {
          <pf-skeleton class="h-56" />
        }
      </div>
    } @else if (sys.data(); as d) {
      <div class="space-y-5">
        @if (d.warnings.length > 0) {
          <pf-notice tone="warning" title="Settings to fix before a real cohort uses this">
            <ul class="mt-1 list-disc space-y-0.5 pl-4">
              @for (w of d.warnings; track w) {
                <li>{{ w }}</li>
              }
            </ul>
          </pf-notice>
        }

        <section aria-labelledby="ai-h" class="space-y-4">
          <div>
            <h2 id="ai-h" class="text-[15px] font-semibold">AI configuration</h2>
            <p class="mt-0.5 text-[13px] text-fg-muted">
              Preset <span class="font-medium text-fg">{{ d.ai.preset }}</span>. The Coach and the Judge must come from different model families so
              one model never marks its own work.
            </p>
          </div>
          @for (e of d.ai.errors; track e) {
            <pf-notice tone="danger" [title]="d.ai.same_family ? 'Coach and Judge use the same model family' : 'AI configuration error'">{{ e }}</pf-notice>
          }
          @for (w of d.ai.warnings; track w) {
            <pf-notice tone="warning">{{ w }}</pf-notice>
          }
          @if (d.ai.errors.length === 0) {
            @if (d.ai.coach.provider === 'offline' || d.ai.judge.provider === 'offline') {
              <pf-notice tone="info" title="Running in offline mode">
                {{
                  d.ai.coach.provider === 'offline' && d.ai.judge.provider === 'offline'
                    ? 'No AI keys are configured, so the built-in Coach and Judge are in use. They follow the same rules (quoted evidence, hints only) with simple heuristics. '
                    : 'One role uses the built-in offline model. '
                }}
                Add API keys and restart to use the paid or free models: on AWS with set-secret.ps1 and then deploy.ps1 -SkipBuild, on a laptop in the .env file. The setup guide explains each preset.
              </pf-notice>
            } @else if (!d.ai.same_family) {
              <pf-notice tone="success" title="Coach and Judge use different model families.">This meets the independence rule (NFR3).</pf-notice>
            }
          }
          <div class="grid gap-5 lg:grid-cols-2">
            <pf-ai-role-card role="coach" [cfg]="d.ai.coach" />
            <pf-ai-role-card role="judge" [cfg]="d.ai.judge" />
          </div>
        </section>

        <section aria-labelledby="infra-h" class="space-y-4">
          <h2 id="infra-h" class="text-[15px] font-semibold">Services</h2>
          <div class="grid gap-5 lg:grid-cols-2">
            <pf-card>
              <pf-card-header title="Database">
                <pf-icon-tile icon><svg lucideDatabase></svg></pf-icon-tile>
                <pf-ok actions [ok]="d.database.ok" />
              </pf-card-header>
              <pf-card-body>
                @if (d.database.error) {
                  <pf-notice tone="danger" class="mb-3">{{ d.database.error }}</pf-notice>
                }
                <dl pfKv dense>
                  <div pfKvItem label="Database">{{ d.database.database ?? 'Not known' }}</div>
                  <div pfKvItem label="PostgreSQL">{{ d.database.postgres_version ?? 'Not known' }}</div>
                  <div pfKvItem label="pgvector">
                    @if (d.database.pgvector_version) {
                      Version {{ d.database.pgvector_version }}
                    } @else {
                      <span class="text-danger">Not installed</span>
                    }
                  </div>
                </dl>
              </pf-card-body>
            </pf-card>

            <pf-card>
              <pf-card-header title="File storage">
                <pf-icon-tile icon><svg lucideHardDrive></svg></pf-icon-tile>
                <pf-ok actions [ok]="d.storage.ok" />
              </pf-card-header>
              <pf-card-body>
                <dl pfKv dense>
                  <div pfKvItem label="Backend">{{ d.storage.backend }}</div>
                  @if (d.storage.detail) {
                    <div pfKvItem label="Detail">{{ d.storage.detail }}</div>
                  }
                </dl>
              </pf-card-body>
            </pf-card>

            <pf-card>
              <pf-card-header title="Email">
                <pf-icon-tile icon><svg lucideMail></svg></pf-icon-tile>
                <pf-ok actions [ok]="d.email.ok" />
              </pf-card-header>
              <pf-card-body class="space-y-3">
                @if (d.email.backend === 'console') {
                  <pf-notice tone="info"
                    >Email is not configured. Staff see invitation links on screen. Verification and password-reset links are listed in the Email
                    outbox below.</pf-notice
                  >
                }
                <dl pfKv dense>
                  <div pfKvItem label="Backend">{{ d.email.backend }}</div>
                  @if (d.email.detail) {
                    <div pfKvItem label="Detail">{{ d.email.detail }}</div>
                  }
                </dl>
              </pf-card-body>
            </pf-card>

            <pf-card>
              <pf-card-header title="Retrieval and live updates">
                <pf-icon-tile icon><svg lucideServer></svg></pf-icon-tile>
                @if (d.embeddings.loaded === null || d.embeddings.loaded === undefined) {
                  <pf-badge actions>Not installed</pf-badge>
                } @else {
                  <pf-ok actions [ok]="d.embeddings.loaded" yes="Loaded" no="Not loaded" />
                }
              </pf-card-header>
              <pf-card-body>
                <dl pfKv dense>
                  <div pfKvItem label="Embedding model"><span class="font-mono text-[12.5px]">{{ d.embeddings.model }}</span></div>
                  <div pfKvItem label="Vector size"><span class="num">{{ d.embeddings.dimension }}</span></div>
                  <div pfKvItem label="Live updates">
                    {{ d.events.listening ? 'Listening, ' + d.events.subscribers + ' open connection' + (d.events.subscribers === 1 ? '' : 's') : 'Not listening' }}
                  </div>
                  @if (d.embeddings.detail) {
                    <div pfKvItem label="Detail">{{ d.embeddings.detail }}</div>
                  }
                </dl>
              </pf-card-body>
            </pf-card>
          </div>
        </section>

        <pf-email-outbox-card />

        <section aria-labelledby="run-h" class="grid gap-5 lg:grid-cols-2">
          <pf-card>
            <pf-card-header title="Background jobs" description="Work the server does outside a page request." />
            <pf-card-body>
              @if (jobs().length === 0) {
                <p class="text-[13.5px] text-fg-muted">No jobs recorded.</p>
              } @else {
                <dl pfKv dense>
                  @for (j of jobs(); track j.label) {
                    <div pfKvItem [label]="j.label"><span class="num">{{ num(j.value) }}</span></div>
                  }
                </dl>
              }
            </pf-card-body>
          </pf-card>
          <pf-card>
            <pf-card-header title="Environment" />
            <pf-card-body>
              <dl pfKv dense>
                <div pfKvItem label="Environment"><pf-badge [tone]="d.environment === 'production' ? 'primary' : 'neutral'">{{ d.environment }}</pf-badge></div>
                <div pfKvItem label="Python"><span class="num">{{ d.python_version }}</span></div>
                @for (s of sdks(); track s.label) {
                  <div pfKvItem [label]="s.label">
                    @if (s.value) {
                      <span class="font-mono text-[12.5px]">{{ s.value }}</span>
                    } @else {
                      <span class="text-fg-subtle">Not installed</span>
                    }
                  </div>
                }
                <div pfKvItem label="Campaigns"><span class="num">{{ num(d.campaigns) }} ({{ num(d.live_campaigns) }} live)</span></div>
                @for (u of users(); track u.label) {
                  <div pfKvItem [label]="u.label"><span class="num">{{ num(u.value) }}</span></div>
                }
                <div pfKvItem label="Checked">{{ dateTime(d.checked_at) }}</div>
              </dl>
            </pf-card-body>
          </pf-card>
        </section>
      </div>
    } @else {
      <pf-notice tone="danger" title="Could not load the system status.">
        {{ sysError() }}
        <button action pfButton size="sm" variant="secondary" (click)="sys.refetch()">Try again</button>
      </pf-notice>
    }
  `,
})
export class SystemPage {
  private readonly api = inject(Api);
  protected readonly num = num;
  protected readonly dateTime = dateTime;

  protected readonly sys = injectQuery(() => ({
    queryKey: accountKeys.system,
    queryFn: () => this.api.get<SystemStatus>('/admin/system'),
    refetchInterval: 30_000,
  }));
  protected readonly sysError = computed(() => errorMessage(this.sys.error()));
  protected readonly jobs = computed(() =>
    Object.entries(this.sys.data()?.jobs ?? {}).map(([k, v]) => ({ label: k.replace(/_/g, ' '), value: v as number })),
  );
  protected readonly sdks = computed(() => Object.entries(this.sys.data()?.sdk_versions ?? {}).map(([label, value]) => ({ label, value })));
  protected readonly users = computed(() =>
    Object.entries(this.sys.data()?.users ?? {}).map(([k, v]) => ({ label: `${k} accounts`, value: v as number })),
  );

  constructor() {
    injectCrumbs(() => [{ label: 'Lecturers', href: '/admin' }, { label: 'System' }]);
  }
}
