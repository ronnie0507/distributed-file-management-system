import { fileURLToPath } from "node:url";
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const envDir = fileURLToPath(new URL("..", import.meta.url));
const publicFirebaseKeys = [
  "VITE_FIREBASE_API_KEY",
  "VITE_FIREBASE_AUTH_DOMAIN",
  "VITE_FIREBASE_PROJECT_ID",
  "VITE_FIREBASE_APP_ID",
];

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, envDir, publicFirebaseKeys);
  return {
    plugins: [react(), tailwindcss()],
    envDir,
    envPrefix: [],
    define: Object.fromEntries(
      publicFirebaseKeys.map((key) => [`import.meta.env.${key}`, JSON.stringify(env[key] ?? "")]),
    ),
    server: {
      port: 5173,
      proxy: {
        "/api": {
          target: "http://127.0.0.1:8000",
          changeOrigin: true,
        },
      },
    },
  };
});
