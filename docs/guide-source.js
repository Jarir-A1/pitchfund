// Builds docs/PitchFund_Setup_and_Deployment_Guide.docx
// Usage:  node docs/guide-source.js docs/PitchFund_Setup_and_Deployment_Guide.docx
// Needs the docx package on NODE_PATH (see the install lines in docs/guide-screenshots.js).
// Screenshots come from docs/guide-images (made by docs/guide-screenshots.js).
const fs = require("fs");
const path = require("path");
const {
  Document, Packer, Paragraph, TextRun, HeadingLevel, AlignmentType, Table, TableRow, TableCell,
  WidthType, ShadingType, BorderStyle, LevelFormat, Footer, PageNumber, PageBreak, ImageRun,
} = require("docx");

const FONT = "Calibri";
const MONO = "Consolas";
const NAVY = "1E3A5F";
const FULL = 9306; // A4 width minus the two 1300-twip margins

// ---------- helpers ----------
const run = (text, opts = {}) => new TextRun({
  text, font: opts.mono ? MONO : FONT, size: opts.size ?? (opts.mono ? 20 : 22),
  bold: opts.bold, italics: opts.italics, color: opts.color,
});
// A "part" is a plain string, or [text, {bold|mono|italics}].
const isPart = (x) => Array.isArray(x) && x.length === 2 && typeof x[0] === "string" && !!x[1] && typeof x[1] === "object" && !Array.isArray(x[1]);
// Accepts one part or a list of parts and always returns a list of parts.
const asParts = (x) => (typeof x === "string" || isPart(x) ? [x] : x);
function rich(parts) {
  return asParts(parts).map((p) => (typeof p === "string" ? run(p) : run(p[0], p[1])));
}
const B = (t) => [t, { bold: true }]; // something on the screen: a button, menu, tab or label
const M = (t) => [t, { mono: true }]; // something you type, or an address
const P = (...parts) => new Paragraph({ children: rich(parts), spacing: { after: 140, line: 300 } });
const H1 = (t) => new Paragraph({ heading: HeadingLevel.HEADING_1, children: [new TextRun({ text: t })] });
const H2 = (t) => new Paragraph({ heading: HeadingLevel.HEADING_2, children: [new TextRun({ text: t })] });
const H3 = (t) => new Paragraph({ heading: HeadingLevel.HEADING_3, children: [new TextRun({ text: t })] });

let listId = 0;
const numberingConfigs = [];
// One numbered list. Call the returned function several times (with grey boxes or tables
// in between) and the numbers carry on: 1, 2, [box], 3, 4.
function newSteps() {
  const ref = `steps-${listId++}`;
  numberingConfigs.push({
    reference: ref,
    levels: [{ level: 0, format: LevelFormat.DECIMAL, text: "%1.", alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 460, hanging: 340 } } } }],
  });
  return (items) => items.map((item) => new Paragraph({
    numbering: { reference: ref, level: 0 },
    children: rich(item),
    spacing: { after: 110, line: 290 },
  }));
}
const steps = (items) => newSteps()(items);
function bullets(items) {
  return items.map((item) => new Paragraph({
    numbering: { reference: "bullets", level: 0 },
    children: rich(item),
    spacing: { after: 90, line: 290 },
  }));
}
// Grey box: text to type or paste exactly.
function code(...lines) {
  return lines.map((line, i) => new Paragraph({
    children: [new TextRun({ text: line || " ", font: MONO, size: 20, color: "1F2937" })],
    shading: { type: ShadingType.CLEAR, fill: "EEEEE8", color: "auto" },
    spacing: { before: i === 0 ? 80 : 0, after: i === lines.length - 1 ? 180 : 0 },
    indent: { left: 460, right: 200 },
    keepLines: true,
    keepNext: i < lines.length - 1,
  }));
}
function note(label, text, fill, bar) {
  return new Paragraph({
    children: [run(label + " ", { bold: true, color: bar }), ...rich(text)],
    shading: { type: ShadingType.CLEAR, fill, color: "auto" },
    border: { left: { style: BorderStyle.SINGLE, size: 18, color: bar, space: 8 } },
    spacing: { before: 80, after: 180, line: 290 },
    indent: { left: 160, right: 160 },
  });
}
const tip = (text) => note("Tip:", text, "E9EEF5", NAVY);
const warn = (text) => note("Important:", text, "FDF3E1", "8F5A00");
const see = (text) => note("You should see:", text, "E7F4EA", "1E6B3A");

