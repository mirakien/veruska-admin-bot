from __future__ import annotations

from pathlib import Path
from typing import Any

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

GOOGLE_SCOPES: tuple[str, ...] = (
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/calendar.events",
)


class GoogleAuthError(RuntimeError):
    """Raised when Google OAuth credentials are missing, invalid, or permanently revoked."""


class GoogleTransientError(RuntimeError):
    """Raised when a temporary network/service error occurs while refreshing Google credentials."""


class GoogleAuthManager:
    """Loads, refreshes, and persists OAuth2 credentials for votre-compte@gmail.com."""

    def __init__(self, token_path: Path) -> None:
        self.token_path = token_path

    def token_mtime(self) -> float | None:
        try:
            return self.token_path.stat().st_mtime
        except OSError:
            return None

    def get_credentials(self) -> Credentials:
        if not self.token_path.exists():
            raise GoogleAuthError(
                f"Fichier de token Google introuvable : {self.token_path}. "
                "Exécutez scripts/authorize_google.py pour autoriser votre-compte@gmail.com."
            )

        try:
            creds = Credentials.from_authorized_user_file(
                str(self.token_path), list(GOOGLE_SCOPES)
            )
        except Exception as exc:
            raise GoogleAuthError(f"Impossible de lire {self.token_path}: {exc}") from exc

        if creds.valid:
            return creds

        if creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except RefreshError as exc:
                raise GoogleAuthError(f"Échec du rafraîchissement OAuth Google: {exc}") from exc
            except Exception as exc:
                raise GoogleTransientError(f"Erreur réseau temporaire lors du rafraîchissement: {exc}") from exc

            tmp_path = self.token_path.with_suffix(".tmp")
            tmp_path.write_text(creds.to_json(), encoding="utf-8")
            tmp_path.replace(self.token_path)
            return creds

        raise GoogleAuthError(
            "Le token Google n'est plus valide et ne possède pas de refresh_token."
        )

    def build_service(self, service_name: str, version: str) -> Any:
        creds = self.get_credentials()
        return build(service_name, version, credentials=creds, cache_discovery=False)
