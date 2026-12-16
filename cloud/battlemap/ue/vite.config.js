import { defineConfig } from 'vite';
import { resolve } from 'node:path';

// One file, next to the map's copy of three.js (which it shares rather than carrying its own).
export default defineConfig({
  build: {
    target: 'es2022', outDir: '../three', emptyOutDir: false, minify: true, chunkSizeWarningLimit: 4000,
    lib: { entry: resolve(import.meta.dirname, 'host.js'), formats: ['es'], fileName: () => 'spellfx.js' },
    rollupOptions: { external: ['three'], output: { paths: { three: './three.module.js' }, inlineDynamicImports: true } },
  },
});
