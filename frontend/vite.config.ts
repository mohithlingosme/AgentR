import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// The API is a separate local process (`legalresearch serve api`, default 127.0.0.1:8030).
// Proxying /api through Vite keeps the browser on one origin, so no CORS grant is needed for
// development and the same relative paths work when FastAPI serves the built dist/.
const API_TARGET = process.env.LRP_API_TARGET ?? "http://127.0.0.1:8030";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": "/src" } },
  server: {
    port: 5173,
    strictPort: false,
    proxy: {
      "/api": { target: API_TARGET, changeOrigin: false },
    },
  },
  build: {
    outDir: "dist",
    sourcemap: true,
    rollupOptions: {
      output: {
        manualChunks: (id: string) => {
          const path = id.replace(/\\/g, "/");
          // Recharts is mounted by the dashboard and two workspace tabs. Left alone it is inlined into
          // the entry script every page downloads, which is most of a ~1 MB bundle on a local app.
          if (path.includes("/recharts/") || path.includes("/d3-") || path.includes("/victory-vendor/")) {
            return "charts";
          }
          return undefined;
        },
      },
    },
  },
});
