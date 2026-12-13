/**
 * The whole PitchFund journey in a real browser, following the TST101 testing guide:
 * admin -> lecturer -> campaign -> rubric and brief -> teams -> students and an investor ->
 * uploads and the Pitch Coach -> investing -> lock -> AI Judge -> review -> publish ->
 * results -> archive, plus privacy, audit, evaluation and password-reset checks, and finally
 * the lecturer deletes the campaign (which also removes this run's campaign data).
 *
 * Every person works in their own browser context (like a private window). Each run uses
 * new email addresses, so the test can run again and again on the same database.
 * Links that a real deployment would email are read from the screen (staff invitations)
 * or from the administrator's Email outbox (sign-up verification, password reset).
 */
import { expect, test, type Browser, type BrowserContext, type Locator, type Page } from '@playwright/test';
import path from 'node:path';

const FIXTURES = path.join(__dirname, '..', 'fixtures');
const file = (name: string) => path.join(FIXTURES, name);

const ADMIN_EMAIL = process.env.PF_ADMIN_EMAIL ?? 'admin@apu.edu.my';
const ADMIN_PASSWORD = process.env.PF_ADMIN_PASSWORD ?? 'Test1234';
const PASSWORD = 'Test1234';
const VIDEO = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ';

// New addresses for every run, so the same database can be used again and again.
// PF_RUN_ID="" on an EMPTY database uses exactly the names and emails of the Testing Guide.
// PF_KEEP_CAMPAIGN=1 skips the last step (deleting the campaign), e.g. to retake the guide's screenshots.
const RUN = process.env.PF_RUN_ID ?? `${Date.now().toString(36).slice(-4)}${Math.floor(Math.random() * 90 + 10)}`;
const base = 90000 + Math.floor(Math.random() * 9000);
const staff = (local: string, domain: string) => `${local}${RUN ? `.${RUN}` : ''}@${domain}`;
const student = (n: number, kit: string) => (RUN ? `tp${base + n}${RUN.slice(0, 2)}@mail.apu.edu.my` : kit);
const P = {
  lecturer: { name: 'Dr. Test Lecturer', email: staff('test.lecturer', 'apu.edu.my') },
  other: { name: 'Dr. Other Lecturer', email: staff('other.lecturer', 'apu.edu.my') },
  ali: { name: 'Ali Hassan', email: student(1, 'tp099001@mail.apu.edu.my') },
  mei: { name: 'Mei Tan', email: student(2, 'tp099002@mail.apu.edu.my') },
  ravi: { name: 'Ravi Kumar', email: student(3, 'tp099003@mail.apu.edu.my') },
  sara: { name: 'Sara Lim', email: student(4, 'tp099004@mail.apu.edu.my') },
  investor: { name: 'Mr. Test Investor', email: staff('test.investor', 'example.com') },
};
const TITLE = RUN ? `TST101 Campus Venture Pitch ${RUN}` : 'TST101 Campus Venture Pitch';

type Persona = { context: BrowserContext; page: Page };

async function persona(browser: Browser): Promise<Persona> {
  const context = await browser.newContext();
  const page = await context.newPage();
  page.on('pageerror', (err) => console.log(`[browser error] ${err.message}`));
  return { context, page };
}

/** Types into a field and checks the value stuck (dialogs reset their form as they open). */
async function fill(locator: Locator, value: string): Promise<void> {
  await expect(async () => {
    await locator.fill(value);
    await expect(locator).toHaveValue(value, { timeout: 1_000 });
  }).toPass({ timeout: 15_000 });
}

async function signIn(page: Page, email: string, password: string): Promise<void> {
  await page.goto('/login');
  await page.locator('#email').fill(email);
  await page.locator('#password').fill(password);
  await page.getByRole('button', { name: /^Sign in/ }).click();
  await expect(page).not.toHaveURL(/\/login/);
}

