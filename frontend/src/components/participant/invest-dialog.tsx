"use client";

import { Coins } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { CapMeter, Stat } from "@/components/ui/data";
import { Dialog } from "@/components/ui/dialog";
import { Notice } from "@/components/ui/feedback";
import { Field, Input } from "@/components/ui/field";
import { ApiError, errorMessage } from "@/lib/api";
import { money } from "@/lib/format";
import { useInvest, type PitchPageData } from "@/lib/queries/participant";

const CHIPS = [100, 250, 500];

/** Mounts fresh each time it opens, so the form always starts clean. */
export function InvestDialog(props: { open: boolean; onOpenChange: (open: boolean) => void; cid: string; pitch: PitchPageData }) {
  if (!props.open) return null;
  return <InvestForm {...props} />;
}

function InvestForm({
  open,
  onOpenChange,
  cid,
  pitch,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  cid: string;
  pitch: PitchPageData;
}) {
  const position = pitch.position;
  const max = position?.max_investable ?? 0;
  const [raw, setRaw] = useState(() => (max > 0 ? String(Math.min(max, 100)) : ""));
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const invest = useInvest(cid);

  if (!position) return null;

  const parsed = raw.trim() === "" ? NaN : Number(raw);
  const valid = Number.isInteger(parsed) && parsed > 0 && parsed <= max;
  const amount = valid ? parsed : 0;

  const localError = (() => {
    if (raw.trim() === "") return null;
    if (!Number.isInteger(parsed)) return "Enter a whole number, for example 250.";
    if (parsed <= 0) return "Enter an amount above V$0.";
    if (parsed > position.wallet_left) return `You only have ${money(position.wallet_left)} left in your wallet.`;
    if (parsed > position.cap_left) return `You can add at most ${money(position.cap_left)} to this team.`;
    if (parsed > max) return `The most you can add now is ${money(max)}.`;
    return null;
  })();

  function setAmount(v: number) {
    setRaw(String(Math.max(0, Math.min(max, Math.round(v)))));
    setFieldError(null);
    setFormError(null);
  }

  function submit() {
    if (!valid) {
      setFieldError(localError ?? "Enter an amount to invest.");
      return;
    }
    setFieldError(null);
    setFormError(null);
    invest.mutate(
      { team_id: pitch.team_id, amount: parsed },
      {
        onSuccess: (res) => {
          toast.success(res.message || `You put ${money(parsed)} into ${pitch.display_name}.`);
          onOpenChange(false);
        },
        onError: (err) => {
          if (err instanceof ApiError && err.field === "amount") setFieldError(err.message);
          else setFormError(errorMessage(err));
        },
      },
    );
  }

  const after = position.invested + amount;
  const effect =
    amount > 0
      ? `Your position in ${pitch.display_name} will go from ${money(position.invested)} to ${money(after)}. Your wallet will go from ${money(
          position.wallet_left,
        )} to ${money(position.wallet_left - amount)}.`
      : "Choose an amount to see what changes.";

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => !invest.isPending && onOpenChange(o)}
      title={`Back ${pitch.display_name}`}
      description="Virtual dollars only. You can withdraw while the campaign is open or in funding."
      size="sm"
      onSubmit={submit}
      footer={
        <>
          <Button variant="secondary" onClick={() => onOpenChange(false)} disabled={invest.isPending}>
            Cancel
          </Button>
          <Button type="submit" icon={<Coins />} loading={invest.isPending} disabled={!valid}>
            {valid ? `Invest ${money(amount)}` : "Invest"}
          </Button>
        </>
      }
    >
      <div className="space-y-5">
        <div className="grid grid-cols-3 gap-4">
          <Stat size="sm" label="In your wallet" value={money(position.wallet_left)} />
          <Stat size="sm" label="Already here" value={money(position.invested)} tone={position.invested > 0 ? "funding" : "default"} />
          <Stat size="sm" label="Room left" value={money(position.cap_left)} hint={`Cap ${money(position.cap)}`} />
        </div>

        <Field label="Amount (V$)" htmlFor="invest-amount" error={fieldError ?? localError} hint={`Whole dollars. Up to ${money(max)} right now.`}>
          <Input
            id="invest-amount"
            inputMode="numeric"
            autoComplete="off"
            autoFocus
            value={raw}
            onChange={(e) => {
              setRaw(e.target.value.replace(/[^0-9]/g, ""));
              setFieldError(null);
              setFormError(null);
            }}
            invalid={!!(fieldError ?? localError)}
            leading={<span className="text-[13px]">V$</span>}
            className="num"
            aria-describedby="invest-amount-hint invest-amount-error"
          />
        </Field>

        <div>
          <input
            type="range"
            min={0}
            max={Math.max(max, 1)}
            step={1}
            value={valid ? amount : 0}
            onChange={(e) => setAmount(Number(e.target.value))}
            aria-label="Amount to invest"
            className="h-2 w-full cursor-pointer accent-primary"
          />
          <div className="mt-2 flex flex-wrap gap-2">
            {CHIPS.map((c) => (
              <Button key={c} size="sm" variant="secondary" disabled={c > max} onClick={() => setAmount(c)}>
                {money(c)}
              </Button>
            ))}
            <Button size="sm" variant="secondary" disabled={max <= 0} onClick={() => setAmount(max)}>
              Max
            </Button>
          </div>
        </div>

        <div>
          <div className="mb-1.5 flex justify-between text-[12px] text-fg-muted">
            <span>Your share of the cap</span>
            <span className="num">
              {money(after)} of {money(position.cap)}
            </span>
          </div>
          <CapMeter current={position.invested} adding={amount} cap={position.cap} />
        </div>

        <Notice tone={amount > 0 ? "info" : "neutral"} title="What this does">
          {effect}
        </Notice>
        {formError && (
          <Notice tone="danger" title="This investment did not go through">
            {formError}
          </Notice>
        )}
      </div>
    </Dialog>
  );
}
