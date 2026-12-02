"""Point house storage at a temp dir before the app is imported, so tests never touch real-user data."""
import os
import tempfile

os.environ.setdefault("NESTORA_STORAGE_DIR", tempfile.mkdtemp(prefix="nestora_test_"))
os.environ.setdefault("NESTORA_RATE_LIMIT", "off")
# the suite runs background structural designs alongside the solver: a longer time limit keeps search results
# deterministic under that load (a time-limit outcome is tested on purpose in test_brief_truth.py)
os.environ.setdefault("NESTORA_SOLVER_SECONDS", "10")
