const fs = require("fs");
const {
  Document, Packer, Paragraph, TextRun, HeadingLevel, AlignmentType, Table, TableRow, TableCell,
  WidthType, ShadingType, BorderStyle, LevelFormat, Footer, PageNumber, TableOfContents, PageBreak,
} = require("docx");

const FONT = "Calibri";
const MONO = "Consolas";
const NAVY = "1E3A5F";

// ---------- helpers ----------
const run = (text, opts = {}) => new TextRun({ text, font: opts.mono ? MONO : FONT, size: opts.size ?? 22, bold: opts.bold, italics: opts.italics, color: opts.color });
function rich(parts) {
  // parts: strings, or [text, {bold|mono|italics}]
  return parts.map((p) => (typeof p === "string" ? run(p) : run(p[0], p[1])));
}
const P = (...parts) => new Paragraph({ children: rich(parts), spacing: { after: 140, line: 300 } });
const H1 = (t) => new Paragraph({ heading: HeadingLevel.HEADING_1, children: [new TextRun({ text: t })] });
const H2 = (t) => new Paragraph({ heading: HeadingLevel.HEADING_2, children: [new TextRun({ text: t })] });
const H3 = (t) => new Paragraph({ heading: HeadingLevel.HEADING_3, children: [new TextRun({ text: t })] });

let listId = 0;
const numberingConfigs = [];
function steps(items) {
  const ref = `steps-${listId++}`;
  numberingConfigs.push({
    reference: ref,
    levels: [{ level: 0, format: LevelFormat.DECIMAL, text: "%1.", alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 460, hanging: 340 } } } }],
  });
  return items.map((item) => new Paragraph({ numbering: { reference: ref, level: 0 }, children: rich(Array.isArray(item) ? item : [item]), spacing: { after: 100, line: 290 } }));
}
function bullets(items) {
  return items.map((item) => new Paragraph({ numbering: { reference: "bullets", level: 0 }, children: rich(Array.isArray(item) ? item : [item]), spacing: { after: 80, line: 290 } }));
}
function code(...lines) {
  return lines.map((line, i) => new Paragraph({
    children: [new TextRun({ text: line, font: MONO, size: 19, color: "1F2937" })],
    shading: { type: ShadingType.CLEAR, fill: "F1F1EC", color: "auto" },
    spacing: { before: i === 0 ? 60 : 0, after: i === lines.length - 1 ? 160 : 0 },
    indent: { left: 200, right: 200 },
  }));
}
function note(label, text, fill = "E9EEF5", bar = NAVY) {
  return new Paragraph({
    children: [run(label + " ", { bold: true, color: bar }), ...rich(Array.isArray(text) ? text : [text])],
    shading: { type: ShadingType.CLEAR, fill, color: "auto" },
    border: { left: { style: BorderStyle.SINGLE, size: 18, color: bar, space: 8 } },
    spacing: { before: 80, after: 180, line: 290 },
    indent: { left: 160, right: 160 },
  });
}
const warn = (text) => note("Important:", text, "FDF3E1", "8F5A00");

function table(headers, rows, widths) {
  const total = widths.reduce((a, b) => a + b, 0);
  const cell = (text, isHeader, w) => new TableCell({
    width: { size: w, type: WidthType.DXA },
    shading: isHeader ? { type: ShadingType.CLEAR, fill: NAVY, color: "auto" } : undefined,
    margins: { top: 70, bottom: 70, left: 110, right: 110 },
    children: [isHeader
      ? new Paragraph({ children: [new TextRun({ text: String(text), font: FONT, size: 20, bold: true, color: "FFFFFF" })] })
      : new Paragraph({ children: rich(Array.isArray(text) ? text : [text]).map((r) => r), spacing: { after: 0 } })],
  });
  return new Table({
    width: { size: total, type: WidthType.DXA },
    columnWidths: widths,
    rows: [
      new TableRow({ tableHeader: true, children: headers.map((h, i) => cell(h, true, widths[i])) }),
      ...rows.map((r) => new TableRow({ cantSplit: true, children: r.map((c, i) => cell(c, false, widths[i])) })),
    ],
  });
}
const spacer = () => new Paragraph({ children: [], spacing: { after: 120 } });

