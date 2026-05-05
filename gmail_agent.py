"""
Gmail AI Agent
--------------
Bruker Claude som agent til å kategorisere og rydde innboksen din.
Ingen hardkodede regler — Claude leser hver mail og bestemmer selv.

Oppsett:
  pip install google-auth google-auth-oauthlib google-auth-httplib2 google-api-python-client anthropic

Første gang: kjør med --auth for å sette opp OAuth.
"""

import os
import json
import base64
import argparse
from pathlib import Path
from typing import Optional

import anthropic
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build

# ── Konfig ──────────────────────────────────────────────────────────────────

SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
CREDS_FILE = "credentials.json"       # Last ned fra Google Cloud Console
TOKEN_FILE  = "token.json"            # Opprettes automatisk ved første kjøring

# Labelnavn som opprettes hvis de ikke finnes
LABELS = {
    "jobbsoknader": "Jobbsøknader",
    "kvitteringer":  "Kvitteringer",
    "viktig":        "Viktig",
}

# Antall mails å behandle per kjøring (sett høyere for full rydding)
BATCH_SIZE = 0

# ── Gmail API ────────────────────────────────────────────────────────────────

def get_gmail_service():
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


def fetch_threads(service, max_results=None) -> list[dict]:
    """Henter tråder fra innboksen effektivt med batch-requests."""
    import time

    # Steg 1: hent alle tråd-IDer (50 per kall, rask)
    all_stubs = []
    page_token = None
    while True:
        kwargs = {"userId": "me", "labelIds": ["INBOX"], "maxResults": 50}
        if page_token:
            kwargs["pageToken"] = page_token
        result = service.users().threads().list(**kwargs).execute()
        all_stubs.extend(result.get("threads", []))
        page_token = result.get("nextPageToken")
        if not page_token:
            break
        if max_results and len(all_stubs) >= max_results:
            all_stubs = all_stubs[:max_results]
            break

    total = len(all_stubs)
    print(f"   Fant {total} tråder, henter metadata...")

    # Steg 2: hent metadata 10 om gangen med batch-requests
    threads = []
    for i in range(0, total, 10):
        chunk = all_stubs[i:i+10]
        results_map = {}

        batch = service.new_batch_http_request()

        def make_cb(tid):
            def cb(request_id, response, exception):
                if exception or not response:
                    return
                msgs = response.get("messages", [])
                if not msgs:
                    return
                first = msgs[0]
                hdrs = {h["name"]: h["value"] for h in first.get("payload", {}).get("headers", [])}
                results_map[tid] = {
                    "id":      response["id"],
                    "msg_id":  first["id"],
                    "from":    hdrs.get("From", ""),
                    "subject": hdrs.get("Subject", ""),
                    "date":    hdrs.get("Date", ""),
                    "snippet": first.get("snippet", "")[:300],
                }
            return cb

        for t in chunk:
            batch.add(
                service.users().threads().get(
                    userId="me", id=t["id"], format="metadata",
                    metadataHeaders=["From", "Subject", "Date"]
                ),
                callback=make_cb(t["id"])
            )

        batch.execute()
        threads.extend(results_map.values())

        if i % 50 == 0 and i > 0:
            print(f"   Metadata hentet: {min(i+10, total)}/{total}")
        time.sleep(0.05)

    return threads


def get_or_create_label(service, name: str) -> str:
    """Returnerer label-ID, oppretter labelen hvis den ikke finnes."""
    existing = service.users().labels().list(userId="me").execute().get("labels", [])
    for label in existing:
        if label["name"].lower() == name.lower():
            return label["id"]

    new_label = service.users().labels().create(
        userId="me", body={"name": name, "labelListVisibility": "labelShow",
                           "messageListVisibility": "show"}
    ).execute()
    print(f"  [+] Opprettet label: {name}")
    return new_label["id"]


def archive_thread(service, thread_id: str):
    """Arkiverer tråden (fjerner INBOX-label)."""
    service.users().threads().modify(
        userId="me", id=thread_id,
        body={"removeLabelIds": ["INBOX"]}
    ).execute()


def trash_thread(service, thread_id: str):
    """Kaster tråden i papirkurven."""
    service.users().threads().trash(userId="me", id=thread_id).execute()


def label_thread(service, thread_id: str, label_id: str):
    """Legger til en label på tråden."""
    service.users().threads().modify(
        userId="me", id=thread_id,
        body={"addLabelIds": [label_id]}
    ).execute()


# ── Agentisk AI ──────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """Du er en e-postrydder-agent. Du får en liste med e-poster og skal bestemme hva som skal gjøres med hver enkelt.

For hver e-post, returner én av disse handlingene:
- "slett"    → søppel, reklame, nyhetsbrev, utdaterte notifikasjoner
- "arkiver"  → lest og ferdig, ikke søppel, men trenger ikke ligge i innboksen
- "label:Jobbsøknader" → jobbsøknader, svar fra arbeidsgivere, rekruttering
- "label:Kvitteringer" → ordrebekreftelser, fakturaer, billetter, kvitteringer
- "label:Viktig"       → betalingsvarsler, kritiske kontovarslinger, uleste viktige meldinger
- "behold"   → personlig kommunikasjon, aktive diskusjoner, noe som bør forbli i innboksen

Returner KUN gyldig JSON — ingen forklaringer, ingen markdown:
{
  "decisions": [
    {"id": "THREAD_ID", "action": "handling", "reason": "kort begrunnelse på norsk"}
  ]
}

