# AWS Lambda image (built by .github/workflows/lambda.yml, context = repo root). One image, two functions:
# nestora-api (public Function URL) and nestora-worker (NESTORA_WORKER=1, async jobs; services/jobs.py).
FROM python:3.12-slim
# runs the unchanged FastAPI app on Lambda; non-HTTP events (the worker's async invokes) are POSTed to /events
COPY --from=public.ecr.aws/awsguru/aws-lambda-adapter:0.9.1 /lambda-adapter /opt/extensions/lambda-adapter
WORKDIR /var/task
COPY backend/requirements.txt backend/requirements.txt
# boto3: the API invokes the worker (Lambda image only, so not in requirements.txt)
RUN pip install --no-cache-dir -r backend/requirements.txt boto3==1.35.99
COPY backend/app backend/app
# the filesystem is read-only on Lambda: compile now, and keep any scratch in /tmp
RUN python -m compileall -q backend /usr/local/lib/python3.12
ENV PORT=8080 HOME=/tmp NESTORA_STORAGE_DIR=/tmp/houses PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    AWS_LWA_READINESS_CHECK_PATH=/health AWS_LWA_ASYNC_INIT=true
CMD ["sh", "-c", "exec uvicorn backend.app.main:app --host 0.0.0.0 --port $PORT"]
