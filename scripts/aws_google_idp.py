"""Adds Google sign-in to the Cognito pool, from GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET in backend/.env. Prints no secret.
Run from the repo root with AWS_PROFILE=nestora: python scripts/aws_google_idp.py  (safe to re-run)"""
import json
import os
import subprocess
import sys

POOL, CLIENT = "ap-south-1_A6kg0cHB8", "7q4oskmm863mhek1hbjek122tv"
CALLBACKS = ["https://nestora-studio.vercel.app/auth/callback", "https://master.d3fsaldd3ah2i4.amplifyapp.com/auth/callback", "https://feat-aws.d3fsaldd3ah2i4.amplifyapp.com/auth/callback", "http://localhost:3000/auth/callback"]
LOGOUTS = ["https://nestora-studio.vercel.app/", "https://master.d3fsaldd3ah2i4.amplifyapp.com/", "https://feat-aws.d3fsaldd3ah2i4.amplifyapp.com/", "http://localhost:3000/"]

env = {}
with open(os.path.join("backend", ".env"), encoding="utf-8") as f:
    for line in f:
        k, sep, v = line.strip().partition("=")
        if sep:
            env[k] = v.strip().strip('"').strip("'")
cid, secret = env.get("GOOGLE_CLIENT_ID"), env.get("GOOGLE_CLIENT_SECRET")
if not (cid and secret):
    sys.exit("Add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET to backend/.env first.")


def aws(*args: str, query: str = "''") -> str:
    r = subprocess.run(["aws", "cognito-idp", *args, "--query", query, "--output", "text"], capture_output=True, text=True)
    if r.returncode:
        msg = r.stderr.replace(secret, "[secret]")  # never echo it, even in an error
        if "DuplicateProvider" in msg:
            return "exists"
        sys.exit(msg.strip()[:400])
    return r.stdout.strip()


details = json.dumps({"client_id": cid, "client_secret": secret, "authorize_scopes": "openid email profile"})
mapping = json.dumps({"email": "email", "email_verified": "email_verified", "username": "sub"})
if aws("create-identity-provider", "--user-pool-id", POOL, "--provider-name", "Google", "--provider-type", "Google",
       "--provider-details", details, "--attribute-mapping", mapping) == "exists":
    aws("update-identity-provider", "--user-pool-id", POOL, "--provider-name", "Google",
        "--provider-details", details, "--attribute-mapping", mapping)
# update-user-pool-client replaces every setting, so all of them are given again
aws("update-user-pool-client", "--user-pool-id", POOL, "--client-id", CLIENT, "--client-name", "nestora-web",
    "--explicit-auth-flows", "ALLOW_USER_AUTH", "ALLOW_REFRESH_TOKEN_AUTH", "--allowed-o-auth-flows", "code",
    "--allowed-o-auth-scopes", "openid", "email", "--allowed-o-auth-flows-user-pool-client",
    "--callback-urls", *CALLBACKS, "--logout-urls", *LOGOUTS, "--supported-identity-providers", "COGNITO", "Google",
    "--prevent-user-existence-errors", "ENABLED", "--refresh-token-validity", "30")
print("Google sign-in is on.")
