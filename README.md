# Gmail AI Agent — oppsett

## Hva den gjør
Claude leser hver mail og bestemmer selv: slett / arkiver / label / behold.
Ingen if-else-regler. Agenten bruker kontekst (avsender, emne, innhold) til å resonere.

## Oppsett (én gang)

### 1. Google Cloud Console
1. Gå til https://console.cloud.google.com
2. Opprett nytt prosjekt (eller bruk eksisterende)
3. Søk etter "Gmail API" → Enable
4. Gå til "Credentials" → "Create Credentials" → "OAuth 2.0 Client ID"
5. Velg "Desktop app" → opprett
6. Last ned JSON → lagre som `credentials.json` i samme mappe som scriptet

### 2. Installer avhengigheter
```bash
pip install google-auth google-auth-oauthlib google-auth-httplib2 \
            google-api-python-client anthropic
```

### 3. Sett API-nøkkel
```bash
export ANTHROPIC_API_KEY="sk-ant-..."
```

### 4. Første kjøring (OAuth)
```bash
python gmail_agent.py --dry-run
```
Nettleseren åpnes → logg inn med Google-kontoen din → godkjenn tilganger.
`token.json` opprettes automatisk og gjenbrukes fremover.

## Bruk

```bash
# Forhåndsvis beslutninger uten å endre noe
python gmail_agent.py --dry-run

# Rydd 30 mails (standard)
python gmail_agent.py

# Rydd 100 mails i én kjøring
python gmail_agent.py --batch 100

# Full innboks (kjør flere ganger til ferdig)
python gmail_agent.py --batch 50
```

## Hva Claude bestemmer

| Handling | Eksempel |
|---|---|
| `slett` | AliExpress, GASP, nyhetsbrev, utdaterte notifikasjoner |
| `arkiver` | Leste mails som er ferdig behandlet |
| `label:Jobbsøknader` | Søknader, svar fra arbeidsgivere |
| `label:Kvitteringer` | Billetter, ordrebekreftelser, fakturaer |
| `label:Viktig` | Betalingsvarsler, Digipost, sikkerhetsvarsler |
| `behold` | Personlig kommunikasjon, aktive tråder |

## Endre agentens oppførsel
Rediger `SYSTEM_PROMPT` i scriptet. Eksempler:
- Legg til: `"Trondheim Stage-konserter → behold"` for å spare konsertmails
- Legg til: `"Nordnet-mails → label:Investering"`
- Endre terskel for hva som er "viktig"

## Kjøre automatisk (cron)
```bash
# Rydd innboks hver morgen kl 07:00
0 7 * * * cd /sti/til/mappe && python gmail_agent.py --batch 50
```