// ---------- content ----------
const content = [];
content.push(
  new Paragraph({ children: [new TextRun({ text: "PitchFund", font: FONT, size: 56, bold: true, color: NAVY })], spacing: { before: 2400, after: 120 } }),
  new Paragraph({ children: [new TextRun({ text: "Setup, API Keys and Deployment Guide", font: FONT, size: 36, color: "374151" })], spacing: { after: 480 } }),
  P("Developing Simulated Crowdfunding Platform with Artificial Intelligence Based Coach and Judge for Business Pitch"),
  P("Sayed Jarir Ahmed (TP080421) · BSc (Hons) Computer Science (Artificial Intelligence) · Asia Pacific University"),
  P("This guide explains three things. How to run PitchFund on your own computer. How to add your AI API keys. And how to put the whole platform live on the internet."),
  new Paragraph({ children: [new PageBreak()] }),
  new TableOfContents("Contents", { hyperlink: true, headingStyleRange: "1-2" }),
  new Paragraph({ children: [new PageBreak()] }),
);

// 1
content.push(
  H1("1. What you are setting up"),
  P("PitchFund has three parts. They always run together."),
  table(["Part", "What it does", "Technology"], [
    ["Database", "Stores users, campaigns, the ledger, documents and scores. It also enforces the security rules.", "PostgreSQL 17 with pgvector"],
    ["Backend (API)", "All business logic, the RAG pipeline, the Pitch Coach and the AI Judge. Runs a background job worker.", "Python 3.12, FastAPI"],
    ["Frontend (web app)", "The website people use. It forwards every /api request to the backend.", "Next.js 16, React 19"],
  ], [1900, 4700, 2426]),
  spacer(),
  P("The AI keys are optional. Without any key, PitchFund uses its built-in offline Coach and Judge. They are simple, transparent rules, and the app labels them clearly. Every feature still works, so you can demo the full flow before you buy anything."),
  P("The project folder is called ", ["pitchfund", { mono: true }], ". All commands in this guide start inside that folder unless a step says otherwise."),
);

// 2
content.push(
  H1("2. Before you start"),
  H2("2.1 Tools to install on your computer"),
  table(["Tool", "Why you need it", "Where to get it"], [
    ["Git", "To copy the code and push it to GitHub.", "git-scm.com/downloads"],
    ["Docker Desktop (recommended)", "Runs the database, backend and frontend with one command.", "docker.com/products/docker-desktop"],
    ["uv (only without Docker)", "Installs Python 3.12 and the backend libraries.", "docs.astral.sh/uv"],
    ["Node.js 22 (only without Docker)", "Runs the Next.js frontend.", "nodejs.org"],
    ["Anaconda or Miniconda (only without Docker)", "Installs PostgreSQL with pgvector on Windows.", "anaconda.com/download"],
  ], [2700, 3600, 2726]),
  spacer(),
  P("Pick one path. Docker is easier and matches how the project is deployed. The no-Docker path is useful if Docker Desktop is too heavy for your laptop."),
  H2("2.2 Accounts you need for going live (all have free plans)"),
  bullets ? null : null,
);
content.push(...bullets([
  [["GitHub", { bold: true }], " to store the code. Render and Vercel deploy from it."],
  [["Neon", { bold: true }], " (neon.tech) for the free PostgreSQL database. Supabase also works."],
  [["Render", { bold: true }], " (render.com) for the backend."],
  [["Vercel", { bold: true }], " (vercel.com) for the frontend."],
]));
content.push(warn("Never put API keys or passwords into the code or into GitHub. They only go into a .env file on your computer, or into the Environment settings of Render. The .env file is already listed in .gitignore."));

