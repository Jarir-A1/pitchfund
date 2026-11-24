import { ChangeDetectionStrategy, Component, computed, inject, input, output, signal } from '@angular/core';
import { LucideCoins } from '@lucide/angular';
import { ApiError, errorMessage } from '../../core/api';
import { money } from '../../core/format';
import { injectInvest, injectWithdrawInvestment, type LedgerActionResult, type PitchPageData } from '../../core/queries/participant';
import { ToastService } from '../../core/toast';
import { Button } from '../../ui/button';
import { CapMeter, Stat } from '../../ui/data';
import { ConfirmService, Dialog } from '../../ui/dialog';
import { Notice } from '../../ui/feedback';
import { Autofocus, Field, Input, InputGroup } from '../../ui/field';

const CHIPS = [100, 250, 500];

/** Back a team. Create it only while open (inside @if), so the form always starts clean. */
@Component({
  selector: 'pf-invest-dialog',
  imports: [Dialog, Button, CapMeter, Stat, Notice, Field, Input, InputGroup, Autofocus, LucideCoins],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (pitch().position; as position) {
      <pf-dialog
        [open]="true"
        (openChange)="!$event && !invest.isPending() && closed.emit()"
        [title]="'Back ' + pitch().display_name"
        description="Virtual dollars only. You can withdraw while the campaign is open or in funding."
        size="sm"
        form
        (submitted)="submit()"
      >
        <div class="space-y-5">
          <div class="grid grid-cols-3 gap-4">
            <pf-stat size="sm" label="In your wallet" [value]="money(position.wallet_left)" />
            <pf-stat size="sm" label="Already here" [value]="money(position.invested)" [tone]="position.invested > 0 ? 'funding' : 'default'" />
            <pf-stat size="sm" label="Room left" [value]="money(position.cap_left)" [hint]="'Cap ' + money(position.cap)" />
          </div>

          <pf-field label="Amount (V$)" htmlFor="invest-amount" [error]="fieldError() ?? localError()" [hint]="'Whole dollars. Up to ' + money(max()) + ' right now.'">
            <pf-input-group>
              <span leading class="text-[13px]">V$</span>
              <input
                pfInput
                pfAutofocus
                id="invest-amount"
                class="num"
                inputmode="numeric"
                autocomplete="off"
                [value]="raw()"
                [invalid]="!!(fieldError() ?? localError())"
                aria-describedby="invest-amount-hint invest-amount-error"
                (input)="onType($event)"
              />
            </pf-input-group>
          </pf-field>

          <div>
            <input
              type="range"
              min="0"
              [max]="max() > 1 ? max() : 1"
              step="1"
              [value]="valid() ? amount() : 0"
              (input)="setAmount(+$any($event.target).value)"
              aria-label="Amount to invest"
              class="h-2 w-full cursor-pointer accent-primary"
            />
            <div class="mt-2 flex flex-wrap gap-2">
              @for (c of chips; track c) {
                <button pfButton type="button" size="sm" variant="secondary" [disabled]="c > max()" (click)="setAmount(c)">{{ money(c) }}</button>
              }
              <button pfButton type="button" size="sm" variant="secondary" [disabled]="max() <= 0" (click)="setAmount(max())">Max</button>
            </div>
          </div>

          <div>
            <div class="mb-1.5 flex justify-between text-[12px] text-fg-muted">
              <span>Your share of the cap</span>
              <span class="num">{{ money(position.invested + amount()) }} of {{ money(position.cap) }}</span>
            </div>
            <pf-cap-meter [current]="position.invested" [adding]="amount()" [cap]="position.cap" />
          </div>

          <pf-notice [tone]="amount() > 0 ? 'info' : 'neutral'" title="What this does">{{ effect() }}</pf-notice>
          @if (formError()) {
            <pf-notice tone="danger" title="This investment did not go through">{{ formError() }}</pf-notice>
          }
        </div>
        <ng-container footer>
          <button pfButton type="button" variant="secondary" (click)="closed.emit()" [disabled]="invest.isPending()">Cancel</button>
          <button pfButton type="submit" [loading]="invest.isPending()" [disabled]="!valid()">
            <svg lucideCoins></svg>{{ valid() ? 'Invest ' + money(amount()) : 'Invest' }}
          </button>
        </ng-container>
      </pf-dialog>
    }
  `,
})
export class InvestDialog {
  private readonly toast = inject(ToastService);
  readonly cid = input.required<string>();
  readonly pitch = input.required<PitchPageData>();
  readonly closed = output<void>();
  protected readonly money = money;
  protected readonly chips = CHIPS;
  protected readonly invest = injectInvest(this.cid);

  protected readonly max = computed(() => this.pitch().position?.max_investable ?? 0);
  protected readonly raw = signal('');
  protected readonly fieldError = signal<string | null>(null);
  protected readonly formError = signal<string | null>(null);

  ngOnInit(): void {
    const max = this.max();
    this.raw.set(max > 0 ? String(Math.min(max, 100)) : '');
  }

  private readonly parsed = computed(() => (this.raw().trim() === '' ? NaN : Number(this.raw())));
  protected readonly valid = computed(() => Number.isInteger(this.parsed()) && this.parsed() > 0 && this.parsed() <= this.max());
  protected readonly amount = computed(() => (this.valid() ? this.parsed() : 0));
  protected readonly localError = computed(() => {
    const position = this.pitch().position;
    const parsed = this.parsed();
    if (!position || this.raw().trim() === '') return null;
    if (!Number.isInteger(parsed)) return 'Enter a whole number, for example 250.';
    if (parsed <= 0) return 'Enter an amount above V$0.';
    if (parsed > position.wallet_left) return `You only have ${money(position.wallet_left)} left in your wallet.`;
    if (parsed > position.cap_left) return `You can add at most ${money(position.cap_left)} to this team.`;
    if (parsed > this.max()) return `The most you can add now is ${money(this.max())}.`;
    return null;
  });
  protected readonly effect = computed(() => {
    const position = this.pitch().position;
    const amount = this.amount();
    if (!position || amount <= 0) return 'Choose an amount to see what changes.';
    const name = this.pitch().display_name;
    return `Your position in ${name} will go from ${money(position.invested)} to ${money(position.invested + amount)}. Your wallet will go from ${money(
      position.wallet_left,
    )} to ${money(position.wallet_left - amount)}.`;
  });

  protected onType(e: Event): void {
    const el = e.target as HTMLInputElement;
    const digits = el.value.replace(/[^0-9]/g, '');
    if (digits !== el.value) el.value = digits;
    this.raw.set(digits);
    this.fieldError.set(null);
    this.formError.set(null);
  }

  protected setAmount(v: number): void {
    this.raw.set(String(Math.max(0, Math.min(this.max(), Math.round(v)))));
    this.fieldError.set(null);
    this.formError.set(null);
  }

  protected submit(): void {
    if (!this.valid()) {
      this.fieldError.set(this.localError() ?? 'Enter an amount to invest.');
      return;
    }
    this.fieldError.set(null);
    this.formError.set(null);
    const amount = this.parsed();
    const name = this.pitch().display_name;
    this.invest.mutate(
      { team_id: this.pitch().team_id, amount },
      {
        onSuccess: (res: LedgerActionResult) => {
          this.toast.success(res.message || `You put ${money(amount)} into ${name}.`);
          this.closed.emit();
        },
        onError: (err: Error) => {
          if (err instanceof ApiError && err.field === 'amount') this.fieldError.set(err.message);
          else this.formError.set(errorMessage(err));
        },
      },
    );
  }
}

/** Withdraw an investment after a confirmation. Call from a component field initialiser. */
export function injectWithdraw(cid: () => string) {
  const confirm = inject(ConfirmService);
  const toast = inject(ToastService);
  const mutation = injectWithdrawInvestment(cid);

  async function withdraw(entry: { id: string; display_name: string; amount: number }): Promise<void> {
    const { confirmed } = await confirm.ask({
      title: `Withdraw ${money(entry.amount)} from ${entry.display_name}?`,
      message: 'The money goes back to your wallet straight away. You can invest again while funding is open.',
      confirmLabel: 'Withdraw',
      tone: 'danger',
    });
    if (!confirmed) return;
    try {
      const res = await mutation.mutateAsync(entry.id);
      toast.success(res.message || `You withdrew ${money(entry.amount)} from ${entry.display_name}.`);
    } catch (err) {
      toast.error(errorMessage(err));
    }
  }
  return { withdraw, pending: mutation.isPending, pendingId: mutation.variables };
}
