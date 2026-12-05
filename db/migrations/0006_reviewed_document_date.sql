-- Migration 0006: the document date a review leaves, stored beside the
-- record so the documents list shows it. Only code in the AI service
-- computes dates; the API stores what its review-apply returns. Records
-- reviewed before this show the date as read until their next review.
-- See docs/adr/0003-printed-and-derived-values.md and
-- docs/adr/0011-clinician-review.md.

ALTER TABLE document_records
    ADD COLUMN reviewed_document_date date,
    ADD COLUMN document_date_reviewed boolean NOT NULL DEFAULT false,
    ADD CHECK (document_date_reviewed OR reviewed_document_date IS NULL);
