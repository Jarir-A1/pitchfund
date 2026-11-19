"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Toaster } from "sonner";
import { ConfirmProvider } from "@/components/ui/dialog";
import { TooltipProvider } from "@/components/ui/menu";
import { ApiError } from "@/lib/api";

export function Providers({ children }: { children: ReactNode }) {
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 15_000,
            refetchOnWindowFocus: true,
            retry: (count, error) => {
              // Never retry permission or validation problems; retry network blips twice.
              if (error instanceof ApiError && error.status >= 400 && error.status < 500) return false;
              return count < 2;
            },
          },
          mutations: { retry: false },
        },
      }),
  );

  return (
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <ConfirmProvider>
          {children}
          <Toaster
            position="bottom-right"
            closeButton
            toastOptions={{
              classNames: {
                toast: "!rounded-[var(--r-lg)] !border !border-line !bg-surface !text-fg !shadow-pop !font-sans",
                description: "!text-fg-muted",
                actionButton: "!bg-primary !text-on-fill",
              },
            }}
          />
        </ConfirmProvider>
      </TooltipProvider>
    </QueryClientProvider>
  );
}
