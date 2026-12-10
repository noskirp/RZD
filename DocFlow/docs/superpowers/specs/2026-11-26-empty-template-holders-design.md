# Empty Template Holder Matching

**Intent:** An otherwise empty template may contain only named Word heading placeholders. Suggestions must compare source-section headings to those placeholder names.

**Approaches considered:**

1. Embed template heading text only. This is selected: it supports truly empty holders and preserves the headers-only embedding contract.
2. Embed headings and body text when present. Rejected because matching would vary with incidental template prose and is unnecessary for holder-based templates.

**Design:** The indexer produces one vector per non-empty document heading. In a template this heading is the holder name; no body item is inspected. Existing ranking then compares source-heading vectors to those target holder vectors and returns the existing percentage scores.

**Non-goals:** Do not embed template body text, change link-generation rules, or alter document assembly.
