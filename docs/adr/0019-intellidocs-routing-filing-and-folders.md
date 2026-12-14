# 0019. IntelliDocs: documents are routed by rules, filed into folders by name, and asked about by folder

- **Status:** Accepted, 2026-12-09, by the owner. Built 2026-12-10: the decision trail (`decisions`, `observability/decisions.py`), routing by the packs' rules with the embedding step behind them (`pipeline/route.py`, each pack's `routing.py`), filing (`pipeline/filing.py`, each pack's `filing.py`), folders in the schema, the API and the app, questions by folder or picked documents (`chat/scope.py`, `chat/mixed.py`), and the reviewer role; patients and their routes are gone, and the migrations start again from one baseline. The new model was first run live on 2026-12-11: the routing eval, the chat over several patients and vendors, and both MCP client evals ([Live eval results](../eval-results.md)). It supersedes in part [0005](0005-local-models-with-fallback.md), [0010](0010-staff-access-and-security.md), [0011](0011-clinician-review.md), [0014](0014-desktop-release.md), [0015](0015-patient-records-on-the-desktop.md), [0017](0017-questions-on-a-patients-records.md) and [0018](0018-domain-packs.md); each names the part below.

## Context

The product was built as a reader of one person's medical documents, and [0018](0018-domain-packs.md) split it into a domain-free core and two packs, medical and finance. A person still has to do the routing: before uploading, they create a patient or a folder of invoices, and the case they chose decides which pack reads the document. Every upload needs that choice, and a document that belongs to neither pack has nowhere to go.

The person the desktop app is for ([0014](0014-desktop-release.md), [0015](0015-patient-records-on-the-desktop.md)) has a pile of documents: lab reports, prescriptions, pharmacy and hospital bills, tax invoices, letters. They want to put them in, find them again and ask about them, not sort them first. Nobody uses a released version yet, so this is the cheap moment to change the data model and the name.

Three things constrain the change. The models read and parse; code decides ([0001](0001-extract-and-display.md), [0004](0004-deterministic-checks-decide-routing.md)), and choosing which rules check a document is a decision. The recorded medical replays must stay identical: re-recording them takes about 30 CPU-hours. And every value keeps its citation to page and lines ([0012](0012-shared-tool-layer.md)).

## Decision

**The product is IntelliDocs**, a single-user desktop app. You upload any document, browse what you uploaded and ask about it. The app works out what each document is, reads and checks it, files it into a folder and cites every value to its page and lines. The product was called Med-Sum until 2026-12-09; every name in the code, the build, the data folder, the settings and the databases changes with it, and the released migrations are left as they were until the fresh start below replaces them.

**There are two domains and *other*.**
- *Medical* is what someone looking after a person's health needs: lab reports and prescriptions are parsed. A clinical document the pack can't parse yet (a discharge summary, an imaging report) is "medical, type not supported yet", not *other*.
- *Finance* is every bill: tax invoices and receipts, pharmacy, hospital and lab bills included.
- *Other* has no pack. It is kept, transcribed and cited, never parsed, and never read by the chat.

**Routing is a cascade, with no LLM in it.**
1. Rules over the document's text decide medical, finance or other when they can. The text is the PDF's text layer for a page that has one, else the page's transcription. Each pack owns its rules; the core owns the cascade.
2. Otherwise one local embedding model embeds the text, and code compares it with labelled example documents of each domain, giving a score and a margin.
3. Below the margin, or when the pages score for different domains, the document is transcribed but not parsed, and you choose its domain. Nothing is split.

A document placed by the embedding model is parsed, but can't end `checks_passed` until you confirm its domain (one click). Moving a document to another domain reprocesses it. The latest user route supplies the retry choice. The stored domain changes atomically with the record, so a stopped or failed run keeps the previous record readable by its own pack. Every recorded medical document is decided by the rules, so its replay makes no new model call; a CI check asserts it.

**The embedding model** amends [0005](0005-local-models-with-fallback.md)'s two models: there is one more, an embedding model, used only for routing and never to read or parse a value. It runs on local Ollama only, never on a cloud provider, whatever the deployment. Its call goes through `llm.py` and `providers.py` like every model call, is traced, and its tag and digest are kept with the decision. The desktop's first-run model check offers to pull it. When it is missing or down, routing falls to you. Which model, how many examples per domain and where the margin sits are measured on the routing eval set. Chosen 2026-12-09: **all-minilm** (about 45 MB), with ten short synthetic examples per domain (`scripts/routing/<domain>/`), a domain's score the mean cosine similarity of its three nearest examples, over the document's first 2,000 characters. A domain is decided when its score reaches a **floor of 0.20** and leads the second by a **margin of 0.10**. Measured on the set's 399 single-domain runs, clean and faulted: no wrong decision; of the 66 runs the rules leave, the model decides 10 and the other 56 wait for you. Every wrong first choice led by at most 0.078 (a letter with a lab result line added), so the margin has about a quarter more in hand; the floor changes nothing on the set and keeps a document unlike every example from being placed by its lead alone. nomic-embed-text (about 274 MB), measured the same way with the same room, also decided 10 of the 66, at six times the size and a tenth of the speed. The thresholds belong to the model: any other router model is asked and its scores kept, but it never decides. The routing live eval measures them again on documents the set didn't hold. Run 2026-12-11 on 30 held-out documents: 17 decided, none wrongly, 13 left to you; the largest lead of a wrong first choice was 0.0915, so the margin stays and has little room to be lowered.

**Automatic filing.** Each document has exactly one app-made folder, which says whose it is:
- a **patient folder** by the printed patient name (medical);
- a **vendor folder** by the printed vendor name (finance);
- **Unassigned** when no name could be read, and the document goes to review;
- **Other documents** for the *other* domain.

Names are normalised before they are matched: case, spacing and punctuation, the titles Mr, Mrs, Ms, Dr, Shri and Smt for patients, and company suffixes (Pvt Ltd, Private Limited, LLP and the like) for vendors. The same normalised name is the same folder. "For patient X" at upload overrides the filing, and LC-13 fires when the printed patient differs, as it does today. A correction that changes the printed name re-files the document, unless you placed it by hand or chose "for patient X".

**Folders.** You create custom folders, rename, move, split and merge folders, and add or edit entities (patients, vendors). A custom folder is a label: a document sits in any number of them, besides its one app-made folder. Merging two entity folders keeps both names as the merged folder's names, so later documents under either name file there. Custom folders have no summary; the chat covers them. Every folder action is audited.

**Checks across documents** are a core primitive, and the packs supply the checks. They re-run on a correction, a filing change and a delete. The finance duplicate check matches the invoice number and the vendor across all finance documents: by GSTIN when both invoices print one, as the pack's `same_vendor` already does, else by the normalised vendor name.

**Summaries.** Each patient and vendor folder has a summary, built as today: facts by code, a checked overview, a page by code ([0007](0007-pages-built-by-code.md)). A spend view built by code covers all finance documents by month, vendor and tax head, with no model and no chat.

**Chat** runs over any folder, app-made or custom, or a set of documents you pick ([0017](0017-questions-on-a-patients-records.md)). A mixed scope uses the tools of every pack whose documents are in it. Each value names its patient or vendor and cites its document, page and lines. Advice is refused as today, and *other* documents are not read.

**The decision trail.** Every routing and filing decision is stored with its evidence and who decided: a rule, a model or a person. A rule's or a model's decision is an audit row the AI service writes with no actor; a person's is written by the API with the actor. Evidence holds rule names, scores, margins, the model's tag and digest, and citations; never a value or a name ([0008](0008-patient-data-protection.md)).

**The fresh start.** One model replaces patients and cases: documents, folders (entity, custom and system folders), entity names and folder membership. Released databases are disregarded. The migrations restart from a new baseline, and the upgrade fixtures and the release's `--selftest --upgrade-from` gate start again from it.

**Single user, local mode** stays as [0014](0014-desktop-release.md) built it: a launch token signs you in, and Staff, Account and Log out are hidden. All the auth, role and audit code stays, with its tests, for a later server mode, and the audit log keeps being written. The role `clinician` becomes `reviewer`, the wording about clinicians becomes neutral, and the API's permissions follow the folder model.

**What this supersedes:**
- [0005](0005-local-models-with-fallback.md): "exactly two models" gains the embedding model, for routing only.
- [0010](0010-staff-access-and-security.md): patients as the records that scope access, and the `clinician` role, become folders and `reviewer`.
- [0011](0011-clinician-review.md): the review's clinician wording becomes neutral; the review itself is unchanged.
- [0014](0014-desktop-release.md): the product's names; the migrations' baseline and the upgrade fixtures restart.
- [0015](0015-patient-records-on-the-desktop.md): patient records and the MRN become entity folders and their details.
- [0017](0017-questions-on-a-patients-records.md): a patient's records as the chat's scope become a folder or a selection of documents.
- [0018](0018-domain-packs.md): a case chosen when it is created, no model choosing a pack, and the `patients` and `cases` tables. The core and the packs stay as it describes them.

## Alternatives rejected

- **An LLM classifying the domain.** A model would decide which rules check a document, it is slower than rules or an embedding on a CPU, and every recorded medical request would change.
- **Splitting a document whose pages score for different domains.** There is no reliable page boundary for a person to check; a mixed document goes to you instead.
- **Fuzzy name matching.** A silent wrong merge of two people's records is worse than a visible duplicate folder you merge in one action.
- **One folder per document type.** It doesn't say whose document it is, which is the question a person asks first.
- **Keeping patients and cases beside folders.** Two models to keep in step, for no behaviour a person sees.
- **Asking the person to choose a domain for every upload.** It is the setup step this decision removes.

## Consequences

- No setup step: you upload, browse and ask.
- Two people with the same normalised name share a folder until you split it. No check compares their age or sex; you can fix the filing.
- Vendors are matched by name. Name variants or misreads make separate folders until you merge them.
- The finance pack's accuracy with a real model is unknown until its live evals run.
- A third model runs on the machine, for routing only, and must be pulled once.
- Routing and filing get fault checks of their own, with committed baselines: a routing set written before the rules, holding documents of other domains, and a filing and name-normalisation set.
- Every installed database is replaced, not upgraded. Nobody uses a release yet, so nothing is lost.

## What would change it

- The routing eval set shows the rules and the embedding model misplace documents a person would expect placed, often enough that you correct routing more than you confirm it.
- People with the same normalised name share folders often enough in use that a check on age or sex is worth its false splits.
- A third domain, or documents that really do mix domains page by page.
