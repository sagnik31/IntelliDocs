import assert from "node:assert/strict";
import test from "node:test";
import { progressLine, splitFiles, uploadSummary } from "./uploads.js";

test("only the file types the API takes are sent", () => {
  const files = [{ name: "a.PDF" }, { name: "b.png" }, { name: "notes.docx" }, { name: "scan.jpeg" }, { name: "noext" }];
  const { accepted, refused } = splitFiles(files);
  assert.deepEqual(
    accepted.map((f) => f.name),
    ["a.PDF", "b.png", "scan.jpeg"]
  );
  assert.deepEqual(refused, ["notes.docx", "noext"]);
  assert.deepEqual(splitFiles(null), { accepted: [], refused: [] });
});

test("the summary says what was and wasn't uploaded", () => {
  assert.equal(uploadSummary({ uploaded: 1 }), "1 file uploaded.");
  assert.equal(
    uploadSummary({ uploaded: 2, failed: ["b.pdf"], refused: ["c.docx"] }),
    "2 files uploaded. Not uploaded: b.pdf. Only PDF, JPEG and PNG files can be uploaded: c.docx."
  );
  assert.equal(uploadSummary({}), "");
});

test("the progress line comes from the run's latest step", () => {
  const doc = (progress, status = "processing") => ({ insight_status: status, progress });
  assert.equal(progressLine(doc({ step: "transcribe", page: 2, pages: 5 })), "Reading page 2 of 5");
  assert.equal(progressLine(doc({ step: "transcribe", page: 1 })), "Reading page 1");
  assert.equal(progressLine(doc({ step: "open" })), "Opening the file");
  assert.equal(progressLine(doc({ step: "parse", page: 3, pages: 4 })), "Picking out the values (page 3 of 4)");
  assert.equal(progressLine(doc({ step: "validate" })), "Checking the values");
  assert.equal(progressLine(doc({ step: "something_new" })), "Processing");
  assert.equal(progressLine(doc(undefined)), "Waiting to start");
  assert.equal(progressLine(doc(undefined, "not_started")), "Waiting to start");
  assert.equal(progressLine(doc({ step: "transcribe", page: 2, pages: 5 }, "failed")), "");
});
