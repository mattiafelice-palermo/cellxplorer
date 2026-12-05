import { Button, Code, Collapse, Paper, Stack, Text } from "@mantine/core";
import { IconChevronDown } from "@tabler/icons-react";
import { useState } from "react";

import { HELP_INTRO, HELP_SECTIONS, SETTINGS_LABELS, type HelpBlock } from "./mcpHelpContent";

function Block({ block }: { block: HelpBlock }) {
  return (
    <Stack gap={4}>
      {block.text && <Text size="sm">{block.text}</Text>}
      {block.items && (
        <ul style={{ margin: 0, paddingLeft: 18 }}>
          {block.items.map((item) => (
            <li key={item}><Text size="sm" component="span">{item}</Text></li>
          ))}
        </ul>
      )}
      {block.code && <Code block>{block.code}</Code>}
    </Stack>
  );
}

/** Spec 126.15: the collapsed-by-default "How it works" help of Settings -> AI connection. */
export function AiHelp() {
  const [opened, setOpened] = useState(false);
  return (
    <div>
      <Button
        size="compact-sm"
        variant="subtle"
        rightSection={<IconChevronDown size={14} style={{ transform: opened ? "rotate(180deg)" : undefined }} />}
        aria-expanded={opened}
        aria-controls="ai-connection-help"
        onClick={() => setOpened((value) => !value)}
      >
        {SETTINGS_LABELS.help}
      </Button>
      <Collapse in={opened}>
        <Paper withBorder p="md" id="ai-connection-help">
          <Stack gap="md">
            <Text size="xs" c="dimmed">{HELP_INTRO}</Text>
            {HELP_SECTIONS.map((section) => (
              <Stack key={section.id} gap={6}>
                <Text size="sm" fw={700}>{section.title}</Text>
                {section.blocks.map((block, index) => <Block key={index} block={block} />)}
              </Stack>
            ))}
          </Stack>
        </Paper>
      </Collapse>
    </div>
  );
}
