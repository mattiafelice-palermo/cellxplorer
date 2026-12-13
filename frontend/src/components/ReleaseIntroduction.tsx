import { ActionIcon, Button, Group, Stack, Text, Title, Tooltip, UnstyledButton, VisuallyHidden } from "@mantine/core";
import {
  IconArrowLeft, IconArrowRight, IconChartLine, IconChevronLeft, IconCircleCheck, IconFileSearch,
  IconFocus2, IconFolderOpen, IconSparkles, IconStack2,
} from "@tabler/icons-react";
import { useState } from "react";
import { ALSO_NEW, FEATURES, FIXES, MORE_TIMINGS, TIMINGS } from "./releaseContent";
import { ReleaseExample } from "./ReleaseExample";
import { ReleaseTide } from "./ReleaseTide";
import { SearchIntroduction } from "./SearchIntroduction";
import styles from "./ReleaseIntroduction.module.css";

const ICONS = { ai: IconSparkles, navigation: IconFocus2, shading: IconChartLine, import: IconFolderOpen, layers: IconStack2 };
const PERFORMANCE = FEATURES.length;
const BUG_FIXES = PERFORMANCE + 1;

function Performance() {
  return <section className={styles.notes}>
    <Title order={3}>Less time waiting for imports, updates and figures</Title>
    <Text size="xs" c="dimmed" mt={4}>Earlier and updated times for each task</Text>
    {TIMINGS.map(([task, workload, before, after, saved]) => <div key={task} className={styles.metric}>
      <div><Text size="sm" fw={600}>{task}</Text><Text size="xs" c="dimmed">{workload}</Text></div>
      <div>
        <div className={styles.duration}><span>{before}</span><div><i /></div></div>
        <div className={styles.duration}><span>{after}</span><div><i style={{ width: (100 - saved) + "%" }} /></div></div>
      </div>
      <div className={styles.percent}>{saved}%<Text size="xs">less time</Text></div>
    </div>)}
    <Text mt="xs" size="xs" c="dimmed">Measured on specific test workloads. Your results depend on the files, computer and network.</Text>
    <details>
      <summary>More measurements ({MORE_TIMINGS.length})</summary>
      <Text size="sm">Each test compares a change with its previous implementation. These timings cover separate tasks and can’t be added together.</Text>
      {MORE_TIMINGS.map(([task, before, after, detail]) => <div className={styles.measure} key={task}>
        <Group justify="space-between" gap={4}>
          <Text size="sm">{task}</Text><Text size="sm" fw={600}>{before} → {after}</Text>
        </Group>
        <Text size="xs" c="dimmed">{detail}</Text>
      </div>)}
    </details>
    <details>
      <summary>More detail in dense plots</summary>
      <Stack gap="xs">
        <Text size="sm">In a six-cell comparison, all 164 complete cycles retained their peaks and dips within the test thresholds.</Text>
        <Stack className={styles.folder} gap={4}>
          <b>Cycles with a missed peak or dip</b>
          <Group justify="space-between">Voltage <b>152 → 0</b></Group>
          <Group justify="space-between">Charge balance <b>136 → 0</b></Group>
        </Stack>
        <Text size="sm">We checked days 33–44 against the full records. We counted cycles where either extreme differed by more than 0.1 V or 0.1 mAh. The earlier overview allowed 2,400 points per cell. The new preview targeted 4,000. This measures preview detail only.</Text>
        <Text size="sm">Auto selected 16,000 points per cell in the regular browser and 4,000 with a fourfold browser CPU slowdown and four advertised processors. The backend, GPU and memory were unchanged.</Text>
      </Stack>
    </details>
  </section>;
}

function BugFixes() {
  return <section className={styles.notes}>
    <Title order={3}>Fixes for startup, importing files and reading your results</Title>
    {FIXES.map(([name, first, ...others]) => <div className={styles.fix} key={name}>
      <details>
        <summary><IconCircleCheck size={18} aria-hidden />{name}</summary>
        {[first, ...others].map(item => <Text key={item} size="sm">{item}</Text>)}
      </details>
      <Text size="sm">{first}</Text>
    </div>)}
  </section>;
}

