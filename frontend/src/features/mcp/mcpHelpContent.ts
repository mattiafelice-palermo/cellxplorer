// Spec 126.15: the plain-language "How it works" help for Settings -> AI connection.
// Kept free of React so node tests can check the sections, the numbers and every name it uses.
//
// Names of settings and buttons are written as [[key]] tokens and filled in from SETTINGS_LABELS,
// the same constants the settings page renders, so the help cannot name a setting that is gone.

import { POLICY_ROWS } from "./mcpPolicy.ts";

/** The visible names of the AI connection settings; AiConnectionSettings renders these. */
export const SETTINGS_LABELS = {
  help: "How it works",
  enable: "Allow AI clients to use this library",
  policies: "What assistants may do",
  access: "What assistants can see",
  reach: "Reach",
  hideNames: "Hide real names from the AI provider",
  extraDetails: "Extra details the assistant may read",
  connectAssistant: "Connect an assistant",
  clients: "Connected assistants",
  test: "Test",
  newKey: "New key",
  revoke: "Revoke",
  addToCodex: "Add to Codex",
  addToClaudeDesktop: "Add to Claude Desktop",
} as const;

/** Names used elsewhere in the app that the help points to (each is checked against its source file). */
export const APP_LABELS = {
  activityCenter: "Activity Center",
  aiActivity: "AI activity",
  takeOver: "Take over",
  handBack: "Hand back",
  release: "Release",
  openCopy: "Open a copy",
  sentRecord: "What was sent to the AI provider",
  exportRecord: "Export record",
  // The answers of CellXplorer's question in the AI client; the bridge (backend/app/mcp_bridge.py) offers them.
  allowOnce: "Allow once",
  allowChanges: "Allow changes for this session",
  deny: "Deny",
} as const;

/** Numbers the help states; a Python test compares them with the backend's constants. */
export const HELP_FACTS = {
  bulkGuardCalls: 20,
  bulkGuardMinutes: 10,
  sessionIdleHours: 2,
  maxTasks: 20,
  taskIdleHours: 24,
} as const;

export interface HelpBlock {
  /** A paragraph, or a short list when `items` is given. */
  text?: string;
  items?: string[];
  /** Text shown in a code box, for example a configuration line. */
  code?: string;
}

export interface HelpSection {
  id: string;
  title: string;
  blocks: HelpBlock[];
}

const labelKeys = { ...SETTINGS_LABELS, ...APP_LABELS } as Record<string, string>;
const TOKEN = /\[\[([A-Za-z]+)\]\]/g;
const FACT_TOKEN = /\{\{([A-Za-z]+)\}\}/g;

/** Tokens a raw help text uses, in order (for the test). */
export function tokensIn(text: string): { labels: string[]; facts: string[] } {
  return {
    labels: [...text.matchAll(TOKEN)].map((match) => match[1]),
    facts: [...text.matchAll(FACT_TOKEN)].map((match) => match[1]),
  };
}

/** Fill [[label]] and {{fact}} tokens. An unknown token stays visible so a test can find it. */
export function resolveHelpText(text: string): string {
  return text
    .replace(TOKEN, (whole, key: string) => labelKeys[key] ?? whole)
    .replace(FACT_TOKEN, (whole, key: string) => (key in HELP_FACTS ? String(HELP_FACTS[key as keyof typeof HELP_FACTS]) : whole));
}

const policyWords = POLICY_ROWS.map((row) => row.label).join(", ");

