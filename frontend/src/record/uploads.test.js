import assert from "node:assert/strict";
import test from "node:test";
import { MAX_UPLOAD_BYTES, fileProblem, progressLine, rowsSummary, splitFiles, uploadRows, uploadSummary } from "./uploads.js";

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

test("a file the API would refuse is caught before it is sent", () => {
  const f = (name, size = 10) => ({ name, size });
  assert.equal(fileProblem(f("a.pdf")), "");
  assert.equal(fileProblem(f("A.PNG")), "");
  assert.match(fileProblem(f("a.docx")), /PDF, JPEG and PNG/);
  assert.match(fileProblem(f("big.pdf", MAX_UPLOAD_BYTES + 1)), /20 MB/);
  assert.equal(fileProblem(f("edge.pdf", MAX_UPLOAD_BYTES)), "");
  assert.match(fileProblem(f("empty.pdf", 0)), /empty/);
});

test("the dialog's rows and their summary", () => {
  const rows = uploadRows([{ name: "a.pdf", size: 5 }, { name: "b.gif", size: 5 }], 3);
  assert.deepEqual(
    rows.map((r) => [r.key, r.state]),
    [
      ["3:a.pdf", "ready"],
      ["4:b.gif", "refused"],
    ]
  );
  assert.equal(rowsSummary(rows), "1 to go · 1 can't be uploaded");
  assert.equal(rowsSummary([{ state: "uploaded" }, { state: "uploaded" }, { state: "failed" }]), "2 uploaded · 1 failed");
  assert.equal(rowsSummary([]), "");
});
