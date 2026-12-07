# SOW & CCN Tracker

A small web app for tracking Statements of Work (SOWs), Contract Change Notes (CCNs) and the resources assigned to them: role title, day rate and dates.

The home page is a dashboard showing live, ended and upcoming SOWs, how many CCNs are linked to SOWs, total resources, and the total contract value of SOWs and CCNs.

The app is deliberately simple. The point of the project is the AWS infrastructure: ECS Fargate, provisioned with Terraform and deployed with CI/CD.

## Run locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Open http://localhost:8000. Sample (fictional) data loads on first run.

## Run in Docker

```bash
docker build -t sow-tracker .
docker run -p 8000:8000 sow-tracker
```

## Endpoints

| Path | What it does |
|---|---|
| `/` | Dashboard and list of all SOWs |
| `/sow/new` | Add a SOW |
| `/sow/<id>/edit` | Edit a SOW (fix typos, dates, PO, value) |
| `/sow/<id>` | SOW detail: CCNs, resources, add forms |
| `/health` | Health check for the load balancer |

## Notes

- Data is stored in SQLite at `DATABASE_PATH`. On ECS this is lost when a task restarts; moving to RDS Postgres is a planned next step.
- A SOW is Live between its start and end dates, Ended after its end date, and Upcoming before its start date.
- Resources are counted as distinct people; one person on a SOW and a CCN counts once.
- All sample data is fictional.
