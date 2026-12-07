import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { LucideDynamicIcon, LucideListChecks, LucideScale, LucideShieldCheck } from '@lucide/angular';
import { LogoMark } from '../../ui/logo';

export const PRINCIPLES = [
  {
    icon: LucideListChecks,
    title: 'A Coach that only hints',
    text: 'Reads the draft against the rubric and names what is missing. It never writes the work.',
  },
  {
    icon: LucideScale,
    title: 'A Judge that shows its evidence',
    text: "Every score quotes the rubric line and the passage in the team's own proposal, checked word for word.",
  },
  {
    icon: LucideShieldCheck,
    title: 'A lecturer confirms the result',
    text: 'Funding and AI scores are a proposal. Nothing is published until the lecturer agrees.',
  },
];

/**
 * The navy brand panel of the sign-in pages. Its background plays a short, silent product
 * demo on a 15-second loop, one scene per principle: the Coach flags a gap in a draft, the
 * Judge highlights the quoted evidence behind a verified score, and funding rises before the
 * lecturer confirms the result. Pure SVG and CSS (no video, no script), animating only
 * opacity and transforms. With reduced motion, or on small screens where the panel is
 * hidden, the principles appear as a static list instead.
 */
@Component({
  selector: 'pf-auth-brand',
  imports: [RouterLink, LucideDynamicIcon, LogoMark],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'pf-brand-panel relative hidden flex-col justify-between gap-8 overflow-hidden px-12 py-10 lg:flex' },
  styles: `
    :host { isolation: isolate; }
    .grid-layer {
      position: absolute; inset: -32px; z-index: -1; pointer-events: none;
      background-image:
        linear-gradient(rgba(255, 255, 255, 0.045) 1px, transparent 1px),
        linear-gradient(90deg, rgba(255, 255, 255, 0.045) 1px, transparent 1px);
      background-size: 32px 32px;
      mask-image: radial-gradient(85% 70% at 70% 60%, #000 20%, transparent 80%);
      animation: grid-drift 16s linear infinite;
      will-change: transform;
    }
    .sweep {
      position: absolute; inset: 0; z-index: -1; pointer-events: none; overflow: hidden;
    }
    .sweep::before {
      content: ''; position: absolute; top: -20%; bottom: -20%; width: 40%;
      background: linear-gradient(100deg, transparent, rgba(143, 227, 210, 0.07), transparent);
      transform: translateX(-120%) skewX(-12deg);
      animation: sweep 15s ease-in-out infinite;
    }
    @keyframes grid-drift { to { transform: translate3d(32px, 32px, 0); } }
    @keyframes sweep { 0%, 55% { transform: translateX(-120%) skewX(-12deg); } 85%, 100% { transform: translateX(320%) skewX(-12deg); } }

    .demo { position: relative; }
    .stage { display: block; width: 100%; height: auto; }
    .stage * { transform-box: fill-box; }
    .scene { opacity: 0; }
    .s1 { animation: s1 15s linear infinite; }
    .s2 { animation: s2 15s linear infinite; }
    .s3 { animation: s3 15s linear infinite; }
    @keyframes s1 { 0% { opacity: 0; } 3%, 29% { opacity: 1; } 32%, 100% { opacity: 0; } }
    @keyframes s2 { 0%, 32% { opacity: 0; } 36%, 62% { opacity: 1; } 65%, 100% { opacity: 0; } }
    @keyframes s3 { 0%, 65% { opacity: 0; } 69%, 95% { opacity: 1; } 98%, 100% { opacity: 0; } }

    /* Scene 1: the draft is written line by line, a gap shows, the Coach names it. */
    .line { transform-origin: left center; animation: line-in 15s ease-out infinite; }
    .l2 { animation-delay: 0.15s; } .l3 { animation-delay: 0.3s; } .l4 { animation-delay: 0.45s; } .l5 { animation-delay: 0.6s; }
    @keyframes line-in { 0% { transform: scaleX(0); } 8%, 100% { transform: scaleX(1); } }
    .gap { animation: gap-in 15s ease-out infinite; }
    @keyframes gap-in { 0%, 11% { opacity: 0; } 14%, 100% { opacity: 1; } }
    .hint { transform-origin: left center; animation: hint-in 15s cubic-bezier(0.2, 0.8, 0.2, 1) infinite; }
    @keyframes hint-in { 0%, 15% { opacity: 0; transform: translateX(14px); } 19%, 100% { opacity: 1; transform: none; } }

    /* Scene 2: a passage is highlighted, linked to the rubric line, and a verified score appears. */
    .mark { transform-origin: left center; animation: mark-in 15s ease-in-out infinite; }
    @keyframes mark-in { 0%, 38% { transform: scaleX(0); } 44%, 100% { transform: scaleX(1); } }
    .link { stroke-dasharray: 120; animation: link-in 15s ease-out infinite; }
    @keyframes link-in { 0%, 44% { stroke-dashoffset: 120; } 49%, 100% { stroke-dashoffset: 0; } }
    .score { transform-origin: center; animation: score-in 15s cubic-bezier(0.2, 0.8, 0.2, 1) infinite; }
    @keyframes score-in { 0%, 48% { opacity: 0; transform: scale(0.92); } 52%, 100% { opacity: 1; transform: none; } }

    /* Scene 3: funding rises team by team, then the lecturer confirms the awards. */
    .bar { transform-origin: center bottom; animation: bar-in 15s cubic-bezier(0.2, 0.8, 0.2, 1) infinite; }
    .b2 { animation-delay: 0.25s; } .b3 { animation-delay: 0.5s; }
    @keyframes bar-in { 0%, 69% { transform: scaleY(0); } 76%, 100% { transform: scaleY(1); } }
    .value { animation: value-in 15s ease-out infinite; }
    @keyframes value-in { 0%, 80% { opacity: 0; } 83%, 100% { opacity: 1; } }
    .stamp { transform-origin: center; animation: stamp-in 15s cubic-bezier(0.2, 0.8, 0.2, 1) infinite; }
    @keyframes stamp-in { 0%, 83% { opacity: 0; transform: scale(0.85); } 87%, 100% { opacity: 1; transform: none; } }

    /* Captions follow the scenes; the step marks show where the loop is. */
    .caption { position: absolute; inset: 0; opacity: 0; }
    .c1 { animation: s1 15s linear infinite; } .c2 { animation: s2 15s linear infinite; } .c3 { animation: s3 15s linear infinite; }
    .step { height: 4px; width: 8px; border-radius: 999px; background: rgba(255, 255, 255, 0.28); }
    .p1 { animation: p1 15s linear infinite; } .p2 { animation: p2 15s linear infinite; } .p3 { animation: p3 15s linear infinite; }
    @keyframes p1 { 0%, 32% { width: 22px; background: #8fe3d2; } 33%, 100% { width: 8px; background: rgba(255, 255, 255, 0.28); } }
    @keyframes p2 { 0%, 32% { width: 8px; background: rgba(255, 255, 255, 0.28); } 33%, 65% { width: 22px; background: #8fe3d2; } 66%, 100% { width: 8px; background: rgba(255, 255, 255, 0.28); } }
    @keyframes p3 { 0%, 65% { width: 8px; background: rgba(255, 255, 255, 0.28); } 66%, 100% { width: 22px; background: #8fe3d2; } }

    .static-list { display: none; }
    @media (prefers-reduced-motion: reduce) {
      .grid-layer, .sweep { display: none; }
      .demo { display: none; }
      .static-list { display: block; }
    }
  `,
  template: `
    <div class="grid-layer" aria-hidden="true"></div>
    <div class="sweep" aria-hidden="true"></div>

    @if (linkHome()) {
      <a routerLink="/login" class="flex w-fit items-center gap-2.5 rounded-[10px] text-white no-underline hover:no-underline">
        <pf-logo-mark class="size-8" />
        <span class="text-[16px] font-semibold tracking-tight">PitchFund</span>
      </a>
    } @else {
      <div class="flex items-center gap-2.5">
        <pf-logo-mark class="size-8" />
        <span class="text-[16px] font-semibold tracking-tight">PitchFund</span>
      </div>
    }

    <div class="max-w-[520px]">
      <p class="mb-3 text-[12px] font-semibold uppercase tracking-[0.12em] text-white/75">School of Business and Accounting</p>
      @if (headingLevel() === 'h1') {
        <h1 class="text-[32px] font-semibold leading-[1.15] tracking-tight text-white">The pitch assignment, run as a live funding round.</h1>
      } @else {
        <p class="text-[30px] font-semibold leading-[1.2] tracking-tight text-white">The pitch assignment, run as a live funding round.</p>
      }
      @if (lead()) {
        <p class="mt-3 text-[14.5px] leading-relaxed text-white/80">
          Teams pitch to classmates and invited alumni, who back ideas with virtual dollars. An AI Judge scores each proposal against the
          rubric with quoted evidence, and the lecturer confirms the awards.
        </p>
      }

      <!-- The silent demo (decorative: the captions carry the same content as the list below). -->
      <div class="demo mt-7" aria-hidden="true">
        <div class="rounded-[18px] border border-white/15 bg-white/[0.05] p-3 shadow-[inset_0_1px_0_rgba(255,255,255,0.12)]">
          <svg class="stage" viewBox="0 0 460 196" font-family="inherit">
            <!-- Scene 1: Coach hint -->
            <g class="scene s1">
              <rect x="8" y="8" width="226" height="180" rx="12" fill="#ffffff" fill-opacity="0.06" stroke="#ffffff" stroke-opacity="0.18" />
              <text x="24" y="32" fill="#ffffff" fill-opacity="0.85" font-size="11" font-weight="600">Proposal draft</text>
              <rect class="line" x="24" y="46" width="186" height="7" rx="3.5" fill="#ffffff" fill-opacity="0.32" />
              <rect class="line l2" x="24" y="62" width="168" height="7" rx="3.5" fill="#ffffff" fill-opacity="0.32" />
              <rect class="line l3" x="24" y="78" width="178" height="7" rx="3.5" fill="#ffffff" fill-opacity="0.32" />
              <rect class="gap" x="20" y="96" width="196" height="34" rx="6" fill="#f5c26b" fill-opacity="0.08" stroke="#f5c26b" stroke-opacity="0.8" stroke-dasharray="5 4" />
              <rect class="line l4" x="24" y="144" width="182" height="7" rx="3.5" fill="#ffffff" fill-opacity="0.32" />
              <rect class="line l5" x="24" y="160" width="124" height="7" rx="3.5" fill="#ffffff" fill-opacity="0.32" />
              <g class="hint">
                <path d="M244 113 L252 107 L252 119 Z" fill="#c4a5f0" fill-opacity="0.28" />
                <rect x="252" y="62" width="198" height="104" rx="12" fill="#c4a5f0" fill-opacity="0.16" stroke="#c4a5f0" stroke-opacity="0.55" />
                <text x="266" y="84" fill="#e4d4fb" font-size="10" font-weight="600" letter-spacing="0.06em">PITCH COACH · HINT</text>
                <text x="266" y="104" fill="#ffffff" font-size="12" font-weight="600">Criterion 2: Pricing</text>
                <text x="266" y="124" fill="#ffffff" fill-opacity="0.82" font-size="11">The draft does not show how</text>
                <text x="266" y="140" fill="#ffffff" fill-opacity="0.82" font-size="11">the price was calculated.</text>
              </g>
            </g>

            <!-- Scene 2: Judge evidence -->
            <g class="scene s2">
              <rect x="8" y="8" width="226" height="180" rx="12" fill="#ffffff" fill-opacity="0.06" stroke="#ffffff" stroke-opacity="0.18" />
              <text x="24" y="32" fill="#ffffff" fill-opacity="0.85" font-size="11" font-weight="600">Team proposal</text>
              <rect x="24" y="46" width="186" height="7" rx="3.5" fill="#ffffff" fill-opacity="0.32" />
              <rect x="24" y="62" width="168" height="7" rx="3.5" fill="#ffffff" fill-opacity="0.32" />
              <rect class="mark" x="20" y="74" width="196" height="31" rx="5" fill="#8fe3d2" fill-opacity="0.22" />
              <rect x="24" y="78" width="178" height="7" rx="3.5" fill="#ffffff" fill-opacity="0.55" />
              <rect x="24" y="94" width="150" height="7" rx="3.5" fill="#ffffff" fill-opacity="0.55" />
              <rect x="24" y="118" width="182" height="7" rx="3.5" fill="#ffffff" fill-opacity="0.32" />
              <rect x="24" y="134" width="160" height="7" rx="3.5" fill="#ffffff" fill-opacity="0.32" />
              <rect x="24" y="150" width="124" height="7" rx="3.5" fill="#ffffff" fill-opacity="0.32" />
              <rect x="252" y="8" width="198" height="46" rx="10" fill="#ffffff" fill-opacity="0.07" stroke="#ffffff" stroke-opacity="0.2" />
              <text x="266" y="27" fill="#ffffff" fill-opacity="0.7" font-size="10" font-weight="600" letter-spacing="0.06em">RUBRIC · C1</text>
              <text x="266" y="44" fill="#ffffff" font-size="11.5">Problem and customer</text>
              <path class="link" d="M216 90 C 236 90, 236 120, 252 124" fill="none" stroke="#8fe3d2" stroke-width="1.5" />
              <g class="score">
                <rect x="252" y="76" width="198" height="104" rx="12" fill="#8fe3d2" fill-opacity="0.12" stroke="#8fe3d2" stroke-opacity="0.6" />
                <text x="266" y="98" fill="#c9f2ea" font-size="10" font-weight="600" letter-spacing="0.06em">AI JUDGE · SCORE</text>
                <text x="266" y="134" fill="#ffffff" font-size="28" font-weight="600">4<tspan fill-opacity="0.6" font-size="16"> / 5</tspan></text>
                <circle cx="275" cy="158" r="7" fill="#8fe3d2" fill-opacity="0.9" />
                <path d="M271.5 158 l2.5 2.5 l4.5 -5" fill="none" stroke="#12324a" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
                <text x="288" y="162" fill="#ffffff" fill-opacity="0.85" font-size="11">Quote verified word for word</text>
              </g>
            </g>

            <!-- Scene 3: funding and confirmation -->
            <g class="scene s3">
              <text x="16" y="24" fill="#ffffff" fill-opacity="0.85" font-size="11" font-weight="600">Funding raised (virtual dollars)</text>
              <line x1="16" y1="168" x2="290" y2="168" stroke="#ffffff" stroke-opacity="0.25" />
              <rect class="bar" x="36" y="104" width="52" height="64" rx="6" fill="#ffffff" fill-opacity="0.35" />
              <rect class="bar b2" x="126" y="52" width="52" height="116" rx="6" fill="#8fe3d2" fill-opacity="0.85" />
              <rect class="bar b3" x="216" y="80" width="52" height="88" rx="6" fill="#ffffff" fill-opacity="0.55" />
              <text class="value" x="62" y="96" text-anchor="middle" fill="#ffffff" fill-opacity="0.85" font-size="10.5">V$900</text>
              <text class="value" x="152" y="44" text-anchor="middle" fill="#c9f2ea" font-size="10.5" font-weight="600">V$1,650</text>
              <text class="value" x="242" y="72" text-anchor="middle" fill="#ffffff" fill-opacity="0.85" font-size="10.5">V$1,250</text>
              <text x="62" y="184" text-anchor="middle" fill="#ffffff" fill-opacity="0.7" font-size="10.5">T01</text>
              <text x="152" y="184" text-anchor="middle" fill="#ffffff" fill-opacity="0.7" font-size="10.5">T02</text>
              <text x="242" y="184" text-anchor="middle" fill="#ffffff" fill-opacity="0.7" font-size="10.5">T03</text>
              <g class="stamp">
                <rect x="306" y="52" width="144" height="116" rx="12" fill="#ffffff" fill-opacity="0.08" stroke="#ffffff" stroke-opacity="0.3" />
                <circle cx="378" cy="88" r="16" fill="none" stroke="#8fe3d2" stroke-width="2" />
                <path d="M370 88 l5.5 5.5 l9.5 -10.5" fill="none" stroke="#8fe3d2" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />
                <text x="378" y="126" text-anchor="middle" fill="#ffffff" font-size="11.5" font-weight="600">Confirmed by</text>
                <text x="378" y="142" text-anchor="middle" fill="#ffffff" font-size="11.5" font-weight="600">the lecturer</text>
                <text x="378" y="158" text-anchor="middle" fill="#ffffff" fill-opacity="0.65" font-size="10">Awards published</text>
              </g>
            </g>
          </svg>
        </div>
        <div class="mt-4 flex items-start gap-4">
          <div class="mt-2 flex shrink-0 gap-1.5">
            <span class="step p1"></span><span class="step p2"></span><span class="step p3"></span>
          </div>
          <div class="relative h-[62px] flex-1">
            @for (p of principles; track p.title; let i = $index) {
              <div class="caption" [class]="'caption c' + (i + 1)">
                <span class="block text-[14.5px] font-semibold text-white">{{ p.title }}</span>
                <span class="block text-[13px] leading-relaxed text-white/80">{{ p.text }}</span>
              </div>
            }
          </div>
        </div>
      </div>

      <!-- Reduced motion: the same content as a static list. Screen readers always get this list. -->
      <ul class="static-list mt-8 space-y-5" aria-hidden="true">
        @for (p of principles; track p.title) {
          <li class="flex gap-3.5">
            <span class="mt-0.5 inline-flex size-9 shrink-0 items-center justify-center rounded-[12px] border border-white/15 bg-white/10 shadow-[inset_0_1px_0_rgba(255,255,255,0.18)]">
              <svg [lucideIcon]="p.icon" class="size-4 text-white/90" aria-hidden="true"></svg>
            </span>
            <span>
              <span class="block text-[14.5px] font-semibold text-white">{{ p.title }}</span>
              <span class="block text-[13.5px] leading-relaxed text-white/80">{{ p.text }}</span>
            </span>
          </li>
        }
      </ul>
      <ul class="sr-only">
        @for (p of principles; track p.title) {
          <li>{{ p.title }}: {{ p.text }}</li>
        }
      </ul>
    </div>

    <div class="flex flex-col gap-1 border-t border-white/15 pt-5 text-[12.5px] text-white/75">
      <span>Asia Pacific University · School of Business and Accounting</span>
      <span>Virtual dollars only. No real money.</span>
    </div>
  `,
})
export class AuthBrand {
  /** The sign-in page uses an h1 here; pages with their own h1 use a paragraph. */
  readonly headingLevel = input<'h1' | 'p'>('p');
  /** Show the one-paragraph introduction (the sign-in page). */
  readonly lead = input(false);
  /** Make the logo a link back to the sign-in page (the other sign-in pages). */
  readonly linkHome = input(false);
  protected readonly principles = PRINCIPLES;
}
