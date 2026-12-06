import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "0.0.0.0",
    proxy: {
      "/api": "http://api:8000",
      "/purchase-orders": "http://api:8000",
      "/invoices": "http://api:8000",
      "/agent": "http://api:8000",
    },
  },
});