// 3
content.push(
  H1("3. Run PitchFund on your computer"),
  H2("3.1 Option A: with Docker (easiest)"),
);
content.push(...steps([
  "Install and open Docker Desktop. Wait until it says it is running.",
  "Open a terminal in the pitchfund folder.",
  ["Copy the example settings file: ", ["copy .env.example .env", { mono: true }], " on Windows, or ", ["cp .env.example .env", { mono: true }], " on macOS and Linux."],
  "Open .env in VS Code. For a local test you can leave everything as it is. Add API keys later (section 4).",
  ["Start everything: ", ["docker compose up --build", { mono: true }], ". The first build takes 5 to 10 minutes. It downloads Python, Node and the embedding model."],
  ["When the log shows that the frontend is ready, open ", ["http://localhost:3000", { mono: true }], ". Demo data is created on the first start."],
  ["To stop, press Ctrl+C. Next time ", ["docker compose up", { mono: true }], " starts in seconds. Your data stays in a Docker volume."],
]));
content.push(
  note("Tip:", ["To wipe everything and start again, run ", ["docker compose down -v", { mono: true }], ". The -v flag deletes the database volume."]),
  H2("3.2 Option B: without Docker (Windows)"),
  P("This path uses three helper scripts in the scripts folder. Run them in PowerShell from the pitchfund folder."),
);
content.push(...steps([
  ["Start the database: ", [".\\scripts\\dev-db-windows.ps1", { mono: true }], ". The first run installs PostgreSQL 16 and pgvector with conda (about 3 minutes). It runs on port 5433 with user postgres and password postgres."],
  ["Create the backend settings file: copy ", ["backend\\.env.example", { mono: true }], " to ", ["backend\\.env", { mono: true }], "."],
  ["Start the backend in a second terminal: ", [".\\scripts\\dev-backend.ps1", { mono: true }], ". It installs the Python libraries, creates the tables, loads the demo data and starts the API on port 8000."],
  ["Start the frontend in a third terminal: ", [".\\scripts\\dev-frontend.ps1", { mono: true }], ". It installs the Node packages and starts the website on port 3000."],
  ["Open ", ["http://localhost:3000", { mono: true }], ". The API documentation is at ", ["http://localhost:8000/api/docs", { mono: true }], "."],
]));
content.push(
  P("If PowerShell blocks the scripts, run this once in the same window: ", ["Set-ExecutionPolicy -Scope Process Bypass", { mono: true }], "."),
  H2("3.3 Sign in and try it"),
  P("Every demo account uses the password ", ["demo1234", { mono: true, bold: true }], ". The sign-in page also has one-click buttons for each account."),
  table(["Role", "Email", "What to try"], [
    ["Admin", "admin@apu.edu.my", "Add a lecturer. Open System status and test the AI connection."],
    ["Lecturer", "aisha.rahman@apu.edu.my", "Manage ENT301, lock it, run the AI Judge, check the evidence, publish awards."],
    ["Student", "tp080392@mail.apu.edu.my", "Upload a proposal, run the Pitch Coach, invest in another team."],
    ["Investor", "tan.wk@alumni.apu.edu.my", "Browse pitches, invest, see your portfolio and the results."],
  ], [1500, 3300, 4226]),
  spacer(),
  P("Press ", ["Guided tour", { bold: true }], " at the bottom right. It lists twelve steps that cover every feature. Each step has a Take me there button that switches account and opens the right page for you. ", ["Reset demo data", { bold: true }], " in the account menu puts everything back to the start."),
  H2("3.4 Run the automated tests"),
  P("The backend has more than 600 tests. They run against a real PostgreSQL database, because the security rules live in the database."),
  ...code("cd backend", "uv run pytest", "", "cd ../frontend", "npm run typecheck", "npm run lint", "npm run build"),
  P("The backend tests need the local database from section 3.2 (port 5433). With Docker only, set PF_TEST_PG_PORT to the port where your test database runs."),
);

