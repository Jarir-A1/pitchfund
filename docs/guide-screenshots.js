// Takes the guide's screenshots of the running app (http://localhost:3000) with red markers
// around the thing to click. Run it while the app is running, from the pitchfund folder.
// The two helper packages live outside the project (install them once):
//   npm install --prefix %TEMP%\pf-guide playwright docx
//   set NODE_PATH=%TEMP%\pf-guide\node_modules
//   node docs/guide-screenshots.js docs/guide-images
// Then rebuild the guide with docs/guide-source.js.
const path = require("path");
const { chromium } = require("playwright");

const BASE = "http://localhost:3000";
const OUT = process.argv[2];

async function waitForApp(page) {
  for (let i = 0; i < 90; i++) {
    try {
      const r = await page.request.get(`${BASE}/api/health`);
      if (r.ok()) return;
    } catch { /* not up yet */ }
    await page.waitForTimeout(2000);
  }
  throw new Error("app did not come up");
}

async function signIn(page, demoKey) {
  const r = await page.request.post(`${BASE}/api/demo/login`, {
    data: { demo_key: demoKey },
    headers: { "X-PF-Request": "1" },
  });
  if (!r.ok()) throw new Error(`demo login ${demoKey} failed: ${r.status()}`);
}

// Draws a red rounded box around each locator, with a label pill next to it.
async function mark(page, items) {
  const boxes = [];
  for (const { locator, label, side } of items) {
    await locator.scrollIntoViewIfNeeded();
    const b = await locator.boundingBox();
    if (!b) throw new Error(`no box for ${label}`);
    boxes.push({ ...b, label, side: side || "above" });
  }
  await page.evaluate((boxes) => {
    for (const b of boxes) {
      const pad = 5;
      const ring = document.createElement("div");
      Object.assign(ring.style, {
        position: "fixed", left: `${b.x - pad}px`, top: `${b.y - pad}px`,
        width: `${b.width + pad * 2}px`, height: `${b.height + pad * 2}px`,
        border: "3px solid #DC2626", borderRadius: "10px", zIndex: 2147483646,
        boxShadow: "0 0 0 3px rgba(220,38,38,0.18)", pointerEvents: "none",
      });
      ring.className = "pf-shot-mark";
      document.body.appendChild(ring);
      if (!b.label) continue;
      const tag = document.createElement("div");
      tag.textContent = b.label;
      Object.assign(tag.style, {
        position: "fixed", zIndex: 2147483647, background: "#DC2626", color: "#fff",
        font: "600 14px/1.2 Segoe UI, Arial, sans-serif", padding: "6px 10px",
        borderRadius: "999px", whiteSpace: "nowrap", pointerEvents: "none",
        boxShadow: "0 2px 6px rgba(0,0,0,0.25)",
      });
      tag.className = "pf-shot-mark";
      document.body.appendChild(tag);
      const t = tag.getBoundingClientRect();
      let left, top;
      if (b.side === "above") { left = b.x; top = b.y - pad - t.height - 8; }
      else if (b.side === "below") { left = b.x; top = b.y + b.height + pad + 8; }
      else if (b.side === "left") { left = b.x - pad - t.width - 10; top = b.y + b.height / 2 - t.height / 2; }
      else { left = b.x + b.width + pad + 10; top = b.y + b.height / 2 - t.height / 2; }
      left = Math.max(6, Math.min(left, window.innerWidth - t.width - 6));
      top = Math.max(6, Math.min(top, window.innerHeight - t.height - 6));
      Object.assign(tag.style, { left: `${left}px`, top: `${top}px` });
    }
  }, boxes);
}

async function clearMarks(page) {
  await page.evaluate(() => document.querySelectorAll(".pf-shot-mark").forEach((e) => e.remove()));
}

async function shot(page, name) {
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(OUT, name) });
  console.log("saved", name);
}

