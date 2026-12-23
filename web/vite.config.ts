import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vitest/config';

const here = (path: string) => fileURLToPath(new URL(path, import.meta.url));

export default defineConfig({
  resolve: { alias: { '@kit': here('../engine/assets/svg1-kit/svg1-kit.js') } },
  // The room server serves this folder as it is, so people who install Conclave need no Node.
  build: { outDir: here('../engine/assets/room_ui'), emptyOutDir: true, assetsDir: 'app', modulePreload: { polyfill: false } },
  test: { environment: 'jsdom', include: ['test/**/*.test.{ts,tsx}'] },
});