// 4
content.push(
  H1("4. Add your AI API keys"),
  H2("4.1 How PitchFund chooses the models"),
  P("Your IR asks for two different model families. The Pitch Coach and the AI Judge must not share a model (NFR3). PitchFund checks this when it starts. If both come from the same family, it blocks the Judge and shows the reason to the admin."),
  table(["Preset (AI_PRESET)", "Pitch Coach", "AI Judge", "Keys needed"], [
    ["paid", "OpenAI GPT-5 Nano", "Anthropic Claude Haiku 5.5", "OPENAI_API_KEY and ANTHROPIC_API_KEY"],
    ["free", "Google Gemini Flash (free tier)", "gpt-oss-120b on Groq (free tier)", "GEMINI_API_KEY and GROQ_API_KEY"],
    ["auto (default)", "Picked from the keys you add", "Picked from the keys you add", "Any of the four"],
    ["offline", "Built-in rules", "Built-in rules", "None"],
  ], [1800, 2300, 2500, 2426]),
  spacer(),
  P("With ", ["auto", { mono: true }], ", each role picks its own provider. The Coach uses OpenAI if that key exists, then Gemini, then offline. The Judge uses Anthropic, then Groq, then offline. You can mix them, but the family check still applies."),
  H2("4.2 Paid option: OpenAI and Anthropic"),
  H3("OpenAI key (Pitch Coach)"),
);
content.push(...steps([
  ["Go to ", ["platform.openai.com", { mono: true }], " and sign in."],
  "Open Settings, then Billing. Add a payment method and a small credit, for example US$5.",
  "Open API keys and press Create new secret key. Copy it. It starts with sk-.",
  ["Put it in .env as ", ["OPENAI_API_KEY=your-key", { mono: true }], "."],
]));
content.push(
  H3("Anthropic key (AI Judge)"),
);
content.push(...steps([
  ["Go to ", ["console.anthropic.com", { mono: true }], " (the Claude Console) and sign in."],
  "Open Billing and buy a small amount of credit, for example US$5.",
  "Open API keys, press Create Key, give it a name such as pitchfund, and copy it. It starts with sk-ant-.",
  ["Put it in .env as ", ["ANTHROPIC_API_KEY=your-key", { mono: true }], "."],
]));
content.push(
  P("Cost is low. GPT-5 Nano costs about US$0.05 per million input tokens and Claude Haiku 5.5 about US$0.10. Judging the four demo proposals costs well under one US cent per run. Running the full consistency study (ten runs) is still only a few cents."),
  H2("4.3 Free option: Google Gemini and Groq"),
  H3("Gemini key (Pitch Coach)"),
);
content.push(...steps([
  ["Go to ", ["aistudio.google.com", { mono: true }], " and sign in with a Google account."],
  "Press Get API key, then Create API key. Copy it.",
  ["Put it in .env as ", ["GEMINI_API_KEY=your-key", { mono: true }], "."],
]));
content.push(H3("Groq key (AI Judge)"));
content.push(...steps([
  ["Go to ", ["console.groq.com", { mono: true }], " and sign up."],
  "Open API Keys, press Create API Key and copy it. It starts with gsk_.",
  ["Put it in .env as ", ["GROQ_API_KEY=your-key", { mono: true }], "."],
]));
content.push(
  warn("Gemini's free tier may use your prompts to improve Google's products. That is fine for the demo data. It is not suitable for real student work under the PDPA 2010 (your NFR11). For a real cohort, use the paid option or a paid Gemini key."),
  P("Free tiers have strict rate limits. PitchFund handles this. When a provider says \"too many requests\", the Judge waits and retries by itself (NFR14). A run may simply take longer."),
  H2("4.4 Where the keys go"),
  table(["How you run it", "Where to put the keys", "Then"], [
    ["Docker on your computer", "The .env file in the pitchfund folder", "docker compose up -d --build"],
    ["Without Docker", "backend\\.env", "Stop and start dev-backend.ps1"],
    ["Render (live)", "Render dashboard → your service → Environment", "Save. Render redeploys by itself."],
  ], [2600, 3800, 2626]),
  spacer(),
  H2("4.5 Check that the keys work"),
);
content.push(...steps([
  "Sign in as the admin (admin@apu.edu.my).",
  "Open System status in the sidebar.",
  "Check the Coach and Judge cards. They show the provider, the model and the family. A red notice appears if the two families are the same.",
  "Press Test connection on each card. A green result with the response time means the key works. An error message tells you what is wrong, for example a rejected key.",
]));
content.push(
  note("Note about GPT-5 Nano:", "OpenAI has marked gpt-5-nano as deprecated. It shuts down on 11 December 2026. PitchFund already handles this. If OpenAI stops serving gpt-5-nano, the Coach switches to gpt-6-luna by itself. You can also switch now by adding AI_COACH_MODEL=gpt-6-luna to your settings."),
);

