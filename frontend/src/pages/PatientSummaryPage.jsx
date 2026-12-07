// src/pages/PatientSummaryPage.jsx
import React, { useMemo } from "react";
import { useParams } from "react-router";
import {
  fetchPatient,
  fetchPatientSummary,
  fetchSummaryPrint,
  triggerPatientSummary,
} from "../api/client.js";
import SummaryView from "../components/SummaryView.jsx";

const API = {
  fetchOwner: fetchPatient,
  fetch: fetchPatientSummary,
  trigger: triggerPatientSummary,
  fetchPrint: fetchSummaryPrint,
};

// One patient's cumulative summary, built from their processed documents.
function PatientSummaryPage() {
  const { id } = useParams();
  const words = useMemo(
    () => ({
      title: "Patient summary",
      ownerName: (p) => p.full_name,
      ownerPath: `/patients/${id}`,
      back: "Back to the patient",
      listPath: "/patients",
    }),
    [id],
  );
  return <SummaryView id={id} api={API} words={words} />;
}

export default PatientSummaryPage;
