import { ChangeDetectionStrategy, Component, computed, inject, input, model } from '@angular/core';
import { Router } from '@angular/router';
import { injectMutation, injectQuery } from '@tanstack/angular-query';
import { LucideCheck, LucideCompass } from '@lucide/angular';
import { Api, errorMessage } from '../core/api';
import { AuthService, homeFor, type Me } from '../core/auth';
import { ToastService } from '../core/toast';
import { cn } from '../core/utils';
import { Button } from '../ui/button';
import { IconTile } from '../ui/card';
import { Meter } from '../ui/data';
import { Drawer } from '../ui/dialog';
import { Skeleton } from '../ui/feedback';

type TourStep = { id: string; title: string; hint: string; done: boolean; role: string; demo_key?: string | null; href?: string | null };
type Tour = { steps: TourStep[] };

/**
 * Guided tour (demo mode). Every step is a real interaction; completion is computed by
 * the server from real data. "Take me there" switches to the right demo account first.
 */
@Component({
  selector: 'pf-guided-tour',
  imports: [Drawer, IconTile, Meter, Skeleton, Button, LucideCompass, LucideCheck],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-drawer [(open)]="open" title="Guided tour" description="Every step is a real interaction. Progress is tracked from what you actually do.">
      <pf-icon-tile icon tone="primary"><svg lucideCompass></svg></pf-icon-tile>
      @if (tour.isLoading()) {
        <div class="space-y-3">
          @for (i of [1, 2, 3, 4, 5, 6]; track i) {
            <pf-skeleton class="h-14" />
          }
        </div>
      } @else {
        <div class="mb-5">
          <div class="mb-2 flex items-baseline justify-between">
            <span class="text-[14px] font-semibold">{{ done() }} of {{ steps().length }} steps done</span>
            <span class="text-[12.5px] text-fg-subtle">Take me there switches account and page</span>
          </div>
          <pf-meter [value]="done()" [max]="steps().length || 1" [tone]="done() === steps().length ? 'funding' : 'primary'" label="Tour progress" />
        </div>
        <ol class="space-y-2">
          @for (step of steps(); track step.id; let i = $index) {
            <li [class]="rowClass(step, i)">
              <span [class]="step.done ? 'mt-0.5 inline-flex size-5 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold bg-funding text-on-fill' : 'mt-0.5 inline-flex size-5 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold border border-line-strong text-fg-muted'">
                @if (step.done) {
                  <svg lucideCheck class="size-3" [strokeWidth]="3"></svg>
                } @else {
                  {{ i + 1 }}
                }
              </span>
              <span class="min-w-0 flex-1">
                <span [class]="step.done ? 'block text-[13.5px] font-medium text-fg-muted line-through decoration-fg-subtle/50' : 'block text-[13.5px] font-medium'">{{ step.title }}</span>
                <span class="block text-[12.5px] text-fg-muted">{{ step.hint }}</span>
              </span>
              @if (!step.done && step.href) {
                <button
                  pfButton
                  size="sm"
                  [variant]="i === nextIndex() ? 'primary' : 'secondary'"
                  [loading]="go.isPending() && go.variables()?.id === step.id"
                  (click)="go.mutate(step)"
                >
                  Take me there
                </button>
              }
            </li>
          }
        </ol>
      }
    </pf-drawer>
  `,
})
export class GuidedTour {
  private readonly api = inject(Api);
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  private readonly toast = inject(ToastService);

  readonly open = model(false);
  readonly me = input.required<Me>();

  protected readonly tour = injectQuery(() => ({
    queryKey: ['demo-tour'],
    queryFn: () => this.api.get<Tour>('/demo/tour'),
    enabled: this.open(),
    refetchOnMount: 'always' as const,
  }));

  protected readonly steps = computed(() => this.tour.data()?.steps ?? []);
  protected readonly done = computed(() => this.steps().filter((s) => s.done).length);
  protected readonly nextIndex = computed(() => this.steps().findIndex((s) => !s.done));

  protected readonly go = injectMutation(() => ({
    mutationFn: async (step: TourStep) => {
      const needsSwitch = !!step.demo_key && step.role !== this.me().user.role;
      if (needsSwitch) await this.api.post('/demo/switch', { demo_key: step.demo_key });
      return { step, switched: needsSwitch };
    },
    onSuccess: async ({ step, switched }: { step: TourStep; switched: boolean }) => {
      this.open.set(false);
      if (switched) {
        // One step: the new person and the step's page, so the shell cannot send them home first.
        await this.auth.switchTo((me) => step.href ?? homeFor(me));
        this.toast.info('Switched demo account', { description: `Now signed in as the ${step.role}.` });
      } else if (step.href) {
        await this.router.navigateByUrl(step.href);
      }
    },
    onError: (err: Error) => this.toast.error(errorMessage(err)),
  }));

  protected rowClass(step: TourStep, i: number): string {
    return cn(
      'flex items-start gap-3 rounded-[var(--r-lg)] border px-3 py-2.5',
      step.done ? 'border-line bg-surface-2' : i === this.nextIndex() ? 'border-primary-line bg-primary-soft' : 'border-line bg-surface',
    );
  }
}
