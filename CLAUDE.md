# Courses app: notes for Claude

- Never print, log or commit keys. Secrets live in Coolify's environment settings only.
- Personal Udemy account only. Never Genpact's Udemy Business or anything from Genpact.
- Never download or decrypt video, and never try to get around Udemy's bot protection. Content comes in only through the in-browser exporter (`courses/static/exporter.js`) that Praful runs himself.
- All AI calls go through `courses/llm.py` (LiteLLM key `courses-app`, $15 / 30 days).
- Ask Praful before merging to main or deploying. After a deploy, check the live container runs the new commit and `/health` is ok.
- Write for Praful in plain, low-jargon language.
