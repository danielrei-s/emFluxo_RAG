import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Porta fixa: o tauri.conf.json aponta para ela em desenvolvimento.
export default defineConfig({
  plugins: [react()],
  clearScreen: false,
  server: { port: 1420, strictPort: true, host: "127.0.0.1" },
  build: { target: "es2022", sourcemap: false },
});
