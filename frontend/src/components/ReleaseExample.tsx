import { Button, Group, Paper, Stack, Text, useComputedColorScheme, useMantineTheme } from "@mantine/core";
import { IconChartLine, IconFileImport, IconFolder } from "@tabler/icons-react";
import { useMemo, useState, type ReactNode } from "react";
import { DEFAULT_PLOT_STYLE, PALETTE } from "../features/analyses/editor/plotting/plotStyle";
import { plotAxisStyle } from "../features/analyses/editor/plotting/plotLayout";
import Plot from "./Plot";
import type { FeatureId } from "./releaseContent";
import styles from "./ReleaseIntroduction.module.css";

const ACTIONS = {
  ai: ["Full prompt", "Short prompt"],
  navigation: ["Zoom in", "Fit all"],
  shading: ["Single color", "Shade by cycle"],
  import: ["Import & open analysis", "Hide Batch B", "Reset example"],
  layers: ["Add Cell A", "Add Cell B", "Show legend", "Restart"],
};
const SHADES = ["#6950ed", "#5476dc", "#448bc6", "#35a2af", "#19ad95", "#0dae7e", "#08b26c"];
const SAMPLES = [SHADES[0], PALETTE[0], PALETTE[1], PALETTE[4], PALETTE[2], PALETTE[3]];
const CONFIG = { responsive: true, staticPlot: true, displaylogo: false, displayModeBar: false };

// Synthetic illustrations only. Zoom and layer changes keep the same coordinates.
function exampleTraces(id: FeatureId, step: number) {
  const traces: Plotly.Data[] = [];
  function line(name: string, color: string, x: number[], y: number[]) {
    traces.push({ type: "scatter", mode: "lines", name, x, y, line: { color, width: 2 } });
  }
  if (id === "navigation") {
    const x = Array.from({ length: 9 * 100 + 1 }, (_, i) => i / 50);
    line("Voltage", PALETTE[0], x, x.map((hour, i) => {
      const phase = (i % 50) / 50;
      const v = i % 100 < 50
        ? 3.24 + .18 * phase ** .24 + .14 * phase ** 9
        : 3.16 - .1 * Math.sqrt(phase) - .22 * phase ** 8;
      return v - .014 * Math.sin(hour / 3);
    }));
  } else if (id === "shading") {
    SHADES.forEach((color, j) => {
      const x = Array.from({ length: 101 }, (_, i) => (2.5 - j * .07) * i / 100);
      line("Cycle " + (1 + Math.round(99 * j / 6)), step ? SHADES[0] : color, x, x.map((_, i) => {
        const f = i / 100;
        return 3.54 - .13 * f ** .3 - .1 * f - .36 * f ** 12 - j * .02;
      }));
    });
  } else {
    const x = Array.from({ length: 100 }, (_, i) => i + 1);
    const count = id === "layers" ? Math.min(2, step) : 6;
    SAMPLES.slice(0, count).forEach((color, j) => {
      line("Cell " + String.fromCharCode(65 + j), color, x, x.map(cycle => {
        const f = cycle / 100;
        return 2.54 - .032 * j - (.095 + .023 * j) * f ** 2 - .025 * Math.sqrt(f)
          + .005 * Math.sin(cycle * 2 + j) + .005 * Math.sin(cycle * .21 + j);
      }));
    });
  }
  return traces;
}

