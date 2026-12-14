// src/components/DomainBanner.jsx
//
// On the page of a document uploaded to the organisation: how its domain
// was decided, as a sentence (record/routing.js), and, while it waits for
// a person, Confirm (the embedding model's choice) or Choose (medical,
// finance or other; the document is read again). A person's choice is
// final until another person changes it. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.
import React, { useEffect, useState } from "react";
import { chooseDomain, confirmDomain, fetchDecisions } from "../api/client.js";
import { useAuth } from "../auth/context.js";
import { PERM, can } from "../auth/permissions.js";
import { CHOOSABLE_DOMAINS, domainWord, latestRoute, needOf, routeSentence } from "../record/routing.js";
import Button from "../ui/Button.jsx";
import { Notice } from "../ui/Card.jsx";
import ApiErrorNotice from "./ApiErrorNotice.jsx";

export default function DomainBanner({ documentId, status, onChanged }) {
  const { user } = useAuth();
  const [route, setRoute] = useState(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState(null);
  const [loaded, setLoaded] = useState(0);

  useEffect(() => {
    let cancelled = false;
    fetchDecisions(documentId)
      .then((data) => !cancelled && setRoute(latestRoute(data?.decisions)))
      .catch(() => {}); // the page reports a document it can't read
    return () => {
      cancelled = true;
    };
  }, [documentId, status, loaded]);

  if (!route) return null;
  const need = can(user, PERM.reviewWrite)
    ? needOf({ route_decided_by: route.decided_by, route_outcome: route.outcome, status })
    : null;

  async function act(key, call) {
    setBusy(key);
    setError(null);
    try {
      await call();
      setLoaded((n) => n + 1);
      onChanged?.();
    } catch (err) {
      setError(err);
    } finally {
      setBusy("");
    }
  }

  return (
    <div className="mb-4 flex flex-col gap-2">
      <Notice tone={need ? "warning" : "info"} title={need === "choose" ? "Choose this document's domain" : need === "confirm" ? "Confirm this document's domain" : "Domain"}>
        <p>{routeSentence(route)}</p>
        {route.decided_by === "user" && ["stopped", "failed"].includes(status) && (
          <p>Retry to apply this choice. Any earlier record keeps its original domain until the new record is saved.</p>
        )}
        {need && (
          <div className="mt-2 flex flex-wrap items-center gap-2">
            {need === "confirm" && (
              <Button size="sm" variant="primary" icon="check" loading={busy === "confirm"} disabled={busy !== ""} onClick={() => act("confirm", () => confirmDomain(documentId))}>
                Confirm {domainWord(route.outcome)}
              </Button>
            )}
            <span className="text-xs text-fg">{need === "confirm" ? "or choose:" : "Choose:"}</span>
            {CHOOSABLE_DOMAINS.filter((d) => need === "choose" || d !== route.outcome).map((d) => (
              <Button key={d} size="sm" loading={busy === d} disabled={busy !== ""} onClick={() => act(d, () => chooseDomain(documentId, d))}>
                {domainWord(d)}
              </Button>
            ))}
          </div>
        )}
      </Notice>
      <ApiErrorNotice error={error} />
    </div>
  );
}
