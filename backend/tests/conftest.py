import os
import tempfile

os.environ.setdefault("GEMINI_MODE", "fake")
os.environ.setdefault("FHIR_BACKEND", "local")
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="arogyavaani-test-")
