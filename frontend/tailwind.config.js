// The design tokens (src/ui/tokens.js) are the only colours: Tailwind's
// palette is replaced, not extended, so a raw class like bg-slate-900 has
// no effect and the source test refuses it.
import { FONT, tailwindColors } from "./src/ui/tokens.js";

/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,jsx,ts,tsx}"],
  theme: {
    colors: tailwindColors(),
    extend: {
      borderColor: { DEFAULT: "rgb(var(--color-line) / <alpha-value>)" },
      ringColor: { DEFAULT: "rgb(var(--color-focus) / <alpha-value>)" },
      boxShadow: { DEFAULT: "var(--shadow-card)", card: "var(--shadow-card)", pop: "var(--shadow-pop)" },
      borderRadius: { DEFAULT: "var(--radius-sm)", md: "var(--radius-md)", lg: "var(--radius-lg)", xl: "var(--radius-lg)" },
      fontFamily: { sans: FONT.sans.split(", "), mono: FONT.mono.split(", ") },
    },
  },
  plugins: [],
};
