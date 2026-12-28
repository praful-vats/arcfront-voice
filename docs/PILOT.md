# Clinic pilot runbook

Stack chosen for the pilot:
- **Telephony:** Twilio (Programmable Voice + Media Streams)
- **Speech-to-text and text-to-speech:** ElevenLabs (Scribe realtime STT, TTS)
- **LLM (slot extraction only):** Gemini on Google Cloud Vertex AI, Standard Mode
- **Hosting and database:** AWS (ECS Fargate, RDS PostgreSQL, Secrets Manager)

Each gate must pass before the next. Items marked **[you]** need a person outside the code.

## Gate 0: paperwork (before any real call)
- [you] Sign BAAs, or confirm they are available on your plan, for: AWS, Google Cloud, Twilio,
  and ElevenLabs. The model extracts slots from PHI, so Gemini counts as a PHI processor.
- [you] Get the clinic's sign-off on: call recording (the pilot records transcripts, so disclose
  this to callers), retention period, who may read transcripts, and the emergency script.
- [you] Confirm recording-consent rules for the clinic's state (two-party consent states need
  an explicit disclosure in the greeting).

## Gate 1: deploy to a sandbox
- Follow `deploy/aws/README.md`. Run everything in a non-production AWS account first.
- Verify `GET /health` returns `"live_voice": true`. If it returns `false`, a key or the
  stream secret is missing, and calls will get the holding message.

## Gate 2: telephony and speech, end to end
1. Buy a Twilio number and point its voice webhook at `https://<host>/twilio/voice`.
2. Put the real number into the practice YAML (`practice.phone_number`), replacing the 555 placeholder.
   Put the clinic's staff line into `escalation.transfer_number`.
3. Call the number from a phone. Expected: the greeting, then the first question. Answer all four
   questions. The console should show the call and a `booking_request` in the staff queue.
4. Say "I can't breathe". Expected: the handoff message, then the call transfers to the staff line,
   and an `escalation` item appears in the queue.
5. Interrupt the agent mid-question. Expected: playback stops, the agent acknowledges, and it asks
   the question again.

**Known to verify on the first live call:**
- The ElevenLabs realtime audio-chunk field names. The docs list the events, and the code uses the
  documented `input_audio_chunk` shape, but this must be checked against a real key. The first call
  will show it in CloudWatch.
- Echo: the agent's own audio can come back through the phone and trigger barge-in. If that
  happens, raise the threshold in `media_stream.py` (`BARGE_MIN_WORDS`) or use a headset-quality line.

## Gate 3: measured latency
Run 20 scripted calls through the real pipeline and record, per turn:
- time from end of caller speech to first agent audio frame
- time from caller interruption to playback stopping

Exit criteria: median under 1 s and p95 under 2 s for end-of-speech to first audio. Anything
slower needs a tuning pass (shorter `vad_silence_secs`, a faster TTS model, or a faster LLM model)
before the clinic goes live. The offline tracer does not measure this, so it needs real calls.

## Gate 4: supervised pilot
- Start with the clinic's after-hours line only, with a human reviewing every queue item the
  same day.
- Review the audit log weekly, including who read which transcripts.
- Track booking requests, escalations, barge-in recoveries, and caller hang-ups.
- Stop criteria: any PHI in a log line, any emergency not escalated, or a latency regression. Turn
  the line off and investigate.

## Known gaps before real PHI
- **Names are not redacted in transcripts.** The regex covers SSN, phone, email, DOB, and insurance
  IDs. Add Presidio or an equivalent recognizer before live calls. Speech-to-text can also return
  entity detection and redaction (`entity_redaction`, `phi`), which is a candidate.
- **Login is one shared admin token.** Replace it with per-user accounts and roles.
- **No retention job.** Transcripts are encrypted, but nothing deletes them on schedule.
- **Backups and key rotation** are not automated.
- **No notifications.** Staff must check the console. Add SMS or email alerts for queue items.
- **Booking is a request.** The front desk confirms it. Writing to the clinic's real calendar
  would be a separate integration, with its own review.
- **Tool arguments are minimum-necessary but not tokenized.** Connecting a scheduler later needs
  a token instead of the patient's name.