export function ReleaseIntroduction({ onClose, onChooseFolders, reducedMotion }: {
  onClose: () => void;
  onChooseFolders: () => void;
  reducedMotion: boolean;
}) {
  const [index, setIndex] = useState(0);
  const [guide, setGuide] = useState(false);
  const feature = FEATURES[index];
  const Icon = feature && ICONS[feature.id];
  const section = feature ? 0 : index;
  const title = feature?.title ?? (index === PERFORMANCE ? "Performance" : "Bug fixes");
  const next = index === BUG_FIXES ? "Done" : index === PERFORMANCE ? "Bug fixes" :
    index === PERFORMANCE - 1 ? "Performance" : "Next";

  if (guide) {
    return <Stack gap="xs" className={styles.surface + " " + styles.guide}>
      <Button autoFocus variant="subtle" leftSection={<IconArrowLeft size={16} />}
        onClick={() => setGuide(false)} style={{ alignSelf: "flex-start" }}>
        Back to release cards
      </Button>
      <SearchIntroduction onClose={onClose} onChooseFolders={onChooseFolders} reducedMotion={reducedMotion} />
    </Stack>;
  }

  return <div className={styles.surface}>
    {feature && <ReleaseTide reducedMotion={reducedMotion} />}
    <nav className={styles.tabs} aria-label="What’s new sections">
      {([["New features", 0], ["Performance", PERFORMANCE], ["Bug fixes", BUG_FIXES]] as const).map(([label, target]) =>
        <UnstyledButton key={label} aria-current={section === target ? "page" : undefined}
          onClick={() => setIndex(target)}>{label}</UnstyledButton>)}
    </nav>
    <VisuallyHidden role="status" aria-atomic="true">{`Card ${index + 1} of ${BUG_FIXES + 1}. ${title}`}</VisuallyHidden>
    <div key={index} className={styles.work + " cx-vertical-scroll"} role="region" aria-label={title} tabIndex={0}>
      {feature ? <div className={styles.hero}>
        <div>
          <Group className={styles.category} gap="xs"><Icon size={16} aria-hidden />{feature.category}</Group>
          <Title order={3} className={styles.headline}>{feature.title}</Title>
          <Text className={styles.description}>{feature.description}</Text>
          <details>
            <summary>{feature.summary}</summary>
            {feature.id === "ai" && <Text size="sm" fw={600}>Settings → AI connection</Text>}
            <Text size="sm">{feature.details}</Text>
            {feature.id === "layers" && <Text size="sm" mt="xs"><b>Also new</b> · {ALSO_NEW}</Text>}
          </details>
        </div>
        <ReleaseExample id={feature.id} />
      </div> : index === PERFORMANCE ? <Performance /> : <BugFixes />}
    </div>
    <footer className={styles.footer}>
      {feature && <Group gap={0} wrap="nowrap" aria-label="New features">
        {FEATURES.map((item, step) => <Tooltip key={item.id} label={item.title}>
          <UnstyledButton aria-label={item.title} aria-current={step === index ? "step" : undefined}
            className={styles.dot} onClick={() => setIndex(step)}><span /></UnstyledButton>
        </Tooltip>)}
      </Group>}
      <Tooltip label="File search guide">
        <ActionIcon variant="subtle" color="gray" aria-label="File search guide" onClick={() => setGuide(true)}>
          <IconFileSearch size={17} />
        </ActionIcon>
      </Tooltip>
      <Group gap={6} ml="auto" wrap="nowrap">
        {index > 0 && <Tooltip label="Previous">
          <ActionIcon variant="subtle" color="gray" aria-label="Previous" onClick={() => setIndex(index - 1)}>
            <IconChevronLeft size={18} />
          </ActionIcon>
        </Tooltip>}
        <Button size="sm" rightSection={index !== BUG_FIXES && <IconArrowRight size={16} />}
          onClick={() => index === BUG_FIXES ? onClose() : setIndex(index + 1)}>{next}</Button>
      </Group>
    </footer>
  </div>;
}
