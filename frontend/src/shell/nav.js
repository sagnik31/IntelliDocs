// src/shell/nav.js
//
// What the navigation rail shows: the items a person's permissions allow,
// in desktop mode without the multi-user ones (a pack's organisation-wide
// page only where the organisation has that pack's documents), and which
// item the current
// page belongs to. Plain functions, tested without a browser. The API
// enforces every permission; this only shows or hides.
import { PERM, can, multiUserScreensShown, staffPageShown } from "../auth/permissions.js";

// Each item: id, label, where it goes, its icon, and the path prefixes of
// the pages that belong to it (a document's page belongs to Documents).
const ITEMS = [
  {
    id: "documents",
    label: "Documents",
    to: "/documents",
    icon: "files",
    perm: PERM.documentRead,
    prefixes: ["/documents"],
  },
  {
    id: "attention",
    label: "Needs attention",
    to: "/documents?attention=1",
    icon: "flag",
    perm: PERM.documentRead,
    prefixes: [],
  },
  {
    id: "folders",
    label: "Folders",
    to: "/folders",
    icon: "folder",
    perm: PERM.folderRead,
    prefixes: ["/folders"],
  },
  {
    id: "spend",
    label: "Spend",
    to: "/spend",
    icon: "receipt",
    perm: PERM.summaryRead,
    domain: "finance",
    prefixes: ["/spend"],
  },
  { id: "runs", label: "Runs", to: "/admin/runs", icon: "activity", perm: PERM.runsRead, prefixes: ["/admin/runs"] },
  { id: "traces", label: "Traces", to: "/admin/traces", icon: "clock", perm: PERM.runsRead, prefixes: ["/admin/traces"] },
  { id: "metrics", label: "Metrics", to: "/admin/metrics", icon: "chart", perm: PERM.runsRead, prefixes: ["/admin/metrics"] },
  { id: "audit", label: "Audit log", to: "/admin/audit", icon: "shield", perm: PERM.auditRead, prefixes: ["/admin/audit"] },
];

// The rail's main items for this person.
export function navItems(user, desktop) {
  const items = ITEMS.filter((it) => can(user, it.perm) && (!it.domain || (user?.domains || []).includes(it.domain)));
  if (staffPageShown(user, desktop)) {
    items.push({ id: "staff", label: "Staff", to: "/admin/staff", icon: "users", prefixes: ["/admin/staff"] });
  }
  if (desktop) items.push({ id: "settings", label: "Settings", to: "/settings", icon: "settings", prefixes: ["/settings"] });
  return items;
}

// The rail's foot: the account page and Log out, hidden in desktop mode.
export function footerItems(user, desktop) {
  if (!multiUserScreensShown(desktop) || !user) return [];
  return [
    { id: "account", label: user.full_name || "Account", to: "/account", icon: "user", prefixes: ["/account"] },
    { id: "logout", label: "Log out", icon: "logout", action: "logout" },
  ];
}

// The id of the item the page at pathname (with its search string)
// belongs to, or "" when none does. The documents list filtered to what
// needs attention is its own item.
export function activeItem(items, pathname, search = "") {
  if (pathname === "/documents" && new URLSearchParams(search).get("attention") === "1") {
    if (items.some((it) => it.id === "attention")) return "attention";
  }
  let best = "";
  let bestLength = -1;
  for (const it of items) {
    for (const p of it.prefixes || []) {
      const hit = pathname === p || pathname.startsWith(p.endsWith("/") ? p : `${p}/`);
      if (hit && p.length > bestLength) {
        best = it.id;
        bestLength = p.length;
      }
    }
  }
  return best;
}

// The rail folds into a top bar below this width (px).
export const RAIL_BREAKPOINT = 900;
