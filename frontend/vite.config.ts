import { defineConfig } from "vite";

export default defineConfig({
  // JSX без плагина: esbuild собирает .tsx напрямую
  esbuild: {
    jsx: "automatic",
  },
  server: {
    host: true, // слушать снаружи контейнера
    port: 5173,
  },
});
