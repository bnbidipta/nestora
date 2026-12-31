"""Sets the environment of both Lambdas (nestora-api, nestora-worker) from backend/.env, printing no values.
Run from the repo root with AWS_PROFILE=nestora: python scripts/aws_lambda_env.py
--environment replaces the whole set, so every variable either function needs is listed here."""
import json
import os
import subprocess
import sys
import tempfile

SECRET = ["SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY", "GROQ_API_KEY", "GROQ_MODEL"]
ORIGINS = "https://feat-aws.d3fsaldd3ah2i4.amplifyapp.com,https://nestora-studio.vercel.app"
REGEX = r"^https://((nestora-studio|frontend(-[a-z0-9-]+)?-bnbidipta)\.vercel\.app|[a-z0-9-]+\.d3fsaldd3ah2i4\.amplifyapp\.com)$"
AWS = {"NESTORA_TABLE": "nestora-houses", "NESTORA_BODIES": "nestora-bodies-321321189253",
       "RENDERS_BUCKET": "nestora-renders-321321189253",
       "RENDERS_URL": "https://gkhjbbhswheqkay7h4sxlqiv3m0rejze.lambda-url.ap-south-1.on.aws/renders",
       "COGNITO_DOMAIN": "nestora-auth.auth.ap-south-1.amazoncognito.com"}
OWN = {
    "nestora-api": {"WORKER_FUNCTION": "nestora-worker", "CORS_ORIGINS": ORIGINS, "CORS_ORIGIN_REGEX": REGEX,
                    "NESTORA_SOLVER_WORKERS": "2"},
    "nestora-worker": {"NESTORA_WORKER": "1", "AWS_LWA_PASS_THROUGH_PATH": "/events", "NESTORA_SOLVER_WORKERS": "2"},
}

env = {}
with open(os.path.join("backend", ".env"), encoding="utf-8") as f:
    for line in f:
        k, sep, v = line.strip().partition("=")
        if sep and k in SECRET:
            env[k] = v.strip().strip('"').strip("'")
missing = [k for k in SECRET if not env.get(k)]
if missing:
    sys.exit(f"missing in backend/.env: {', '.join(missing)}")

for fn, own in OWN.items():
    fd, path = tempfile.mkstemp(suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"Variables": {**env, **AWS, **own}}, f)
        r = subprocess.run(["aws", "lambda", "update-function-configuration", "--function-name", fn,
                            "--environment", f"file://{path}", "--query", "LastUpdateStatus", "--output", "text"],
                           capture_output=True, text=True)
        print(fn, (r.stdout or r.stderr).strip()[:300])  # the CLI's own output would echo the values
    finally:
        os.remove(path)
