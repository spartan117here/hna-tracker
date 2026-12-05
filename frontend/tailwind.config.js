/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: ["Inter", "system-ui", "-apple-system", "Segoe UI", "Roboto", "sans-serif"],
      },
      colors: {
        navy: {
          950: "#071021",
          900: "#0B162C",
          800: "#122344",
          700: "#1B325E",
          600: "#28457D",
        },
        gold: {
          50: "#FBF8EE",
          100: "#F5EDD2",
          200: "#EAD69F",
          400: "#D4AF37",
          500: "#B8860B",
          600: "#9A6F07",
          700: "#7A5605",
        },
      },
    },
  },
  plugins: [],
};
