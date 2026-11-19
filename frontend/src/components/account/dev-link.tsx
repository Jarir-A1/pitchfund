"use client";

import { Check, Copy } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/feedback";

/** Copy text and show a short confirmation. */
export async function copyText(text: string, label = "Link"): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    toast.success(`${label} copied.`);
    return true;
  } catch {
    toast.error("Could not copy. Select the text and copy it by hand.");
    return false;
  }
}

/** Shown when the server has no email service and returns the link directly (demo mode). */
export function DevLink({ link, className }: { link: string; className?: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <Notice tone="info" title="Email is not configured in this demo, so here is the link:" className={className}>
      <div className="mt-2 flex items-center gap-2">
        <input
          readOnly
          value={link}
          aria-label="Link"
          onFocus={(e) => e.currentTarget.select()}
          className="h-8 min-w-0 flex-1 rounded-[var(--r)] border border-line-strong bg-surface px-2 font-mono text-[12px] text-fg"
        />
        <Button
          size="sm"
          variant="secondary"
          icon={copied ? <Check /> : <Copy />}
          onClick={async () => {
            if (await copyText(link)) {
              setCopied(true);
              setTimeout(() => setCopied(false), 2000);
            }
          }}
        >
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
      <a href={link} className="mt-2 inline-block text-[12.5px]">
        Open the link
      </a>
    </Notice>
  );
}
