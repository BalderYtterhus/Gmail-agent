"""
Sletter alle mails i en Gmail-label (f.eks. Reklame).
Kjør: python3 slett_reklame.py
"""

import time
from pathlib import Path
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
TOKEN_FILE = "token.json"
CREDS_FILE = "credentials.json"

# Hvilken label du vil slette alt i
LABEL_NAME = "CATEGORY_PROMOTIONS"


def get_service():
    creds = None
    if Path(TOKEN_FILE).exists():
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(CREDS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)
        Path(TOKEN_FILE).write_text(creds.to_json())
    return build("gmail", "v1", credentials=creds)


def get_label_id(service, name):
    labels = service.users().labels().list(userId="me").execute().get("labels", [])
    for l in labels:
        if l["name"].lower() == name.lower():
            return l["id"]
    raise ValueError(f"Fant ikke label: {name}")


def slett_alle_i_label(service, label_id, label_name):
    total = 0
    while True:
        result = service.users().threads().list(
            userId="me", labelIds=[label_id], maxResults=50
        ).execute()

        threads = result.get("threads", [])
        if not threads:
            break

        # Batch-slett
        batch = service.new_batch_http_request()
        for t in threads:
            batch.add(service.users().threads().trash(userId="me", id=t["id"]))
        batch.execute()

        total += len(threads)
        print(f"  🗑️  Slettet {total} så langt...")
        time.sleep(0.2)

    print(f"\n✅ Ferdig! Totalt {total} mails sendt til papirkurven fra '{label_name}'.")


if __name__ == "__main__":
    print(f"🔧 Kobler til Gmail...")
    service = get_service()

    print(f"🏷️  Finner label '{LABEL_NAME}'...")
    label_id = get_label_id(service, LABEL_NAME)

    print(f"🗑️  Sletter alle mails i '{LABEL_NAME}'...\n")
    slett_alle_i_label(service, label_id, LABEL_NAME)
