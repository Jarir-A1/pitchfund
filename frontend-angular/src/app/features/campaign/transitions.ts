import { inject } from '@angular/core';
import { Router } from '@angular/router';
import { injectMutation } from '@tanstack/angular-query';
import { Api, errorMessage } from '../../core/api';
import { injectRefreshCampaign, type CampaignDetail, type TransitionOption } from '../../core/queries/campaign';
import { ToastService } from '../../core/toast';
import { ConfirmService } from '../../ui/dialog';
import { campaignHref } from './paths';

type TransitionResult = {
  campaign: CampaignDetail;
  from_status: string;
  to_status: string;
  warnings?: string[];
  stale_judge_runs: number;
};

const COPY: Record<string, { title: string; message: string; done: string }> = {
  open: {
    title: 'Open the campaign?',
    message: 'Students and invited investors can see it. Teams can upload their proposals and use the Pitch Coach.',
    done: 'The campaign is open.',
  },
  funding: {
    title: 'Start the investment window?',
    message: 'Students and investors can back teams. From now on the money rules (balances, cap and minimum spread) are fixed.',
    done: 'The investment window is open.',
  },
  locked: {
    title: 'Close and lock submissions?',
    message:
      'Investing stops and teams can no longer change their files. The AI Judge unlocks. You can reopen investing later if you need to, with a reason.',
    done: 'Submissions are locked.',
  },
  review: {
    title: 'Start the review?',
    message: "You move to the review stage, where you audit the AI Judge's evidence and confirm the awards.",
    done: 'The review has started.',
  },
  archived: {
    title: 'Archive this campaign?',
    message: 'An archived campaign is a read-only record. Nobody can change it or invest in it again. This cannot be undone.',
    done: 'The campaign is archived.',
  },
};

/**
 * Runs a lifecycle transition behind a confirm dialog (with a reason where the API asks
 * for one). Call from a component field initialiser.
 */
export function injectTransitionAction(campaignId: () => string) {
  const api = inject(Api);
  const toast = inject(ToastService);
  const confirm = inject(ConfirmService);
  const router = inject(Router);
  const refresh = injectRefreshCampaign(campaignId);

  const mutation = injectMutation(() => ({
    mutationFn: (v: { to: string; reason?: string }) =>
      api.post<TransitionResult>(`/campaigns/${campaignId()}/transition`, { to: v.to, reason: v.reason || null }),
    onSuccess: async (res: TransitionResult, v: { to: string; reason?: string }) => {
      await refresh();
      const note = res.stale_judge_runs
        ? ` ${res.stale_judge_runs} earlier judging ${res.stale_judge_runs === 1 ? 'run is' : 'runs are'} now out of date.`
        : '';
      toast.success((COPY[v.to]?.done ?? 'Status changed.') + note);
      for (const w of res.warnings ?? []) toast.message(w);
    },
    onError: (err: Error) => toast.error(errorMessage(err)),
  }));

  async function run(option: TransitionOption): Promise<void> {
    if (!option.allowed) return;
    const copy = COPY[option.to];
    const reopen = option.kind === 'reopen';
    const archive = option.kind === 'archive';
    const result = await confirm.ask({
      title: reopen ? 'Reopen investing?' : (copy?.title ?? option.label),
      message: reopen
        ? 'Earlier judging runs become out of date and the AI Judge must run again after you lock. Say why you are reopening. The reason is saved in the audit trail.'
        : copy?.message,
      points: option.warnings ?? [],
      confirmLabel: reopen ? 'Reopen investing' : option.label,
      tone: archive ? 'danger' : 'primary',
      requireReason: option.requires_reason ? { label: 'Reason', placeholder: "For example: a team's late submission was approved" } : undefined,
    });
    if (!result.confirmed) return;
    await mutation.mutateAsync({ to: option.to, reason: result.reason }).catch(() => undefined);
  }

  /** Start a new cohort: go to the creation wizard in copy mode. */
  function startNewCohort(): void {
    void router.navigate(['/lecturer/campaigns/new'], { queryParams: { from: campaignId() } });
  }

  return { run, pending: mutation.isPending, startNewCohort, hrefFor: (tab: string) => campaignHref(campaignId(), tab) };
}