function table(headers, rows, widths) {
  const total = widths.reduce((a, b) => a + b, 0);
  const cell = (text, isHeader, w) => new TableCell({
    width: { size: w, type: WidthType.DXA },
    shading: isHeader ? { type: ShadingType.CLEAR, fill: NAVY, color: "auto" } : undefined,
    margins: { top: 70, bottom: 70, left: 110, right: 110 },
    children: [isHeader
      ? new Paragraph({ children: [new TextRun({ text: String(text), font: FONT, size: 20, bold: true, color: "FFFFFF" })] })
      : new Paragraph({ children: rich(text), spacing: { after: 0, line: 270 } })],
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

// A screenshot in a thin grey frame, with a numbered caption under it.
const IMG_DIR = path.join(__dirname, "guide-images");
let figureNo = 0;
function figure(file, caption) {
  const data = fs.readFileSync(path.join(IMG_DIR, file));
  const w = data.readUInt32BE(16); // PNG header: width and height
  const h = data.readUInt32BE(20);
  const width = 584;
  const height = Math.round((h * width) / w);
  figureNo += 1;
  const line = { style: BorderStyle.SINGLE, size: 6, color: "C3C8D0" };
  const frame = new Table({
    width: { size: 9026, type: WidthType.DXA },
    columnWidths: [9026],
    rows: [new TableRow({
      cantSplit: true,
      children: [new TableCell({
        width: { size: 9026, type: WidthType.DXA },
        margins: { top: 60, bottom: 60, left: 60, right: 60 },
        borders: { top: line, bottom: line, left: line, right: line },
        children: [new Paragraph({
          alignment: AlignmentType.CENTER,
          keepNext: true,
          children: [new ImageRun({
            type: "png", data, transformation: { width, height },
            altText: { name: file, title: `Figure ${figureNo}`, description: caption },
          })],
        })],
      })],
    })],
  });
  const label = new Paragraph({
    children: [run(`Figure ${figureNo}. `, { bold: true, size: 20, color: "374151" }), run(caption, { size: 20, italics: true, color: "374151" })],
    spacing: { before: 80, after: 240 },
  });
  return [frame, label];
}

const PROJECT_PATH = "C:\\Users\\jarir\\Documents\\3rd Year 2nd Semester\\FYP\\FYP-2nd Sem\\Project-1st version\\pitchfund";

// =====================================================================
// Content
// =====================================================================
const content = [];

// ---------- cover ----------
content.push(
  new Paragraph({ children: [new TextRun({ text: "PitchFund", font: FONT, size: 60, bold: true, color: NAVY })], spacing: { before: 2200, after: 120 } }),
  new Paragraph({ children: [new TextRun({ text: "Setup, API Keys and Deployment Guide", font: FONT, size: 36, color: "374151" })], spacing: { after: 120 } }),
  new Paragraph({ children: [new TextRun({ text: "A step-by-step guide for beginners", font: FONT, size: 26, italics: true, color: "4B5563" })], spacing: { after: 600 } }),
  P("Developing Simulated Crowdfunding Platform with Artificial Intelligence Based Coach and Judge for Business Pitch"),
  P("Sayed Jarir Ahmed (TP080421) · BSc (Hons) Computer Science (Artificial Intelligence) · Asia Pacific University"),
  P("Updated November 2026"),
  new Paragraph({ children: [], spacing: { after: 400 } }),
  P("This guide takes you from nothing to a working PitchFund. First on your own laptop, then on the internet. Every step says where to go, what to click and what you should see. You do not need to know Docker, servers or cloud hosting before you start."),
  new Paragraph({ children: [new PageBreak()] }),
);

// ---------- how to read ----------
content.push(
  new Paragraph({ children: [new TextRun({ text: "How to read this guide", font: FONT, size: 32, bold: true, color: NAVY })], spacing: { after: 160 } }),
);
content.push(...bullets([
  [B("Bold words"), " are things on the screen: a button, a menu, a tab or a label. For example: press ", B("New"), ", then ", B("Blueprint"), "."],
  ["Text in a grey box is something to type or paste exactly as shown. Press ", B("Enter"), " after each line."],
  ["A green ", B("You should see"), " box tells you how to check that a step worked. Do not move on until your screen matches it."],
  ["In the screenshots of PitchFund, a ", B("red box"), " marks the thing to click, and a red label says what it does."],
  ["Words in angle brackets, like ", M("<your-username>"), ", are placeholders. Replace them with your own value and delete the brackets."],
  ["Web addresses are written like ", M("render.com"), ". Type them into the address bar of your browser."],
]));
content.push(
  spacer(),
  new Paragraph({ children: [new TextRun({ text: "What is inside", font: FONT, size: 26, bold: true, color: "1F2937" })], spacing: { before: 200, after: 120 } }),
  table(["Part", "What you will do", "Time"], [
    ["1. Words you will meet", "Learn the eight words this guide uses.", "2 min"],
    ["2. Run it on your laptop", "Install the tools and start PitchFund.", "30 to 45 min"],
    ["3. Add AI keys", "Get keys so the Coach and Judge use real AI. Optional.", "15 min"],
    ["4. Put it on the internet", "Make a public link with four free services.", "45 to 60 min"],
    ["5. Your own server", "Run it on a paid server that never sleeps. Optional.", "About 1 hour"],
    ["6. Before a real class", "Make it safe for real students.", "15 min"],
    ["7. When something goes wrong", "Find your error message and its fix.", "As needed"],
    ["8. Quick reference", "All commands on one page, plus a viva-day checklist.", "As needed"],
  ], [3000, 4526, 1500]),
  spacer(),
  new Paragraph({ children: [new TextRun({ text: "Which parts do I need?", font: FONT, size: 26, bold: true, color: "1F2937" })], spacing: { before: 200, after: 120 } }),
  table(["I want to...", "Follow"], [
    ["Show PitchFund on my own laptop", "Part 2"],
    ["Use real AI instead of the built-in offline Coach and Judge", "Part 2, then Part 3"],
    ["Send my supervisor or testers a link they can open anywhere", "Parts 2, 3 and 4"],
    ["Use it with a real class of students", "Parts 3 (paid option), 4 and 6"],
  ], [5800, 3226]),
);

// ---------- 1 ----------
content.push(
  H1("1. Words you will meet"),
  P("You will see these words many times. Each one has a simple meaning here."),
  table(["Word", "What it means in this guide"], [
    [B("Terminal"), "A window where you type commands and press Enter. On Windows it is called PowerShell or Windows Terminal."],
    [B("Project folder"), ["The ", M("pitchfund"), " folder that holds all the code. On your laptop it is here: ", M(PROJECT_PATH)]],
    [B("localhost"), ["Your own computer. ", M("http://localhost:3000"), " only works on the computer that is running PitchFund."]],
    [B(".env file"), "A small text file with settings, passwords and API keys. It stays on your computer. It never goes to GitHub."],
    [B("API key"), "A secret password that lets PitchFund use an AI service. Treat it like a bank PIN. Anyone who has it can spend your credit."],
    [B("Repository (repo)"), "A copy of your project folder stored on GitHub. Render and Vercel read your code from it."],
    [B("Deploy"), "Copy the code to a server on the internet, so anyone with the link can open the site."],
    [B("Environment variable"), ["One setting with a name and a value, such as ", M("GROQ_API_KEY=gsk_abc123"), ". The .env file is a list of them. On Render and Vercel you type them into a form instead."]],
  ], [2300, 6726]),
  spacer(),
  P("PitchFund itself has three parts that always run together:"),
  table(["Part", "What it does", "Built with"], [
    ["Database", "Stores users, campaigns, the money ledger, documents and scores. It also enforces the security rules.", "PostgreSQL with pgvector"],
    ["Backend (API)", "All the logic: the RAG pipeline, the Pitch Coach and the AI Judge.", "Python, FastAPI"],
    ["Frontend (website)", "The pages people see and click. It passes every request to the backend.", "Angular, TypeScript"],
  ], [2100, 4826, 2100]),
);

// ---------- 2 ----------
content.push(
  H1("2. Run PitchFund on your laptop"),
  P("Start here even if your goal is the live website. If something is wrong, it is much easier to see and fix on your own laptop first."),
  H2("2.1 Open a terminal inside the project folder"),
  P("Almost every command in this guide must run inside the pitchfund folder. Use either way below."),
  H3("Way 1: from File Explorer"),
);
content.push(...steps([
  ["Open ", B("File Explorer"), " and go into the ", M("pitchfund"), " folder. You should see folders called ", M("backend"), ", ", M("frontend"), " and ", M("docs"), "."],
  ["Right-click an empty white area inside the folder (not on a file). Choose ", B("Open in Terminal"), ". If you do not see it, choose ", B("Show more options"), " first."],
]));
content.push(H3("Way 2: from VS Code"));
content.push(...steps([
  ["Open VS Code. Choose ", B("File"), " → ", B("Open Folder..."), ", pick the ", M("pitchfund"), " folder and press ", B("Select Folder"), "."],
  ["Choose ", B("Terminal"), " → ", B("New Terminal"), ". A terminal opens at the bottom of the window."],
]));
content.push(
  see(["the text just before the blinking cursor ends with ", M("\\pitchfund>"), ". If it ends with something else, type ", M("cd \"<path to the pitchfund folder>\""), " and press Enter. Keep the quote marks, because the path has spaces in it."]),
  H2("2.2 Choose your path"),
  table(["Path", "Choose it when", "What you install"], [
    [B("Option A: Docker (recommended)"), "Your laptop has 8 GB of RAM or more. One command starts everything. It is also how the live version runs.", "Docker Desktop only"],
    [B("Option B: without Docker"), "Docker will not install, or your laptop is slow with it.", "uv, Node.js and Miniconda"],
  ], [2600, 4426, 2000]),
  spacer(),
  H2("2.3 Option A: with Docker"),
  H3("Step 1. Install Docker Desktop (one time only)"),
);
content.push(...steps([
  ["Go to ", M("docker.com/products/docker-desktop"), ". Press ", B("Download Docker Desktop"), " and choose ", B("Download for Windows - AMD64"), ". Almost all Intel and AMD laptops are AMD64. Choose ARM64 only if your laptop has a Snapdragon chip."],
  ["Open the downloaded file, ", M("Docker Desktop Installer.exe"), ". Press ", B("Yes"), " if Windows asks for permission."],
  ["Keep ", B("Use WSL 2 instead of Hyper-V"), " ticked. Press ", B("OK"), " and wait for the install to finish."],
  ["Press ", B("Close and restart"), ". If you do not see that button, restart Windows yourself."],
  ["After the restart, open ", B("Docker Desktop"), " from the Start menu. Press ", B("Accept"), " on the service agreement. You can press ", B("Skip"), " on the sign-in and the survey screens."],
  ["If Docker says WSL needs an update, press the update button it shows. You can also type ", M("wsl --update"), " in a terminal, then open Docker Desktop again."],
]));
content.push(
  see(["at the bottom-left of the Docker Desktop window, the words ", B("Engine running"), " next to a green dot."]),
  H3("Step 2. Create your settings file"),
);
content.push(...steps([
  "Open a terminal in the pitchfund folder (section 2.1).",
  "Type this line and press Enter:",
]));
content.push(
  ...code("copy .env.example .env"),
  see(["no message at all. That is normal. A new file called ", M(".env"), " now sits next to ", M(".env.example"), ". For a first test you do not need to change anything inside it."]),
  H3("Step 3. Start PitchFund"),
);
const startSteps = newSteps();
content.push(...startSteps([
  ["Check that Docker Desktop is open and says ", B("Engine running"), "."],
  "In the terminal, type this line and press Enter:",
]));
content.push(...code("docker compose up --build"));
content.push(...startSteps([
  "Wait. The first start takes 5 to 15 minutes. Docker downloads Python, Node.js, PostgreSQL and the embedding model, then builds the app. A lot of text scrolls past. This is normal. Do not close the terminal.",
  ["When the text stops moving for a while, open your browser and go to ", M("http://localhost:3000"), ". If the page does not load, wait one more minute and refresh. The backend loads the demo data on its first start."],
]));
content.push(
  see(["the PitchFund sign-in page, with a ", B("Demo accounts"), " list under the sign-in form, like Figure 1."]),
  ...figure("01-sign-in.png", "The sign-in page. Click any name in the Demo accounts list to sign in as that person. No password is needed for these buttons."),
  H3("Step 4. Stop it, and start it again later"),
);
content.push(...bullets([
  ["To stop: click inside the terminal and press ", B("Ctrl + C"), ". Wait until the cursor comes back."],
  ["Next time: open Docker Desktop, open a terminal in the pitchfund folder and type ", M("docker compose up"), ". It starts in under a minute, and your data is still there."],
  ["To keep the terminal free while it runs, use ", M("docker compose up -d"), " instead. Stop it later with ", M("docker compose down"), "."],
  ["To wipe all data and start fresh, type ", M("docker compose down -v"), ". The demo data comes back on the next start."],
]));

content.push(
  H2("2.4 Option B: without Docker (Windows)"),
  P("You install three tools and then use three terminal windows. One runs the database, one runs the backend and one runs the website."),
  H3("Step 1. Install the tools (one time only)"),
);
const toolSteps = newSteps();
content.push(...toolSteps([
  ["Install ", B("uv"), " (it installs Python for you). Open any terminal, paste this line and press Enter:"],
]));
content.push(...code("powershell -ExecutionPolicy ByPass -c \"irm https://astral.sh/uv/install.ps1 | iex\""));
content.push(...toolSteps([
  ["Install ", B("Node.js"), ". Go to ", M("nodejs.org"), " and press the big ", B("LTS"), " download button. Run the installer and press ", B("Next"), " until ", B("Finish"), ". Keep all the default options."],
  ["Install ", B("Miniconda"), " (it installs the database). Go to ", M("anaconda.com/download"), ", find ", B("Miniconda"), " and download the Windows installer. Run it with the default options (", B("Just Me"), ")."],
  "Close every terminal, then open a new one so it sees the new tools.",
]));
content.push(
  see(["typing ", M("uv --version"), " and then ", M("node --version"), " each prints a version number, not an error."]),
  H3("Step 2. Start the database (terminal 1)"),
);
const dbSteps = newSteps();
content.push(...dbSteps([
  ["Open the Start menu, search for ", B("Anaconda PowerShell Prompt"), " and open it. This special terminal already knows where Miniconda is."],
  "Go to the project folder. Change the path if your folder is somewhere else:",
]));
content.push(...code(`cd "${PROJECT_PATH}"`));
content.push(...dbSteps(["Start the database:"]));
content.push(...code(".\\scripts\\dev-db-windows.ps1"));
content.push(
  P("The first time, it installs PostgreSQL and pgvector. This takes about 3 to 5 minutes."),
  see([M("PostgreSQL is running on localhost:5433 (database pitchfund, user postgres, password postgres)."), " The database keeps running in the background, so you can close this window."]),
  H3("Step 3. Start the backend (terminal 2)"),
);
content.push(...steps(["Open a normal terminal in the pitchfund folder (section 2.1). Copy the backend settings file, then start the backend:"]));
content.push(...code("copy backend\\.env.example backend\\.env", ".\\scripts\\dev-backend.ps1"));
content.push(
  P("The first time, it installs the Python libraries (2 to 5 minutes), builds the database tables and loads the demo data."),
  see([M("Uvicorn running on http://127.0.0.1:8000"), ". Leave this window open."]),
  H3("Step 4. Start the website (terminal 3)"),
);
content.push(...steps(["Open one more terminal in the pitchfund folder and type:"]));
content.push(...code(".\\scripts\\dev-frontend.ps1"));
content.push(
  see([M("Application bundle generation complete"), " and ", M("Local: http://localhost:3000/"), ". The first start takes about half a minute. Open that address in your browser. Leave this window open too."]),
  tip(["If PowerShell says that running scripts is disabled, type ", M("Set-ExecutionPolicy -Scope Process Bypass"), " in that window, press Enter, and run the script again. It only changes that one window."]),
  P("Next time, run the three scripts again in the same order. Nothing is installed again, so it takes about a minute. To stop the database, run ", M(".\\scripts\\dev-db-windows.ps1 -Stop"), " in the Anaconda PowerShell Prompt."),
);

content.push(
  H2("2.5 Sign in and try every feature"),
  P("The easiest way to sign in is to click a name in the ", B("Demo accounts"), " list under the sign-in form. You can also type an email below with the password ", M("demo1234"), "."),
  table(["Role", "Email", "What to try"], [
    ["Admin", "admin@apu.edu.my", "Add a lecturer. Open System status and test the AI connection."],
    ["Lecturer", "aisha.rahman@apu.edu.my", "Manage ENT301. Lock it, run the AI Judge, check the evidence and publish the awards."],
    ["Student", "tp080392@mail.apu.edu.my", "Upload a proposal, ask the Pitch Coach for hints and invest in another team."],
    ["Investor", "tan.wk@alumni.apu.edu.my", "Browse pitches, invest, then check your portfolio and the results."],
  ], [1400, 3300, 4326]),
  spacer(),
);
content.push(...bullets([
  [B("Account menu"), ": click your name at the bottom of the left sidebar (Figure 2). Your initials at the top-right open the same menu. It has ", B("My profile"), ", the light or dark theme, ", B("Switch demo account"), " and ", B("Sign out"), "."],
  [B("Guided tour"), ": press the ", B("Guided tour"), " button at the bottom-right of any page (Figure 2). Its twelve steps cover every feature."],
]));
content.push(
  ...figure("02-home-menu-and-tour.png", "The lecturer's dashboard. The account menu is at the bottom-left. The Guided tour button is at the bottom-right."),
);
content.push(...bullets([
  [B("Reset demo data"), ": open the account menu, choose ", B("Reset demo data"), " (Figure 3) and press ", B("Reset everything"), ". All demo data goes back to the start. Do this before every demo."],
]));
content.push(
  ...figure("03-account-menu.png", "The account menu, open. Switch demo account lets you become another person without signing out. Reset demo data is near the bottom."),
);
content.push(...bullets([
  ["In the tour, each step has a ", B("Take me there"), " button (Figure 4). It switches to the right account and opens the right page for that step. A tick appears when you finish a step."],
]));
content.push(
  ...figure("04-guided-tour.png", "The guided tour panel. Press Take me there on any step, then do what the step says."),
);
content.push(
  H2("2.6 Run the automated tests (optional)"),
  P("The backend has more than 600 tests. They run against a real PostgreSQL database, because the security rules live in the database. They need the database from Option B (section 2.4, step 2)."),
  ...code("cd backend", "uv run pytest", "cd ..\\frontend", "npm run typecheck", "npm run build"),
  see(["dots and a final line with ", M("passed"), " for the backend, and no errors for the frontend checks."]),
);

// ---------- 3 ----------
content.push(
  H1("3. Add your AI API keys (optional)"),
  H2("3.1 Do you need keys?"),
  P("No. Without any key, PitchFund uses its built-in offline Coach and Judge. They are simple, transparent rules, and the app labels them clearly. Every feature still works. Add keys when you want the Coach and the Judge to use real AI models."),
  table(["Option", "Pitch Coach", "AI Judge", "Cost", "Card needed?"], [
    [B("Free"), "Google Gemini Flash", "gpt-oss-120b on Groq", "US$0", "No"],
    [B("Paid"), "OpenAI GPT-5 Nano", "Anthropic Claude Haiku 5.5", "About US$5 credit each. It lasts the whole project.", "Yes"],
  ], [1100, 2000, 2300, 2426, 1200]),
  spacer(),
  P("Start with the free option. Move to the paid option before you use PitchFund with real students (Part 6)."),
  P("Why two different companies? Your IR says the Coach and the Judge must not share a model family (NFR3). PitchFund checks this when it starts. If both come from the same family, it blocks the Judge and tells the admin why. With ", M("AI_PRESET=auto"), " (the default), each role picks a provider from the keys you add. The Coach tries OpenAI, then Gemini. The Judge tries Anthropic, then Groq. If no key fits, that role uses the offline rules."),
  H2("3.2 How to put a key into the .env file"),
);
content.push(...steps([
  ["Find the right file. With Docker it is ", M(".env"), " in the pitchfund folder. Without Docker it is ", M("backend\\.env"), "."],
  ["Right-click the file and choose ", B("Open with"), " → ", B("Notepad"), ". VS Code also works."],
  ["Find the line for your key, for example ", M("GEMINI_API_KEY="), ". Paste the key straight after the ", M("="), " sign. Do not add spaces or quote marks."],
  ["Save with ", B("Ctrl + S"), "."],
]));
content.push(
  P("When you are done, the AI lines look like this (with your real keys):"),
  ...code("AI_PRESET=auto", "OPENAI_API_KEY=", "ANTHROPIC_API_KEY=", "GEMINI_API_KEY=AIzaSyB...your-key...", "GROQ_API_KEY=gsk_...your-key..."),
  warn("Never paste API keys into the code, a chat or a screenshot, and never upload the .env file to GitHub. The project already tells Git to ignore .env, so a normal push leaves it out. If a key ever leaks, delete it on the provider's website and make a new one."),
  H2("3.3 Free option: Gemini and Groq"),
  H3("Gemini key (for the Pitch Coach)"),
);
content.push(...steps([
  ["Go to ", M("aistudio.google.com/apikey"), " and sign in with your Google account. Accept the terms if it asks."],
  ["Press ", B("Create API key"), ". If it asks you to pick a Google Cloud project, choose the one it suggests or press ", B("Create project"), "."],
  ["Press the copy icon next to the new key. The key starts with ", M("AIza"), "."],
  ["Paste it after ", M("GEMINI_API_KEY="), " in your .env file and save."],
]));
content.push(
  warn("Do not set up billing for this key. New Google accounts start on the free tier, and that is enough for PitchFund. On the free tier, Google may use your prompts to improve its products. That is fine for the demo data, but not for real student work under the PDPA 2010 (your NFR11)."),
  H3("Groq key (for the AI Judge)"),
);
content.push(...steps([
  ["Go to ", M("console.groq.com"), " and sign up. Google or GitHub sign-in is the quickest. No card is needed."],
  ["Press ", B("API Keys"), " in the menu, or go straight to ", M("console.groq.com/keys"), "."],
  ["Press ", B("Create API Key"), ". Type a name such as ", M("pitchfund"), " and press ", B("Submit"), "."],
  ["Copy the key straight away. It starts with ", M("gsk_"), ". Groq shows it only once."],
  ["Paste it after ", M("GROQ_API_KEY="), " in your .env file and save."],
]));
content.push(
  P("Free plans have rate limits. PitchFund handles them. When a provider says \"too many requests\", the Judge waits and tries again by itself (NFR14). A judging run may just take a little longer."),
  H2("3.4 Paid option: OpenAI and Anthropic"),
  H3("OpenAI key (for the Pitch Coach)"),
);
content.push(...steps([
  ["Go to ", M("platform.openai.com"), " and sign up or log in. OpenAI may ask you to verify your phone number."],
  ["Add credit. Go to ", M("platform.openai.com/settings/organization/billing"), ", press ", B("Add payment details"), ", enter your card and add US$5 of credit. Leave auto-recharge off, so you never pay more than you planned."],
  ["Go to ", M("platform.openai.com/api-keys"), " and press ", B("Create new secret key"), ". Name it ", M("pitchfund"), " and press ", B("Create secret key"), "."],
  ["Press ", B("Copy"), ". The key starts with ", M("sk-"), ". You will not be able to see it again."],
  ["Paste it after ", M("OPENAI_API_KEY="), " in your .env file and save."],
]));
content.push(H3("Anthropic key (for the AI Judge)"));
content.push(...steps([
  ["Go to ", M("platform.claude.com"), " and sign up. This is the Claude Console. The old address, console.anthropic.com, now opens the same place."],
  ["Add credit. Open ", B("Settings"), " → ", B("Billing"), " and buy US$5 of credits."],
  ["Open ", B("Settings"), " → ", B("API keys"), " and press ", B("Create key"), ". Name it ", M("pitchfund"), " and confirm."],
  ["Copy the key. It starts with ", M("sk-ant-"), ". It is shown only once."],
  ["Paste it after ", M("ANTHROPIC_API_KEY="), " in your .env file and save."],
]));
content.push(
  P("The cost is very low. GPT-5 Nano costs about US$0.05 per million input tokens, and Claude Haiku 5.5 about US$0.10. Judging the four demo proposals costs well under one US cent. Even the ten-run consistency study costs only a few cents."),
  note("Note about GPT-5 Nano:", ["OpenAI has marked gpt-5-nano as deprecated, and it shuts down on 11 December 2026. PitchFund already handles this. If OpenAI stops serving it, the Coach moves to gpt-6-luna by itself. To switch now, add the line ", M("AI_COACH_MODEL=gpt-6-luna"), " to your .env file."], "E9EEF5", NAVY),
  H2("3.5 Restart so PitchFund reads the new keys"),
  table(["How you run PitchFund", "What to do after saving the keys"], [
    ["Docker on your laptop", ["Press ", B("Ctrl + C"), " in the terminal (or type ", M("docker compose down"), "). Then type ", M("docker compose up -d"), "."]],
    ["Without Docker", ["In terminal 2 (the backend), press ", B("Ctrl + C"), ". Then run ", M(".\\scripts\\dev-backend.ps1"), " again."]],
    ["Render (the live site)", ["Add the keys on Render's ", B("Environment"), " page and press ", B("Save Changes"), ". Render restarts by itself (Part 4, step 5)."]],
  ], [2600, 6426]),
  spacer(),
  H2("3.6 Check that the keys work"),
);
content.push(...steps([
  ["Sign in as the admin. Click ", B("Nurul Huda"), " in the Demo accounts list."],
  ["Press ", B("System status"), " in the left menu."],
  ["Look at the two cards, one for the Pitch Coach and one for the AI Judge. Each shows the provider, the model and a badge such as ", B("Key set"), "."],
  ["Press ", B("Test connection"), " on each card (Figure 5)."],
]));
content.push(
  ...figure("05-system-status.png", "System status, as the admin sees it before any key is added. Both cards say offline and No key needed. After you add keys, they show the provider and model, and the badge says Key set."),
  see(["a green result with a response time on both cards. A red message tells you what is wrong, for example a rejected key. There must be no red notice saying both roles use the same model family."]),
);

// ---------- 4 ----------
content.push(
  H1("4. Put PitchFund on the internet (free)"),
  P("This part gives you a public link, such as https://pitchfund-abc.vercel.app, that works on any phone or laptop. It uses four free services. Each one does one job."),
  table(["Service", "Its job", "Sign up at"], [
    [B("GitHub"), "Stores your code. Render and Vercel copy the code from here.", "github.com"],
    [B("Neon"), "Runs the database.", "neon.tech"],
    [B("Render"), "Runs the backend (the Python API).", "render.com"],
    [B("Vercel"), "Runs the website that people open.", "vercel.com"],
  ], [1600, 5426, 2000]),
  spacer(),
  tip("Sign up to Neon, Render and Vercel with the Continue with GitHub button. Then you only need one password, and Render and Vercel can see your code straight away."),
  P("Do the steps in order, because each step needs an address from the one before. Open Notepad now and keep it open. You will paste three things into it: the Neon connection string, the Render address and the Vercel address."),
  H2("Step 1. Put your code on GitHub"),
);
const gitSteps = newSteps();
content.push(...gitSteps([
  ["Go to ", M("github.com"), ". Press ", B("Sign up"), " if you do not have an account, and verify your email."],
  ["Press the ", B("+"), " button at the top-right, then ", B("New repository"), "."],
  ["Type ", M("pitchfund"), " as the repository name. Choose ", B("Private"), ". Do not tick ", B("Add a README file"), ", and leave .gitignore and license as ", B("None"), ". Press ", B("Create repository"), "."],
  ["GitHub opens a page with setup instructions. In the ", B("Quick setup"), " box, copy the address that ends in ", M(".git"), "."],
  "Open a terminal in the pitchfund folder. Type these two lines, using the address you just copied:",
]));
content.push(...code("git remote add origin https://github.com/<your-username>/pitchfund.git", "git push -u origin main"));
content.push(...gitSteps([
  ["The first time, a window asks you to sign in to GitHub. Choose ", B("Sign in with your browser"), " and press ", B("Authorize"), "."],
]));
content.push(
  see(["after you refresh the GitHub page, folders called backend, frontend and docs, and files such as render.yaml. You must ", B("not"), " see a file called ", M(".env"), ", only ", M(".env.example"), ". If .env is there, go to Part 7 before you continue."]),
  H2("Step 2. Create the database on Neon"),
);
content.push(...steps([
  ["Go to ", M("neon.tech"), ", press ", B("Sign up"), " and choose ", B("Continue with GitHub"), "."],
  ["Create a project. Name it ", M("pitchfund"), ". Leave the Postgres version as it is. For the region, choose ", B("Singapore"), " (AWS Asia Pacific). Press ", B("Create project"), "."],
  ["On the project page, press the ", B("Connect"), " button."],
  ["A window called ", B("Connect to your branch"), " opens. Find the ", B("Connection pooling"), " switch and turn it ", B("off"), ". PitchFund needs a direct connection for its live updates."],
  ["Press the copy button next to the connection string. Paste it into your Notepad file."],
]));
content.push(
  see(["a string that starts with ", M("postgresql://"), " and does not contain the word ", M("-pooler"), ". It looks like ", M("postgresql://neondb_owner:AbC123@ep-cool-name-123456.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"), "."]),
  P("Use the string exactly as Neon shows it. PitchFund converts it to the format it needs. You do not need to create any tables. The backend creates them, and turns on pgvector, the first time it starts."),
  H2("Step 3. Run the backend on Render"),
);
const renderSteps = newSteps();
content.push(...renderSteps([
  ["Go to ", M("render.com"), ", press ", B("Get Started"), " and sign up with GitHub."],
  ["In the Render Dashboard, press ", B("New"), " at the top-right, then ", B("Blueprint"), "."],
  ["Under ", B("Connect a repository"), ", find ", M("pitchfund"), " and press ", B("Connect"), ". If it is not in the list, press the link to configure GitHub access, choose ", B("Only select repositories"), ", pick ", M("pitchfund"), " and save."],
  ["For ", B("Blueprint Name"), ", type ", M("pitchfund"), ". Leave the branch as ", M("main"), "."],
  ["Render reads the render.yaml file in your code. It shows one service, ", M("pitchfund-api"), ", and a form for the secret values. Fill it in as in the table below."],
]));
content.push(
  table(["Field", "What to enter"], [
    [M("DATABASE_URL"), "The Neon string from Step 2."],
    [M("PUBLIC_BASE_URL"), [M("https://example.com"), " for now. You will fix it in Step 5."]],
    [M("ALLOWED_ORIGINS"), [M("https://example.com"), " for now, the same as above."]],
    [["The four ", M("..._API_KEY"), " fields"], "Paste the keys you made in Part 3. Leave the others empty. You can add them later."],
  ], [2600, 6426]),
  spacer(),
);
content.push(...renderSteps([
  ["Press ", B("Deploy Blueprint"), ". Some screens call this button ", B("Apply"), "."],
  ["Wait 10 to 15 minutes for the first build. To watch it, press ", M("pitchfund-api"), " and open the ", B("Logs"), " tab."],
  ["When the status turns into a green ", B("Live"), ", copy the address shown under the service name at the top. It looks like ", M("https://pitchfund-api.onrender.com"), ". Paste it into Notepad."],
  ["Test it. In your browser, open your Render address with ", M("/api/health"), " added to the end."],
]));
content.push(
  see([M("{\"status\":\"ok\",\"app\":\"PitchFund\"}"), ". Then try the address with ", M("/api/ready"), " at the end. It should show ", M("\"database\":\"ok\""), " and a version number for pgvector."]),
  H2("Step 4. Run the website on Vercel"),
);
content.push(...steps([
  ["Go to ", M("vercel.com"), " and press ", B("Sign Up"), ". Choose ", B("Hobby"), " (free, for personal projects), type your name and press ", B("Continue with GitHub"), "."],
  ["In the dashboard, press ", B("Add New..."), " at the top-right, then ", B("Project"), "."],
  ["Under ", B("Import Git Repository"), ", find ", M("pitchfund"), " and press ", B("Import"), ". If it is not listed, press ", B("Adjust GitHub App Permissions"), " and allow the pitchfund repository."],
  ["On the ", B("Configure Project"), " page, find ", B("Root Directory"), " and press ", B("Edit"), ". Choose the ", M("frontend"), " folder and press ", B("Continue"), ". The ", B("Framework Preset"), " should now say ", B("Other"), ". Leave the build settings as they are: the project's own vercel.json fills them in."],
  ["Open the ", B("Environment Variables"), " section. In ", B("Key"), ", type ", M("BACKEND_INTERNAL_URL"), ". In ", B("Value"), ", paste your Render address with no slash at the end. Press ", B("Add"), "."],
  ["Press ", B("Deploy"), " and wait 2 to 4 minutes."],
  ["On the success screen, press ", B("Continue to Dashboard"), ". Under ", B("Domains"), ", copy the short address, such as ", M("https://pitchfund-abc.vercel.app"), ". Paste it into Notepad."],
]));
content.push(
  see(["the PitchFund sign-in page when you open your Vercel address. Do not sign in yet. Signing in only works after Step 5."]),
  H2("Step 5. Connect the website and the backend"),
);
content.push(...steps([
  ["Go back to the Render Dashboard. Press ", M("pitchfund-api"), ", then ", B("Environment"), " in the left menu."],
  ["Press ", B("Edit"), ". Change ", M("PUBLIC_BASE_URL"), " to your Vercel address. Change ", M("ALLOWED_ORIGINS"), " to the same address. Start with ", M("https://"), " and do not put a slash at the end."],
  ["If you skipped the AI keys earlier, you can add them here now."],
  ["Press ", B("Save Changes"), ". If Render asks how to apply them, choose the option that deploys (for example ", B("Save, rebuild, and deploy"), "). Wait until the status is ", B("Live"), " again."],
  ["Open your Vercel address and click a name in the Demo accounts list."],
]));
content.push(
  see(["the dashboard for that role. Your site is live. Send the Vercel address to anyone who should try it."]),
  H2("4.1 Update the live site after you change the code"),
  P("Save your work in Git and push it. Render and Vercel notice the push and rebuild by themselves within a few minutes."),
  ...code("git add -A", "git commit -m \"Describe what you changed\"", "git push"),
  H2("4.2 Limits of the free plans"),
);
content.push(...bullets([
  "Render's free backend goes to sleep after 15 minutes with no visitors. The next visit takes about a minute to wake it up. Before your viva, open the /api/health address a few minutes early.",
  "Render's free disk is wiped on every restart. Proposal text, chunks and scores are stored in the database, so judging keeps working. Downloads of the original uploaded files would be lost. To keep them, connect S3-compatible storage such as Supabase Storage or Cloudflare R2 (the STORAGE_BACKEND and S3_ settings in .env.example).",
  "Neon's free database pauses when nobody uses it. It wakes on the first request, which adds a second or two.",
  "If you ever change BACKEND_INTERNAL_URL on Vercel, open the latest deployment and press Redeploy. Vercel only reads that value while it builds.",
]));

// ---------- 5 ----------
content.push(
  H1("5. Your own server with Docker (optional)"),
  P("Use this if you want a site that never sleeps. A small Linux server costs about US$5 to US$6 a month (DigitalOcean, Hetzner or similar). You also need a domain name, which costs about US$10 a year. Choose Ubuntu with at least 2 GB of RAM."),
);
const serverSteps = newSteps();
content.push(...serverSteps([
  ["In your domain's DNS settings, add an ", B("A record"), " that points your domain (for example ", M("pitchfund.yourname.com"), ") to your server's IP address. The domain seller's website has a DNS page for this."],
  "Open a terminal on your laptop and connect to the server:",
]));
content.push(...code("ssh root@<server-ip>"));
content.push(...serverSteps(["Install Docker and download your code:"]));
content.push(...code("curl -fsSL https://get.docker.com | sh", "git clone https://github.com/<your-username>/pitchfund.git", "cd pitchfund", "cp .env.example .env", "nano .env"));
content.push(...serverSteps([
  ["In the nano editor, set ", M("DOMAIN"), ", ", M("PUBLIC_BASE_URL=https://<your-domain>"), ", ", M("COOKIE_SECURE=true"), ", a long ", M("SECRET_KEY"), ", a new ", M("POSTGRES_PASSWORD"), " and your API keys. Save with ", B("Ctrl + O"), " and ", B("Enter"), ", then exit with ", B("Ctrl + X"), "."],
  "Start everything with HTTPS:",
]));
content.push(...code("docker compose --profile https up -d --build"));
content.push(
  see(["your site at ", M("https://<your-domain>"), " after a few minutes. Caddy gets a free HTTPS certificate by itself."]),
  tip(["To make a long random SECRET_KEY, run ", M("python -c \"import secrets; print(secrets.token_urlsafe(48))\""), " on your laptop and paste the result."]),
  P("To update the server later, connect with ssh, go into the pitchfund folder, run ", M("git pull"), " and then the same docker compose command again."),
);

// ---------- 6 ----------
content.push(
  H1("6. Before using it with a real class"),
  P("Demo mode is great for a viva, but real students need a few changes first."),
);
content.push(...bullets([
  ["Turn demo mode off: set ", M("DEMO_MODE=false"), " and ", M("SEED_ON_STARTUP=false"), ". This removes the demo sign-in buttons, account switching and the reset button."],
  ["Create the first real admin. With Docker: ", M("docker compose exec backend python -m app.cli create-admin"), ". On Render: open ", M("pitchfund-api"), ", press the ", B("Shell"), " tab and run ", M("python -m app.cli create-admin"), "."],
  "Set up real email, so that invitations arrive. Gmail works with an App Password (EMAIL_BACKEND=smtp and the SMTP_ settings in .env.example).",
  "Use the paid AI option, so that student work is not used to train AI models (NFR11).",
  "Use a long, random SECRET_KEY and keep the .env file private.",
]));

// ---------- 7 ----------
content.push(
  H1("7. When something goes wrong"),
  P("Find the message you see in the left column. Most problems have a simple cause."),
  H2("7.1 On your laptop"),
  table(["What you see", "What it means and how to fix it"], [
    [["The term 'docker' is not recognized"], "Docker Desktop is not installed or not open. Open it, wait for Engine running, then open a new terminal."],
    ["Docker says WSL needs an update, or virtualization is off", ["Run ", M("wsl --update"), " and restart. If virtualization is off, it must be switched on in your laptop's BIOS (search for your laptop model and \"enable virtualization\"). Or use Option B."]],
    ["Cannot find path '.env.example'", "The terminal is not in the pitchfund folder. Go back to section 2.1."],
    ["port is already allocated, or address already in use", ["Another copy of PitchFund is still running. Type ", M("docker compose down"), " or close the other terminals. You can also add ", M("WEB_PORT=3001"), " to .env and open localhost:3001 instead."]],
    ["running scripts is disabled on this system", ["Type ", M("Set-ExecutionPolicy -Scope Process Bypass"), " in that window, then run the script again."]],
    ["conda was not found", "You ran the database script in a normal terminal. Use the Anaconda PowerShell Prompt (section 2.4, step 2)."],
    ["The page says \"We could not reach PitchFund\"", "The backend is not running or is still starting. Wait a minute and press Try again. Check the backend terminal for a red error."],
    ["A proposal stays \"processing\"", "The background worker is not running. Check the backend log. A file that cannot be read ends as \"failed\" with a message."],
  ], [3300, 5726]),
  spacer(),
  H2("7.2 Going live"),
  table(["What you see", "What it means and how to fix it"], [
    ["git push asks for a password, or says Authentication failed", "Use the browser sign-in window, not your password. If no window appears, install Git for Windows again with its default options."],
    ["error: remote origin already exists", ["Type ", M("git remote set-url origin <the .git address from GitHub>"), " and push again."]],
    ["The .env file appears on GitHub", ["Treat every key in it as stolen. Delete those keys on the provider websites and make new ones. Then run ", M("git rm --cached .env"), ", commit and push."]],
    ["Render's build or deploy fails", "Open the Logs tab. If it mentions the database, copy the Neon string again with Connection pooling turned off, and check that there are no spaces around it."],
    ["The Vercel build fails at once, or the site shows a 404 page", "The Root Directory is wrong. In the Vercel project, open Settings, set Root Directory to frontend, save and redeploy."],
    ["The live site opens, but sign-in fails", "PUBLIC_BASE_URL or ALLOWED_ORIGINS on Render does not match your Vercel address exactly. It must start with https:// and have no slash at the end."],
    ["The live site takes about a minute to open", "Render's free backend was asleep. This is normal on the free plan. Open /api/health a few minutes before a demo."],
  ], [3300, 5726]),
  spacer(),
  H2("7.3 AI keys"),
  table(["What you see", "What it means and how to fix it"], [
    ["Test connection says the key was rejected", "The key was copied wrongly or has no credit left. Make a new key and check the billing page."],
    ["System status shows \"same model family\"", "The Coach and the Judge use the same family. Use one key from each company in Part 3."],
    ["The Judge run says \"waiting for the AI provider\"", "A rate limit or a short outage. Nothing is lost. It retries by itself, or you can press Retry now."],
    ["The cards still show offline after you added a key", "PitchFund has not restarted since you saved the key. Follow section 3.5. Also check the key line has no spaces or quote marks."],
  ], [3300, 5726]),
);

// ---------- 8 ----------
content.push(
  H1("8. Quick reference"),
  table(["Task", "Command or address"], [
    ["Start with Docker (first time)", M("docker compose up --build")],
    ["Start with Docker (later)", M("docker compose up -d")],
    ["Stop Docker", M("docker compose down")],
    ["Stop and delete all data", M("docker compose down -v")],
    ["Website on your laptop", M("http://localhost:3000")],
    ["API documentation on your laptop", M("http://localhost:8000/api/docs")],
    ["Is the backend alive?", M("<backend address>/api/health")],
    ["Is the database connected?", M("<backend address>/api/ready")],
    ["Load the demo data again (in backend)", M("uv run python -m app.cli reset-demo --yes")],
    ["Create an admin (in backend)", M("uv run python -m app.cli create-admin")],
    ["Backend tests (in backend)", M("uv run pytest")],
    ["Frontend checks (in frontend)", M("npm run typecheck")],
    ["Retrieval benchmark (in backend)", M("uv run python -m app.evaluation.retrieval_benchmark")],
    ["Demo password", M("demo1234")],
  ], [3800, 5226]),
  spacer(),
  H2("8.1 Viva-day checklist"),
  H3("The day before"),
);
content.push(...bullets([
  "Open the live site and sign in once with every demo account.",
  "As the admin, open System status and press Test connection on both cards.",
  "Open the account menu and choose Reset demo data, so the story starts fresh.",
  "Make sure the Docker version on your laptop still starts. It is your backup if the internet fails.",
]));
content.push(H3("30 minutes before"));
content.push(...bullets([
  "Open your Render address with /api/health at the end to wake the backend. Then open the Vercel site.",
  ["Start the laptop copy as well with ", M("docker compose up -d"), ". If the Wi-Fi fails, you can still demo at localhost:3000."],
  "Close other heavy programs, and plug in your charger.",
]));

// =====================================================================
const doc = new Document({
  creator: "Sayed Jarir Ahmed",
  title: "PitchFund - Setup, API Keys and Deployment Guide",
  styles: {
    default: { document: { run: { font: FONT, size: 22 } } },
    paragraphStyles: [
      { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 34, bold: true, color: NAVY },
        paragraph: { spacing: { before: 0, after: 200 }, keepNext: true, pageBreakBefore: true, outlineLevel: 0 } },
      { id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 27, bold: true, color: "1F2937" },
        paragraph: { spacing: { before: 300, after: 120 }, keepNext: true, outlineLevel: 1 } },
      { id: "Heading3", name: "Heading 3", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 23, bold: true, color: "374151" },
        paragraph: { spacing: { before: 220, after: 90 }, keepNext: true, outlineLevel: 2 } },
    ],
  },
  numbering: {
    config: [
      { reference: "bullets", levels: [{ level: 0, format: LevelFormat.BULLET, text: "\u2022", alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 460, hanging: 280 } } } }] },
      ...numberingConfigs,
    ],
  },
  sections: [{
    properties: { page: { margin: { top: 1300, bottom: 1300, left: 1300, right: 1300 } } },
    footers: {
      default: new Footer({
        children: [new Paragraph({
          alignment: AlignmentType.CENTER,
          children: [new TextRun({ font: FONT, size: 18, color: "6B7280", children: ["PitchFund Setup Guide  \u00b7  page ", PageNumber.CURRENT] })],
        })],
      }),
    },
    children: content,
  }],
});

Packer.toBuffer(doc).then((buf) => {
  fs.writeFileSync(process.argv[2], buf);
  console.log("written", process.argv[2], buf.length);
});
