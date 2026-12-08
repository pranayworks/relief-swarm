# Security

ReliefSwarm handles emergency requests and personal data (phone numbers, locations, names of missing people), so it is built to be safe by default.

## What is protected, and how

| Risk | Protection |
|---|---|
| Malformed or malicious input | Every request body, query and path is validated with Pydantic (types, lengths, patterns, ranges); path ids must match `^[A-Za-z0-9_-]{1,40}$`; validation errors never echo input back |
| Abuse and cost | Per-IP rate limit on writes, a tighter limit on Gemini-backed endpoints, 8 KB body cap (1.3 MB only for photo uploads) |
| Cross-site scripting | Strict Content-Security-Policy (`script-src 'self'`, no inline scripts or styles); the frontend only uses `textContent`, never `innerHTML`; uploaded images are checked by magic bytes and served with `nosniff` |
| Clickjacking and transport | `X-Frame-Options: DENY`, `frame-ancestors 'none'`, HSTS, strict referrer policy, Permissions-Policy limiting GPS/microphone to this site |
| Unauthorised control actions | Optional `OPS_ACCESS_CODE` / `DRIVER_ACCESS_CODE`, compared in constant time (`hmac.compare_digest`) |
| Forged SMS | Inbound SMS webhook verifies Twilio's `X-Twilio-Signature` (HMAC-SHA1) whenever `TWILIO_AUTH_TOKEN` is set |
| Reading someone else's chat | Each citizen chat has a random secret token (`secrets.token_urlsafe`), checked in constant time; tokens never appear in dashboard data |
| Personal data exposure | Phone numbers are stored only for call-backs and always shown masked (`+91••••••3210`); never in reports, logs or the public state |
| Spreadsheet formula injection | CSV report cells starting with `= + - @` are neutralised |
| Prompt injection | User text sent to Gemini is fenced as untrusted data; Gemini output is parsed into a strict schema and validated before use |
| Secrets | No secrets in code; configuration via environment variables (see `.env.example`); `.env` is git-ignored |
| Container | Runs as a non-root user; pinned dependency versions |

All of these are covered by automated tests (`tests/`), which run on every push.

## Reporting a vulnerability

Please open a private security advisory on this GitHub repository (Security → Report a vulnerability) rather than a public issue. We aim to respond within 72 hours.