Regler:
- AliExpress, GASP og liknende ren reklame → alltid slett
- Nyhetsbrev (konsert, klær, mat, krypto) → slett
- LinkedIn/Slack/Discord-notifikasjoner som er lest → slett
- Personlige e-poster til/fra venner, familie, studenter → behold
- Nordea-betalingsvarsler, Digipost-meldinger → label:Viktig
- Jobbsøknader og svar fra arbeidsgivere → label:Jobbsøknader
- Kvitteringer, billetter, ordrebekreftelser → label:Kvitteringer
"""


def ask_agent_chunk(client: anthropic.Anthropic, threads: list[dict]) -> list[dict]:
    """Sender én chunk med maks 20 e-poster til Claude."""
    email_list = "\n\n".join([
        f"ID: {t['id']}\nFra: {t['from']}\nEmne: {t['subject']}\nDato: {t['date']}\nUtdrag: {t['snippet']}"
        for t in threads
    ])

    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=8096,
        system=SYSTEM_PROMPT,
        messages=[{
            "role": "user",
            "content": f"Kategoriser disse {len(threads)} e-postene:\n\n{email_list}"
        }]
    )

    raw = response.content[0].text.strip()
    raw = raw.replace("```json", "").replace("```", "").strip()
    # Ekstraher bare JSON-objektet selv om Claude legger til ekstra tekst
    start = raw.find("{")
    end = raw.rfind("}") + 1
    if start == -1 or end == 0:
        raise ValueError("Ingen JSON funnet i svaret")
    return json.loads(raw[start:end])["decisions"]


def ask_agent(client: anthropic.Anthropic, threads: list[dict]) -> list[dict]:
    """Sender e-poster til Claude i chunks på 20 for å unngå avkuttet JSON."""
    chunk_size = 20
    all_decisions = []
    chunks = [threads[i:i+chunk_size] for i in range(0, len(threads), chunk_size)]

    for i, chunk in enumerate(chunks):
        if len(chunks) > 1:
            print(f"   Chunk {i+1}/{len(chunks)} ({len(chunk)} e-poster)...")
        decisions = ask_agent_chunk(client, chunk)
        all_decisions.extend(decisions)

    return all_decisions


# ── Agentic loop ─────────────────────────────────────────────────────────────

def run_agent(dry_run: bool = False):
    print("🔧 Kobler til Gmail...")
    service = get_gmail_service()
    client  = anthropic.Anthropic()  # leser ANTHROPIC_API_KEY fra miljø

    # Sørg for at labels finnes
    label_ids = {}
    if not dry_run:
        print("🏷️  Oppretter/finner labels...")
        for key, name in LABELS.items():
            label_ids[name] = get_or_create_label(service, name)

    print(f"📬 Henter {'alle' if BATCH_SIZE == 0 else f'opptil {BATCH_SIZE}'} e-poster fra innboksen...")
    threads = fetch_threads(service, max_results=BATCH_SIZE if BATCH_SIZE > 0 else None)
    print(f"   Fant {len(threads)} e-poster\n")

    if not threads:
        print("Innboksen er allerede tom!")
        return

    # Agent tar beslutninger
    print("🤖 Sender til Claude for kategorisering...")
    decisions = ask_agent(client, threads)

    # Statistikk
    stats = {"slett": 0, "arkiver": 0, "label": 0, "behold": 0, "feil": 0}

    print(f"\n{'='*60}")
    print(f"{'BESLUTNINGER':^60}")
    print(f"{'='*60}")

    for d in decisions:
        action = d.get("action", "")
        reason = d.get("reason", "")
        tid    = d.get("id", "")

        # Finn matchende tråd for display
        thread_info = next((t for t in threads if t["id"] == tid), {})
        subject = thread_info.get("subject", tid)[:50]

        if action == "slett":
            stats["slett"] += 1
            print(f"🗑️  SLETT    | {subject}")
            print(f"            → {reason}")
            if not dry_run:
                try:
                    trash_thread(service, tid)
                except Exception as e:
                    print(f"            ⚠️  Feil: {e}")

        elif action == "arkiver":
            stats["arkiver"] += 1
            print(f"📦 ARKIVER  | {subject}")
            print(f"            → {reason}")
            if not dry_run:
                try:
                    archive_thread(service, tid)
                except Exception as e:
                    print(f"            ⚠️  Feil: {e}")

        elif action.startswith("label:"):
            label_name = action.split("label:", 1)[1]
            stats["label"] += 1
            print(f"🏷️  LABEL    | {subject}")
            print(f"            → [{label_name}] {reason}")
            if not dry_run:
                try:
                    lid = label_ids.get(label_name)
                    if lid:
                        label_thread(service, tid, lid)
                        archive_thread(service, tid)
                    else:
                        print(f"            ⚠️  Ukjent label: {label_name}")
                except Exception as e:
                    print(f"            ⚠️  Feil: {e}")

        elif action == "behold":
            stats["behold"] += 1
            print(f"✅ BEHOLD   | {subject}")
            print(f"            → {reason}")

        else:
            stats["feil"] += 1
            print(f"❓ UKJENT   | {subject} | handling: {action}")

    print(f"\n{'='*60}")
    print(f"OPPSUMMERING:")
    print(f"  🗑️  Slettet:    {stats['slett']}")
    print(f"  📦 Arkivert:   {stats['arkiver']}")
    print(f"  🏷️  Labelet:    {stats['label']}")
    print(f"  ✅ Beholdt:    {stats['behold']}")
    if dry_run:
        print(f"\n  ⚠️  DRY RUN — ingen endringer ble gjort")
    print(f"{'='*60}\n")


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Gmail AI Agent")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Vis beslutninger uten å endre noe i Gmail"
    )
    parser.add_argument(
        "--batch", type=int, default=0,
        help="Antall e-poster per kjøring (standard: 0 = alle)"
    )
    args = parser.parse_args()

    BATCH_SIZE = args.batch
    run_agent(dry_run=args.dry_run)
