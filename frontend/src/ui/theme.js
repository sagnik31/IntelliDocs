// src/ui/theme.js
//
// The person's theme: "system" (follow the computer), "light" or "dark",
// kept per browser. A chosen theme is data-theme on <html>, which the
// token stylesheet reads (src/ui/tokens.js).

export const THEME_KEY = "intellidocs.theme";
export const THEME_CHOICES = ["system", "light", "dark"];
export const THEME_LABELS = { system: "Match this computer", light: "Light", dark: "Dark" };

export function readTheme(storage) {
  try {
    const v = storage?.getItem(THEME_KEY);
    return THEME_CHOICES.includes(v) ? v : "system";
  } catch {
    return "system";
  }
}

export function saveTheme(storage, choice) {
  const v = THEME_CHOICES.includes(choice) ? choice : "system";
  try {
    if (v === "system") storage?.removeItem(THEME_KEY);
    else storage?.setItem(THEME_KEY, v);
  } catch {
    // nowhere to keep it: it applies until the page is reloaded
  }
  return v;
}

// Sets or clears data-theme on the root element.
export function applyTheme(root, choice) {
  if (!root) return;
  if (choice === "light" || choice === "dark") root.setAttribute("data-theme", choice);
  else root.removeAttribute("data-theme");
}
