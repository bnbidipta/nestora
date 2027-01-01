# Nestora on AWS

Account 321321189253, region ap-south-1, CLI profile `nestora`. All of it within the always-free tier or the Free plan's
credits (plan ends 2027-06-19: upgrade to the paid plan before then, or AWS closes the account).

| Resource | Name | Notes |
|---|---|---|
| Website | Amplify app `nestora-web` (d3fsaldd3ah2i4), branch `master` (auto-build) | `amplify.yml`; env vars on the app (`update-app` replaces the whole set) |
| API | Lambda `nestora-api` + Function URL | image from ECR `nestora-api`, built by `.github/workflows/lambda.yml` on every push to master |
| Jobs | Lambda `nestora-worker` (no URL) | async invokes from the API (`backend/app/services/jobs.py`), 0 retries |
| Houses | DynamoDB `nestora-houses` (5/5 provisioned, TTL `expires_at`) | small state items; bodies in S3 (`backend/app/services/aws_store.py`) |
| Leads, rate limit | DynamoDB `nestora-houses-leads`, `nestora-houses-hits` (TTL) | |
| House bodies | S3 `nestora-bodies-321321189253` (private) | one object per save; tag `anon=1` expires after 8 days |
| Renders | S3 `nestora-renders-321321189253` (private) | served by the API's `/renders/...` signed links until CloudFront is allowed (needs AWS account verification) |
| Sign-in | Cognito pool `nestora-users` (ap-south-1_A6kg0cHB8), domain `nestora-auth`, client `nestora-web` | Managed Login: Google + email code; owners are verified emails |
| Deploy | IAM OIDC provider + role `nestora-github-deploy` | trusts `repo:bnbidipta@147019418/nestora@1464361488:ref:refs/heads/{feat/aws,master}` |
| Batch jobs | IAM role `nestora-github-jobs` (OIDC, master only) | `photos.yml`, `simulate.yml`: the tables and buckets above |
| Runtime role | IAM `nestora-lambda` | logs, invoke the worker, the tables and buckets above |
| Keep-warm | EventBridge schedule `nestora-api-warm` (every 5 min) + role `nestora-scheduler` (may invoke `nestora-api` only) | keeps one API copy warm; the ping gets a harmless 404 from `/events` |
| Public address | Vercel project `frontend`, routing rule "Serve the AWS site" | `nestora-studio.vercel.app` passes every request to the Amplify site, not cached on Vercel; survives Vercel deploys. To undo: delete the rule (Vercel > project > Routing) |
| Budget | `nestora-1usd` | email alert at 1 cent actual / 100% forecast |

Scripts: `scripts/aws_lambda_env.py` (sets both Lambdas' env from `backend/.env`, prints no values);
boto3 1.35 can't read an `aws login`
session: run scripts with `eval "$(aws configure export-credentials --profile nestora --format env)"` first.
