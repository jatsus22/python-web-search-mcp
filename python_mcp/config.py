"""Runtime configuration. Secrets are supplied by the hosting platform, never Git."""
import os

GOOGLE_API_KEY = os.getenv('GOOGLE_API_KEY', '')
GOOGLE_CX = os.getenv('GOOGLE_CX', '871edc6cb49394af9')
MAX_BATCH = 20
MAX_CHARS = 100_000
