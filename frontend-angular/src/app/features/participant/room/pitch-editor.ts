import { ChangeDetectionStrategy, Component, computed, inject, input, linkedSignal } from '@angular/core';
import { QueryClient, injectMutation } from '@tanstack/angular-query';
import { LucidePenLine } from '@lucide/angular';
import { Api, ApiError, errorMessage } from '../../../core/api';
import { relative } from '../../../core/format';
import type { TeamRoom } from '../../../core/queries/participant';
import { ToastService } from '../../../core/toast';
import { Button } from '../../../ui/button';
import { Card, CardBody, CardFooter, CardHeader, IconTile } from '../../../ui/card';
import { Field, Input } from '../../../ui/field';

const IDEA_MAX = 160;
const SUMMARY_MAX = 900;
const HIGHLIGHT_MAX = 140;

/** FR16: the pitch card investors see. It starts again from the saved text whenever that text changes. */
@Component({
  selector: 'pf-pitch-editor',
  imports: [Button, Card, CardBody, CardFooter, CardHeader, IconTile, Field, Input, LucidePenLine],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-card>
      <pf-card-header title="Your pitch card" description="This is what investors and classmates read first.">
        <pf-icon-tile icon><svg lucidePenLine></svg></pf-icon-tile>
      </pf-card-header>
      <form (submit)="$event.preventDefault(); canEdit() && dirty() && !tooLong() && save.mutate()" novalidate>
        <pf-card-body class="space-y-4">
          <pf-field label="The idea in one line" htmlFor="pitch-idea" [error]="errors()['idea']">
            <span aside [class]="counterClass(idea().length, ideaMax)"><span class="num">{{ idea().length }}</span> / {{ ideaMax }}</span>
            <input pfInput id="pitch-idea" [value]="idea()" [disabled]="!canEdit()" [invalid]="!!errors()['idea']" (input)="idea.set($any($event.target).value)" />
          </pf-field>
          <pf-field label="Summary" htmlFor="pitch-summary" [error]="errors()['summary']" hint="What problem you solve, for whom, and why your team can do it.">
            <span aside [class]="counterClass(summary().length, summaryMax)"><span class="num">{{ summary().length }}</span> / {{ summaryMax }}</span>
            <textarea pfInput id="pitch-summary" rows="6" [value]="summary()" [disabled]="!canEdit()" [invalid]="!!errors()['summary']" (input)="summary.set($any($event.target).value)"></textarea>
          </pf-field>
          <fieldset class="space-y-2">
            <legend class="text-[13px] font-medium">Three highlights</legend>
            @for (h of highlights(); track $index; let i = $index) {
              <pf-field [htmlFor]="'pitch-highlight-' + i" [error]="i === 0 ? errors()['highlights'] : null">
                <input
                  pfInput
                  [id]="'pitch-highlight-' + i"
                  [attr.aria-label]="'Highlight ' + (i + 1)"
                  [placeholder]="'Highlight ' + (i + 1)"
                  [value]="h"
                  [disabled]="!canEdit()"
                  [maxLength]="highlightMax + 20"
                  (input)="setHighlight(i, $any($event.target).value)"
                />
              </pf-field>
            }
            <p class="text-[12.5px] text-fg-subtle">Short and concrete. Up to {{ highlightMax }} characters each.</p>
          </fieldset>
        </pf-card-body>
        <pf-card-footer>
          <span class="text-[12.5px] text-fg-muted">{{ canEdit() ? 'Last saved ' + relative(room().pitch.updated_at) + '.' : 'The pitch card is read-only now.' }}</span>
          @if (canEdit()) {
            <div class="ml-auto flex gap-2">
              <button pfButton type="button" variant="ghost" [disabled]="!dirty() || save.isPending()" (click)="discard()">Discard changes</button>
              <button pfButton type="submit" [loading]="save.isPending()" [disabled]="!dirty() || tooLong()">Save pitch card</button>
            </div>
          }
        </pf-card-footer>
      </form>
    </pf-card>
  `,
})
export class PitchEditor {
  private readonly api = inject(Api);
  private readonly qc = inject(QueryClient);
  private readonly toast = inject(ToastService);
  readonly room = input.required<TeamRoom>();
  protected readonly relative = relative;
  protected readonly ideaMax = IDEA_MAX;
  protected readonly summaryMax = SUMMARY_MAX;
  protected readonly highlightMax = HIGHLIGHT_MAX;
  protected readonly canEdit = computed(() => this.room().permissions.can_edit_pitch);

  /** Keyed on the pitch text, not updated_at: that is the team row's timestamp, which also moves when low visibility or the name changes. */
  private readonly saved = computed(
    () => {
      const p = this.room().pitch;
      return { idea: p.idea, summary: p.summary, highlights: [0, 1, 2].map((i) => p.highlights[i] ?? '') };
    },
    { equal: (a, b) => JSON.stringify(a) === JSON.stringify(b) },
  );
  protected readonly idea = linkedSignal(() => this.saved().idea);
  protected readonly summary = linkedSignal(() => this.saved().summary);
  protected readonly highlights = linkedSignal(() => this.saved().highlights);
  protected readonly errors = linkedSignal<Record<string, string>>(() => {
    this.saved();
    return {};
  });

  protected readonly dirty = computed(() => {
    const s = this.saved();
    return this.idea() !== s.idea || this.summary() !== s.summary || this.highlights().some((h, i) => h !== s.highlights[i]);
  });
  protected readonly tooLong = computed(
    () => this.idea().length > IDEA_MAX || this.summary().length > SUMMARY_MAX || this.highlights().some((h) => h.length > HIGHLIGHT_MAX),
  );

  protected readonly save = injectMutation(() => ({
    mutationFn: () =>
      this.api.patch(`/teams/${this.room().team_id}/pitch`, {
        idea: this.idea().trim(),
        summary: this.summary().trim(),
        highlights: this.highlights()
          .map((h) => h.trim())
          .filter(Boolean),
      }),
    onSuccess: () => {
      this.errors.set({});
      this.toast.success('Pitch card saved.');
      void this.qc.invalidateQueries({ queryKey: ['room', this.room().team_id] });
      void this.qc.invalidateQueries({ queryKey: ['pitch'] });
      void this.qc.invalidateQueries({ queryKey: ['pitches', this.room().campaign.id] });
    },
    onError: (e: Error) => {
      if (e instanceof ApiError && e.field) this.errors.set({ [e.field.split('.')[0]]: e.message });
      else this.toast.error(errorMessage(e));
    },
  }));

  protected setHighlight(i: number, value: string): void {
    this.highlights.update((prev) => prev.map((x, j) => (j === i ? value : x)));
  }

  protected discard(): void {
    const s = this.saved();
    this.idea.set(s.idea);
    this.summary.set(s.summary);
    this.highlights.set(s.highlights);
    this.errors.set({});
  }

  protected counterClass(length: number, max: number): string {
    return length > max ? 'font-medium text-danger' : length > max * 0.9 ? 'text-warning' : '';
  }
}
