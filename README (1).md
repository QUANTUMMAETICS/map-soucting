# MapScout AI — Autonomous Google Maps Lead Agent

An autonomous prospecting agent that roams Google Maps across multi-sector geographic grids, audits every company's website live, detects businesses with **no website**, scores **SaaS needs** and **AI/automation needs**, streams live discoveries to an interactive radar map, writes tailored outreach scripts, and compiles **daily briefings** (HTML, multi-sheet Excel `.xlsx`, CSV, and Markdown) with optional Email/Telegram/Slack/Discord/Webhook delivery.

## Quick Start

```bash
pip install -r requirements.txt
playwright install chromium
./start.sh
```

Open `http://localhost:8000`.

## Data Sources

1. **Live Google Maps Browser Roamer (default, free — no API key)** via headless Playwright Chromium.
2. **Official Google Places API (New)** — recommended for high-volume production & ToS compliance. Add your key under **Settings → Data Source**.
3. **SerpAPI Google Maps** — optional managed proxy/API adapter in **Settings**.

## Running 24/7 for Daily Reports

The web server includes a built-in async daily scheduler (`DailyScheduler`) that fires enabled missions at their configured local time (default `Asia/Kolkata`) as long as `server.py` stays running.

For always-on automated daily delivery on your own machine or cloud:

- **Linux/macOS Cron** (runs every morning at 08:30):
  ```cron
  30 8 * * * cd /path/to/mapscout-agent && /usr/bin/python3 daily_runner.py --run-schedules --notify >> data/cron.log 2>&1
  ```
- **Docker** (keeps dashboard + scheduler alive 24/7 with persistent `./data`):
  ```bash
  docker build -t mapscout-agent .
  docker run -d -p 8000:8000 -v $(pwd)/data:/app/data --name mapscout mapscout-agent
  ```
- **GitHub Actions**: Push to a repository and `.github/workflows/daily-scan.yml` runs automatically at 08:30 IST and uploads Excel/HTML/CSV artifacts.

## What Gets Saved Daily

Every daily report saves to `data/reports/`:
- `daily-briefing-YYYY-MM-DD.html` — printable, email-ready briefing
- `daily-leads-YYYY-MM-DD.xlsx` — multi-sheet workbook (*Summary*, *All Leads*, *No Website*, *Needs SaaS*, *Needs Automation*)
- `daily-leads-YYYY-MM-DD.csv` — flat CSV with outreach pitches included
