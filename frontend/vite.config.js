import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The UI calls /copilot/... and Vite forwards it to the FastAPI server,
// so there is nothing to configure for CORS during development.
const api = { "/copilot": "http://127.0.0.1:8000" };

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: api },
  preview: { port: 4173, proxy: api },
});