/** Opens an invitation link, sets the password and lands in the app. */
async function acceptInvite(page: Page, link: string, fullName?: string): Promise<void> {
  await page.goto(new URL(link).pathname);
  await expect(page.getByText('Accept your invitation')).toBeVisible();
  if (fullName) await fill(page.locator('#full_name'), fullName);
  await page.locator('#password').fill(PASSWORD);
  const confirm = page.locator('#confirm');
  if (await confirm.count()) await confirm.fill(PASSWORD);
  await page.getByRole('button', { name: /accept|create|continue|set password|finish/i }).last().click();
  await expect(page).not.toHaveURL(/\/invite\//);
}

/** Waits for one API answer (by method and path) and returns its JSON body. */
async function apiJson<T = any>(
  page: Page,
  method: string,
  pathPart: string | RegExp,
  action: () => Promise<unknown>,
  timeout = 20_000,
): Promise<T> {
  const [response] = await Promise.all([
    page.waitForResponse(
      (r) =>
        r.request().method() === method &&
        (typeof pathPart === 'string' ? r.url().includes(pathPart) : pathPart.test(r.url())) &&
        r.status() < 500,
      { timeout },
    ),
    action(),
  ]);
  expect(response.ok(), `${method} ${response.url()} -> ${response.status()} ${await response.text()}`).toBeTruthy();
  return (await response.json()) as T;
}

/** How long one Coach answer may take (the server itself gives up after 5 minutes). */
const COACH_TIMEOUT = Number(process.env.PF_COACH_TIMEOUT_MS ?? 360_000);

/**
 * Sends a Coach request and returns the finished session. The POST answers at once (HTTP 202,
 * status in_progress) and the worker answers in the background, so - like the page itself -
 * this polls GET /api/teams/{team}/coach/sessions/{id} until the status changes. A question
 * the boundary rules refuse comes back final straight away (HTTP 200).
 */
async function coachAnswer(page: Page, kind: 'review' | 'ask', action: () => Promise<unknown>): Promise<any> {
  const pattern = new RegExp(`/coach/${kind}$`);
  const [response] = await Promise.all([
    page.waitForResponse((r) => r.request().method() === 'POST' && pattern.test(new URL(r.url()).pathname)),
    action(),
  ]);
  expect(response.ok(), `POST ${response.url()} -> ${response.status()} ${await response.text()}`).toBeTruthy();
  const accepted = await response.json();
  expect(response.status()).toBe(accepted.status === 'in_progress' ? 202 : 200);
  let session = accepted;
  const sessionUrl = `${new URL(response.url()).pathname.replace(pattern, '/coach')}/sessions/${accepted.id}`;
  await expect
    .poll(
      async () => {
        session = await (await page.request.get(sessionUrl)).json();
        return session.status;
      },
      { timeout: COACH_TIMEOUT, intervals: [1_500, 2_000, 3_000, 5_000], message: `the Coach answers ${kind} in time` },
    )
    .not.toBe('in_progress');
  return session;
}

/** Clicks the confirm button of a confirmation box (role "alertdialog", like every "Are you sure?"). */
async function confirmDialog(page: Page, name: RegExp | string, reason?: string): Promise<void> {
  const dialog = page.locator('[role=alertdialog]').last();
  await expect(dialog).toBeVisible();
  if (reason) await dialog.getByRole('textbox').last().fill(reason);
  await dialog.getByRole('button', { name }).click();
  await expect(dialog).toBeHidden();
}

/** Lecturer: move the campaign to the next stage from the Controls tab. */
async function transition(page: Page, campaignId: string, label: string, reason?: string): Promise<void> {
  await page.goto(`/lecturer/campaigns/${campaignId}?tab=controls`);
  const button = page.getByRole('tabpanel', { name: 'Controls' }).getByRole('button', { name: label, exact: true });
  await expect(button).toBeEnabled();
  await button.click();
  await apiJson(page, 'POST', `/campaigns/${campaignId}/transition`, () => confirmDialog(page, label, reason));
}

/** The data notice (FR33) opens over the page on a participant's first visit; accept it if it comes. */
async function acknowledgeNotice(page: Page): Promise<void> {
  const button = page.getByRole('button', { name: 'I have read this' });
  await button.waitFor({ state: 'visible', timeout: 6_000 }).catch(() => undefined);
  if (await button.isVisible()) {
    await button.click();
    await expect(button).toBeHidden();
  }
}

/** Reads the newest link sent to `email` from the admin's Email outbox (console email). */
async function outboxLink(admin: Page, email: string, kind: RegExp): Promise<string> {
  const response = await admin.request.get('/api/admin/email-outbox');
  expect(response.ok()).toBeTruthy();
  const body = await response.json();
  const message = body.messages.find((m: any) => m.to === email && kind.test(m.link ?? ''));
  expect(message, `no ${kind} message for ${email} in the outbox`).toBeTruthy();
  return message.link as string;
}

async function waitForText(locator: Locator, text: RegExp | string, timeout = 120_000): Promise<void> {
  await expect(locator).toContainText(text, { timeout });
}

test('the full TST101 journey works for every role', async ({ browser }) => {
  // Long enough for the real AI on free tiers (Groq paces the Judge to about two calls a minute).
  test.setTimeout(45 * 60_000);
  const admin = await persona(browser);
  const lecturer = await persona(browser);
  let campaignId = '';
  const teamIds: Record<string, string> = {};
  const links: Record<string, string> = {};
  let fixItCode = '';

  await test.step('1. The administrator adds the lecturers', async () => {
    await signIn(admin.page, ADMIN_EMAIL, ADMIN_PASSWORD);
    await expect(admin.page).toHaveURL(/\/admin/);
    for (const who of [P.lecturer, P.other]) {
      await admin.page.getByRole('button', { name: 'Add lecturer' }).first().click();
      const dialog = admin.page.getByRole('dialog');
      await expect(dialog.getByRole('textbox', { name: 'Full name' })).toBeFocused();
      await fill(dialog.getByRole('textbox', { name: 'Full name' }), who.name);
      await fill(dialog.getByRole('textbox', { name: 'Email' }), who.email);
      await fill(dialog.getByRole('textbox', { name: 'Department' }), 'School of Business');
      const body = await apiJson(admin.page, 'POST', '/api/admin/lecturers', () =>
        dialog.getByRole('button', { name: 'Send invitation' }).click(),
      );
      links[who.email] = body.invite?.dev_link ?? body.dev_link;
      expect(links[who.email], 'the invitation link is shown on screen (console email)').toMatch(/\/invite\//);
      await expect(admin.page.getByRole('dialog').getByText('Here is your link:')).toBeVisible();
      await expect(admin.page.getByRole('dialog').getByText(/not set up/i)).toHaveCount(0); // no "email is not set up" notice
      await admin.page.getByRole('dialog').getByRole('button', { name: 'Done' }).click();
    }
    await expect(admin.page.getByText(P.lecturer.email)).toBeVisible();
  });

  await test.step('2. The lecturer accepts the invitation', async () => {
    await acceptInvite(lecturer.page, links[P.lecturer.email]);
    await expect(lecturer.page).toHaveURL(/\/lecturer/);
  });

  await test.step('3. The lecturer creates the campaign with the wizard', async () => {
    const page = lecturer.page;
    await page.goto('/lecturer/campaigns/new');
    await page.getByLabel('Campaign title').fill(TITLE);
    await page.getByLabel('Module code').fill('TST101');
    await page.getByLabel('What are students pitching?').fill('Practice campaign for testing PitchFund.');
    await page.getByRole('button', { name: 'Continue' }).click();
    // Funding rules: only two teams, so each person can back one other team.
    await page.getByLabel('Teams to back at least').fill('1');
    await page.getByRole('button', { name: 'Continue' }).click();
    await page.getByRole('button', { name: 'Continue' }).click(); // scoring: keep 90/10
    await page.getByRole('switch', { name: 'Allow external investors' }).click();
    await page.getByRole('button', { name: 'Continue' }).click();
    await page.getByRole('button', { name: 'Continue' }).click(); // data notice: standard
    const created = await apiJson(page, 'POST', /\/api\/campaigns$/, () => page.getByRole('button', { name: 'Create campaign' }).click());
    campaignId = created.id;
    expect(campaignId).toBeTruthy();
    await expect(page).toHaveURL(new RegExp(campaignId));
  });

  await test.step('4. The lecturer uploads and confirms the rubric, then the brief', async () => {
    const page = lecturer.page;
    await page.goto(`/lecturer/campaigns/${campaignId}?tab=rubric`);
    const rubric = await apiJson(page, 'POST', `/campaigns/${campaignId}/rubric`, () =>
      page.locator('input[type=file][aria-label="Upload rubric"]').setInputFiles(file('TST101_Marking_Rubric.docx')),
    );
    const criteria = rubric.rubric.criteria as { title: string; max_score: number }[];
    expect(criteria.map((c) => c.title), 'four criteria are read from the rubric').toEqual([
      'Problem and customer',
      'Pricing and cash flow',
      'Team and operations',
      'Risks and mitigation',
    ]);
    expect(criteria.reduce((sum, c) => sum + Number(c.max_score), 0)).toBe(100);
    // The review screen shows each criterion in an editable box.
    for (const c of criteria) {
      await expect(page.locator('input').filter({ hasText: '' }).and(page.locator(`input:not([type=file])`)).first()).toBeVisible();
      await expect.poll(async () => page.locator('input').evaluateAll((els, t) => els.some((e) => (e as HTMLInputElement).value === t), c.title)).toBe(true);
    }
    await page.getByRole('button', { name: 'Confirm rubric' }).click();
    const confirmed = await apiJson(page, 'POST', `/campaigns/${campaignId}/rubric/confirm`, () =>
      confirmDialog(page, 'Confirm rubric'),
    );
    expect(confirmed.rubric.status).toBe('confirmed');
    await expect(page.getByText(/Confirmed/).first()).toBeVisible();

    await apiJson(page, 'POST', `/campaigns/${campaignId}/brief`, () =>
      page.locator('input[type=file][aria-label="Upload brief"]').setInputFiles(file('TST101_Assignment_Brief.docx')),
    );
    await expect(page.getByText(/Version 1/).first()).toBeVisible();
  });

  await test.step('5. The lecturer forms the two teams', async () => {
    const page = lecturer.page;
    await page.goto(`/lecturer/campaigns/${campaignId}?tab=teams`);
    const plans = [
      { name: 'GreenCup', idea: 'Reusable cup scheme for campus cafes', members: [P.ali, P.mei] },
      { name: 'FixIt Corner', idea: 'Phone and laptop repairs on campus', members: [P.ravi] },
    ];
    for (const plan of plans) {
      await page.getByRole('button', { name: /^Form (your first )?team$/ }).first().click();
      const dialog = page.getByRole('dialog');
      await expect(dialog.locator('#ft-name')).toBeFocused();
      await fill(dialog.locator('#ft-name'), plan.name);
      await fill(dialog.locator('#ft-idea'), plan.idea);
      const emails = dialog.getByLabel('Member emails');
      for (const m of plan.members) {
        await emails.fill(m.email);
        await emails.press('Enter');
      }
      const body = await apiJson(page, 'POST', `/campaigns/${campaignId}/teams`, () =>
        dialog.getByRole('button', { name: 'Form team' }).click(),
      );
      teamIds[plan.name] = body.team.id;
      for (const invite of body.invites ?? []) links[invite.email] = invite.dev_link;
      const done = page.getByRole('dialog').getByRole('button', { name: 'Done' });
      if (await done.isVisible().catch(() => false)) await done.click();
    }
    for (const m of [P.ali, P.mei, P.ravi]) expect(links[m.email], `invite link for ${m.email}`).toMatch(/\/invite\//);
    const teams = await page.request.get(`/api/campaigns/${campaignId}/teams`);
    const list = await teams.json();
    const fixit = (list.teams ?? list).find((t: any) => t.name === 'FixIt Corner');
    fixItCode = fixit.join_code;
    expect(fixItCode).toMatch(/^PF-/);
  });

  const ali = await persona(browser);
  const mei = await persona(browser);
  const ravi = await persona(browser);
  const sara = await persona(browser);
  const investor = await persona(browser);

  await test.step('6. Students accept their invitations; Sara signs up and joins by code', async () => {
    await acceptInvite(ali.page, links[P.ali.email], P.ali.name);
    await acceptInvite(mei.page, links[P.mei.email], P.mei.name);
    await acceptInvite(ravi.page, links[P.ravi.email], P.ravi.name);

    const page = sara.page;
    await page.goto('/signup');
    await page.locator('#full_name').fill(P.sara.name);
    await page.locator('#email').fill(P.sara.email);
    await page.locator('#password').fill(PASSWORD);
    const confirm = page.locator('#confirm');
    if (await confirm.count()) await confirm.fill(PASSWORD);
    const signup = await apiJson(page, 'POST', '/api/auth/signup', () =>
      page.getByRole('button', { name: /create|sign up/i }).last().click(),
    );
    // Outside production the link is on screen; in production the admin reads the outbox.
    const verify = signup.dev_link ?? (await outboxLink(admin.page, P.sara.email, /\/verify-email\//));
    await page.goto(new URL(verify).pathname);
    await expect(page.getByText(/confirmed|verified/i).first()).toBeVisible();
    await signIn(page, P.sara.email, PASSWORD);
    await page.goto('/student?join=1');
    await page.getByPlaceholder('PF-XXXXXXXX').fill(fixItCode);
    await apiJson(page, 'POST', '/api/auth/join', () => page.getByRole('button', { name: 'Join team' }).click());
    await expect(page).toHaveURL(/\/student/);
  });

  await test.step('7. The lecturer invites the investor, who accepts', async () => {
    const page = lecturer.page;
    await page.goto(`/lecturer/campaigns/${campaignId}?tab=investors`);
    await page.getByRole('button', { name: /^Invite (an )?investor$/ }).first().click();
    const dialog = page.getByRole('dialog');
    await expect(dialog.locator('#iv-name')).toBeFocused();
    await fill(dialog.locator('#iv-name'), P.investor.name);
    await fill(dialog.locator('#iv-email'), P.investor.email);
    await dialog.locator('#iv-type').selectOption({ label: 'Alumni' });
    await fill(dialog.locator('#iv-org'), 'Test Angels');
    const body = await apiJson(page, 'POST', `/campaigns/${campaignId}/investors`, () =>
      dialog.getByRole('button', { name: 'Send invitation' }).click(),
    );
    const invite = body.invite ?? body.invites?.[0] ?? body;
    links[P.investor.email] = invite.dev_link;
    expect(links[P.investor.email]).toMatch(/\/invite\//);
    const done = page.getByRole('dialog').getByRole('button', { name: 'Done' });
    if (await done.isVisible().catch(() => false)) await done.click();
    await acceptInvite(investor.page, links[P.investor.email], P.investor.name);
  });

  await test.step('8. Both teams have two members; the lecturer opens the campaign', async () => {
    const teams = await (await lecturer.page.request.get(`/api/campaigns/${campaignId}/teams`)).json();
    for (const t of teams.teams ?? teams) expect(t.members.length, `${t.name} members`).toBe(2);
    await transition(lecturer.page, campaignId, 'Open the campaign');
  });

  async function prepareRoom(student: Persona, proposal: string, slides: string): Promise<void> {
    // Waits for the call that SAVES each file: the multipart upload (local storage) or, on AWS,
    // .../direct-upload/complete after the browser has sent the file straight to S3 (D10).
    const page = student.page;
    await page.goto(`/student/c/${campaignId}/room`);
    await acknowledgeNotice(page);
    await apiJson(page, 'POST', /\/submission\/proposal(\/direct-upload\/complete)?$/, () =>
      page.locator('input[type=file][aria-label="Choose proposal file"]').setInputFiles(file(proposal)),
    );
    await apiJson(page, 'POST', /\/submission\/slides(\/direct-upload\/complete)?$/, () =>
      page.locator('input[type=file][aria-label="Choose slides file"]').setInputFiles(file(slides)),
    );
    await page.getByLabel('Video link').fill(VIDEO);
    await apiJson(page, 'PUT', /\/submission\/video/, () => page.getByRole('button', { name: 'Save link' }).click());
  }

  await test.step('9. The teams upload their work and use the Pitch Coach', async () => {
    await prepareRoom(ali, 'GreenCup_Proposal.docx', 'GreenCup_Pitch_Slides.pdf');
    await prepareRoom(ravi, 'FixIt_Proposal.docx', 'FixIt_Pitch_Slides.pdf');

    for (const student of [ali, ravi]) {
      const page = student.page;
      // The proposal is processed in the background (text, sanitiser, chunks, embeddings).
      await expect(async () => {
        await page.reload();
        await expect(page.getByRole('button', { name: /Check my draft/ })).toBeEnabled({ timeout: 2_000 });
      }).toPass({ timeout: 120_000 });
      const review = await coachAnswer(page, 'review', () => page.getByRole('button', { name: /Check my draft/ }).click());
      expect(review.status, `the draft check finished (${review.error ?? 'no error'})`).toBe('completed');
      expect(review.items.length, 'the Coach reports on every criterion').toBe(4);
      await expect(page.getByText(/criteria reviewed/)).toBeVisible({ timeout: 30_000 }); // the page picked it up

      // The info pop-up says what the Coach will and will not do.
      await page.getByRole('button', { name: 'What can it help with?' }).click();
      await expect(page.getByRole('dialog').getByText('Write, rewrite or polish any part of your proposal.')).toBeVisible();
      await page.keyboard.press('Escape');

      await page.getByRole('tab', { name: 'Ask a question' }).click();
      await page.getByPlaceholder(/which part of our proposal/i).fill('Write my risk section for me');
      const refused = await coachAnswer(page, 'ask', () => page.getByRole('button', { name: 'Ask the Coach' }).click());
      expect(refused.refused, 'the Coach refuses to write the work').toBe(true);
      await expect(page.getByText('The Coach cannot answer that')).toBeVisible({ timeout: 30_000 });
      await expect(page.getByText(/never writes|will not write|cannot write|can't write|not write/i).first()).toBeVisible();

      // A question about improving the team's own work is coaching: it is answered, not refused.
      await page.getByPlaceholder(/which part of our proposal/i).fill('What are the things I can do to improve my proposal?');
      const improve = await coachAnswer(page, 'ask', () => page.getByRole('button', { name: 'Ask the Coach' }).click());
      expect(improve.refused, 'an improvement question is answered').toBe(false);

      await page.getByPlaceholder(/which part of our proposal/i).fill('What does the brief say about the main supplier?');
      const answer = await coachAnswer(page, 'ask', () => page.getByRole('button', { name: 'Ask the Coach' }).click());
      expect(answer.status, `the question was answered (${answer.error ?? 'no error'})`).toBe('completed');
      expect(answer.refused).toBe(false);
      expect(JSON.stringify(answer.brief_quote ?? answer.answer ?? '').toLowerCase()).toContain('supplier');
    }
  });

  async function invest(who: Persona, role: 'student' | 'investor', team: string, amount: number): Promise<number> {
    const page = who.page;
    await page.goto(`/${role}/c/${campaignId}/teams/${teamIds[team]}`);
    await acknowledgeNotice(page);
    const button = page.getByRole('button', { name: /Invest in this team|Add to your investment/ });
    if (!(await button.isVisible().catch(() => false))) return 0;
    await button.click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Amount to invest').fill(String(amount));
    const [response] = await Promise.all([
      page.waitForResponse((r) => r.request().method() === 'POST' && /\/investments$/.test(r.url())),
      dialog.getByRole('button', { name: /^Invest/ }).click(),
    ]);
    return response.status();
  }

  await test.step('10. The investment window: students and the investor back teams', async () => {
    await transition(lecturer.page, campaignId, 'Start the investment window');
    expect(await invest(ali, 'student', 'FixIt Corner', 400)).toBe(201);
    expect(await invest(mei, 'student', 'FixIt Corner', 300)).toBe(201);
    expect(await invest(ravi, 'student', 'GreenCup', 400)).toBe(201);
    expect(await invest(sara, 'student', 'GreenCup', 300)).toBe(201);
    expect(await invest(investor, 'investor', 'GreenCup', 500)).toBe(201);
    expect(await invest(investor, 'investor', 'FixIt Corner', 200)).toBe(201);

    // The rules hold: no investing in your own team, and at most V$500 per team.
    const own = await ali.page.request.post(`/api/campaigns/${campaignId}/investments`, {
      data: { team_id: teamIds['GreenCup'], amount: 50 },
      headers: { 'X-PF-Request': '1' },
    });
    expect(own.status()).toBeGreaterThanOrEqual(400);
    const overCap = await ali.page.request.post(`/api/campaigns/${campaignId}/investments`, {
      data: { team_id: teamIds['FixIt Corner'], amount: 200 },
      headers: { 'X-PF-Request': '1' },
    });
    expect(overCap.status()).toBeGreaterThanOrEqual(400);

    // The lecturer's overview shows the money that came in.
    await lecturer.page.goto(`/lecturer/campaigns/${campaignId}`);
    await waitForText(lecturer.page.locator('main'), /2,100|2100/);
  });

  await test.step('11. Lock, then run the AI Judge', async () => {
    await transition(lecturer.page, campaignId, 'Close and lock submissions');
    const page = lecturer.page;
    await page.goto(`/lecturer/campaigns/${campaignId}/judging`);
    await apiJson(page, 'POST', `/campaigns/${campaignId}/judging/runs`, async () => {
      await page.getByRole('button', { name: /Run AI Judge/ }).click();
      // A confirmation may appear first; otherwise the run starts at once.
      const dialog = page.locator('[role=alertdialog]').last();
      await dialog.waitFor({ state: 'visible', timeout: 3_000 }).catch(() => undefined);
      if (await dialog.isVisible()) await dialog.getByRole('button').last().click();
    }, 60_000); // a busy small server (t3.micro, swap) may take longer than usual to commit
    // Offline AI finishes in seconds; free-tier real models may need several minutes.
    await waitForText(page.locator('main'), /has finished|Start your review|Finished/i, Number(process.env.PF_JUDGE_TIMEOUT_MS ?? 900_000));
  });

  await test.step('12. The integrity report shows the hidden instruction in FixIt', async () => {
    const page = lecturer.page;
    await page.goto(`/lecturer/campaigns/${campaignId}?tab=integrity`);
    await waitForText(page.locator('main'), /Text removed before the AI read it/);
    const report = await (await page.request.get(`/api/campaigns/${campaignId}/integrity`)).json();
    const flagged = (report.sanitisation as any[]).map((f) => f.team?.display_name ?? f.team?.name);
    expect(flagged, 'the hidden instruction in FixIt was removed and reported').toContain('FixIt Corner');
    expect(flagged, 'GreenCup has nothing hidden').not.toContain('GreenCup');
  });

  await test.step('13. Review: mark escalations, override one score, publish', async () => {
    await transition(lecturer.page, campaignId, 'Start the review');
    const page = lecturer.page;
    // The evaluation lab: one dashboard with three checks, and two presets with a time estimate.
    // The test never starts a run: on the live site that would spend the free AI quota.
    await page.goto(`/lecturer/campaigns/${campaignId}/evaluation`);
    await expect(page.getByText('Can the AI Judge be trusted?')).toBeVisible();
    for (const check of ['Consistency', 'Evidence', 'Agreement with you']) {
      await expect(page.getByRole('heading', { name: check, exact: true })).toBeVisible();
    }
    await expect(page.getByRole('radio', { name: /Quick/ })).toBeVisible();
    await expect(page.getByRole('radio', { name: /Standard/ })).toBeVisible();
    await expect(page.getByText(/About \d+–\d+ minutes/).first()).toBeVisible();
    await expect(page.getByRole('button', { name: /Run the Quick evaluation/ })).toBeEnabled();
    await expect(page.getByRole('heading', { name: 'Blind marking' })).toBeVisible();
    for (const team of ['GreenCup', 'FixIt Corner']) {
      await page.goto(`/lecturer/campaigns/${campaignId}/judging/${teamIds[team]}`);
      await expect(page.getByText(/Rubric score/).first()).toBeVisible();
      // Any criterion the Judge escalated must be marked by hand before publishing.
      const toMark = page.getByRole('button', { name: 'Mark manually' });
      for (let left = await toMark.count(); left > 0; left--) {
        await toMark.first().click();
        const dialog = page.getByRole('dialog');
        await fill(dialog.locator('input[type=number]'), '12');
        await fill(dialog.locator('textarea'), 'Marked by the lecturer during the end-to-end test.');
        await apiJson(page, 'POST', /\/judge-scores\/.+\/override/, () => dialog.getByRole('button', { name: /Save mark/ }).click());
        await expect(dialog).toBeHidden();
        await expect(toMark).toHaveCount(left - 1); // the card now says "Change your mark"
      }
    }
    // One override with a reason, on GreenCup's first criterion.
    await page.goto(`/lecturer/campaigns/${campaignId}/judging/${teamIds['GreenCup']}`);
    const override = page.getByRole('button', { name: 'Override score' }).first();
    await expect(override, 'the Judge verified at least one GreenCup criterion').toBeVisible();
    await override.click();
    const overrideDialog = page.getByRole('dialog');
    await fill(overrideDialog.locator('input[type=number]'), '22');
    await fill(overrideDialog.locator('textarea'), 'Strong first-hand survey evidence; the lecturer adjusts the AI score.');
    await apiJson(page, 'POST', /\/judge-scores\/.+\/override/, () => overrideDialog.getByRole('button', { name: 'Save override' }).click());
    await expect(overrideDialog).toBeHidden();

    await page.goto(`/lecturer/campaigns/${campaignId}/judging`);
    await page.getByRole('button', { name: 'Confirm and publish' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByText('I have read the integrity report').click();
    await apiJson(page, 'POST', `/campaigns/${campaignId}/awards/publish`, () => dialog.getByRole('button', { name: 'Publish results' }).click());
    await waitForText(page.locator('main'), /published/i);
  });

  await test.step('14. Students and the investor see the published results', async () => {
    for (const [who, role] of [
      [ali, 'student'],
      [ravi, 'student'],
      [investor, 'investor'],
    ] as const) {
      await who.page.goto(`/${role}/c/${campaignId}/results`);
      await waitForText(who.page.locator('main'), /The podium|Ranking/);
      await waitForText(who.page.locator('main'), /GreenCup/);
    }
    const results = await (await ali.page.request.get(`/api/campaigns/${campaignId}/results`)).json();
    expect(results.status).toBe('published');
    expect(results.podium[0].display_name, 'the strong proposal wins').toBe('GreenCup');
  });

  await test.step('15. Privacy: another lecturer cannot see this campaign', async () => {
    const other = await persona(browser);
    await acceptInvite(other.page, links[P.other.email]);
    await expect(other.page.getByText(TITLE)).toHaveCount(0);
    const direct = await other.page.request.get(`/api/campaigns/${campaignId}`);
    expect([403, 404]).toContain(direct.status());
    await other.context.close();
  });

  await test.step('16. Audit trail, evaluation lab and archive', async () => {
    const page = lecturer.page;
    await page.goto(`/lecturer/campaigns/${campaignId}?tab=audit`);
    await waitForText(page.locator('main'), /award|publish/i);
    await apiJson(page, 'GET', `/campaigns/${campaignId}/audit/verify`, () => page.getByRole('button', { name: 'Verify chain' }).click());
    await waitForText(page.locator('main'), /intact|verified|unbroken/i);

    await page.goto(`/lecturer/campaigns/${campaignId}/evaluation`);
    await expect(page.getByText('Consistency').first()).toBeVisible();

    await transition(page, campaignId, 'Archive the campaign');
    await page.goto(`/lecturer/campaigns/${campaignId}?tab=controls`);
    await waitForText(page.locator('main'), /archived/i);
  });

  await test.step('17. Password reset through the emailed link', async () => {
    const page = (await persona(browser)).page;
    await page.goto('/forgot-password');
    await page.locator('#email').fill(P.mei.email);
    const answer = await apiJson(page, 'POST', '/api/auth/forgot-password', () =>
      page.getByRole('button', { name: /send|reset/i }).last().click(),
    );
    const link = answer.dev_link ?? (await outboxLink(admin.page, P.mei.email, /\/reset-password\//));
    await page.goto(new URL(link).pathname);
    await page.locator('#password').fill('NewPass2026');
    await page.locator('#confirm').fill('NewPass2026');
    await apiJson(page, 'POST', '/api/auth/reset-password', () => page.getByRole('button', { name: /save|reset|change|set/i }).last().click());
    await signIn((await persona(browser)).page, P.mei.email, 'NewPass2026');
  });

  await test.step('18. The lecturer deletes the campaign; its participants are told it is gone', async () => {
    if (process.env.PF_KEEP_CAMPAIGN) return; // keep it for docs/tools/screenshots.js
    const page = lecturer.page;
    await page.goto(`/lecturer/campaigns/${campaignId}?tab=controls`);
    await page.getByRole('button', { name: 'Delete campaign' }).click();
    const dialog = page.locator('[role=alertdialog]').last();
    await expect(dialog).toBeVisible();
    const confirm = dialog.getByRole('button', { name: 'Delete permanently' });
    await expect(confirm, 'the title must be typed first').toBeDisabled();
    await dialog.getByRole('textbox').fill(TITLE);
    await apiJson(page, 'DELETE', `/campaigns/${campaignId}`, () => confirm.click());
    await page.waitForURL('**/lecturer');
    await expect(page.getByText(`"${TITLE}" was deleted.`)).toBeVisible();
    await expect(page.locator('main').getByText(TITLE)).toHaveCount(0);
    await ali.page.goto(`/student/c/${campaignId}/room`);
    await expect(ali.page.getByText('This campaign is no longer available')).toBeVisible();
  });

  for (const p of [admin, lecturer, ali, mei, ravi, sara, investor]) await p.context.close();
});
