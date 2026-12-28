<p align="center"><img src="docs/banner.svg" alt="InsightForge: ask your business data why, and get the answer with evidence" width="100%"></p>

<p align="center">
  <a href="https://github.com/InsightForge-AI/ai-business-intelligence-agent/actions/workflows/ci.yml"><img src="https://github.com/InsightForge-AI/ai-business-intelligence-agent/actions/workflows/ci.yml/badge.svg" alt="CI status"></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-257de0?logo=python&logoColor=white" alt="Python 3.11 or newer">
  <img src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/pandas-150458?logo=pandas&logoColor=white" alt="pandas">
  <img src="https://img.shields.io/badge/LLM-local%20with%20Ollama-111111?logo=ollama&logoColor=white" alt="Runs a local LLM with Ollama">
</p>

**InsightForge is a business intelligence agent.** Give it a sales file and customer reviews, and ask *"Why did sales drop in March?"* It finds what changed, traces it to a product and region, checks what customers said there, and shows the evidence for every number.

<p align="center"><img src="docs/screenshot.png" alt="InsightForge tracing a March sales drop to leaking Aurora Kettles in the West region" width="900"></p>

## ⚡ Try it in two minutes

```bash
git clone https://github.com/InsightForge-AI/ai-business-intelligence-agent.git
cd ai-business-intelligence-agent
pip install ".[ocr]"
python -m insightforge
```

Open **http://127.0.0.1:8000** and click **Try it with sample data**. Or use Docker: `docker compose up --build`.

It works straight away with a built-in planner. For freer questions, install [Ollama](https://ollama.com) and run `ollama pull qwen3:4b-instruct`. InsightForge finds it by itself, and your data stays on your machine.

## 🧠 How it works

```mermaid
flowchart LR
    Q([Your question]) --> A{Agent}
    A -->|picks a tool| T[query_data<br>compare_periods<br>find_anomalies<br>review_themes<br>search_text]
    T -->|result or error| A
    A --> G[Number check]
    G -->|not in the evidence| A
    G --> R([Answer, charts, evidence])
```

- **It is a real agent loop.** The model picks a tool, reads the result, and decides what to do next. If a call is wrong, the error tells it how to fix it.
- **The model never does the maths.** Every figure is calculated in pandas. The model only chooses what to calculate and explains the result.
- **Numbers are checked.** Each number in an answer is matched against the evidence. The model gets one chance to correct a mismatch, and anything left is flagged on screen.
- **It finds the real driver.** If every region falls 10%, no region is "the cause". InsightForge looks for the segment that moved more than its fair share, then drills into it.
- **It keeps working without a model.** A rule-based planner uses the same tools and evidence.

| You upload | It becomes |
|---|---|
| CSV, XLSX | Sales tables or reviews, with column meanings worked out automatically |
| PDF, DOCX, TXT, MD | Searchable passages |
| PNG, JPG | Text read by OCR, then searchable |

## 📊 Measured, not claimed

| | Main set (30) | Held-out set (12) | Typical time per answer |
|---|---|---|---|
| Built-in planner, no LLM | 30 | **10** | under 1 s |
| `qwen3:4b-instruct` on a 4 GB laptop GPU | 27 | **11** | 6 s |

The main set is 30 questions about the sample shop. I improved the app while looking at it, so treat it as a regression test. The **held-out set is the fairer number**: 12 questions about a different business with different column names. I haven't tuned for it. The planner scored 10 on its first run too, and the model scored 12 on its first run and 11 on the final version. Small models vary, and every answer is saved in [evals/results](evals/results). Correct answers are calculated separately from the app's own analytics code.

```bash
python -m evals.run                          # built-in planner
python -m evals.run --mode llm --set holdout # your local model
```

## 🔧 Settings

Set these as environment variables. All are optional, and [.env.example](.env.example) lists the rest.

| Variable | Default | Purpose |
|---|---|---|
| `INSIGHTFORGE_LLM_MODEL` | `qwen3:4b-instruct` | Any model that supports tool calling |
| `INSIGHTFORGE_LLM_PROVIDER` | `ollama` | Set to `openai` for any OpenAI-compatible API |
| `INSIGHTFORGE_LLM_URL` | `http://127.0.0.1:11434` | For OpenAI-compatible APIs, include `/v1` |
| `INSIGHTFORGE_LLM_API_KEY` | empty | Needed for hosted APIs |
| `INSIGHTFORGE_MODE` | `auto` | `rules` turns the LLM off |

With a hosted API, your question, column names, example values and calculated results are sent to that provider.

## 🗂️ Project layout

```
insightforge/
  ingest.py      files to clean tables or text       agent.py      the tool-calling loop
  schema.py      what each column means              planner.py    answers without an LLM
  analytics.py   totals, drivers, anomalies          grounding.py  checks every number
  reviews.py     sentiment, themes, search           api.py        HTTP API and web page
  tools.py       what the agent can do               static/       the web page
evals/           questions with known answers, and saved results
```

Run the tests with `pip install -e ".[ocr,dev]"` and `pytest`.

## ⚠️ Limits

- **No login.** Run it on your own machine or behind something that adds access control.
- **It finds patterns, not proof.** A drop and a wave of complaints happening together suggest a cause. They don't prove it.
- **The number check has a blind spot.** It proves a number came from your data, not that the sentence around it is right. The evidence is one click away for that reason.
- **English only** for questions and reviews. Review themes come from a fixed list.
- **Ambiguous dates** such as 03/04/2025 are read month-first, unless another date in the column shows otherwise.
- **OCR can drop spaces**, and scanned PDFs need to be uploaded as images.
- **The sample data is invented**, with the March story planted on purpose.

## 👥 Team

InsightForge began as a team project with separate agent, ML, NLP, computer vision and RAG services. Thank you to [everyone who contributed](https://github.com/InsightForge-AI/ai-business-intelligence-agent/graphs/contributors). Version 1.0 rebuilds that work as one tested application, led by [Nasir Hussain](https://github.com/ShahhNasir). The original services are kept at the [`documind-microservices`](https://github.com/InsightForge-AI/ai-business-intelligence-agent/tree/documind-microservices) tag.
