import { defineConfig } from "vite"
import react from "@vitejs/plugin-react"
import { fileURLToPath } from "node:url"

// One minified ES module (+ its CSS) in app/static/board — VG loads it with import() the first time SP opens.
// (Not lib mode: Vite doesn't minify ES libraries.)
export default defineConfig({
  plugins: [react()],
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: {
    outDir: fileURLToPath(new URL("../app/static/board", import.meta.url)),
    emptyOutDir: false,
    cssCodeSplit: false,
    sourcemap: false,
    minify: "esbuild",
    modulePreload: false,
    rollupOptions: {
      input: "src/main.jsx",
      preserveEntrySignatures: "exports-only",
      output: { format: "es", entryFileNames: "board.js", assetFileNames: "board[extname]", inlineDynamicImports: true },
    },
  },
})
