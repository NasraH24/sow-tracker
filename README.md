# SOW & CCN Tracker

A web app for tracking Statements of Work (SOWs), Contract Change Notes (CCNs) and the resources assigned to them, deployed on AWS ECS Fargate with Terraform.

## Features

- Dashboard: live, ending-soon, ended and upcoming SOWs, CCNs, resources, total contract value and a split by programme
- Ending in the next 30 days: SOWs and resources about to end, for renewals and leavers
- Budget committed: billed value (day rate × working days) against SOW and CCN value
- Gross profit: cost rate per resource, with GP% by resource, SOW and programme, and a list of SOWs below the 30% target
- Add, edit and delete SOWs, CCNs and resources
- CCN types: extension, additional resources and additional deliverables
- Search and filter SOWs and resources by status and programme
- Export resources to CSV
- `/health` endpoint for the load balancer

Sample data (in `sample_data.json`) is fictional: 25 SOWs across two programmes for a public sector client, 19 CCNs and around 340 senior resources, each with a day rate and a cost rate. Dates are generated relative to today, so the dashboard always shows a realistic mix of live, ending and upcoming work.

## Run locally

```bash
docker build -t sow-tracker .
docker run -p 8000:8000 sow-tracker
```

Open http://localhost:8000.

## Infrastructure

Terraform in `terraform/` builds:

- ECR repository for the image
- VPC with two public subnets across two availability zones
- Application Load Balancer with a `/health` check
- ECS Fargate cluster and service
- CloudWatch logs and an alarm that emails when no healthy containers are running

## Notes

- Data is stored in SQLite, so it resets when the container restarts. Moving to RDS Postgres is a planned next step.
- A SOW's end date includes any CCN that extends it.
