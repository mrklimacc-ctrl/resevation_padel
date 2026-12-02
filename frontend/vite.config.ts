import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// В режиме разработки Vite проксирует API на gateway, чтобы фронтенд
// работал с того же origin, что и в docker-сборке (nginx).
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": "http://localhost:8000",
      "/auth": "http://localhost:8000",
      "/payments": "http://localhost:8000",
    },
  },
});
