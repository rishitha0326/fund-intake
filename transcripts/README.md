Raw AI coding session transcripts, one file per session, named by date and part.

Files are Claude Code session logs (JSON Lines), copied on 2026-12-06 from
~/.claude/projects/-Users-rishithachandra-fund-intake/. Name format:
`<local date>_part<NN>_<first 8 characters of the session id>.jsonl`.

| Part | File | Note |
|---|---|---|
| 0 | 2026-12-06_part00_02539980.jsonl | setup |
| 1 | 2026-12-06_part01_0287d0e0.jsonl | |
| 2 | 2026-12-06_part02_e43ba19a.jsonl | |
| 3 | 2026-12-06_part03_6d12c531.jsonl | |
| 4 | 2026-12-06_part04_e8f7a12e.jsonl | |
| 5 | 2026-12-06_part05a_3b21d832.jsonl | first attempt, stopped before committing |
| 5 | 2026-12-06_part05b_d9fa9aa9.jsonl | updated Part 5 prompt; code and cassettes commits |
| 6 | 2026-12-06_part06_efa385e8.jsonl | also the Part 6 golden fixes |
| 7 | 2026-12-06_part07_9594f469.jsonl | |
| 8 | 2026-12-06_part08_e6798290.jsonl | |
| 9 | 2026-12-06_part09_231c7b0e.jsonl | |
| 10 | 2026-12-06_part10_49bce963.jsonl | |
| 11 | 2026-12-06_part11_3a93f6d1.jsonl | |
| 12 | 2026-12-06_part12_10e5682b.jsonl | |
| 13 | 2026-12-06_part13_f376863c.jsonl | code and the live chat eval cassettes (two commits) |
| 14 | 2026-12-06_part14_1f02a96d.jsonl | ran at the same time as the end of Part 13 |
| 15 | 2026-12-06_part15_e43de789.jsonl | copied while the session was still open; ends at the copy |

Redaction: every file was scanned for API keys (Anthropic, GitHub, AWS, Slack,
bearer tokens, and the key values in backend/.env and the shell). No key was
found. The bare text of the Anthropic key prefix (in grep commands and notes) was
replaced with `sk_ant` in 377 places, so the repository's pre-commit key grep stays clean.