// 5
content.push(
  H1("5. Put PitchFund live on the internet"),
  P("There are two good ways. Option A costs nothing and is enough for the viva and for testing with users. Option B costs about US$5 to US$6 a month and keeps the site awake all the time."),
  H2("5.1 Option A: free (Neon + Render + Vercel)"),
  H3("Step 1. Put the code on GitHub"),
);
content.push(...steps([
  "Create a new empty repository on github.com, for example pitchfund. Keep it private if you prefer.",
  "In the pitchfund folder, connect it and push:",
]));
content.push(...code("git remote add origin https://github.com/<your-username>/pitchfund.git", "git push -u origin main"));
content.push(H3("Step 2. Create the database on Neon"));
content.push(...steps([
  "Sign up at neon.tech and create a project. Choose the region AWS Asia Pacific (Singapore).",
  "Open Connect. Turn connection pooling OFF, so you get the direct connection string. PitchFund needs a direct connection for its live updates.",
  ["Copy the string. It looks like ", ["postgresql://user:password@ep-xxx.ap-southeast-1.aws.neon.tech/neondb?sslmode=require", { mono: true }], ". Paste it exactly as it is. PitchFund converts it for you."],
]));
content.push(
  P("You do not need to create any tables. The backend creates them, and the pgvector extension, the first time it starts."),
  H3("Step 3. Deploy the backend on Render"),
);
content.push(...steps([
  "Sign up at render.com with your GitHub account.",
  "Press New, then Blueprint. Pick your pitchfund repository. Render reads the render.yaml file and prepares a free web service called pitchfund-api.",
  "Render asks for the values marked as secret. Paste your Neon string into DATABASE_URL. For PUBLIC_BASE_URL and ALLOWED_ORIGINS, type https://example.com for now. You will fix them in step 5.",
  "Add the API keys you have (section 4). Leave the others empty.",
  "Press Apply. The first build takes about 10 minutes.",
  ["When it shows Live, open ", ["https://pitchfund-api.onrender.com/api/health", { mono: true }], " (use your own service address). You should see status ok."],
]));
content.push(H3("Step 4. Deploy the frontend on Vercel"));
content.push(...steps([
  "Sign up at vercel.com with your GitHub account.",
  "Press Add New, then Project, and import the pitchfund repository.",
  ["Set Root Directory to ", ["frontend", { mono: true }], ". Vercel detects Next.js."],
  ["Under Environment Variables add ", ["BACKEND_INTERNAL_URL", { mono: true }], " with your Render address, for example https://pitchfund-api.onrender.com (no slash at the end)."],
  "Press Deploy. After about 2 minutes you get an address such as https://pitchfund.vercel.app.",
]));
content.push(H3("Step 5. Connect the two"));
content.push(...steps([
  "Go back to Render, open pitchfund-api, then Environment.",
  "Set PUBLIC_BASE_URL and ALLOWED_ORIGINS to your Vercel address, for example https://pitchfund.vercel.app.",
  "Save. Render restarts the service.",
  "Open your Vercel address. Sign in with a demo account. Everything should work.",
]));
content.push(
  H3("Limits of the free plan, and how to handle them"),
);
content.push(...bullets([
  "Render's free service sleeps after 15 minutes without visitors. The next visit takes about a minute to wake it. Before your viva, open the /api/health address a few minutes early.",
  "Render's free disk is wiped on every restart. Proposal text, chunks and scores live in the database, so judging keeps working. Downloads of the original uploaded files would be lost. To keep them, connect S3-compatible storage such as Supabase Storage or Cloudflare R2 (the STORAGE_BACKEND and S3_ settings in .env.example).",
  "Neon's free database pauses when idle and wakes on the first request. This adds a second or two.",
  "If you change BACKEND_INTERNAL_URL on Vercel, press Redeploy, because the value is used at build time.",
]));
content.push(
  H2("5.2 Option B: your own server with Docker (always on)"),
  P("Rent a small Linux server (Ubuntu, 2 GB RAM or more) from DigitalOcean, Hetzner or similar. You also need a domain name. A cheap one costs about US$10 a year."),
);
content.push(...steps([
  "In your domain's DNS settings, add an A record that points your domain (for example pitchfund.yourname.com) to the server's IP address.",
  ["Connect to the server with ", ["ssh root@<server-ip>", { mono: true }], " and install Docker: ", ["curl -fsSL https://get.docker.com | sh", { mono: true }], "."],
  ["Copy the code: ", ["git clone https://github.com/<your-username>/pitchfund.git && cd pitchfund", { mono: true }], "."],
  ["Create the settings: ", ["cp .env.example .env", { mono: true }], ". Edit it with nano. Set DOMAIN, PUBLIC_BASE_URL=https://your-domain, COOKIE_SECURE=true, a long SECRET_KEY, a new POSTGRES_PASSWORD and your API keys."],
  ["Start everything with HTTPS: ", ["docker compose --profile https up -d --build", { mono: true }], ". Caddy gets a free certificate automatically."],
  "Open https://your-domain.",
]));
content.push(
  P("To update the site later, run ", ["git pull", { mono: true }], " and then the same docker compose command again."),
  H2("5.3 Before using it with a real class"),
);
content.push(...bullets([
  ["Turn demo mode off: ", ["DEMO_MODE=false", { mono: true }], " and ", ["SEED_ON_STARTUP=false", { mono: true }], ". This removes demo sign-in, account switching and the reset button."],
  ["Create the first admin: ", ["docker compose exec backend python -m app.cli create-admin", { mono: true }], " (on Render, use the Shell tab with ", ["python -m app.cli create-admin", { mono: true }], ")."],
  "Set up real email so invitations arrive. Gmail works with an App Password (EMAIL_BACKEND=smtp and the SMTP_ settings).",
  "Use the paid AI option, so that student work is not used for training (NFR11).",
  "Set a strong SECRET_KEY and keep the .env file private.",
]));

