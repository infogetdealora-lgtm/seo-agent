# REM slice 2 (not started, recorded only)

Migration `0008_rem_report` (down_revision `0007_rem`) will add to `rem_runs`:
`provider` String(20), `model` String(80), `report_md` Text, `report_tokens` Integer,
`report_at` DateTime. Additive and idempotent like 0007. Not written yet on purpose,
so slice 1 stays zero-AI. The report uses the customer's own Gemini key from
`user_ai_keys` (Fernet, decrypted at use), never a server key.
