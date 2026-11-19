"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Compass } from "lucide-react";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { IconTile } from "@/components/ui/card";
import { Drawer } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/feedback";
import { Meter } from "@/components/ui/data";
import { api, errorMessage } from "@/lib/api";
import { ME_KEY, type Me } from "@/lib/auth";
import { cn } from "@/lib/utils";

type TourStep = { id: string; title: string; hint: string; done: boolean; role: string; demo_key?: string | null; href?: string | null };
type Tour = { steps: TourStep[] };

/**
 * Guided tour (demo mode). Every step is a real interaction; completion is computed by
 * the server from real data. "Take me there" switches to the right demo account first.
 */
export function GuidedTour({ open, onOpenChange, me }: { open: boolean; onOpenChange: (o: boolean) => void; me: Me }) {
  const router = useRouter();
  const qc = useQueryClient();
  const tour = useQuery<Tour>({ queryKey: ["demo-tour"], queryFn: () => api.get("/demo/tour"), enabled: open, refetchOnMount: "always" });
  const go = useMutation({
    mutationFn: async (step: TourStep) => {
      const needsSwitch = step.demo_key && step.role !== me.user.role;
      if (needsSwitch) await api.post("/demo/switch", { demo_key: step.demo_key });
      return { step, switched: !!needsSwitch };
    },
    onSuccess: async ({ step, switched }) => {
      onOpenChange(false);
      if (switched) {
        qc.clear();
        await qc.fetchQuery({ queryKey: ME_KEY, queryFn: () => api.get<Me>("/auth/me") });
        toast.info("Switched demo account", { description: `Now signed in as the ${step.role}.` });
      }
      if (step.href) router.push(step.href);
    },
    onError: (err) => toast.error(errorMessage(err)),
  });

  const steps = tour.data?.steps ?? [];
  const done = steps.filter((s) => s.done).length;
  const nextIndex = steps.findIndex((s) => !s.done);

  return (
    <Drawer
      open={open}
      onOpenChange={onOpenChange}
      title="Guided tour"
      description="Every step is a real interaction. Progress is tracked from what you actually do."
      icon={
        <IconTile tone="primary">
          <Compass />
        </IconTile>
      }
    >
      {tour.isLoading ? (
        <div className="space-y-3">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-14" />
          ))}
        </div>
      ) : (
        <>
          <div className="mb-5">
            <div className="mb-2 flex items-baseline justify-between">
              <span className="text-[14px] font-semibold">
                {done} of {steps.length} steps done
              </span>
              <span className="text-[12.5px] text-fg-subtle">Take me there switches account and page</span>
            </div>
            <Meter value={done} max={Math.max(steps.length, 1)} tone={done === steps.length ? "funding" : "primary"} label="Tour progress" />
          </div>
          <ol className="space-y-2">
            {steps.map((step, i) => (
              <li
                key={step.id}
                className={cn(
                  "flex items-start gap-3 rounded-[var(--r-lg)] border px-3 py-2.5",
                  step.done ? "border-line bg-surface-2" : i === nextIndex ? "border-primary-line bg-primary-soft" : "border-line bg-surface",
                )}
              >
                <span
                  className={cn(
                    "mt-0.5 inline-flex size-5 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold",
                    step.done ? "bg-funding text-on-fill" : "border border-line-strong text-fg-muted",
                  )}
                >
                  {step.done ? <Check className="size-3" strokeWidth={3} /> : i + 1}
                </span>
                <span className="min-w-0 flex-1">
                  <span className={cn("block text-[13.5px] font-medium", step.done && "text-fg-muted line-through decoration-fg-subtle/50")}>{step.title}</span>
                  <span className="block text-[12.5px] text-fg-muted">{step.hint}</span>
                </span>
                {!step.done && step.href && (
                  <Button size="sm" variant={i === nextIndex ? "primary" : "secondary"} loading={go.isPending && go.variables?.id === step.id} onClick={() => go.mutate(step)}>
                    Take me there
                  </Button>
                )}
              </li>
            ))}
          </ol>
        </>
      )}
    </Drawer>
  );
}
