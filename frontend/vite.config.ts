import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": "http://localhost:8000" } },
  build: {
    outDir: "dist",
    chunkSizeWarningLimit: 700,
    rollupOptions: {
      // four front doors from one code base: back office, customer website & app, employee mobile app (v4.4)
      input: { main: "index.html", customer: "customer.html", staff: "staff.html", app: "app.html" },
      output: {
        // libraries change rarely: separate files the browser keeps cached across releases
        // React stays with the app; libraries without React (maps) get their own long-cached file.
        // Charts and other React libraries are split automatically along the lazily-loaded pages.
        manualChunks(id) {
          // v4.10.1: the vector map engine (MapLibre GL, ~1 MB) is its own file, downloaded only when someone picks it
          if (id.includes("node_modules") && /maplibre/.test(id)) return "vector-map";
          if (id.includes("node_modules") && /[\\/]leaflet[\\/]/.test(id)) return "maps";
          return undefined;
        },
      },
    },
  },
});
