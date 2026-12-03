# AI Job Search Assistant

**A personal job-search engine for the Israeli market: it collects postings from 20+ sources, removes duplicates, scores each job against the candidate's profile, and uses Claude to tailor CVs, cover letters and career advice.**

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-app-FF4B4B?logo=streamlit&logoColor=white)
![Claude API](https://img.shields.io/badge/Claude-API-D97757)
![Status](https://img.shields.io/badge/status-in%20daily%20use-2ea44f)

## The problem

Relevant roles in Israel are spread across company career sites (Greenhouse, Lever, Comeet, Workday…), local boards (AllJobs, Drushim), agencies and LinkedIn. The same job appears several times, most listings are irrelevant to a given profile, and checking every source by hand takes hours a day.

## What it does

| Stage | How |
|---|---|
| **Collect** | Fetchers for 20+ sources: ATS boards (Greenhouse, Lever, Ashby, SmartRecruiters, Comeet, Workday, Workable, BambooHR), Israeli boards (AllJobs, Drushim, JobMaster, HireMe), agencies (Manpower, Experis, GotFriends), VC portfolio boards, and more |
| **Clean** | Cross-source de-duplication (company + title normalization, agency-aware), location rules for Israeli cities, and "first seen" tracking so re-posted jobs are not shown as new |
| **Score** | A rule-based fit score per job: role fit, required years vs. the candidate's experience, tool/skill overlap, and red flags |
| **Learn** | "Not relevant" feedback with a reason updates per-word and per-company weights, so similar jobs rank lower next time |
| **Act** | Claude generates a tailored CV and cover letter per job, gives career and offer-negotiation advice, and a tracker follows each application through a kanban pipeline |
| **Notify** | Automatic refresh every few hours, with an e-mail digest of new relevant jobs only |

## Highlights

- **~10,000 lines of Python**, built iteratively over 70+ commits (July–November 2026).
- **Profile-driven:** target titles, experience level and hidden categories come from the user's profile, so the same app works for different candidates.
- **Shareable:** a one-click install package and a standalone HTML job board per profile, so non-technical users can run it.
- **Bilingual UI** (Hebrew / English).

## Tech stack

Python · Streamlit · Anthropic Claude API · pandas · scikit-learn · BeautifulSoup · requests · Plotly · python-docx · ReportLab · PyMuPDF

## Project structure

```
app.py               Streamlit entry point and navigation
config.py            Role categories, company directory, app settings
modules/
  job_search.py      Source fetchers, de-duplication, filters, results UI
  matching.py        Fit scoring and the feedback model
  cv_builder.py      Tailored CV generation (Claude)
  cover_letter.py    Tailored cover letters (Claude)
  career_advisor.py  Career guidance (Claude)
  offer_tools.py     Offer comparison and negotiation (Claude)
  tracker.py         Application pipeline
  auto_refresh.py    Scheduled refresh with a lock against parallel runs
  notify.py          E-mail digest of new relevant jobs
tools/               Board discovery, source funnel report, packaging
package/             One-click installer for other users
```

## Run it locally

```bash
pip install -r requirements.txt
cp .env.example .env      # add your own API keys
streamlit run app.py
```

Fill in your profile in the app (see `data/profile.example.json`). Personal files such as the real profile, resumes and the application log are git-ignored.

## How it was built

Designed, specified and tested by me; the code was written together with **Claude Code**. My part: the product decisions (which sources, what counts as relevant, how to score and dedupe), the rules, the test cases from real searches, and every iteration based on daily use.

## Responsible use

For personal job searching. It reads public job listings at a low request rate. Profiles and results stay on the user's own machine.
