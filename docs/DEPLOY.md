# Put InsightForge online

InsightForge stores accounts, files and history on disk, so the host must offer **persistent storage**. On hosts that wipe the disk, every account disappears at each restart. Run **one instance**: the database is a local file, and rate limits are kept in memory.

## Option 1: Render

1. Sign in at [render.com](https://render.com) and choose **New > Blueprint**.
2. Pick this repository. Render reads [render.yaml](../render.yaml).
3. Leave the LLM values empty to use the built-in planner, or fill in an OpenAI-compatible URL, model and key.
4. Deploy, open the address, and create the first account.

The disk needs a paid plan, and 2 GB of memory is recommended: reading one image takes the app to about 360 MB. Check the current price before you confirm.

## Option 2: Your own server

You need Docker and a domain name pointing at the server.

```bash
git clone https://github.com/InsightForge-AI/ai-business-intelligence-agent.git
cd ai-business-intelligence-agent
SITE=insights.example.com docker compose -f compose.public.yaml up -d --build
```

This adds [Caddy](https://caddyserver.com), which gets an HTTPS certificate by itself.

## Before you invite people

- **Check the visitor address setting.** `INSIGHTFORGE_PROXY_HOPS` must equal the number of proxies in front of the app. Too low, and visitors share rate limits. Too high, and they can dodge them. Both options above start at 1, the safe choice. Option 2 has exactly one proxy. Render's documentation doesn't give a number, so if unrelated visitors there see "too many attempts" messages, ask Render support for the right value.
- **Decide where questions go.** With a hosted model, questions, column names, example values, review text and results are sent to that provider. The page header shows this to users.
- **Set a spending limit** with your model provider. `INSIGHTFORGE_QUESTIONS_PER_DAY` and `INSIGHTFORGE_GUEST_QUESTIONS_PER_DAY` also cap use.
- **Back up `/data`.** It holds everything.
- **Files are not encrypted by the app.** Whoever runs the server can read them. If you store other people's data, you are responsible for privacy law that applies to you, including publishing a privacy policy.

## Day to day

| Task | How |
|---|---|
| Someone forgot their password | `python -m insightforge reset-password EMAIL` inside the container. There is no email reset. |
| Stop new accounts | Set `INSIGHTFORGE_SIGNUPS=closed` and restart |
| Back up | Stop the app, then copy `/data` |
