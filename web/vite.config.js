import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  base: "./",
  plugins: [react(), tailwindcss()],
  build: { outDir: "../site", emptyOutDir: true },
  server: { proxy: { "/api": { target: "https://exofinder.com", changeOrigin: true } } },
});
