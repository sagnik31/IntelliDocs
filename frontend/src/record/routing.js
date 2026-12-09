// src/record/routing.js
//
// How a document's domain was decided, in plain words, and what it waits
// for from a person: confirm the domain the embedding model chose, or
// choose one when none could be decided. Built from the decision trail's
// fields (who decided, the outcome, the evidence's scores), never from a
// value of the document. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.

// The domains a person may choose, in plain words.
export const DOMAIN_WORDS = { medical: "Medical", finance: "Finance", other: "Other" };
export const CHOOSABLE_DOMAINS = Object.keys(DOMAIN_WORDS);

const UNSETTLED = new Set(["undecided", "mixed"]);

// A domain's word; "Not chosen" for an undecided or mixed document.
export function domainWord(domain) {
  return DOMAIN_WORDS[domain] || "Not chosen";
}

// What a document waits for from a person ("confirm", "choose") or null,
// from a list entry's latest routing decision: the API's needs rule
// (backend/internal/db/reviews.go, needsOf). Nothing while it is processed.
export function needOf(entry) {
  if (!entry || entry.status === "processing") return null;
  const by = entry.route_decided_by;
  const outcome = entry.route_outcome;
  if (!by || !outcome) return null;
  if (by === "model" && !UNSETTLED.has(outcome)) return "confirm";
  if (by !== "user" && UNSETTLED.has(outcome)) return "choose";
  return null;
}

function score(n) {
  return typeof n === "number" && Number.isFinite(n) ? n.toFixed(2) : null;
}

// The embedding model's best domain and the next, with their scores, from
// a decision's evidence; null when it holds fewer than two.
export function modelScores(evidence) {
  const scores = Object.entries(evidence?.scores || {}).filter(([, v]) => score(v) !== null);
  if (scores.length < 2) return null;
  scores.sort((a, b) => b[1] - a[1]);
  const [[first, s1], [second, s2]] = scores;
  return { first, second, firstScore: score(s1), secondScore: score(s2) };
}

// One routing decision ({ decided_by, outcome, evidence, actor_name }) as
// a sentence: "Chosen by the rules", "Chosen by the embedding model:
// Finance 0.82 against Medical 0.61. Confirm it." A person's names them.
export function routeSentence(decision) {
  if (!decision) return "Not routed yet";
  const { decided_by: by, outcome, evidence = {}, actor_name: actor } = decision;
  if (by === "user") {
    const who = actor || "a person";
    if (evidence.source === "confirmed") return `${domainWord(outcome)}: confirmed by ${who}`;
    if (evidence.source === "chosen") return `${domainWord(outcome)}: chosen by ${who}`;
    return `${domainWord(outcome)}: the patient or folder it was uploaded to`;
  }
  if (outcome === "mixed") return "Its pages read as different kinds of document. Choose its domain.";
  if (outcome === "undecided") {
    return by === "model"
      ? "Neither the rules nor the embedding model could tell its kind. Choose its domain."
      : "The rules couldn't tell its kind. Choose its domain.";
  }
  if (by === "model") {
    const s = modelScores(evidence);
    const how = s
      ? `: ${domainWord(s.first)} ${s.firstScore} against ${domainWord(s.second)} ${s.secondScore}`
      : "";
    return `${domainWord(outcome)}, chosen by the embedding model${how}. Confirm it.`;
  }
  return `${domainWord(outcome)}, chosen by the rules`;
}

// The latest routing decision in a trail (oldest first), or null.
export function latestRoute(trail) {
  const routes = (trail || []).filter((d) => d.kind === "route");
  return routes.length ? routes[routes.length - 1] : null;
}