async function settle(page) {
  // Let fonts, data and entrance animations finish before the picture is taken.
  await page.waitForTimeout(1800);
}

(async () => {
  const browser = await chromium.launch({
    // If Playwright asks you to install its browser, set PW_CHROMIUM to any chrome.exe instead.
    executablePath: process.env.PW_CHROMIUM || undefined,
  });
  const context = await browser.newContext({
    viewport: { width: 1280, height: 800 },
    deviceScaleFactor: 1.5,
    colorScheme: "light",
  });
  await context.addInitScript(() => {
    try { localStorage.setItem("pitchfund.theme", "light"); } catch { /* ignore */ }
  });
  const page = await context.newPage();
  page.setDefaultTimeout(120000); // the dev server compiles each page on its first visit
  await waitForApp(page);

  // 1. Sign-in page with the demo accounts list
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" });
  await page.getByRole("button", { name: /Nurul Huda/ }).waitFor();
  await settle(page);
  await page.locator("input#email").blur();
  await mark(page, [{ locator: page.locator("ul:has(button:has-text('Nurul Huda'))"), label: "Click a name to sign in", side: "left" }]);
  await shot(page, "01-sign-in.png");
  await page.setViewportSize({ width: 1280, height: 800 });

  // 2. Lecturer home: the account menu and the Guided tour button
  await signIn(page, "lecturer");
  await page.goto(`${BASE}/lecturer`, { waitUntil: "domcontentloaded" });
  const menuButton = page.locator("button:has-text('aisha.rahman@apu.edu.my')").first();
  await menuButton.waitFor();
  const tourButton = page.getByRole("button", { name: "Guided tour", exact: true });
  await tourButton.waitFor();
  await settle(page);
  await mark(page, [
    { locator: menuButton, label: "Account menu", side: "above" },
    { locator: tourButton, label: "Start the tour here", side: "above" },
  ]);
  await shot(page, "02-home-menu-and-tour.png");
  await clearMarks(page);

  // 3. The account menu open, with Reset demo data
  await menuButton.click();
  const reset = page.getByRole("menuitem", { name: "Reset demo data" });
  await reset.waitFor();
  await page.waitForTimeout(500);
  await mark(page, [{ locator: reset, label: "Puts the demo back to the start", side: "right" }]);
  await shot(page, "03-account-menu.png");
  await clearMarks(page);
  await page.keyboard.press("Escape");
  await page.waitForTimeout(400);

  // 4. The guided tour panel
  await tourButton.click();
  const takeMe = page.locator(":is(a,button):text-is('Take me there')").first();
  await takeMe.waitFor();
  await page.waitForTimeout(700);
  await mark(page, [{ locator: takeMe, label: "Opens the right page", side: "above" }]);
  await shot(page, "04-guided-tour.png");
  await clearMarks(page);
  await page.keyboard.press("Escape");

  // 5. Admin: System status with the two Test connection buttons
  await signIn(page, "admin");
  await page.goto(`${BASE}/admin/system`, { waitUntil: "domcontentloaded" });
  const tests = page.getByRole("button", { name: "Test connection" });
  await tests.first().waitFor();
  await settle(page);
  // Scroll so both AI cards are in view, then mark both buttons.
  await tests.first().scrollIntoViewIfNeeded();
  await mark(page, [
    { locator: tests.nth(0), label: "Press it on both cards", side: "left" },
    { locator: tests.nth(1), label: "" },
  ]);
  // Crop just above the "Services" heading, so the local folder path further down is not shown.
  const servicesTop = await page.getByRole("heading", { name: "Services" }).evaluate((el) => el.getBoundingClientRect().top);
  await page.waitForTimeout(400);
  const height = Math.round(Math.min(800, servicesTop - 8));
  await page.screenshot({ path: path.join(OUT, "05-system-status.png"), clip: { x: 0, y: 0, width: 1280, height } });
  console.log("saved 05-system-status.png", height);

  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