function ExamplePlot({ id, step }: { id: FeatureId; step: number }) {
  const theme = useMantineTheme();
  const dark = useComputedColorScheme() === "dark";
  const height = id === "ai" ? 140 : 166;
  const figure = useMemo(() => {
    const tickfont = { size: 11, color: dark ? theme.colors.gray[4] : theme.colors.gray[7] };
    const axis = (gap: number) => ({
      ...plotAxisStyle(DEFAULT_PLOT_STYLE, {
        axis: { ...DEFAULT_PLOT_STYLE.x_axis, tick_label_standoff: gap },
      }),
      gridcolor: dark ? theme.colors.dark[4] : theme.colors.gray[2],
      tickfont,
      fixedrange: true, zeroline: false, automargin: true,
    });
    const xTitle = id === "navigation" ? "Test time (h)" : id === "shading" ? "Discharge capacity (mAh)" : "Cycle";
    const voltage = id === "navigation" || id === "shading";
    const layout: Partial<Plotly.Layout> = {
      autosize: true, height, margin: { l: 32, r: 12, t: 10, b: 44 },
      showlegend: false, paper_bgcolor: "transparent", plot_bgcolor: "transparent",
      xaxis: {
        ...axis(4), title: { text: xTitle, font: tickfont, standoff: 4 },
        range: id === "navigation" ? (step ? [8, 12] : [0, 18]) : id === "shading" ? [0, 2.5] : [1, 100],
        nticks: 6,
      },
      yaxis: { ...axis(5), range: voltage ? [2.8, 3.6] : [2, 2.6],
        tick0: voltage ? 2.8 : 2, dtick: voltage ? .4 : .3 },
      shapes: id === "navigation" && !step ? [{
        type: "rect", x0: 8, x1: 12, yref: "paper", y0: 0, y1: 1,
        line: { color: SHADES[0], width: 1, dash: "dot" }, fillcolor: "rgba(120,100,240,.12)",
      }] : [],
    };
    return { data: exampleTraces(id, step), layout };
  }, [theme, dark, id, step, height]);
  return <div role="img" aria-label={`Synthetic example, ${figure.data.length} curves by ${figure.layout.xaxis?.title?.text}`}>
    <Plot {...figure} config={CONFIG} useResizeHandler style={{ width: "100%", height }} />
  </div>;
}

function Key({ color, children }: { color: string; children: ReactNode }) {
  return <span><span className={styles.swatch} style={{ backgroundColor: color }} />{children}</span>;
}

export function ReleaseExample({ id }: { id: FeatureId }) {
  const [step, setStep] = useState(0);
  const actions = ACTIONS[id];
  const heading = {
    ai: "AI activity", navigation: "Voltage (V)", shading: "Voltage (V)",
    import: step ? "Analysis of 6 cells" : "Review import", layers: "Discharge capacity (mAh)",
  }[id];
  const status = {
    ai: "6 cells · 100 cycles",
    navigation: step ? "Two cycles" : "Full recording",
    shading: step ? "7 cycles" : <><Key color={SHADES[0]}>Cycle 1</Key><Key color={SHADES[6]}>Cycle 100</Key></>,
    import: ["6 ready", "6 visible", "3 visible"][step],
    layers: step === 3 ? <><Key color={SAMPLES[0]}>Cell A</Key><Key color={SAMPLES[1]}>Cell B</Key></> :
      ["Base only", "Base + Cell A", "Both series"][step],
  }[id];
  const Folder = step ? IconFolder : IconFileImport;
  return <Paper p="md" radius="md" withBorder className={styles.example} role="group" aria-label="Synthetic example">
    <Group justify="space-between" mb="xs" gap="xs">
      <Text size="sm" fw={600}>{heading}</Text><Text size="xs" c="dimmed">Example</Text>
    </Group>
    {id === "ai" && <>
      <Text size="sm" className={styles.prompt}>Compare discharge capacity for six cells over their first 100 cycles.
        {step > 0 && " Keep the same color for each cell and flag any that stopped early."}</Text>
      <Group gap={6}><IconChartLine size={16} aria-hidden /><Text size="sm">Discharge capacity (mAh)</Text></Group>
    </>}
    {id === "import" ? <Stack gap="sm" mb="sm">
      {["A", "B"].map((batch, i) => <div key={batch}>
        <Group justify="space-between" className={styles.folder}>
          <Group gap="xs"><Folder size={16} aria-hidden />Batch {batch}</Group>
          {i && step === 2 ? "Hidden" : "3 cells"}
        </Group>
        <Text c="dimmed" size="xs" mt={4}>{i ? "Cell 04 · Cell 05 · Cell 06" : "Cell 01 · Cell 02 · Cell 03"}</Text>
      </div>)}
    </Stack> : <ExamplePlot id={id} step={step} />}
    <Group justify="space-between" gap={6}>
      <Group gap="xs" className={styles.status} aria-live="polite">{status}</Group>
      <Button size="xs" variant="light" onClick={() => setStep((step + 1) % actions.length)}>{actions[step]}</Button>
    </Group>
  </Paper>;
}
