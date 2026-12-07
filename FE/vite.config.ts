import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";
import { VitePWA } from "vite-plugin-pwa";

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "VITE_");

  return {
    plugins: [
      react(),
      VitePWA({
        registerType: "autoUpdate",
        includeAssets: ["favicon.svg"],
        manifest: {
          name: "SADALLAR",
          short_name: "사달라",
          description: "자연어 기반 AI Agent 서비스",
          lang: "ko",
          start_url: "/",
          scope: "/",
          display: "standalone",
          background_color: "#000000",
          theme_color: "#5b4cf0",
          icons: [
            {
              src: "/icon-192.png",
              sizes: "192x192",
              type: "image/png",
            },
            {
              src: "/icon-512.png",
              sizes: "512x512",
              type: "image/png",
            },
          ],
        },
        workbox: {
          navigateFallbackDenylist: [/^\/api\//],
        },
        devOptions: {
          enabled: false,
        },
      }),
    ],
    server: {
      proxy: {
        "/api": {
          target: env.VITE_DEV_BASE_URL,
          changeOrigin: true,
        },
      },
    },
  };
});