// 6
content.push(
  H1("6. Troubleshooting"),
  table(["Problem", "Likely cause and fix"], [
    ["The site loads but sign-in says it cannot reach the server", "The backend is not running, or BACKEND_INTERNAL_URL is wrong. Open /api/health on the backend address. On Vercel, fix the variable and redeploy."],
    ["Render build fails at the database step", "DATABASE_URL is wrong. Copy it again from Neon with pooling turned off."],
    ["Sign-in works locally but not on the live site", "PUBLIC_BASE_URL or ALLOWED_ORIGINS does not match the Vercel address, or COOKIE_SECURE is not true on HTTPS."],
    ["System status shows \"same model family\"", "The Coach and the Judge use the same family. Use one key from each preset, or set AI_COACH_PROVIDER and AI_JUDGE_PROVIDER."],
    ["Test connection says the key was rejected", "The key was copied wrongly or has no credit. Create a new key and check billing."],
    ["The Judge run shows \"waiting for the AI provider\"", "Rate limit or outage. Nothing is lost. It retries by itself, or press Retry now."],
    ["A proposal stays \"processing\"", "The worker is not running. Check the backend log. A file that cannot be read ends as \"failed\" with a message."],
    ["Port 3000, 5433 or 8000 is already in use", "Close the other program, or change the port (WEB_PORT in .env for Docker)."],
    ["PowerShell will not run the scripts", "Run Set-ExecutionPolicy -Scope Process Bypass in that window first."],
  ], [3300, 5726]),
  spacer(),
  H1("7. Quick reference"),
  table(["Task", "Command or address"], [
    ["Start with Docker", "docker compose up --build"],
    ["Stop and delete all data (Docker)", "docker compose down -v"],
    ["Website / API docs (local)", "http://localhost:3000  ·  http://localhost:8000/api/docs"],
    ["Load demo data again", "uv run python -m app.cli reset-demo (in backend)"],
    ["Create an admin", "uv run python -m app.cli create-admin"],
    ["Backend tests", "cd backend  then  uv run pytest"],
    ["Frontend checks", "cd frontend  then  npm run typecheck && npm run build"],
    ["Retrieval benchmark (Sprint 3)", "uv run python -m app.evaluation.retrieval_benchmark"],
    ["Demo password", "demo1234"],
  ], [3600, 5426]),
);

const doc = new Document({
  creator: "Sayed Jarir Ahmed",
  title: "PitchFund - Setup, API Keys and Deployment Guide",
  styles: {
    default: { document: { run: { font: FONT, size: 22 } } },
    paragraphStyles: [
      { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 32, bold: true, color: NAVY }, paragraph: { spacing: { before: 360, after: 160 }, keepNext: true, outlineLevel: 0 } },
      { id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 26, bold: true, color: "1F2937" }, paragraph: { spacing: { before: 260, after: 120 }, keepNext: true, outlineLevel: 1 } },
      { id: "Heading3", name: "Heading 3", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 23, bold: true, color: "374151" }, paragraph: { spacing: { before: 200, after: 80 }, keepNext: true, outlineLevel: 2 } },
    ],
  },
  numbering: {
    config: [
      { reference: "bullets", levels: [{ level: 0, format: LevelFormat.BULLET, text: "•", alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 460, hanging: 280 } } } }] },
      ...numberingConfigs,
    ],
  },
  sections: [{
    properties: { page: { margin: { top: 1300, bottom: 1300, left: 1300, right: 1300 } } },
    footers: { default: new Footer({ children: [new Paragraph({ alignment: AlignmentType.CENTER, children: [new TextRun({ font: FONT, size: 18, color: "6B7280", children: ["PitchFund Setup Guide  ·  page ", PageNumber.CURRENT] })] })] }) },
    children: content.filter(Boolean),
  }],
});

Packer.toBuffer(doc).then((buf) => {
  fs.writeFileSync(process.argv[2], buf);
  console.log("written", process.argv[2], buf.length);
});