export const HELP_SOURCE: HelpSection[] = [
  {
    id: "what-it-does",
    title: "What an assistant can do",
    blocks: [
      {
        text:
          "With the connection on, an AI assistant you connect (Codex or Claude Desktop, for example) can look up your cells, replicate groups and analyses, " +
          "ask CellXplorer to calculate per-cycle values, rate capability, DCIR, chargeability or voltage curves, and ask it to draw figures. " +
          "CellXplorer does every calculation and every drawing itself, on this computer. The assistant only chooses what to ask for and explains the answer, " +
          "so a number it quotes comes from the same code as the number in your own analysis.",
      },
      {
        text:
          "When you allow it, the assistant can also save its work as a new analysis, add plots to an analysis, update one saved plot from a task plot's style or settings, put an analysis in a folder, create a replicate group, " +
          "rename a cell and export values, figures or a portable report into your Downloads folder. It can delete an analysis only after you allow that one deletion in the AI client's question (cells, files and source data are never deleted); " +
          "it never deletes or changes your source files and cannot edit cell notes. " +
          "It can also look for source files on disk, import them as new cells, attach continuation files to a cell and merge a continuation that was imported as its own cell (see Files, imports and the index).",
      },
      {
        text:
          "The assistant works in tasks. Open [[aiActivity]] in the [[activityCenter]] to see each task, what it did and its figure. " +
          "A task is the assistant's own scratch work: it stays separate from your analyses until it is saved.",
      },
    ],
  },
  {
    id: "what-leaves",
    title: "What leaves your computer",
    blocks: [
      {
        text:
          "The AI client sends what it reads from CellXplorer to its AI provider, because the provider's model is what writes the answer. " +
          "That is the cell, group and analysis names, the numbers CellXplorer returns (capacities, efficiencies, resistances, curve points), the settings of a plot and the figures it asks for. " +
          "Treat it as you would pasting those results into the assistant's chat.",
      },
      {
        text: "These never go to the AI provider, whatever the assistant asks:",
        items: [
          "barcodes, remarks and device or instrument identifiers",
          "the raw source files and their headers",
          "the activity log",
          "cell notes, your own metadata entries, instrument channels and file paths with checksums, unless you tick them under [[extraDetails]]",
        ],
      },
      {
        text:
          "Under [[access]] you can limit what the assistant can reach to chosen folders ([[reach]]) and replace real names by labels such as \"Cell 12\" and \"Group 3\" ([[hideNames]]). " +
          "CellXplorer still shows you the real names. Text the assistant writes itself, such as a task title, is kept as written.",
      },
      {
        text:
          "Only your own computer talks to CellXplorer: the connection works while CellXplorer is open, and nothing is reachable from other computers or websites. " +
          "[[sentRecord]] (in a task, under [[aiActivity]]) lists each tool call with the names and counts that were sent, never the values, and [[exportRecord]] saves it as a file in Downloads.",
      },
    ],
  },
  {
    id: "approvals",
    title: "Approvals: who decides what runs",
    blocks: [
      {
        text:
          "Every tool belongs to one of four categories. Reading the library is always allowed while the connection is on. " +
          `Under [[policies]] you choose, for the other three (${policyWords}), whether the assistant may go ahead (Allow), must ask you first (Ask), or may not at all (Off, for Create and Change).`,
        items: [
          "Read: finding cells, reading values, protocols and saved plots. Always allowed.",
          "Work: the assistant's own temporary tasks, calculations and figures. Allow by default, or Ask.",
          "Create: something new, such as saving a new analysis or exporting a file. Ask by default. It never changes an existing item.",
          "Change: altering something that exists, such as adding plots to an analysis, filing it or renaming a cell. Ask by default.",
        ],
      },
      {
        text:
          "When a call needs your approval, CellXplorer asks you in the AI client, as a question in your conversation, and never in its own window. " +
          "The question says in plain words what will happen and what it affects. Your answers are [[allowOnce]], Allow for this session for that kind of action (for example [[allowChanges]]), or [[deny]]. " +
          "Deleting an analysis always asks, whatever Change is set to and whatever was granted, and can only be allowed once; the question lists its saved plots and linked AI tasks first. " +
          "If the analysis changes before you answer, nothing is deleted and the assistant has to ask again. " +
          "If you close the question or do not answer within about two minutes, nothing runs; the assistant is told to ask you in the conversation and try again only if you want it.",
      },
      {
        text:
          "A session is one connection of one client. Allow for this session covers that kind of action for that connection only. Its grants end when the client disconnects, after {{sessionIdleHours}} hours without calls, or when you revoke them in [[aiActivity]] in the [[activityCenter]]. " +
          "A grant never covers a category that is set to Off. Even with a grant or Allow, CellXplorer asks again when one session makes more than {{bulkGuardCalls}} create or change calls within {{bulkGuardMinutes}} minutes.",
      },
      {
        text:
          "The question needs a client that can show it (Codex can). A client that cannot, or a connection that was started by a script or a shell instead of by the client itself, is refused at once and nothing runs: " +
          "set that kind of action to Allow if it should go ahead without asking. A deletion, and a change that accepts findings for you, are only ever done after the question, so such a client can never do them. " +
          "Trust the AI client you connect: it shows the question and returns your answer. Because CellXplorer asks where it matters, a client may run its tools without its own prompt.",
      },
      {
        text:
          "No language model inside CellXplorer decides what is allowed: it has no AI account, and a second model would only send your data out a second time. " +
          "The rules above are fixed and visible. If you want a second opinion on top, your AI client may offer its own automatic approval reviewer (Codex does); that reviewer works on the client's side and can be used with CellXplorer's approvals, not instead of them.",
      },
    ],
  },
  {
    id: "control",
    title: "Staying in control",
    blocks: [
      {
        items: [
          "Watch a task live in [[aiActivity]]: its figure, its plots as tabs and what it did, updated every few seconds. Watching never changes the task.",
          "[[openCopy]] makes your own analysis from a task's current settings; the task carries on separately.",
          "[[takeOver]] stops the assistant's work and change calls on that task while you work. [[handBack]] gives it your plot settings as a new revision, and [[release]] lets the assistant carry on.",
          "You can add a note to a task and the assistant can read it back; the assistant's notes to you appear in the same place.",
          "Each client has its own key under [[clients]]. [[revoke]] cuts one off at once. A key is shown only once; make a new one with [[newKey]].",
          "At most {{maxTasks}} tasks are kept, and an idle task is removed after {{taskIdleHours}} hours. Saved analyses are not affected.",
        ],
      },
    ],
  },
  {
    id: "codex",
    title: "Setting up Codex",
    blocks: [
      {
        items: [
          "Turn on [[enable]].",
          "Under [[connectAssistant]], choose Codex. The name is only a label, so you can tell connections apart; you can keep it.",
          "Press Connect Codex. CellXplorer shows the change it will make to Codex's settings (your other entries stay and a backup is kept) and writes it when you confirm. The key is shown once; if you cancel, the key and the command stay on screen so you can copy the command and run it in a terminal instead.",
          "Restart Codex, then press [[test]] next to it under [[clients]] to check the connection.",
        ],
      },
      {
        text:
          "By default Codex runs tools that only read without asking you. CellXplorer asks where it matters, so this is usually what you want. " +
          "To make Codex also ask before anything other than reading, add this line under the CellXplorer entry in Codex's config.toml (the entry name is the one in the command, for example cellxplorer):",
        code: 'default_tools_approval_mode = "writes"',
      },
      {
        text:
          "Codex may first ask its own question (\"Allow the … MCP server to run tool …?\") before a tool that changes something runs; CellXplorer cannot see that answer, so its own question follows. " +
          "Codex's own approval settings, including its automatic approval reviewer, are described in Codex's documentation; they are separate from CellXplorer's. " +
          "Keep Codex set so that you answer its questions yourself: if its reviewer or a never-ask policy answered them, CellXplorer's question would be answered for you.",
      },
    ],
  },
  {
    id: "claude-desktop",
    title: "Setting up Claude Desktop",
    blocks: [
      {
        items: [
          "Turn on [[enable]], then under [[connectAssistant]] choose Claude Desktop.",
          "Press Connect Claude Desktop. CellXplorer shows the entry it will add to Claude Desktop's configuration file, keeps your other entries and a backup, and writes it after you confirm. If you cancel, the mcpServers JSON stays on screen and you can paste it into that file yourself.",
          "Quit Claude Desktop completely and open it again, then press [[test]] to check the connection.",
        ],
      },
      {
        text: "Any other client that accepts an mcpServers entry: choose Other MCP client under [[connectAssistant]], give it a name, and paste the JSON shown into that client's MCP server settings. Codex is the client CellXplorer is tested with first; Claude Desktop and other clients use the same connection, but try a harmless question first.",
      },
    ],
  },
  {
    id: "examples",
    title: "Questions to try",
    blocks: [
      {
        items: [
          "Which of my replicate groups keeps the most capacity after 200 cycles, and how sure can we be?",
          "How fast does this cell fade per 100 cycles, and in which cycle does it reach 80 % capacity retention?",
          "What is the coulombic efficiency of cycle 1 and on average after formation for these cells?",
          "How does the 1C discharge resistance of this cell change over the test?",
          "How much of its low-rate capacity does this cell keep at 2C?",
          "Where are the dQ/dV peaks of cycle 2 on charge and on discharge, and do they move by cycle 150?",
          "Make a figure of discharge capacity against cycle for these three cells and save it as a new analysis.",
        ],
      },
      {
        text:
          "A good answer states where the numbers came from and says so when the data cannot answer: for example that a rate test has no fade rate, that a retention figure rests on an unfinished last cycle, " +
          "or that a difference is smaller than its uncertainty. If an answer sounds too sure, ask the assistant which tool it used.",
      },
    ],
  },
  {
    id: "bulk-and-raw",
    title: "Bulk calls and raw data",
    blocks: [
      {
        text:
          "To save round trips, an assistant can start a task with several plots at once, add or style several plots in one call, " +
          "read several quantities from one calculation, and ask for the step-by-step table of a cell (one row per protocol step, with its C-rate, time, voltage, capacity and energy).",
      },
      {
        text:
          "When a question needs every recorded point, a program the assistant writes (for example Python) can read a raw data file instead of the assistant reading rows through chat. " +
          "CellXplorer writes that file for one cell on request, joined across the cell's sources the same way your analyses see it, and the assistant only receives the file's location.",
      },
      {
        items: [
          "The file holds measurements only: no cell names, notes, folders or file paths. Its location is inside CellXplorer's own data folder, under mcp\\data.",
          "The assistant's program runs on this computer, so the file does not leave it unless that program or the assistant sends it somewhere. What you allow under Work covers this file too.",
          "Only one file is prepared at a time, in the background at low priority. You see it under Processing in the [[activityCenter]] and can cancel it there.",
          "A file is reused while the cell is unchanged. Files not returned for 14 days are deleted, the folder is kept under 4 GB, and turning off [[enable]] deletes the folder.",
        ],
      },
    ],
  },
  {
    id: "files-imports-index",
    title: "Files, imports and the index",
    blocks: [
      {
        text:
          "Tick File paths and checksums under [[extraDetails]] and the assistant can see where each source file is and its checksum, for many cells at once. " +
          "Those paths show real file and folder names even when [[hideNames]] is on. Barcodes, remarks and device identifiers are still never shared. " +
          "Without them, and with [[hideNames]] on, file names are replaced by labels such as File 3f9a2c71b0de.ndax (the same file always has the same label) and the assistant cannot search or sort by file name. " +
          "A file that is already imported in a cell outside your chosen folders is reported as imported without naming the cell. " +
          "Files on a network share are only read when they are in a folder of the file index, which you choose; the assistant asks you before adding one.",
      },
      {
        text: "What the assistant can do with source files, by the category each action falls in:",
        items: [
          "Read: list the source files of cells, search the file index (files on disk, imported or not, for example every file with more than 300 cycles), read how far indexing has got and follow an import.",
          "Work: check files before importing, check whether files or another cell continue a cell (or, without a cell, how several files would form one new cell, which also starts preparing them), and start a refresh of the index.",
          "Create: import files as new cells, one file per cell or several files as one continued cell.",
          "Change: attach continuation files to a cell, reorder a cell's sources, add a folder to the index, and merge a cell that was imported separately into the cell it continues.",
        ],
      },
      {
        text:
          "Merging moves every source file of the second cell to the end of the first cell's chain; parsed data is kept and nothing is read again. " +
          "The second cell is then removed because it is empty. This is the only removal an assistant can cause, and it is refused if that cell is in an analysis or a replicate group, tracks a folder, is used by an open AI task, or has tags or your own metadata. " +
          "Its notes do not stop the merge: notes that are just its file's Remarks (the import copies them into the notes) stay with the file, and notes you wrote are added to the end of the first cell's notes under a line naming the merged cell. " +
          "A plain reference to it in a folder does not stop the merge: it is removed together with the cell; the question says how many folders, and the check and the result say which. " +
          "The refusal lists what uses it so you can decide; things outside your chosen folders are only counted. You can also merge two cells yourself in Cell details.",
      },
      {
        text:
          "Import, attach, reorder, merge and adding an index folder ask in the AI client's question like other changes. " +
          "The question names the cells and the files by their file names; the folders the files are in are not shown there and are never sent to the assistant. " +
          "The assistant is told to check files first (check_files, and check_continuation for a cell of several files), so problems are refused before you are asked; after you agree, an import waits up to two minutes for the files to be prepared. " +
          "When the assistant says you accepted findings (for example a gap between files), CellXplorer always asks, whatever the category is set to, lists each finding in the question and offers only [[allowOnce]] or [[deny]]; the call is refused until the files have been read so the findings can be shown, and it is refused again if a finding appears that the question did not show.",
      },
      {
        text:
          "Importing never moves or changes the source files; CellXplorer only records where they are. With Chosen folders under [[reach]], searching the file index and importing are not limited by folders (files are not in folders yet), " +
          "and a cell the assistant imports is placed in the folder it names, or in your first chosen folder.",
      },
    ],
  },
  {
    id: "limits",
    title: "Good to know",
    blocks: [
      {
        items: [
          "CellXplorer must be open. Figures are drawn by its window, which may be minimised; with no window open you still get the numbers.",
          "Time/Capacity figures keep the plot's x range and draw the rows inside it, as the app's own export does.",
          "Values the assistant reads are exact, but a long calculation can take a while; the assistant is told when to wait.",
          "Turning off [[enable]] disconnects every client at once.",
        ],
      },
    ],
  },
];

export const HELP_SECTIONS: HelpSection[] = HELP_SOURCE.map((section) => ({
  ...section,
  title: resolveHelpText(section.title),
  blocks: section.blocks.map((block) => ({
    ...(block.text !== undefined ? { text: resolveHelpText(block.text) } : {}),
    ...(block.items ? { items: block.items.map(resolveHelpText) } : {}),
    ...(block.code !== undefined ? { code: block.code } : {}),
  })),
}));

export const HELP_INTRO = "What the assistant can do, what leaves this computer, how approvals work, and how to set up Codex and Claude Desktop.";
