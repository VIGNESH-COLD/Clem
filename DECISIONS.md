# Clem / hero-assistant decisions

- English only initially; speech language is configurable.
- Default LLM context 4096; measure VRAM and tokens/sec after Phase 1 before increasing it.
- CPU-only audio; CPU PyTorch installation in the project venv.
- Added send2trash, dateparser and keyboard to requirements.
- Future web search requires no confirmation; opening domains outside the configured allowlist requires confirmation.
- OCR is a stretch goal. Missed reminders fire when the application resumes or starts.
- Future audit entries store tool name, arguments (with sensitive values redacted), and short result summaries; logs rotate daily with 30 backups.
- Future file tools will resolve Windows known folders and validate resolved paths, including OneDrive redirection.
- Phase 0 includes a read-only GPU checker. Later functionality is intentionally unimplemented.
- Phase 1 retains the 4096 context decision, uses strict typed argument validation and refuses confirmation-required or blocked tools until Phase 2. Runtime tool logging records only tool name and status; structured audit logging is deferred to Phase 2.
