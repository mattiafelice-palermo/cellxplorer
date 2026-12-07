import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const css = readFileSync(
  fileURLToPath(new URL('../src/components/ImportModalShell.module.css', import.meta.url)),
  'utf8',
);

function ruleBody(selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const match = new RegExp(`(?:^|\\n)${escaped}\\s*\\{([^}]*)\\}`).exec(css);
  assert.ok(match, `${selector} rule exists`);
  return match[1];
}

test('the import dialog content rule outranks Mantine whatever the stylesheet order', () => {
  // The production build links this module before Mantine's stylesheet, so a
  // single class lost to Paper's display: block and the modal's height: auto,
  // and the installed app showed Load cell files with an empty body.
  const body = ruleBody('.content.content');
  assert.match(body, /height:\s*min\(54rem/);
  assert.match(body, /display:\s*flex/);
  assert.match(body, /flex-direction:\s*column/);
  assert.doesNotMatch(css, /(?:^|\n)\.content\s*\{/, 'no single-class content rule remains');
});
