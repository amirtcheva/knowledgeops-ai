import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./app/**/*.{js,ts,jsx,tsx,mdx}", "./components/**/*.{js,ts,jsx,tsx,mdx}"],
  theme: {
    extend: {
      colors: {
        ink: "#17211d",
        muted: "#748078",
        canvas: "#f6f8f5",
        forest: "#1e654b",
        mint: "#e7f3ec",
        line: "#e7ebe7"
      },
      boxShadow: {
        soft: "0 8px 30px rgba(27, 48, 37, 0.06)"
      }
    }
  },
  plugins: []
};

export default config;
