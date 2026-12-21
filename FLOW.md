# Flow diagrams 📊

## FollowUpReminder

```
                    ┌──────────────────────────┐
                    │   AWV mail arrives in     │
                    │   Gmail inbox             │
                    └──────────┬───────────────┘
                               │
                               ▼
                    ┌──────────────────────────┐
                    │ FollowUp/Active label     │
                    │ applied (manual or auto)  │
                    └──────────┬───────────────┘
                               │
                    ┌──────────▼───────────────┐
                    │ Every 6h: checkDigests() │
                    │ Every 6h: checkEscalations│
                    └──────────┬───────────────┘
                               │
                               ▼
                    ┌──────────────────────────┐
                    │ syncLabels()             │
                    │ - count reminders        │
                    │ - set FollowUp/N label   │
                    └──────────┬───────────────┘
                               │
                               ▼
                    ┌──────────────────────────┐
                    │ collectPending()          │
                    │                           │
                    │ Filtert:                  │
                    │  ✅ Ouder dan WAIT_DAYS   │
                    │  ❌ FollowUp/Closed       │
                    │  ❌ Heeft reply van       │
                    │     ontvanger             │
                    │  ❌ Cross-thread reply    │
                    └──────────┬───────────────┘
                               │
                    ┌──────────▼───────────────┐
                    │ pending lijst             │
                    │                           │
                    │ voor elk pending item:    │
                    │   - thread                │
                    │   - subject               │
                    │   - ticketCode            │
                    │   - reminderCount         │
                    │   - sentDate              │
                    │   - context (snippet)     │
                    └──────────┬───────────────┘
                               │
                    ┌──────────▼───────────────┐
                    │ Split:                   │
                    │                           │
                    │ reminderCount <           │
                    │ ESCALATE_AFTER            │
                    │         │                 │
                    │         ▼                 │
                    │   toDigest                │
                    │   ─────────               │
                    │   sendDigest():           │
                    │   samenvatting naar       │
                    │   mobiliteit@...          │
                    │                           │
                    │ reminderCount >=          │
                    │ ESCALATE_AFTER            │
                    │   && NIET geëscaleerd     │
                    │         │                 │
                    │         ▼                 │
                    │   toEscalate              │
                    │   ──────────              │
                    │   sendEscalation():       │
                    │   - aparte mail naar      │
                    │     big chief             │
                    │   - FollowUp/Escalated    │
                    │     label toevoegen       │
                    └──────────┬───────────────┘
                               │
                    ┌──────────▼───────────────┐
                    │ Volgende cyclus:          │
                    │                           │
                    │ ✅ Geëscaleerde threads   │
                    │    blijven in pending     │
                    │    (dus nog in digest)    │
                    │                           │
                    │ ❌ Geen nieuwe escalatie  │
                    │    voor reeds             │
                    │    geëscaleerde threads   │
                    └──────────────────────────┘
```

## LabelReminder

```
                    ┌──────────────────────────┐
                    │ Plak remind-every/2weeks  │
                    │ op eender welke e-mail    │
                    └──────────┬───────────────┘
                               │
                    ┌──────────▼───────────────┐
                    │ Elke 6u: checkReminders()│
                    └──────────┬───────────────┘
                               │
                    ┌──────────▼───────────────┐
                    │ Stap 1: autoPauseOnReply()│
                    │                           │
                    │ Voor elke remind-every/*  │
                    │ thread:                   │
                    │                           │
                    │ Heeft ontvanger ge-       │
                    │ antwoord? (niet Aldo,     │
                    │ niet AWV-systeemmails)    │
                    │         │                 │
                    │   Ja ───┴──→ Plak         │
                    │              remind-every │
                    │              /on-hold     │
                    │                           │
                    │   Nee ────→ Niets doen    │
                    └──────────┬───────────────┘
                               │
                    ┌──────────▼───────────────┐
                    │ Stap 2: Reminders sturen  │
                    │                           │
                    │ Filter:                   │
                    │  ✅ remind-every/* label  │
                    │  ❌ remind-every/on-hold  │
                    │                           │
                    │ Voor elke actieve thread: │
                    │                           │
                    │ Interval verstreken sinds │
                    │ laatste bericht van Aldo? │
                    │ (manueel of automatisch)  │
                    │         │                 │
                    │   Ja ───┴──→ Genereer     │
                    │              herinnering: │
                    │              1. Detecteer │
                    │                 taal      │
                    │                 (NL/EN)   │
                    │              2. Gemini    │
                    │                 prompt   │
                    │              3. Verstuur │
                    │                 als       │
                    │                 threaded  │
                    │                 reply     │
                    │                           │
                    │   Nee ────→ Skip, wacht   │
                    │              tot volgende │
                    │              check        │
                    └──────────────────────────┘
```

