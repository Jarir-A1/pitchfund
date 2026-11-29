import { ChangeDetectionStrategy, Component, computed, inject, input, output } from '@angular/core';
import type { components } from '../../core/api-types';
import { ClipboardService } from '../../core/clipboard';
import { Button } from '../../ui/button';
import { Dialog } from '../../ui/dialog';
import { Notice } from '../../ui/feedback';

export type Invite = components['schemas']['InviteOut'];

/** Shown after people are invited. While email is in console mode the API returns each sign-up link. */
@Component({
  selector: 'pf-invite-links-dialog',
  imports: [Dialog, Button, Notice],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-dialog
      [open]="invites().length > 0"
      (openChange)="!$event && closed.emit()"
      [title]="title()"
      [description]="pending().length ? 'These people need to set a password before they can sign in.' : 'Everyone already has an account.'"
    >
      <div class="space-y-4">
        @if (withLinks().length > 0) {
          <pf-notice tone="info" title="Email is not set up on this server">No emails are sent. Copy each link and send it to the person, who opens it to finish the account.</pf-notice>
        } @else if (pending().length > 0) {
          <pf-notice tone="success">Invitation emails are on their way.</pf-notice>
        }
        <ul class="divide-y divide-line rounded-[var(--r)] border border-line">
          @for (i of invites(); track i.user_id) {
            <li class="flex flex-wrap items-center justify-between gap-2 px-3 py-2.5">
              <div class="min-w-0">
                <div class="truncate text-[13.5px] font-medium">{{ i.full_name || i.email }}</div>
                <div class="truncate text-[12.5px] text-fg-muted">
                  {{ i.email }} · {{ i.created ? 'New account' : 'Existing account' }}{{ !i.needs_activation ? ', already active' : '' }}
                </div>
              </div>
              @if (i.dev_link) {
                <button pfButton size="sm" variant="secondary" (click)="clipboard.copy(i.dev_link, 'Invite link')">Copy invite link</button>
              }
            </li>
          }
        </ul>
      </div>
      <ng-container footer><button pfButton (click)="closed.emit()">Done</button></ng-container>
    </pf-dialog>
  `,
})
export class InviteLinksDialog {
  protected readonly clipboard = inject(ClipboardService);
  readonly invites = input.required<Invite[]>();
  readonly title = input('Invitations created');
  readonly closed = output<void>();
  protected readonly pending = computed(() => this.invites().filter((i) => i.needs_activation));
  protected readonly withLinks = computed(() => this.pending().filter((i) => i.dev_link));
}
