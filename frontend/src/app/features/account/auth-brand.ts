import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { LucideDynamicIcon, LucideHandCoins, LucideScale, LucideShieldCheck } from '@lucide/angular';
import { LogoMark } from '../../ui/logo';

/** The three steps the demo plays, in order. Also the caption under it and the static list. */
export const SCENES = [
  {
    icon: LucideHandCoins,
    title: 'Backed live with virtual dollars',
    text: 'Classmates and external investors back the pitches they believe in while the investment window is open.',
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
 * The navy brand panel of the sign-in pages. It plays a short, silent product demo on a
 * 16-second loop, like a muted video: a live funding round where investments arrive and the
 * leaderboard reorders, the AI Judge's evidence-backed score, and the lecturer confirming the
 * awards. Pure SVG and CSS (no video file, no script), animating only opacity, transforms and
 * one stroke offset. The demo grows or shrinks with the free height, so the whole page fits on
 * one screen. With reduced motion the scenes appear as a static list instead; on small screens
 * the panel is hidden.
 */
@Component({
  selector: 'pf-auth-brand',
  imports: [RouterLink, LucideDynamicIcon, LogoMark],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'pf-brand-panel relative hidden flex-col gap-5 overflow-hidden px-11 py-9 lg:flex' },
  styles: `
    :host { isolation: isolate; }
    /* Short screens: tighter spacing and type, so the card still fits without scrolling. */
    @media (max-height: 760px) {
      :host { padding-top: 26px; padding-bottom: 26px; gap: 16px; }
      .headline { font-size: 26px; }
      .lead { font-size: 13.5px; margin-top: 8px; }
    }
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
    @keyframes grid-drift { to { transform: translate3d(32px, 32px, 0); } }

    /* The demo: one SVG that scales to the space left in the panel. Every classed element in it
       runs on the same 16-second clock; each class below only names its keyframes. */
    .stage { position: absolute; inset: 0; width: 100%; height: 100%; }
    .stage * { transform-box: fill-box; }
    .stage [class] {
      animation-duration: 16s;
      animation-iteration-count: infinite;
      animation-fill-mode: both;
      animation-timing-function: cubic-bezier(0.2, 0.8, 0.2, 1);
    }
    .play { animation-name: play; }
    @keyframes play { 0% { opacity: 0; } 3%, 95% { opacity: 1; } 99%, 100% { opacity: 0; } }

    /* Scene 1 (0 to 44%): investments arrive, bars and totals rise, CampusRide takes the lead. */
    .st-open { animation-name: st-open; }
    .st-closed { animation-name: st-closed; }
    @keyframes st-open { 0%, 42% { opacity: 1; } 44%, 100% { opacity: 0; } }
    @keyframes st-closed { 0%, 42% { opacity: 0; } 44%, 100% { opacity: 1; } }
    .stage .ping { transform-origin: center; animation: ping 1.6s ease-out infinite; }
    @keyframes ping { from { opacity: 0.7; transform: scale(1); } to { opacity: 0; transform: scale(2.8); } }

    .bar { transform-origin: left center; }
    .bar-eco { animation-name: bar-eco; }
    .bar-campus { animation-name: bar-campus; }
    .bar-study { animation-name: bar-study; }
    @keyframes bar-eco { 0%, 2% { transform: scaleX(0); } 6%, 100% { transform: scaleX(0.375); } }
    @keyframes bar-campus { 0%, 2% { transform: scaleX(0); } 6%, 9% { transform: scaleX(0.3125); } 11%, 31% { transform: scaleX(0.5625); } 33%, 100% { transform: scaleX(0.8125); } }
    @keyframes bar-study { 0%, 2% { transform: scaleX(0); } 6%, 20% { transform: scaleX(0.1875); } 22%, 100% { transform: scaleX(0.3125); } }

    .v-start { animation-name: v-start; }
    .v-campus-1 { animation-name: v-campus-1; }
    .v-campus-2 { animation-name: v-campus-2; }
    .v-campus-3 { animation-name: v-campus-3; }
    .v-study-1 { animation-name: v-study-1; }
    .v-study-2 { animation-name: v-study-2; }
    @keyframes v-start { 0%, 2% { opacity: 0; } 4%, 100% { opacity: 1; } }
    @keyframes v-campus-1 { 0%, 2% { opacity: 0; } 4%, 8.5% { opacity: 1; } 9.5%, 100% { opacity: 0; } }
    @keyframes v-campus-2 { 0%, 8.5% { opacity: 0; } 9.5%, 30.5% { opacity: 1; } 31.5%, 100% { opacity: 0; } }
    @keyframes v-campus-3 { 0%, 30.5% { opacity: 0; } 31.5%, 100% { opacity: 1; } }
    @keyframes v-study-1 { 0%, 2% { opacity: 0; } 4%, 19.5% { opacity: 1; } 20.5%, 100% { opacity: 0; } }
    @keyframes v-study-2 { 0%, 19.5% { opacity: 0; } 20.5%, 100% { opacity: 1; } }

    .plus-1 { animation-name: plus-1; }
    .plus-2 { animation-name: plus-2; }
    .plus-3 { animation-name: plus-3; }
    @keyframes plus-1 { 0%, 8.5% { opacity: 0; transform: translateY(4px); } 10%, 14% { opacity: 1; transform: none; } 16%, 100% { opacity: 0; transform: translateY(-4px); } }
    @keyframes plus-2 { 0%, 19.5% { opacity: 0; transform: translateY(4px); } 21%, 25% { opacity: 1; transform: none; } 27%, 100% { opacity: 0; transform: translateY(-4px); } }
    @keyframes plus-3 { 0%, 30.5% { opacity: 0; transform: translateY(4px); } 32%, 36% { opacity: 1; transform: none; } 38%, 100% { opacity: 0; transform: translateY(-4px); } }

    .row-campus { animation-name: row-up; }
    .row-eco { animation-name: row-down; }
    @keyframes row-up { 0%, 11% { transform: none; } 14%, 100% { transform: translateY(-52px); } }
    @keyframes row-down { 0%, 11% { transform: none; } 14%, 100% { transform: translateY(52px); } }

    .feed { animation-name: feed; }
    @keyframes feed { 0%, 42% { opacity: 1; } 45%, 100% { opacity: 0; } }
    .f1 { animation-name: f1; }
    .f2 { animation-name: f2; }
    .f3 { animation-name: f3; }
    @keyframes f1 { 0%, 8% { opacity: 0; transform: translateX(10px); } 10%, 100% { opacity: 1; transform: none; } }
    @keyframes f2 { 0%, 19% { opacity: 0; transform: translateX(10px); } 21%, 100% { opacity: 1; transform: none; } }
    @keyframes f3 { 0%, 30% { opacity: 0; transform: translateX(10px); } 32%, 100% { opacity: 1; transform: none; } }

    /* Scene 2 (44 to 70%): the window closes and the AI Judge scores with verified quotes. */
    .judge { animation-name: judge; }
    @keyframes judge { 0%, 45% { opacity: 0; transform: translateY(6px); } 48%, 100% { opacity: 1; transform: none; } }
    .ring { animation-name: ring; }
    @keyframes ring { 0%, 48% { stroke-dashoffset: 150.8; } 56%, 100% { stroke-dashoffset: 20.2; } }
    .score { animation-name: score; }
    @keyframes score { 0%, 50% { opacity: 0; } 54%, 100% { opacity: 1; } }
    .k1 { animation-name: k1; }
    .k2 { animation-name: k2; }
    .k3 { animation-name: k3; }
    .kf { animation-name: kf; }
    @keyframes k1 { 0%, 51% { opacity: 0; transform: translateX(-4px); } 53%, 100% { opacity: 1; transform: none; } }
    @keyframes k2 { 0%, 54% { opacity: 0; transform: translateX(-4px); } 56%, 100% { opacity: 1; transform: none; } }
    @keyframes k3 { 0%, 57% { opacity: 0; transform: translateX(-4px); } 59%, 100% { opacity: 1; transform: none; } }
    @keyframes kf { 0%, 59% { opacity: 0; } 62%, 100% { opacity: 1; } }

    /* Scene 3 (70 to 95%): the lecturer confirms and the awards are published. */
    .btn { transform-origin: center; animation-name: btn-press; }
    @keyframes btn-press { 0%, 75% { transform: none; } 76.5% { transform: scale(0.94); } 78%, 100% { transform: none; } }
    .btn-idle { animation-name: btn-idle; }
    .btn-ready { animation-name: btn-ready; }
    .btn-done { animation-name: btn-done; }
    @keyframes btn-idle { 0%, 70% { opacity: 1; } 72%, 100% { opacity: 0; } }
    @keyframes btn-ready { 0%, 70% { opacity: 0; } 72%, 78.5% { opacity: 1; } 80%, 100% { opacity: 0; } }
    @keyframes btn-done { 0%, 78.5% { opacity: 0; } 80%, 100% { opacity: 1; } }
    .note-wait { animation-name: note-wait; }
    .note-done,
    .rank-on { animation-name: note-done; }
    @keyframes note-wait { 0%, 78.5% { opacity: 1; } 80.5%, 100% { opacity: 0; } }
    @keyframes note-done { 0%, 78.5% { opacity: 0; } 80.5%, 100% { opacity: 1; } }

    /* Captions and the progress marks under the demo follow the three scenes. */
    .caption { position: absolute; inset: 0; opacity: 0; animation: 16s linear infinite both; }
    .c1 { animation-name: c1; }
    .c2 { animation-name: c2; }
    .c3 { animation-name: c3; }
    @keyframes c1 { 0% { opacity: 0; } 2%, 41% { opacity: 1; } 43%, 100% { opacity: 0; } }
    @keyframes c2 { 0%, 43% { opacity: 0; } 45%, 67% { opacity: 1; } 69%, 100% { opacity: 0; } }
    @keyframes c3 { 0%, 69% { opacity: 0; } 71%, 95% { opacity: 1; } 97%, 100% { opacity: 0; } }
    .step { position: relative; display: block; height: 3px; width: 26px; overflow: hidden; border-radius: 999px; background: rgba(255, 255, 255, 0.22); }
    .step > span {
      position: absolute; inset: 0; border-radius: inherit; background: #8fe3d2;
      transform-origin: left center; transform: scaleX(0); animation: 16s linear infinite both;
    }
    .step > .p1 { animation-name: p1; }
    .step > .p2 { animation-name: p2; }
    .step > .p3 { animation-name: p3; }
    @keyframes p1 { 0% { transform: scaleX(0); } 43%, 99% { transform: scaleX(1); } 100% { transform: scaleX(0); } }
    @keyframes p2 { 0%, 43% { transform: scaleX(0); } 69%, 99% { transform: scaleX(1); } 100% { transform: scaleX(0); } }
    @keyframes p3 { 0%, 69% { transform: scaleX(0); } 96%, 99% { transform: scaleX(1); } 100% { transform: scaleX(0); } }

    .static-list { display: none; }
    @media (prefers-reduced-motion: reduce) {
      .grid-layer, .demo, .captions { display: none; }
      .static-list { display: block; }
    }
  `,
  template: `
    <div class="grid-layer" aria-hidden="true"></div>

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
      <p class="mb-2.5 text-[12px] font-semibold uppercase tracking-[0.12em] text-white/75">School of Business and Accounting</p>
      @if (headingLevel() === 'h1') {
        <h1 class="headline text-[31px] font-semibold leading-[1.15] tracking-tight text-white">The pitch assignment, run as a live funding round.</h1>
      } @else {
        <p class="headline text-[30px] font-semibold leading-[1.18] tracking-tight text-white">The pitch assignment, run as a live funding round.</p>
      }
      @if (lead()) {
        <p class="lead mt-3 text-[14.5px] leading-relaxed text-white/80">
          Teams pitch to classmates and external investors, who back ideas with virtual dollars. An AI Judge scores each proposal against
          the rubric with quoted evidence, and the lecturer confirms the awards.
        </p>
      }
    </div>

    <!-- The silent demo (decorative: the captions and the screen-reader list carry the same content). -->
    <div class="demo relative min-h-[150px] flex-1" aria-hidden="true">
      <svg class="stage" viewBox="0 0 480 288" preserveAspectRatio="xMinYMid meet" font-family="inherit">
        <rect x="0.75" y="0.75" width="478.5" height="286.5" rx="14" fill="#ffffff" fill-opacity="0.045" stroke="#ffffff" stroke-opacity="0.16" />
        <g class="play">
          <!-- Top bar: the campaign and the investment window -->
          <text x="18" y="25" fill="#ffffff" font-size="12" font-weight="600">Campus Venture Pitch</text>
          <g class="st-open">
            <circle class="ping" cx="322" cy="21" r="3.5" fill="none" stroke="#8fe3d2" stroke-width="1.5" />
            <circle cx="322" cy="21" r="3.5" fill="#8fe3d2" />
            <text x="332" y="25" fill="#c9f2ea" font-size="10.5">Investment window open</text>
          </g>
          <g class="st-closed">
            <circle cx="322" cy="21" r="3.5" fill="#ffffff" fill-opacity="0.45" />
            <text x="332" y="25" fill="#ffffff" fill-opacity="0.7" font-size="10.5">Investment window closed</text>
          </g>
          <line x1="0" y1="40.5" x2="480" y2="40.5" stroke="#ffffff" stroke-opacity="0.1" />

          <!-- Leaderboard: the rank badges stay put while the team rows reorder -->
          <text x="18" y="60" fill="#ffffff" fill-opacity="0.6" font-size="9" font-weight="600" letter-spacing="0.08em">FUNDING RAISED</text>
          <g fill="#ffffff" font-size="10" font-weight="600" text-anchor="middle">
            <circle cx="28" cy="86" r="10" fill-opacity="0.08" stroke="#ffffff" stroke-opacity="0.18" />
            <circle cx="28" cy="138" r="10" fill-opacity="0.08" stroke="#ffffff" stroke-opacity="0.18" />
            <circle cx="28" cy="190" r="10" fill-opacity="0.08" stroke="#ffffff" stroke-opacity="0.18" />
            <text x="28" y="89.5" fill-opacity="0.85">1</text>
            <text x="28" y="141.5" fill-opacity="0.85">2</text>
            <text x="28" y="193.5" fill-opacity="0.85">3</text>
            <g class="rank-on">
              <circle cx="28" cy="86" r="10" fill="#8fe3d2" />
              <text x="28" y="89.5" fill="#0f2a3f">1</text>
            </g>
          </g>
          <g transform="translate(0 72)">
            <g class="row-eco">
              <text x="48" y="12" fill="#ffffff" font-size="11.5" font-weight="600">EcoBrew</text>
              <text x="48" y="26" fill="#ffffff" fill-opacity="0.55" font-size="9.5">Team 01</text>
              <rect x="48" y="33" width="200" height="5" rx="2.5" fill="#ffffff" fill-opacity="0.1" />
              <rect class="bar bar-eco" x="48" y="33" width="200" height="5" rx="2.5" fill="#ffffff" fill-opacity="0.5" />
              <text class="v-start" x="292" y="12" text-anchor="end" fill="#ffffff" font-size="12" font-weight="600">V$300</text>
            </g>
          </g>
          <g transform="translate(0 124)">
            <g class="row-campus">
              <text x="48" y="12" fill="#ffffff" font-size="11.5" font-weight="600">CampusRide</text>
              <text x="48" y="26" fill="#ffffff" fill-opacity="0.55" font-size="9.5">Team 02</text>
              <rect x="48" y="33" width="200" height="5" rx="2.5" fill="#ffffff" fill-opacity="0.1" />
              <rect class="bar bar-campus" x="48" y="33" width="200" height="5" rx="2.5" fill="#8fe3d2" />
              <g text-anchor="end" font-size="12" font-weight="600" fill="#ffffff">
                <text class="v-campus-1" x="292" y="12">V$250</text>
                <text class="v-campus-2" x="292" y="12">V$450</text>
                <text class="v-campus-3" x="292" y="12" fill="#c9f2ea">V$650</text>
              </g>
              <g text-anchor="end" font-size="9.5" font-weight="600" fill="#8fe3d2">
                <text class="plus-1" x="292" y="26">+V$200</text>
                <text class="plus-3" x="292" y="26">+V$200</text>
              </g>
            </g>
          </g>
          <g transform="translate(0 176)">
            <text x="48" y="12" fill="#ffffff" font-size="11.5" font-weight="600">StudyNest</text>
            <text x="48" y="26" fill="#ffffff" fill-opacity="0.55" font-size="9.5">Team 03</text>
            <rect x="48" y="33" width="200" height="5" rx="2.5" fill="#ffffff" fill-opacity="0.1" />
            <rect class="bar bar-study" x="48" y="33" width="200" height="5" rx="2.5" fill="#ffffff" fill-opacity="0.5" />
            <g text-anchor="end" font-size="12" font-weight="600" fill="#ffffff">
              <text class="v-study-1" x="292" y="12">V$150</text>
              <text class="v-study-2" x="292" y="12">V$250</text>
            </g>
            <text class="plus-2" x="292" y="26" text-anchor="end" fill="#8fe3d2" font-size="9.5" font-weight="600">+V$100</text>
          </g>

          <!-- Right column, scene 1: the live activity feed -->
          <g class="feed">
            <text x="306" y="60" fill="#ffffff" fill-opacity="0.6" font-size="9" font-weight="600" letter-spacing="0.08em">LIVE ACTIVITY</text>
            <g transform="translate(306 70)">
              <g class="f1">
                <rect width="156" height="40" rx="9" fill="#ffffff" fill-opacity="0.06" stroke="#ffffff" stroke-opacity="0.14" />
                <text x="11" y="17" fill="#ffffff" font-size="10.5" font-weight="600"><tspan fill="#8fe3d2">+V$200</tspan> to CampusRide</text>
                <text x="11" y="31" fill="#ffffff" fill-opacity="0.55" font-size="9">External investor</text>
              </g>
            </g>
            <g transform="translate(306 116)">
              <g class="f2">
                <rect width="156" height="40" rx="9" fill="#ffffff" fill-opacity="0.06" stroke="#ffffff" stroke-opacity="0.14" />
                <text x="11" y="17" fill="#ffffff" font-size="10.5" font-weight="600"><tspan fill="#8fe3d2">+V$100</tspan> to StudyNest</text>
                <text x="11" y="31" fill="#ffffff" fill-opacity="0.55" font-size="9">Classmate, Team 01</text>
              </g>
            </g>
            <g transform="translate(306 162)">
              <g class="f3">
                <rect width="156" height="40" rx="9" fill="#ffffff" fill-opacity="0.06" stroke="#ffffff" stroke-opacity="0.14" />
                <text x="11" y="17" fill="#ffffff" font-size="10.5" font-weight="600"><tspan fill="#8fe3d2">+V$200</tspan> to CampusRide</text>
                <text x="11" y="31" fill="#ffffff" fill-opacity="0.55" font-size="9">Classmate, Team 03</text>
              </g>
            </g>
          </g>

          <!-- Right column, scene 2: the AI Judge's score with verified quotes -->
          <g class="judge">
            <text x="306" y="60" fill="#c9f2ea" font-size="9" font-weight="600" letter-spacing="0.08em">AI JUDGE · CAMPUSRIDE</text>
            <rect x="306" y="70" width="156" height="166" rx="11" fill="#8fe3d2" fill-opacity="0.07" stroke="#8fe3d2" stroke-opacity="0.4" />
            <circle cx="346" cy="112" r="24" fill="none" stroke="#ffffff" stroke-opacity="0.12" stroke-width="5" />
            <circle class="ring" cx="346" cy="112" r="24" fill="none" stroke="#8fe3d2" stroke-width="5" stroke-linecap="round" stroke-dasharray="150.8" transform="rotate(-90 346 112)" />
            <text class="score" x="346" y="117" text-anchor="middle" fill="#ffffff" font-size="15" font-weight="700">4.3</text>
            <text x="380" y="108" fill="#ffffff" font-size="10.5" font-weight="600">Rubric score</text>
            <text x="380" y="122" fill="#ffffff" fill-opacity="0.6" font-size="9.5">out of 5</text>
            <g class="k1">
              <circle cx="322" cy="156.5" r="6" fill="#8fe3d2" />
              <path d="M319.2 156.6 l1.9 1.9 l3.6 -4" fill="none" stroke="#0f2a3f" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
              <text x="334" y="160" fill="#ffffff" fill-opacity="0.9" font-size="10">Customer problem</text>
              <text x="450" y="160" text-anchor="end" fill="#ffffff" font-size="10" font-weight="600">4/5</text>
            </g>
            <g class="k2">
              <circle cx="322" cy="178.5" r="6" fill="#8fe3d2" />
              <path d="M319.2 178.6 l1.9 1.9 l3.6 -4" fill="none" stroke="#0f2a3f" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
              <text x="334" y="182" fill="#ffffff" fill-opacity="0.9" font-size="10">Pricing</text>
              <text x="450" y="182" text-anchor="end" fill="#ffffff" font-size="10" font-weight="600">4/5</text>
            </g>
            <g class="k3">
              <circle cx="322" cy="200.5" r="6" fill="#8fe3d2" />
              <path d="M319.2 200.6 l1.9 1.9 l3.6 -4" fill="none" stroke="#0f2a3f" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
              <text x="334" y="204" fill="#ffffff" fill-opacity="0.9" font-size="10">Delivery plan</text>
              <text x="450" y="204" text-anchor="end" fill="#ffffff" font-size="10" font-weight="600">5/5</text>
            </g>
            <text class="kf" x="318" y="226" fill="#c9f2ea" fill-opacity="0.85" font-size="9">Quotes checked word for word</text>
          </g>

          <!-- Bottom bar, scene 3: the lecturer confirms the awards -->
          <line x1="0" y1="248.5" x2="480" y2="248.5" stroke="#ffffff" stroke-opacity="0.1" />
          <text class="note-wait" x="18" y="272" fill="#ffffff" fill-opacity="0.6" font-size="10">Lecturer review · nothing published yet</text>
          <text class="note-done" x="18" y="272" fill="#c9f2ea" font-size="10">Confirmed by the lecturer · awards published</text>
          <g class="btn" font-size="10.5" font-weight="600" text-anchor="middle">
            <g class="btn-idle">
              <rect x="340" y="258" width="122" height="26" rx="8" fill="#ffffff" fill-opacity="0.05" stroke="#ffffff" stroke-opacity="0.2" />
              <text x="401" y="275" fill="#ffffff" fill-opacity="0.5">Confirm awards</text>
            </g>
            <g class="btn-ready">
              <rect x="340" y="258" width="122" height="26" rx="8" fill="#8fe3d2" />
              <text x="401" y="275" fill="#0f2a3f">Confirm awards</text>
            </g>
            <g class="btn-done">
              <rect x="340" y="258" width="122" height="26" rx="8" fill="#8fe3d2" fill-opacity="0.16" stroke="#8fe3d2" stroke-opacity="0.7" />
              <path d="M371 271 l3 3 l5.5 -6" fill="none" stroke="#8fe3d2" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
              <text x="412" y="275" fill="#c9f2ea">Published</text>
            </g>
          </g>
        </g>
      </svg>
    </div>

    <div class="captions flex items-start gap-4" aria-hidden="true">
      <div class="mt-2 flex shrink-0 gap-1.5">
        <span class="step"><span class="p1"></span></span>
        <span class="step"><span class="p2"></span></span>
        <span class="step"><span class="p3"></span></span>
      </div>
      <div class="relative h-[56px] flex-1">
        @for (s of scenes; track s.title; let i = $index) {
          <div class="caption" [class]="'caption c' + (i + 1)">
            <span class="block text-[14px] font-semibold text-white">{{ s.title }}</span>
            <span class="block text-[12.5px] leading-relaxed text-white/80">{{ s.text }}</span>
          </div>
        }
      </div>
    </div>

    <!-- Reduced motion: the same content as a static list. Screen readers always get the list below. -->
    <ul class="static-list flex-1 space-y-5" aria-hidden="true">
      @for (s of scenes; track s.title) {
        <li class="flex gap-3.5">
          <span class="mt-0.5 inline-flex size-9 shrink-0 items-center justify-center rounded-[12px] border border-white/15 bg-white/10 shadow-[inset_0_1px_0_rgba(255,255,255,0.18)]">
            <svg [lucideIcon]="s.icon" class="size-4 text-white/90" aria-hidden="true"></svg>
          </span>
          <span>
            <span class="block text-[14.5px] font-semibold text-white">{{ s.title }}</span>
            <span class="block text-[13.5px] leading-relaxed text-white/80">{{ s.text }}</span>
          </span>
        </li>
      }
    </ul>
    <ul class="sr-only">
      @for (s of scenes; track s.title) {
        <li>{{ s.title }}: {{ s.text }}</li>
      }
    </ul>

    <p class="border-t border-white/15 pt-4 text-[12.5px] text-white/75">Asia Pacific University · Virtual dollars only, no real money.</p>
  `,
})
export class AuthBrand {
  /** The sign-in page uses an h1 here; pages with their own h1 use a paragraph. */
  readonly headingLevel = input<'h1' | 'p'>('p');
  /** Show the one-paragraph introduction (the sign-in page). */
  readonly lead = input(false);
  /** Make the logo a link back to the sign-in page (the other sign-in pages). */
  readonly linkHome = input(false);
  protected readonly scenes = SCENES;
}
