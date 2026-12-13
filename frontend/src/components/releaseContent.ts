// Spec 135.3. Keep the measurements together with their individual test conditions.
export const FEATURES = [
  {
    id: "ai",
    title: "Ask a question about your cells",
    category: "AI connection",
    description: "Connect an AI assistant through MCP and choose which folders it can access. Ask it to compare cells and draw a figure using CellXplorer’s own calculations. Watch the work in AI activity, take over or revoke access at any time.",
    summary: "Setup and permissions",
    details: "Off by default. You control access and permissions. Connection requires setup. Deleting an analysis always asks for approval.",
  },
  {
    id: "navigation",
    title: "Zoom in on the cycle that matters",
    category: "Plot navigation",
    description: "Roll the wheel over a plot to zoom around the pointer. Hold Shift and drag to pan. Double-click an axis, legend or line to edit it. Auto adjusts the detail in supported time plots as you work.",
    summary: "More shortcuts",
    details: "Wheel over one axis to zoom just that axis. Alt-drag constrains the pan. Choose Performance, Quality or Custom when you want a specific rendering policy.",
  },
  {
    id: "shading",
    title: "See how a cell changes over time",
    category: "Cycle shading",
    description: "Follow charge balance across a recording, or estimate state of charge using a starting value and a capacity reference. Shade the curves by cycle, current or another recorded quantity to see where they diverge.",
    summary: "How to read these curves",
    details: "Charge balance is relative. Estimated SOC depends on calibration. Sample colors remain consistent as you hide and reorder traces. BioLogic GCPL constant-voltage holds can show derived interval-average current, labeled for display and export.",
  },
  {
    id: "import",
    title: "Go straight from import to analysis",
    category: "Import & organize",
    description: "Choose Import & open analysis in the final review to start with the cells you just imported. You can also create an analysis from selected cells in the database. Group samples into folders and turn a whole group on or off together.",
    summary: "More import options",
    details: "Review nested selections, remove duplicates with Undo and see which cells already own a file. Confirm before opening more than 30 included cells. Online-only files show the download size and follow your download preference. The sample picker has selectable columns.",
  },
  {
    id: "layers",
    title: "Build a figure one series at a time",
    category: "Figure layers",
    description: "Export a transparent PNG or download aligned layers for a slide. Place the base first, then reveal a curve with each click. Full legend names, spacing and text sizes follow the plot settings.",
    summary: "Layers and batch actions",
    details: "The layers ZIP covers one figure. Batch actions can export finished plots, apply a style with Undo or remove selected plots. New plots use larger labels. Current view follows the on-screen legend. A different aspect ratio may reflow the text.",
  },
] as const;

export type FeatureId = typeof FEATURES[number]["id"];
export const ALSO_NEW = "A quieter startup screen shows progress as the library opens. The desktop controls stay above the workspace. Analysis tabs remain within reach, and Back to top brings the plot back into view.";

export const TIMINGS = [
  ["Import 283 files", "Network share · 179 MB", "8m 42s", "2m 54s", 67],
  ["Check and update 72 growing files", "Simulated network · 3 analyses", "3m 34s", "38 s", 82],
  ["Prepare images for 36 saved plots", "Browser · SVGs and thumbnails", "21.1 s", "5.6 s", 73],
] as const;

export const MORE_TIMINGS = [
  ["Check 1,351 discovered file headers", "99.3 s", "33.2 s", "Real network share. Header phase only. Some folders were inaccessible in both runs."],
  ["Index headers for 400 files", "48.7 s", "12.6 s", "Local synthetic files with a simulated search refresh"],
  ["Inspect 128 small network files", "4.91 s / 2.44 s", "1.75 s / 1.33 s", "Two pairs of runs on the same link, 45–64% less time"],
  ["Prepare caches for 50 imported files", "17.3 s", "10.5 s", "Simulated network latency, four workers"],
  ["Rebuild a growing Neware cache", "0.42 s / 2.64 s", "0.25 s / 1.17 s", "About 71,000 / 570,000 rows, 10% new. Cache work only."],
  ["Retrieve the cell picker list", "150–185 ms", "21–30 ms", "Warm local API call, 300 sources, large headers"],
  ["Open a 500-sample panel", "5.0–5.6 s", "2.5–3.1 s", "Production browser build, synthetic analysis"],
  ["Select all 500 samples", "860–920 ms", "67 ms", "Same panel"],
  ["Search 500 samples", "400 ms", "44 ms", "Same query"],
  ["Clear the sample search", "2.1 s", "0.2 s", "Same panel"],
  ["Render 12 plots with lines and points", "18.0 s", "6.7–7.2 s", "Cycles image benchmark"],
  ["Prepare 12 line thumbnails", "2.08 s", "0.77 s", "Larger hover previews now render on first hover"],
] as const;

export const FIXES = [
  [
    "Startup and library",
    "Returning to a launch that paused in the background resumes the database check. Retry is available if the service still cannot be reached.",
    "Load cells recovers when the last folder is unavailable. You can retry the original location.",
    "A source that becomes reachable again can clear its offline warning. Check results distinguish a skipped file from one verified by checksum.",
    "The next untitled analysis gets a free name in its folder. An analysis changed elsewhere no longer gets silently overwritten.",
  ],
  [
    "Measurements and instruments",
    "Eligible BioLogic GCPL cycles can show observed duration without a calendar timestamp. Nearly constant discharge times have readable axes.",
    "BioLogic MB charge balance continues across supported operation changes and still stops at real acquisition gaps.",
    "Continued recordings keep their source order. Supported Maccor 4608 interruptions retain measured counters and show acquisition breaks.",
    "Rate-capability asymmetry lines appear again. C-rate legends list the traces that are drawn.",
  ],
  [
    "Plots and exports",
    "Time / capacity stays visible when resizing or opening Style. Zoom can load finer detail again after autoscaling.",
    "Hiding or removing samples respects the chosen axis behavior. Refinement no longer creates a bright pulse at the end of a voltage zoom.",
    "Full names stay readable in exported legends. Large PNGs retain the requested width or explain when the size is unsupported.",
    "A zoomed image uses the visible series even if some cells finished earlier. Saved-plot switches keep edits made during the transition.",
  ],
] as const;
