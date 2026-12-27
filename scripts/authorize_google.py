#!/usr/bin/env python3
"""One-time interactive OAuth helper to authorize votre-compte@gmail.com.

Usage:
    uv run python scripts/authorize_google.py --credentials credentials.json --output data/google_token.json
"""
from __future__ import annotations

import argparse
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

from veruska_bot.google_auth import GOOGLE_SCOPES


def main() -> None:
    parser = argparse.ArgumentParser(description="Authorize Google Workspace for Veruska Admin Bot")
    parser.add_argument(
        "--credentials",
        type=Path,
        default=Path("credentials.json"),
        help="Path to OAuth 2.0 Desktop Client JSON downloaded from Google Cloud Console",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/google_token.json"),
        help="Destination path for google_token.json",
    )
    args = parser.parse_args()

    if not args.credentials.exists():
        raise SystemExit(
            f"Fichier introuvable : {args.credentials}\n"
            "Téléchargez vos identifiants OAuth Desktop depuis Google Cloud Console (voir docs/SETUP_GUIDE.md)."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(args.credentials), list(GOOGLE_SCOPES))
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(creds.to_json(), encoding="utf-8")
    print(f"✅ Token enregistré dans {args.output}")


if __name__ == "__main__":
    main()
