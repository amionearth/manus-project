import type { Config } from "tailwindcss";

export default {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        paper: "#F7F6F1",
        ink: "#1D3142",
        muted: "#596875",
        teal: { DEFAULT: "#176B67", hover: "#125652", soft: "#E8F3EF" },
        amber: { DEFAULT: "#E6A94E", soft: "#FBF1DE" },
        coral: "#C96C58",
        line: "#E2E2DA",
      },
      fontFamily: { sans: ["var(--font-sans)", "Segoe UI", "system-ui", "sans-serif"] },
      borderRadius: { xl2: "1rem" },
      boxShadow: { soft: "0 1px 2px rgba(29,49,66,.05), 0 8px 24px rgba(29,49,66,.05)" },
    },
  },
  plugins: [],
} satisfies Config;
