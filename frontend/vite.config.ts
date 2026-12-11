import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev server on port 3000: the CORS allowlist in app/shared/middleware.py
// only permits settings.frontend_url (http://localhost:3000).
export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 3000,
    strictPort: true,
  },
  preview: {
    host: "127.0.0.1",
    port: 3000,
  },
});
