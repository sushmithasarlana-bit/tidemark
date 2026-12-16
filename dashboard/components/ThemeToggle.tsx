"use client";
import { IconMoon, IconSun } from "./Icons";

export const THEME_KEY = "tidemark-theme";

/** Sun/moon button. Light is the default; the choice is remembered in localStorage when the browser allows it. */
export default function ThemeToggle() {
  return (
    <button
      type="button"
      className="icon-btn noprint"
      aria-label="Switch between light and dark theme"
      title="Switch theme"
      onClick={() => {
        const root = document.documentElement;
        const next = root.dataset.theme === "dark" ? "light" : "dark";
        root.dataset.theme = next;
        try { localStorage.setItem(THEME_KEY, next); } catch { /* private mode or storage blocked: the theme still changes for this visit */ }
      }}
    >
      <IconMoon className="theme-moon" />
      <IconSun className="theme-sun" />
    </button>
  );
}
