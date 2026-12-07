/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

// VITE_* settings live in the repo-root .env (see .env.example).
const ENV_DIR = "..";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ENV_DIR, "VITE_");
  return {
    envDir: ENV_DIR,
    plugins: [react(), tailwindcss()],
    // The browser calls the API on its own origin; in development Vite forwards /v1 to it,
    // so the API needs no CORS.
    server: {
      port: 5173,
      strictPort: true,
      proxy: { "/v1": env.VITE_API_BASE_URL ?? "http://localhost:8000" },
    },
    test: {
      environment: "jsdom",
      setupFiles: ["src/test/setup.ts"],
      include: ["src/**/*.test.{ts,tsx}"],
      env: {
        VITE_OIDC_ISSUER_URL: "http://idp.test/realms/test",
        VITE_OIDC_CLIENT_ID: "test-web",
      },
    },
  };
});
