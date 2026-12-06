-- Migration 0009: the chat's failure for a reply that names someone whose
-- records are outside the conversation's scope is named for every domain
-- pack (names_outside_scope), not only the medical pack's patients. A
-- failure is a kind, never content; earlier turns are renamed so one kind
-- has one name. See docs/adr/0018-domain-packs.md.

UPDATE chat_turns SET failure = 'names_outside_scope'
WHERE failure = 'names_other_patient';
