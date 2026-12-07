// src/pages/FolderSummaryPage.jsx
import React, { useMemo } from "react";
import { useParams } from "react-router";
import {
  fetchCase,
  fetchCaseSummary,
  fetchCaseSummaryPrint,
  triggerCaseSummary,
} from "../api/client.js";
import SummaryView from "../components/SummaryView.jsx";

const API = {
  fetchOwner: fetchCase,
  fetch: fetchCaseSummary,
  trigger: triggerCaseSummary,
  fetchPrint: fetchCaseSummaryPrint,
};

// One folder's summary: its invoices' totals by vendor, month and tax head,
// worked out by code, each sum citing its lines. See docs/finance.md.
function FolderSummaryPage() {
  const { id } = useParams();
  const words = useMemo(
    () => ({
      title: "Folder summary",
      ownerName: (c) => c.name,
      ownerPath: `/folders/${id}`,
      back: "Back to the folder",
      listPath: "/folders",
    }),
    [id],
  );
  return <SummaryView id={id} api={API} words={words} />;
}

export default FolderSummaryPage;
