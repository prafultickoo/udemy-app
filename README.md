# Courses

Ask questions in plain English across your own Udemy courses. Live at **apps.prafultickoo.com/courses**.

## How it works

1. **Import.** In Settings, drag the "Export to Courses" button to your bookmarks bar. Click it while logged in on udemy.com, tick courses, and it saves `udemy-export-N.json` files (transcripts and article text only, never video). Upload them in Settings.
   This runs in your own browser because Udemy blocks requests from servers.
2. **Index.** Each lecture is split into ~180-word passages that overlap a little, labelled with course, section, lecture and start time, and stored with an embedding (`openai/text-embedding-3-small`) in Postgres + pgvector.
3. **Ask.** Choose where answers come from:
   - 📚 **My courses**: the 8 closest passages from switched-on courses; the answer cites them and links to the lecture at that moment.
   - 🌐 **Internet**: `openai/gpt-5-search-api` with web links.
   - 📚+🌐 **Both**: course passages plus web findings, each part labelled.
4. **Settings.** Switch courses on/off, pick the default answer source and the answer model (pt-everyday / pt-best / pt-fast), and see the AI budget.

## Running

- Python 3.12, FastAPI. All AI goes through LiteLLM with the `courses-app` key ($15 / 30 days).
- Environment: `DATABASE_URL`, `LITELLM_BASE_URL`, `LITELLM_APP_KEY`, `APP_PASSWORD`, `SESSION_SECRET`, `BASE_PATH` (`/courses` in production).
- Deployed by Coolify from this repo's Dockerfile. Health check: `/health`.
- Tests: `pytest` (the app tests need `TEST_DATABASE_URL` pointing at a throwaway pgvector Postgres).

## Credits

Which Udemy endpoints to call was learnt from reading
[TOA-Anakin/udemy-transcript-downloader](https://github.com/TOA-Anakin/udemy-transcript-downloader) and
[withLinda/Udemy-closed-caption-extractor](https://github.com/withLinda/Udemy-closed-caption-extractor).
No code was copied; neither repo has a licence.
