import { readFileSync } from 'node:fs';
import { expect, it } from 'vitest';

// A missing icon would go unnoticed: the app answers unknown addresses with index.html.
it('serves the same icon files as the website', () => {
  const icons = [...readFileSync('index.html', 'utf8').matchAll(/<link rel="(?:apple-touch-)?icon".*href="(.+?)"/g)];
  expect(icons).toHaveLength(4);
  for (const [, href] of icons) {
    expect(readFileSync(`public${href}`).equals(readFileSync(`site${href}`)), href).toBe(true);
  }
});