## Label lifecycle (per thread)

```
Thread status        Labels                          Gedrag
─────────────────────────────────────────────────────────────────
Nieuw                remind-every/2weeks             Wordt gemonitord
Ontvanger replyt     + remind-every/on-hold          Gepauzeerd ⏸
Jij verwijdert       remind-every/2weeks             Hervat ▶️
  on-hold
Jij verwijdert       (geen labels)                   Uit scope 🗑
  beide labels
Jij antwoordt        remind-every/2weeks             Timer reset
  manueel
```

## Timing

```
FollowUpReminder:
  checkDigests()    → elke 6 uur (digest met openstaande dossiers)
  checkEscalations() → elke 6 uur (escalatie na N reminders)

LabelReminder:
  checkReminders()  → elke 6 uur (auto-pause + reminders)

AttachmentCleaner:
  runCleanerWithContinuation() → TIJDELIJK GEPAUZEERD (Python-sync neemt over)
```

## Gleaner — Google login, Gmail-sync & download

```
Bezoeker ──GET / (geen cookie)──► 302 /login?next=%2F
   │
   ├─GET /login──────────────────► 200 Nederlands login-scherm
   │                                 └─ klik "Inloggen met Google"
   │
   ├─GET /auth/google/start──────► 302 Google consent
   │                                 scope=openid email profile gmail.modify
   │                                 access_type=offline & prompt=consent
   │                                 state = HMAC(next-path + nonce + ts, 10 min)
   │                                 + HttpOnly gleaner_oauth_nonce cookie
   │
   └─Google──► GET /auth/google/callback?code=...&state=...
                          ├─ state/nonce/TTL verifiëren (anders 400)
                          ├─ code → id_token → tokeninfo (audience checked)
                          ├─ refresh_token → versleuteld per tenant opslaan
                          ├─ user_store.add_user(email)
                          └─ 302 next + Set-Cookie: gleaner_session (24h)

Dashboard (met cookie):
  ├─ downloadslijst + ZIP-download
  ├─ .eml upload (drag & drop, echte bijlagen)
  ├─ instellingen: minimaal X dagen oud (30/60/35/365/730) + min. MB (default 10)
  ├─ "Nu synchroniseren" → POST /api/gmail/sync (429 bij cooldown)
  │      └─ query: has:attachment larger:{MB}M older_than:{X}d -label:bijlagen-verwerkt
  │           ├─ Gmail messages.list (max SYNC_MAX_MESSAGES=50)
  │           ├─ messages.get?format=raw + threadId → MIME parsen → save_email (versleuteld)
  │           ├─ reeds opgeslagen messageId overslaan (idempotent)
  │           ├─ messages.insert (bijlagen eruit + downloadlink + headers/threadId behouden)
  │           │      en label bijlagen-verwerkt
  │           ├─ messages.trash (origineel)
  │           └─ mail met downloadlink → {processed, skipped, errors}
  ├─ "Token genereren" → POST /api/user/token (legacy Apps Script)
  └─ /logout → cookie wissen → /login

Legacy (trigger gepauzeerd):
  AttachmentCleaner WEBHOOK_TOKEN ──POST /webhook/gmail-attachments──►
      user_store.user_id_for_token → save_email → signed download URL
```

Trust boundaries: `/login`, `/auth/google/*`, `/logout`, `/download/{tenant}/{id}?sig=&exp=`
en `/health` zijn publiek; `/` → 302 naar login; `/api/*` en `/webhook/*` → 401 JSON.
Refresh token is 7 dagen geldig zolang de OAuth-app in **Testing** staat → 428
"opnieuw inloggen" bij `invalid_grant`.
