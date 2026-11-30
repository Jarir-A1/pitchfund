import { Injectable, inject } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { RouterStateSnapshot, TitleStrategy, type Routes } from '@angular/router';
import { roleGuard } from './core/guards';
import { AppShell } from './shell/app-shell';

/** Page titles read "Sign in · PitchFund", like the React version's title template. */
@Injectable({ providedIn: 'root' })
export class PitchFundTitle extends TitleStrategy {
  private readonly title = inject(Title);
  override updateTitle(snapshot: RouterStateSnapshot): void {
    const page = this.buildTitle(snapshot);
    this.title.setTitle(page ? `${page} · PitchFund` : 'PitchFund');
  }
}

export const routes: Routes = [
  { path: '', pathMatch: 'full', loadComponent: () => import('./pages/misc.pages').then((m) => m.IndexPage) },

  // Public pages
  { path: 'login', title: 'Sign in', loadComponent: () => import('./pages/auth/login.page').then((m) => m.LoginPage) },
  { path: 'signup', title: 'Create your account', loadComponent: () => import('./pages/auth/signup.page').then((m) => m.SignupPage) },
  {
    path: 'forgot-password',
    title: 'Reset your password',
    loadComponent: () => import('./pages/auth/forgot-password.page').then((m) => m.ForgotPasswordPage),
  },
  {
    path: 'reset-password/:token',
    title: 'Choose a new password',
    loadComponent: () => import('./pages/auth/reset-password.page').then((m) => m.ResetPasswordPage),
  },
  { path: 'invite/:token', title: 'Your invitation', loadComponent: () => import('./pages/auth/invite.page').then((m) => m.InvitePage) },
  {
    path: 'verify-email/:token',
    title: 'Confirm your email',
    loadComponent: () => import('./pages/auth/verify-email.page').then((m) => m.VerifyEmailPage),
  },

  // Signed-in area: the shell checks the session and keeps each role in its own area.
  {
    path: '',
    component: AppShell,
    children: [
      { path: 'profile', canMatch: [roleGuard()], title: 'Profile', loadComponent: () => import('./pages/profile.page').then((m) => m.ProfilePage) },
      { path: 'admin', canMatch: [roleGuard('admin')], title: 'Lecturer accounts', loadComponent: () => import('./pages/admin/admin.page').then((m) => m.AdminPage) },
      { path: 'admin/system', canMatch: [roleGuard('admin')], title: 'System health', loadComponent: () => import('./pages/admin/system.page').then((m) => m.SystemPage) },
      { path: 'lecturer', canMatch: [roleGuard('lecturer')], title: 'Campaigns', loadComponent: () => import('./pages/lecturer/dashboard.page').then((m) => m.LecturerDashboardPage) },
      {
        path: 'lecturer/campaigns/new',
        canMatch: [roleGuard('lecturer')],
        title: 'New campaign',
        loadComponent: () => import('./features/campaign/wizard').then((m) => m.CampaignWizard),
      },
      {
        path: 'lecturer/campaigns/:id/judging',
        canMatch: [roleGuard('lecturer')],
        title: 'Judging',
        loadComponent: () => import('./pages/lecturer/judging.page').then((m) => m.JudgingPage),
      },
      {
        path: 'lecturer/campaigns/:id/evaluation',
        canMatch: [roleGuard('lecturer')],
        title: 'Evaluation lab',
        loadComponent: () => import('./pages/lecturer/evaluation.page').then((m) => m.EvaluationPage),
      },
      {
        path: 'lecturer/campaigns/:id/judging/:teamId',
        canMatch: [roleGuard('lecturer')],
        title: 'Team scorecard',
        loadComponent: () => import('./pages/lecturer/scorecard.page').then((m) => m.ScorecardPage),
      },
      {
        path: 'lecturer/campaigns/:id',
        canMatch: [roleGuard('lecturer')],
        title: 'Campaign',
        loadComponent: () => import('./pages/lecturer/campaign.page').then((m) => m.CampaignPage),
      },

      // Students
      { path: 'student', canMatch: [roleGuard('student')], title: 'My campaigns', loadComponent: () => import('./pages/participant/participant.pages').then((m) => m.StudentHomePage) },
      {
        path: 'student/c/:cid',
        canMatch: [roleGuard('student')],
        data: { role: 'student' },
        loadComponent: () => import('./features/participant/campaign-layout').then((m) => m.CampaignLayout),
        children: [
          { path: '', pathMatch: 'full', redirectTo: 'room' },
          { path: 'room', title: 'Project room', loadComponent: () => import('./features/participant/room/room-page').then((m) => m.StudentRoomPage) },
          { path: 'browse', title: 'Browse teams', loadComponent: () => import('./pages/participant/participant.pages').then((m) => m.BrowsePage) },
          { path: 'teams/:tid', title: 'Pitch', loadComponent: () => import('./features/participant/pitch-page').then((m) => m.PitchPage) },
          { path: 'wallet', title: 'My wallet', loadComponent: () => import('./features/participant/wallet-view').then((m) => m.WalletView) },
          { path: 'results', title: 'Results', loadComponent: () => import('./features/participant/results-view').then((m) => m.ResultsView) },
        ],
      },

      // Investors
      { path: 'investor', canMatch: [roleGuard('investor')], title: 'My campaigns', loadComponent: () => import('./pages/participant/participant.pages').then((m) => m.InvestorHomePage) },
      {
        path: 'investor/c/:cid',
        canMatch: [roleGuard('investor')],
        data: { role: 'investor' },
        loadComponent: () => import('./features/participant/campaign-layout').then((m) => m.CampaignLayout),
        children: [
          { path: '', pathMatch: 'full', redirectTo: 'browse' },
          { path: 'browse', title: 'Browse teams', loadComponent: () => import('./pages/participant/participant.pages').then((m) => m.BrowsePage) },
          { path: 'teams/:tid', title: 'Pitch', loadComponent: () => import('./features/participant/pitch-page').then((m) => m.PitchPage) },
          { path: 'portfolio', title: 'My portfolio', loadComponent: () => import('./features/participant/wallet-view').then((m) => m.WalletView) },
          { path: 'results', title: 'Results', loadComponent: () => import('./features/participant/results-view').then((m) => m.ResultsView) },
        ],
      },
    ],
  },

  { path: '**', title: 'Page not found', loadComponent: () => import('./pages/misc.pages').then((m) => m.NotFoundPage) },
];
