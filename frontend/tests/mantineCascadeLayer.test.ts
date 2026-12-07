import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const srcRoot = fileURLToPath(new URL('../src', import.meta.url));

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap(name => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sourceFiles(path);
    return /\.(tsx?|css)$/.test(name) ? [path] : [];
  });
}

test('Mantine styles load in their cascade layer', () => {
  // Spec 129.1 E: the production build links lazy chunks' CSS before the entry
  // CSS. Unlayered Mantine then beat module rules of equal specificity in the
  // installed app only (What's new's header padding, the empty Load cells
  // dialog), while Vite dev showed them winning. In the layer, unlayered app
  // CSS wins over Mantine whatever the link order.
  const main = readFileSync(join(srcRoot, 'main.tsx'), 'utf8');
  assert.match(main, /import\s+["']@mantine\/core\/styles\.layer\.css["']/);
  assert.match(main, /import\s+["']@mantine\/notifications\/styles\.layer\.css["']/);
  const unlayered = sourceFiles(srcRoot).filter(path =>
    /@mantine\/[\w-]+\/styles(?:\/[\w-]+)?\.css["']/.test(readFileSync(path, 'utf8')),
  );
  assert.deepEqual(unlayered, [], 'no unlayered Mantine stylesheet is imported');
});
