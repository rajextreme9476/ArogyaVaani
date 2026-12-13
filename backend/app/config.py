"""Runtime configuration, read from environment variables (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:  # optional: load backend/.env when running locally from PyCharm
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:  # pragma: no cover
    pass


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    # "vertex" = Gemini Live on Vertex AI (uses your GCP credits)
    # "studio" = Gemini API key from AI Studio (quick local testing)
    # "fake"   = scripted offline agent (UI demos / tests, no network)
    gemini_mode: str = field(default_factory=lambda: os.getenv("GEMINI_MODE", "vertex"))
    gcp_project: str = field(default_factory=lambda: os.getenv("GOOGLE_CLOUD_PROJECT", ""))
    gcp_location: str = field(default_factory=lambda: os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1"))
    gemini_api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY", ""))
    live_model: str = field(
        default_factory=lambda: os.getenv("LIVE_MODEL", "gemini-live-2.5-flash-native-audio")
    )
    text_model: str = field(default_factory=lambda: os.getenv("TEXT_MODEL", "gemini-2.5-flash"))
    voice_name: str = field(default_factory=lambda: os.getenv("VOICE_NAME", "Aoede"))

    # FHIR: "local" keeps records in memory + data/fhir_local.json;
    # "healthcare" writes to a Cloud Healthcare API FHIR R4 store.
    fhir_backend: str = field(default_factory=lambda: os.getenv("FHIR_BACKEND", "local"))
    fhir_location: str = field(default_factory=lambda: os.getenv("FHIR_LOCATION", "asia-south1"))
    fhir_dataset: str = field(default_factory=lambda: os.getenv("FHIR_DATASET", "arogyavaani"))
    fhir_store: str = field(default_factory=lambda: os.getenv("FHIR_STORE", "visits"))

    # Facility used for bookings / referrals in the demo
    default_facility: str = field(default_factory=lambda: os.getenv("DEFAULT_FACILITY", "PHC Khed Shivapur"))
    auto_handoff_on_high_risk: bool = field(default_factory=lambda: _bool("AUTO_HANDOFF_ON_HIGH_RISK", True))
    data_dir: Path = field(
        default_factory=lambda: Path(os.getenv("DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
    )

    @property
    def fhir_base_url(self) -> str:
        return (
            "https://healthcare.googleapis.com/v1/projects/"
            f"{self.gcp_project}/locations/{self.fhir_location}/datasets/{self.fhir_dataset}"
            f"/fhirStores/{self.fhir_store}/fhir"
        )


settings = Settings()
