"use client";

import { ListChecks, Scale, ShieldCheck } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";

const PRINCIPLES = [
  {
    icon: ListChecks,
    title: "A Coach that only hints",
    text: "Reads the draft against the rubric and names what is missing. It never writes the work.",
  },
  {
    icon: Scale,
    title: "A Judge that shows its evidence",
    text: "Every score quotes the rubric line and the passage in the team's own proposal.",
  },
  {
    icon: ShieldCheck,
    title: "A lecturer confirms the result",
    text: "The AI ranking is a proposal. Nothing is published until a person agrees with it.",
  },
];

/** Two-column page frame shared by sign-up, reset, invite and verification pages. */
export function AuthLayout({
  title,
  subtitle,
  children,
  footer,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
}) {
  return (
    <div className="grid min-h-dvh lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
      <section className="relative hidden flex-col justify-between overflow-hidden bg-[#162b47] px-12 py-10 text-white lg:flex">
        <Link href="/login" className="flex items-center gap-2.5 text-white no-underline hover:no-underline">
          <span className="inline-flex size-8 items-center justify-center rounded-[var(--r)] bg-white text-[13px] font-bold text-[#162b47]">PF</span>
          <span className="text-[16px] font-semibold tracking-tight">PitchFund</span>
        </Link>
        <div className="max-w-[520px]">
          <p className="mb-3 text-[12px] font-semibold uppercase tracking-[0.12em] text-white/55">School of Business and Accounting</p>
          <p className="text-[30px] font-semibold leading-[1.2] tracking-tight text-white">
            The pitch assignment, run as a live funding round.
          </p>
          <ul className="mt-9 space-y-5">
            {PRINCIPLES.map((p) => (
              <li key={p.title} className="flex gap-3.5">
                <span className="mt-0.5 inline-flex size-8 shrink-0 items-center justify-center rounded-[var(--r)] border border-white/15 bg-white/5">
                  <p.icon className="size-4 text-white/85" aria-hidden />
                </span>
                <span>
                  <span className="block text-[14.5px] font-semibold text-white">{p.title}</span>
                  <span className="block text-[13.5px] leading-relaxed text-white/65">{p.text}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
        <div className="flex justify-between border-t border-white/10 pt-5 text-[12.5px] text-white/60">
          <span>Asia Pacific University · Final Year Project</span>
          <span>Virtual dollars only. No real money.</span>
        </div>
      </section>

      <section className="flex items-center justify-center px-5 py-10 sm:px-10">
        <main id="main" className="w-full max-w-[400px]">
          <div className="mb-8 flex items-center gap-2.5 lg:hidden">
            <span className="inline-flex size-8 items-center justify-center rounded-[var(--r)] bg-primary text-[13px] font-bold text-on-fill">PF</span>
            <span className="text-[16px] font-semibold">PitchFund</span>
          </div>
          <h1 className="text-[24px] font-semibold tracking-tight">{title}</h1>
          {subtitle && <p className="mt-1 text-[14px] text-fg-muted">{subtitle}</p>}
          <div className="mt-7">{children}</div>
          {footer && <div className="mt-6 text-center text-[13.5px] text-fg-muted">{footer}</div>}
          <p className="mt-10 text-center text-[12px] text-fg-subtle">PitchFund · Asia Pacific University · Final Year Project</p>
        </main>
      </section>
    </div>
  );
}
