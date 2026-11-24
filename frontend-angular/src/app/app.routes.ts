import { Injectable, inject } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { RouterStateSnapshot, TitleStrategy, type Routes } from '@angular/router';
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
      { path: 'profile', title: 'Profile', loadComponent: () => import('./pages/profile.page').then((m) => m.ProfilePage) },
      { path: 'admin', title: 'Lecturer accounts', loadComponent: () => import('./pages/admin/admin.page').then((m) => m.AdminPage) },
      { path: 'admin/system', title: 'System health', loadComponent: () => import('./pages/admin/system.page').then((m) => m.SystemPage) },
      { path: 'lecturer', title: 'Campaigns', loadComponent: () => import('./pages/lecturer/dashboard.page').then((m) => m.LecturerDashboardPage) },
      {
        path: 'lecturer/campaigns/new',
        title: 'New campaign',
        loadComponent: () => import('./features/campaign/wizard').then((m) => m.CampaignWizard),
      },
      {
        path: 'lecturer/campaigns/:id/judging',
        title: 'Judging',
        loadComponent: () => import('./pages/lecturer/judging.page').then((m) => m.JudgingPage),
      },
      {
        path: 'lecturer/campaigns/:id/evaluation',
        title: 'Evaluation lab',
        loadComponent: () => import('./pages/lecturer/evaluation.page').then((m) => m.EvaluationPage),
      },
      {
        path: 'lecturer/campaigns/:id/judging/:teamId',
        title: 'Team scorecard',
        loadComponent: () => import('./pages/lecturer/scorecard.page').then((m) => m.ScorecardPage),
      },
      {
        path: 'lecturer/campaigns/:id',
        title: 'Campaign',
        loadComponent: () => import('./pages/lecturer/campaign.page').then((m) => m.CampaignPage),
      },
    ],
  },

  { path: '**', title: 'Page not found', loadComponent: () => import('./pages/misc.pages').then((m) => m.NotFoundPage) },
];
