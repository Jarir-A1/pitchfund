"use client";

import { toast } from "sonner";
import { useConfirm } from "@/components/ui/dialog";
import { errorMessage } from "@/lib/api";
import { money } from "@/lib/format";
import { useWithdrawInvestment } from "@/lib/queries/participant";

/** Withdraw an investment after a confirmation. Returns a function and its pending state. */
export function useWithdraw(cid: string) {
  const confirm = useConfirm();
  const mutation = useWithdrawInvestment(cid);

  async function withdraw(entry: { id: string; display_name: string; amount: number }) {
    const { confirmed } = await confirm({
      title: `Withdraw ${money(entry.amount)} from ${entry.display_name}?`,
      message: "The money goes back to your wallet straight away. You can invest again while funding is open.",
      confirmLabel: "Withdraw",
      tone: "danger",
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
