# SkillSwap — Complete Project & Interview Preparation Guide

> **One-stop reference** to explain **SkillSwap** in technical interviews: system architecture, end-to-end user flows, AI/ML & external integrations, security & concurrency controls, database design, common interview Q&A, and a **complete file-by-file directory map**.

---

## 1. Quick Interview Pitch

### 30-Second Elevator Pitch
> **SkillSwap** is a full-stack, AI-powered mentorship platform that connects students (mentees) with verified mentors (faculty, alumni, senior students, and industry professionals). It combines a **React 19 + Tailwind CSS v4** frontend, a **Node.js/Express 5** API gateway, a **Python/FastAPI + SBERT (`all-MiniLM-L6-v2`)** semantic matching microservice, and **Supabase (PostgreSQL + `pgvector` + Auth)**. Beyond discovery and slot-locked booking, it supports **1-on-1 live video sessions (ZEGOCLOUD)** with **two-party-consented dual-track browser audio recording**, **speaker-diarized speech-to-text (Gnani Vachana STT)**, **AI learning companion & post-session insights (Gnani Evon 30B)**, and an **automated transcript safety & PII moderation pipeline**.

### 2-Minute Architecture Pitch
1. **Tripartite Service Architecture:**
   - **Frontend (`http://localhost:5173`, Vite + React 19):** Role-gated SPA (`student`, `mentor`, `admin`) using Supabase JWT sessions, client-side Web Audio API dual-track mixer/WAV encoder, and ZEGOCLOUD Call Kit UI.
   - **Backend (`http://localhost:5000`, Node.js ESM + Express 5):** Acts as the authoritative business logic & security gateway—validates Supabase JWTs, enforces RBAC, prevents booking race conditions, generates room-scoped ZEGOCLOUD `Token04` tokens, orchestrates Gnani STT & Evon 30B pipelines, and runs safety/PII moderation.
   - **AI Service (`http://127.0.0.1:8000`, Python + FastAPI):** Encodes student and mentor profiles into **384-dimensional dense embeddings** via `all-MiniLM-L6-v2`, queries top 15 semantic candidates via Supabase `pgvector` RPC (`match_mentors`), and applies a **5-factor weighted reranking formula** to return the Top 3 mentors.
   - **Data & Auth Layer (Supabase PostgreSQL):** Stores users, profiles, availability, bookings, reviews, `profile_embeddings` (`pgvector`), `live_sessions`, `session_transcripts`, `chat_messages`, `session_insights`, `safety_flags`, and `moderation_actions`, protected by Row-Level Security (RLS) and PostgreSQL triggers.

---

## 2. System Architecture Diagram

```text
+-------------------------------------------------------------------+
|                  React 19 + Vite + Tailwind v4                    |
|  - Role-gated views (Student / Mentor / Admin)                    |
|  - ZEGOCLOUD UIKit Call + Web Audio Dual-Track Mixer -> 16kHz WAV |
+----------------+--------------------------------+-----------------+
                 | Supabase Auth & JWT            | REST API (Bearer JWT)
                 v                                v
+-----------------------------+    +--------------------------------+
|     Supabase Platform       |    |    Express 5 Backend (:5000)   |
|  - Auth (Email + Google)    |<---|  - Auth/Onboarding & RBAC      |
|  - Postgres + pgvector      |    |  - Booking Slot Lock & States  |
|  - RLS & Security Triggers  |    |  - Zego Token04 (AES-256-CBC)  |
+--------------+--------------+    |  - Gnani STT + Batch Worker    |
               ^                   |  - Evon 30B Chat & Insights    |
               | pgvector RPC      |  - PII + Safety Moderation     |
               | (match_mentors)   +-------+----------------+-------+
               |                           |                |
               |                           v                v
+--------------+--------------+    +---------------+  +-------------+
|  FastAPI AI Service (:8000) |    | Gnani.ai APIs |  |  ZEGOCLOUD  |
|  - SBERT all-MiniLM-L6-v2   |    | - Vachana STT |  |  Call Kit   |
|  - 384-d Embeddings         |    | - Evon 30B    |  |  1:1 Video  |
|  - 5-Factor Reranker (Top3) |    +---------------+  +-------------+
+-----------------------------+
```

---

## 3. Core Functionalities (Deep Dive for Interviews)

### A. Authentication, Google OAuth Onboarding & Hardened RBAC
- **Dual Auth Support:** Email/password (`/auth/register`, `/auth/login`) and Google OAuth (`supabase.auth.signInWithOAuth`).
- **OAuth Onboarding Flow:** `/auth/me` detects Google OAuth users who haven't completed profile onboarding (`needsOnboarding`) and routes them to the `onboarding` step (`POST /auth/google/onboard` or `/auth/oauth/onboard`) to choose `student` or `mentor` and fill college/dept/experience.
- **Privilege Escalation Prevention (Defense in Depth):**
  1. **API Whitelist (`backend/src/routes/auth.js`):** Public registration and onboarding strictly allow only `student` and `mentor`. Passing `admin` returns `400`.
  2. **Database Signup Trigger (`protect_admin_role_trigger.sql` / `add_mentor_verification_status.sql`):** `handle_new_user()` on `auth.users` ignores untrusted metadata claiming `admin`, enforces `mentor` or `student`, and validates integer casts (`semester`, `experience` limited to 1–4 digits).
  3. **Role Modification Trigger (`prevent_user_role_escalation`):** `BEFORE INSERT OR UPDATE ON public.users` blocks non-trusted callers from assigning or changing `role` to `admin`.
  4. **Authoritative Lookup (`adminMiddleware.js` & `App.jsx`):** Admin routes (`adminMiddleware`) and frontend routing (`getAuthoritativeUserRole`) verify `public.users.role` in PostgreSQL rather than trusting client-editable `user_metadata`.

---

### B. Two-Stage AI Mentor Recommendation Engine
- **Triggering Embeddings:**
  - When a student saves their learning profile (`PUT /profile` in `backend/src/routes/profile.js`) or a mentor updates their profile/skills (`PUT /mentors/me`, `PUT /mentors/me/skills` in `backend/src/routes/mentor.js`), Express calls `generateProfileEmbedding()` (`aiService.js`) -> `POST /embed` on FastAPI.
  - FastAPI encodes the profile text into a **384-dimensional vector** using `SentenceTransformer("all-MiniLM-L6-v2")` and upserts it into `profile_embeddings`.
- **Recommendation Pipeline (`GET /recommendations` -> `GET /recommendations/{student_id}`):**
  1. **Stage 1 — Candidate Generation (`pgvector`):** Queries Supabase RPC `match_mentors(query_embedding, match_count=15)` to fetch the top 15 semantically closest mentors.
  2. **Stage 2 — Multi-Factor Reranking:** Batch-fetches `mentor_profiles`, `reviews`, and `availability`, then computes:
     $$\text{Final Score} = 0.60 \cdot S_{\text{semantic}} + 0.15 \cdot S_{\text{goal}} + 0.10 \cdot S_{\text{experience}} + 0.10 \cdot S_{\text{rating}} + 0.05 \cdot S_{\text{availability}}$$
     - **Semantic Similarity (60%):** Cosine similarity from `pgvector` (clamped against `NaN`).
     - **Goal & Skill Match (15%):** `calculate_goal_match()` uses regex boundaries `(?<![a-zA-Z0-9])skill(?![a-zA-Z0-9])` over `career_goal`, `learning_requirement`, and `skills`—preventing false substring hits like `"c"` matching `"react"` while supporting `"c++"` and `"node.js"`.
     - **Experience (10%):** `min(years / 10.0, 1.0)`.
     - **Rating (10%):** `min(avg_rating / 5.0, 1.0)`.
     - **Availability (5%):** `1.0` if the mentor has rows in `availability`, else `0.0`.
  3. **Deterministic Ranking & Approval Filter:** Sorts by `(-final_score, -availability_score, -review_count, profile_id)` and returns **Top 3**. Express (`recommendations.js`) additionally filters so only **approved** mentors (`verification_status === "approved"` or legacy `verified === true`) are returned.
- **Note on `ai/aiml/scripts/`:** Contains earlier/offline ML exploration scripts (e.g., `train_rf.py` producing `rf_matcher.pkl` and `inference_bridge.py` combining 50% SBERT + 50% Random Forest). The live production server uses the **FastAPI + `pgvector` + 5-factor reranker** in `ai/aiml/api/main.py`.

---

### C. Mentor Discovery, Availability & Concurrency-Safe Booking Flow
- **Public Discovery (`GET /mentors`, `GET /mentors/:id`):** Lists only approved mentors with aggregated ratings, review counts, session counts, and weekly slot schedules; supports filtering by `skill`, `type`, and `rating`.
- **Booking Wizard (`BookingFlow.jsx` + `bookingDateUtils.js`):**
  - 5-step flow: Choose Date -> Choose Time -> Select Topic -> Share Requirements -> Confirm.
  - Converts mentor weekday schedules (`Monday`–`Sunday`) into upcoming calendar dates in **`Asia/Kolkata`** timezone and disables past times (`isSlotBookable`) and already-booked slots (`GET /bookings/slots`).
- **Double-Booking Prevention (2 Layers):**
  1. **Application Layer (`backend/src/routes/bookings.js`):** Normalizes 12h/24h time strings to canonical `HH:MM:SS`, checks mentor availability for that weekday, verifies no mentor or student conflict (`pending` / `confirmed`), and serializes concurrent requests using an in-memory promise lock `withSlotLock(`${mentor_id}:${date}:${normalizedTime}`)`.
  2. **Database Layer (`add_bookings_concurrency_constraint.sql`):** Partial unique index `idx_bookings_mentor_date_time_active` on `(mentor_id, date, "time") WHERE status IN ('pending', 'confirmed')`. Any race across processes hits PostgreSQL error `23505` and returns HTTP `409 Conflict`.
- **Booking State Machine (`PATCH /bookings/:id`):**
  - `pending` -> `confirmed` or `declined` (mapped to `cancelled` in DB; **mentor-only**) or `cancelled` (student or mentor).
  - `confirmed` -> `completed` or `cancelled`.
  - `completed` and `cancelled` are terminal states.

---

### D. Live 1-on-1 Video Mentorship (`ZEGOCLOUD`)
- **Authorization & Timing (`backend/src/routes/sessions.js`, `services/liveSession.js`):**
  - Only the booking's assigned `student` or `mentor` (verified against `bookings` + `public.users.role`) can join (`POST /sessions/:bookingId/join`), rate-limited to **10 requests/min per user** (`express-rate-limit`).
  - Join window in **`Asia/Kolkata`**: opens **15 minutes before** scheduled start and expires **2 hours after** scheduled start (`getSessionWindow`).
  - Room ID is deterministic per booking: `skillswap-${bookingIdWithoutDashes}`.
- **Server-Side Token04 Generation (`generateToken04`):**
  - Uses `ZEGOCLOUD_APP_ID` and 32-byte `ZEGOCLOUD_SERVER_SECRET` (kept strictly server-side).
  - Generates AES-256-CBC encrypted `04...` room-scoped privilege tokens expiring at the session deadline.
- **Session Lifecycle (`LiveSessionModal.jsx` + `sessions.js`):**
  - `POST /sessions/:bookingId/joined` records `student_joined_at` / `mentor_joined_at` and `started_at`.
  - `POST /sessions/:bookingId/leave` records departure timestamps (does **not** complete the booking).
  - `POST /sessions/:bookingId/end` (**mentor-only**, must have joined) transitions both `bookings.status` and `live_sessions.status` to `completed`.

---

### E. Dual-Track Audio Capture, Two-Party Consent & Gnani STT Transcription
1. **Strict Two-Party Consent (`POST /bookings/:id/consent`):**
   - Stored in `session_transcripts` (`student_consent`, `mentor_consent`, `consent_confirmed`).
   - Inside `LiveSessionModal.jsx`, participants click *Grant Recording Consent*, which persists consent to the backend **and** broadcasts `SKILLSWAP_RECORDING_CONSENT` via ZEGOCLOUD's `sendInRoomCustomCommand`. Recording only starts automatically once **both** parties have consented.
2. **Client-Side Dual-Track Audio Mixing & WAV Encoding (`src/utils/sessionAudioRecorder.js`):**
   - Gnani Vachana STT **rejects WebM** audio. Therefore, `SessionAudioRecorder` captures both the local microphone track and the remote peer's `MediaStreamTrack` (via `onLocalStreamUpdated` and DOM/`remoteStreamMap` scanning), mixes them in real time through a **Web Audio API `AudioContext`**, monitors audio levels via `AnalyserNode`, records with `MediaRecorder`, and upon stop decodes & resamples to a **16-bit 16kHz PCM WAV (`audio/wav`)** using `encodeAudioBufferToWav()`.
3. **Two STT Ingestion Paths:**
   - **Manual Short Clip (`POST /bookings/:id/audio` + `AudioUpload.jsx` + `gnaniService.js`):** In-memory `multer` upload (max 25 MB, max **30 seconds** enforced via binary WAV RIFF/MP3 frame header duration parsing in `estimateAudioDuration`), calls Gnani REST `https://api.vachana.ai/stt/v3` (`prisma-v3.0`, Indic & code-mixed support: `indic-auto`, `en-IN`, `hi-IN`, `mr-IN`, `en-IN,hi-IN`, `en-IN,mr-IN`).
   - **Auto-Recorded Full Session Batch (`POST /sessions/:bookingId/auto-transcribe` + `gnaniBatchService.js`):**
     - Disk-streaming `multer` upload up to **100 MB** (`os.tmpdir()/skillswap_audio_uploads`), cleaned up in a `finally` block right after upload.
     - **Hybrid Upload Routing:** Files **$\le 10$ MB** go via direct multipart (`POST /stt/v3/batch/jobs`); files **$> 10$ MB** use presigned cloud storage (`POST /stt/v3/batch/v2/jobs` -> `PUT upload_url`).
     - Requests **speaker diarization** (`with_diarization: true, num_speakers: 2`) and maps `Speaker 1` / `Speaker 2` to Mentor & Student names (`parseDiarizedTranscript`).
     - **Reliability & Security:**
       - Background polling with exponential backoff (5s -> 10s -> 20s, up to 15 min).
       - Webhook handler (`POST /sessions/webhook/gnani`) verifies `GNANI_WEBHOOK_SECRET` using **`crypto.timingSafeEqual`** and cross-checks job status authoritatively via Gnani REST before accepting completion.
       - `finalizeBatchTranscription()` uses an in-process lock (`activeFinalizationLocks`) + persistent DB lock (`finalization_lock` with 5-min stale timeout) + timestamps (`moderated_at`, `insights_generated_at`) so **Moderation** and **Evon 30B Insights** run idempotently once.
       - `resumePendingBatchJobs()` recovers interrupted jobs after a backend restart.

---

### F. AI Learning Companion & Post-Session Intelligence (Gnani Evon 30B)
- **LLM Client (`evonService.js`):** Targets `gnani/gnani-evon-v3.3-30B-A3B` via OpenAI-compatible `/v1/chat/completions` (`EVON_API_URL`, `EVON_API_KEY`). In `production`, missing credentials fail loudly; in dev/test or `EVON_MOCK=true`, returns structured simulated responses tagged `isMock: true`.
- **AI Learning Companion (`AIChat.jsx`, `chatbot.js`, `chatbotService.js`):**
  - Endpoints: `POST /chatbot/message`, `GET /chatbot/history`, `DELETE /chatbot/history`.
  - Hydrates student profile (`skills`, `career_goal`, `learning_requirement`, `level`, `semester`, last 3 bookings) + up to `MAX_HISTORY_MESSAGES = 8` prior messages from `chat_messages`, classifies intent (`roadmap`, `project`, `interview`, `text`), and persists turns.
  - Frontend includes interactive weekly roadmap trackers and an offline local reasoning fallback if the backend is unreachable.
- **Post-Session Intelligence (`sessionInsightsService.js`, `TranscriptViewer.jsx`):**
  - Endpoints: `POST /chatbot/session-insights/:bookingId`, `GET /chatbot/session-insights/:bookingId`.
  - Requires participant/admin authorization, completed transcript, dual consent, and **no escalated safety flags** (non-admins get `403` if escalated).
  - **Prompt Injection Defense:** Strips delimiter tokens and truncates to 8,000 chars wrapped in `<<<TRANSCRIPT>>>` untrusted data tags with explicit guardrail instructions at `temperature: 0.3`.
  - Generates & caches 6 structured sections in `session_insights`: `summary`, `key_discussion_points`, `learning_takeaways`, `action_items` (interactive checkboxes in UI), `next_steps`, and `follow_up_questions`.

---

### G. AI Safety & Content Moderation Pipeline
Triggered automatically upon transcript completion (`moderateBookingTranscript` in `moderationService.js`):
1. **Text Normalization (`textNormalizer.js`):** Preserves original text while converting spoken digits (`"plus nine one nine eight double seven..."` -> `"+919877..."`), spoken emails (`"rahul at gmail dot com"` -> `"rahul@gmail.com"`), and spaced phones into canonical text so obfuscated PII is caught.
2. **PII Detection & Masking (`piiDetector.js`):** Detects Indian phone numbers, emails, URLs (including Zoom/Meet/Teams/bit.ly), and `@handles` / WhatsApp / Telegram / LinkedIn links; generates masked previews (`98****10`, `r***a@gmail.com`, `https://meet.google.com/[REDACTED]`).
3. **Contextual Safety Classifier (`safetyClassifier.js`):** Sentence-level rule engine (with optional pluggable `llmProvider` hook) checking 5 violation categories:
   - `platform_bypass` (`critical`) — bypassing SkillSwap bookings/fees
   - `private_channel_migration` (`high`) — moving future mentorship to WhatsApp/Telegram/personal Meet
   - `external_payment` (`high`) — UPI, GPay, PhonePe, Paytm, PayPal, bank transfer, cash/crypto
   - `off_platform_communication` (`medium`) — solicitation verb + off-platform channel
   - `unnecessary_contact_sharing` (`medium`) — sharing phone/email/handles with contact intent
   - **False-Positive Guard (`SAFE_CONTEXT_PATTERNS`):** Ignores educational/technical discussion (e.g., *"WhatsApp is a messaging application"* or *"architecture of UPI"*).
4. **Human-in-the-Loop Admin Review (`moderation.js`, `create_safety_moderation.sql`):**
   - Never auto-bans users. Saves deduplicated flags (`uq_safety_flags_booking_category`) with masked excerpts into `safety_flags`.
   - Admin endpoints (`GET /moderation/flags`, `GET /moderation/flags/:id`, `POST /moderation/flags/:id/action`) allow `dismiss`, `warn`, or `escalate` with mandatory reason logged in `moderation_actions`.

---

### H. Reviews & Admin Dashboard
- **Reviews (`reviews.js`, `Feedback.jsx`):**
  - `GET /reviews/eligible` lists the student's `completed` bookings and whether they've reviewed that mentor.
  - `POST /reviews` verifies a `completed` booking exists between the student and mentor, prevents self-review and duplicate mentor reviews (`409`), and stores rating (1–5) + text (3–1000 chars).
- **Admin Console (`admin.js`, `AdminDashboard.jsx`):**
  - Protected by `adminMiddleware` on all `/admin/*` routes.
  - `GET /admin/stats`: Aggregates student counts, mentor verification counts, booking status counts, and top 6 mentor skills.
  - `GET /admin/users`: Search & role filter over `public.users`.
  - `GET /admin/mentors` & `PATCH /admin/mentors/:id/verify`: Approve/reject mentors (`verification_status` + synced `verified` boolean via DB trigger).
  - `GET /admin/bookings` & `PATCH /admin/bookings/:id/status`: Platform-wide booking oversight and status override.

---

## 4. Which File Does What (Complete Repository Map)

### Root Files
| File | Purpose |
|---|---|
| `package.json` | Root frontend scripts (`dev`, `build`, `preview`, `format`) + `ai` script launching Uvicorn FastAPI from `ai/aiml/api/venv`. |
| `vite.config.js` | Vite 8 configuration with `@vitejs/plugin-react`, `@tailwindcss/vite`, `@` -> `./src` alias, dev port `5173`. |
| `index.html` | HTML shell with `#root` mounting `/src/main.jsx`. |
| `vercel.json` | SPA rewrite rule routing all paths to `/index.html` for client-side navigation. |
| `.env.example` | Frontend env template (`VITE_SUPABASE_URL`, `VITE_SUPABASE_PUBLISHABLE_KEY`, `VITE_API_URL`, `VITE_AI_SERVICE_URL`). |
| `README.md` | Project overview, setup guide, API summary, and architecture docs. |
| `CHANGELOG_AI.md` | Chronological log of AI integration and auth bugfix milestones. |

### Frontend (`src/`)
| File | Purpose |
|---|---|
| `src/main.jsx` | React 19 entrypoint rendering `<App />` with `src/index.css`. |
| `src/index.css` | Tailwind v4 `@import 'tailwindcss'`, `Plus Jakarta Sans` Google Font, and custom theme color tokens. |
| `src/App.jsx` | Central URL-synced state router (`pushState`/`popstate`), auth initialization, authoritative DB role resolution, OAuth onboarding detection, role-allowed page guards, and optional `?demo=true` dev bar. |
| `src/lib/supabase.js` | Browser Supabase client singleton using `VITE_SUPABASE_URL` & `VITE_SUPABASE_PUBLISHABLE_KEY`. |
| `src/lib/api.js` | Exports normalized `API_URL` (`VITE_API_URL` or `http://localhost:5000`). |
| `src/utils/sessionAudioRecorder.js` | `SessionAudioRecorder` class + `encodeAudioBufferToWav()` — Web Audio API dual-track mixer (local mic + remote WebRTC audio) encoding 16-bit 16kHz PCM WAV blobs for Gnani STT. |
| `src/utils/sessionAudioRecorder.test.js` | Unit tests for browser audio recorder & WAV encoding. |
| `src/components/Landing.jsx` | Public marketing landing page (hero, skill tags, sample mentor preview, how-it-works steps). |
| `src/components/Auth.jsx` | Login, two-step Role+Details Registration, and Google OAuth + post-OAuth Onboarding form. |
| `src/components/MenteeDashboard.jsx` | Student home portal with sidebar nav, upcoming sessions (with Join Live Session button), mentor preview, AI chat drawer toggle, and logout. |
| `src/components/MenteeRequirements.jsx` | Student profile/goals intake form calling `PUT /profile` to persist skills/goals and trigger SBERT embedding generation. |
| `src/components/AIRecommendations.jsx` | Displays Top 3 AI-matched mentors from `GET /recommendations` with 5-factor score breakdown, expandable "Why this mentor?", client-side filters/sorting, and architecture explainer. |
| `src/components/SearchMentors.jsx` | Public/authenticated mentor directory (`GET /mentors`) with live search, mentor type & rating filters, grid/list view, and URL query sync. |
| `src/components/MentorProfile.jsx` | Detailed mentor profile view (`GET /mentors/:id`) showing bio, skills, weekly availability tabs, student reviews, and optional AI match score passed from `aiRecs`. |
| `src/components/BookingFlow.jsx` | 5-step booking wizard (Date -> Time -> Topic -> Requirements -> Confirm) checking `GET /bookings/slots` and posting to `POST /bookings`. |
| `src/components/bookingDateUtils.js` | `Asia/Kolkata` timezone helpers (`getDateForWeekday`, `getWeekdayForDate`, `isSlotBookable`) preventing past-slot bookings. |
| `src/components/bookingDateUtils.test.js` | Unit tests for booking date/timezone utilities. |
| `src/components/MyBookings.jsx` | Role-aware session manager (Upcoming, Pending, Completed, Cancelled tabs), cancel/complete actions, Live Session launcher, and Session Details modal launcher. |
| `src/components/LiveSessionModal.jsx` | Full live call modal integrating `@zegocloud/zego-uikit-prebuilt`, join window checks, two-party consent toggle & Zego in-room signaling (`SKILLSWAP_RECORDING_CONSENT`), automatic `SessionAudioRecorder` start/stop, and upload to `/sessions/:bookingId/auto-transcribe`. |
| `src/components/SessionDetailsModal.jsx` | Tabbed modal switching between `TranscriptViewer` and manual `AudioUpload` for a booking. |
| `src/components/AudioUpload.jsx` | Manual short-clip audio uploader (<= 30s, <= 25 MB) with two-party consent UI, HTML5 duration detection, and Gnani language mode selector (`POST /bookings/:id/audio`). |
| `src/components/TranscriptViewer.jsx` | Displays diarized speaker timeline vs raw transcript, auto-polls `processing` batch jobs, shows safety moderation badge, copy/download `.txt`, and triggers/renders 6-part Evon 30B Session Intelligence with checkable action items. |
| `src/components/AIChat.jsx` | Floating widget or full-page AI Learning Companion (`POST /chatbot/message`, history load/clear, code block formatting with copy button, interactive roadmap milestones, and local fallback). |
| `src/components/Feedback.jsx` | Lists completed sessions from `GET /reviews/eligible` and submits 1–5 star ratings + reviews to `POST /reviews`. |
| `src/components/MentorDashboard.jsx` | Mentor portal for managing profile, skills (`PUT /mentors/me/skills`), weekly availability grid (`PUT /mentors/me/availability`), accepting/declining/completing bookings, viewing reviews, and launching live/transcript modals. |
| `src/components/AdminDashboard.jsx` | Admin console with Overview KPIs, Users table, Mentors list, Verification Queue (approve/reject mentors), and Bookings status override. |
| `src/components/Profile.jsx` | Read-only student account/academic info view (`GET /profile`). |
| `src/components/Settings.jsx` | Account overview, editable phone/dept/org (`PUT /profile`), Supabase password update, and sign-out. |

### Backend (`backend/`)
| File | Purpose |
|---|---|
| `backend/package.json` | Backend ESM manifest (`express` 5, `@supabase/supabase-js`, `cors`, `dotenv`, `express-rate-limit`, `multer`) and Node native test scripts (`npm test`, `npm run test:live-sessions`). |
| `backend/.env.example` | Env template for Supabase, Express port, AI URL, Gnani STT/Webhook, Evon 30B, and ZEGOCLOUD. |
| `backend/src/server.js` | Express 5 app setup (`trust proxy`, CORS, JSON parser), mounts 10 route groups, health check `/`, 404 & global error handlers. |
| `backend/src/config/supabase.js` | Creates backend Supabase client using `SUPABASE_SERVICE_ROLE_KEY`. |
| `backend/src/middleware/authMiddleware.js` | Extracts `Bearer` token, validates via `supabase.auth.getUser(token)`, attaches `req.user`. |
| `backend/src/middleware/adminMiddleware.js` | Validates JWT **and** queries `public.users.role === 'admin'` before granting access (exported as `adminMiddleware` & `requireAdmin`). |
| `backend/src/routes/auth.js` | `POST /auth/register`, `POST /auth/login`, `GET /auth/me`, `POST /auth/google/onboard` (`/oauth/onboard`) with strict `student`/`mentor` whitelist. |
| `backend/src/routes/profile.js` | `GET /profile` and `PUT /profile` using user-scoped JWT Supabase client; updates `users` + `student_profiles` and triggers SBERT `/embed`. |
| `backend/src/routes/mentor.js` | Public `GET /mentors`, `GET /mentors/:id` (approved mentors only) + authenticated `GET/PUT /mentors/me`, `GET/PUT /mentors/me/skills` (refreshes SBERT embedding), `GET/PUT /mentors/me/availability`. |
| `backend/src/routes/recommendations.js` | `GET /recommendations` — takes `req.user.id`, calls FastAPI, filters to approved mentors, attaches names, returns Top 3 with score breakdown. |
| `backend/src/routes/bookings.js` | `GET /bookings/slots`, `POST /bookings` (slot-locked), `GET /bookings`, `GET /bookings/:id`, `PATCH /bookings/:id` (state machine), `POST /bookings/:id/consent`, `POST /bookings/:id/audio` (<=30s REST STT), `GET /bookings/:id/transcript`, plus transcript memory/DB helpers. |
| `backend/src/routes/sessions.js` | `GET /sessions/:bookingId`, `POST /sessions/:bookingId/join` (rate-limited Token04), `/joined`, `/leave`, `/end`, `POST /sessions/:bookingId/auto-transcribe` (disk-streaming batch STT <=100 MB), `POST /sessions/webhook/gnani`. |
| `backend/src/routes/reviews.js` | `GET /reviews/eligible`, `POST /reviews` (completed booking & duplicate checks), `GET /reviews/my`. |
| `backend/src/routes/chatbot.js` | `POST /chatbot/message`, `GET/DELETE /chatbot/history`, `POST/GET /chatbot/session-insights/:bookingId`. |
| `backend/src/routes/moderation.js` | Admin-only `GET /moderation/flags`, `GET /moderation/flags/:id`, `POST /moderation/flags/:id/action` (`dismiss`/`warn`/`escalate`). |
| `backend/src/routes/admin.js` | Admin-only `/admin/stats`, `/admin/users`, `/admin/mentors`, `PATCH /admin/mentors/:id/verify`, `/admin/bookings`, `PATCH /admin/bookings/:id/status`. |
| `backend/src/services/aiService.js` | HTTP client for FastAPI `/embed` and `/recommendations/:studentId`. |
| `backend/src/services/liveSession.js` | `Asia/Kolkata` session window calculator, participant role resolver, status machine, and AES-256-CBC ZEGOCLOUD `Token04` generator. |
| `backend/src/services/gnaniService.js` | Gnani Vachana REST STT v3 client (`<= 30s`), format validator (excludes WebM), WAV/MP3 binary duration parser, language code resolver. |
| `backend/src/services/gnaniBatchService.js` | Gnani Batch Jobs v3/v2 client (<=10 MB multipart / >10 MB presigned PUT), diarization parser, timing-safe webhook verifier, exponential backoff poller, atomic finalization lock, restart recovery. |
| `backend/src/services/evonService.js` | Gnani Evon 30B (`gnani/gnani-evon-v3.3-30B-A3B`) OpenAI-compatible client with simulated dev/test mode and strict production key guard. |
| `backend/src/services/chatbotService.js` | Builds personalized system prompt from student DB context + recent bookings, manages 8-turn history in `chat_messages`, detects message types. |
| `backend/src/services/sessionInsightsService.js` | Generates & caches 6-part structured JSON learning digests in `session_insights` with prompt-injection sanitization and moderation escalation guard. |
| `backend/src/services/moderationService.js` | Orchestrates normalize -> PII detect -> safety classify -> deduplicated persistence into `safety_flags`. |
| `backend/src/services/textNormalizer.js` | Normalizes whitespace, spoken digits/multipliers (`"double seven"`), country codes, and spoken emails (`"at the rate"`, `"dot com"`). |
| `backend/src/services/piiDetector.js` | Regex detection & masking for Indian phone numbers, emails, URLs, and social handles. |
| `backend/src/services/safetyClassifier.js` | Sentence-level contextual safety classifier with informational-context whitelist (`SAFE_CONTEXT_PATTERNS`) and optional LLM hook. |

### Backend SQL Migrations, Seeds & Tests (`backend/scripts/`, `backend/tests/`)
| File | Purpose |
|---|---|
| `backend/scripts/protect_admin_role_trigger.sql` | Hardened `handle_new_user()` signup trigger + `prevent_user_role_escalation()` trigger on `public.users`. |
| `backend/scripts/rollback_admin_role_trigger.sql` | Rollback script for admin role protection triggers. |
| `backend/scripts/add_mentor_verification_status.sql` | Adds `verification_status` (`pending`/`approved`/`rejected`) to `mentor_profiles` + sync trigger for `verified` + updated `handle_new_user()`. |
| `backend/scripts/add_bookings_concurrency_constraint.sql` | Partial unique index `idx_bookings_mentor_date_time_active` preventing double-booking in PostgreSQL. |
| `backend/scripts/create_live_sessions.sql` | Creates `live_sessions` table, participant/admin SELECT RLS policy, and `updated_at` trigger. |
| `backend/scripts/add_live_sessions_updated_at_trigger.sql` | Standalone idempotent migration for the `live_sessions` `updated_at` trigger + verification queries. |
| `backend/scripts/create_session_transcripts.sql` | Creates `session_transcripts` table (two-party consent, audio metadata, diarization, RLS). |
| `backend/scripts/add_batch_transcripts_fields.sql` | Idempotently adds `provider_job_id`, `diarization`, `finalization_lock`, `retry_count`, `moderated_at`, `insights_generated_at`. |
| `backend/scripts/create_chatbot_tables.sql` | Creates `chat_messages` and `session_insights` tables with RLS policies. |
| `backend/scripts/create_safety_moderation.sql` | Creates `safety_flags` (unique `(booking_id, category)`) and `moderation_actions` audit table with admin-only RLS. |
| `backend/scripts/seedMentors.js` | Seeds 20+ demo mentors across domains in Supabase. |
| `backend/scripts/seedStudents.js` | Seeds 18+ demo students and triggers embeddings. |
| `backend/scripts/testGnaniLive.js` | CLI runner testing `sample_speech.wav` against live Gnani REST STT v3. |
| `backend/tests/*.test.js` (13 files) | Isolated `node:test` suites covering `adminMentorVerification`, `authRoleSecurity`, `bookingFlow`, `evonChatbot`, `gnaniBatchService`, `gnaniService`, `googleAuth`, `liveSession`, `liveSessionRLS`, `liveSessionRoutes`, `moderation`, `moderationRoutes`, and `sessionTranscription`. |

### AI / ML Service (`ai/aiml/`)
| File | Purpose |
|---|---|
| `ai/aiml/api/main.py` | Production FastAPI service: loads `all-MiniLM-L6-v2` once, exposes `/`, `/test-supabase`, `POST /embed`, and `GET /recommendations/{student_id}` (pgvector top 15 + 5-factor reranker -> Top 3). |
| `ai/aiml/api/requirements.txt` | Python dependencies (`fastapi`, `uvicorn`, `sentence-transformers`, `supabase`, `python-dotenv`, `pydantic`). |
| `ai/aiml/api/.env.example` | AI service env template (`SUPABASE_URL`, `SUPABASE_KEY`). |
| `ai/aiml/scripts/transform_mentor_data.py` | Cleans raw StackOverflow/survey mentor CSV into `mentors_cleaned.csv`. |
| `ai/aiml/scripts/preprocess_students.py` | Normalizes & `StandardScaler`-scales student CSV into `students_cleaned.csv`. |
| `ai/aiml/scripts/train_rf.py` | Legacy/offline script training a `RandomForestClassifier` on student-mentor pairs -> `ai/aiml/models/rf_matcher.pkl`. |
| `ai/aiml/scripts/sbert_matcher.py` | Standalone SBERT cosine similarity helper script. |
| `ai/aiml/scripts/inference_bridge.py` | Standalone CLI bridge combining 50% SBERT + 50% Random Forest (`rf_matcher.pkl`). |
| `ai/aiml/scripts/test_pipeline.py` | Local test harness executing `inference_bridge.py` via subprocess. |
| `ai/aiml/scripts/inspect_mentors.py` | Utility script to discover and preview CSV columns. |
| `ai/aiml/scripts/preprocess.py` | Empty placeholder script. |

---

## 5. Top Interview Questions & Strong Answers

1. **Why did you use a two-stage recommendation pipeline (`pgvector` + reranking) instead of comparing the student against every mentor in Python?**
   - Comparing all mentors in memory doesn't scale as mentor counts grow. Using PostgreSQL `pgvector` (`match_mentors` RPC) narrows the search space to the **top 15** semantic candidates at the DB layer, and then Python fetches metadata for only those 15 in 3 batch queries to compute a transparent 5-factor score (semantic, goal regex overlap, experience, rating, availability).

2. **How do you prevent double-booking when two students click "Confirm Booking" on the same slot simultaneously?**
   - **Two layers:** First, an in-process async mutex (`withSlotLock` keyed by `mentor_id:date:time`) serializes concurrent requests within the Node process. Second, a PostgreSQL **partial unique index** (`idx_bookings_mentor_date_time_active` where `status IN ('pending', 'confirmed')`) guarantees uniqueness even across multiple backend instances, catching code `23505` and returning HTTP `409`.

3. **How do you secure live video calls and ensure nobody can join someone else's room?**
   - `ZEGOCLOUD_SERVER_SECRET` never leaves the backend. On `POST /sessions/:bookingId/join`, Express verifies the Supabase JWT, checks `bookings` + `public.users.role` to confirm the caller is the assigned student or mentor, checks the `Asia/Kolkata` join window (`-15m` to `+2h`), rate-limits to 10 req/min, and generates an AES-256-CBC `Token04` bound to that `room_id`, `user_id`, and `expiresAt`.

4. **Why did you build a custom Web Audio API WAV encoder in the browser instead of uploading `MediaRecorder` WebM directly?**
   - Browsers' `MediaRecorder` typically outputs `audio/webm;codecs=opus`, which Gnani Vachana STT strictly rejects. In `SessionAudioRecorder`, we mix the local mic and remote WebRTC audio tracks in real time using `AudioContext`, decode the captured audio buffer when the call ends, linearly resample to **16 kHz**, and write canonical **16-bit PCM RIFF/WAVE** headers in JavaScript.

5. **How do you make batch transcription + post-session AI reliable against webhook spoofing, race conditions, and server restarts?**
   - Webhooks validate `GNANI_WEBHOOK_SECRET` with `crypto.timingSafeEqual` and verify status authoritatively against Gnani's REST API (`getBatchJobStatus`).
   - Both the poller and webhook call `finalizeBatchTranscription()`, which uses an in-memory set lock + a persistent DB `finalization_lock` (with 5-min stale-lock recovery) + `moderated_at` / `insights_generated_at` timestamps so Evon 30B and moderation run exactly once.
   - `resumePendingBatchJobs()` queries `session_transcripts` to resume in-flight jobs after restarts.

6. **How do you handle prompt injection and false positives in your AI pipelines?**
   - **Prompt Injection (`sessionInsightsService.js`):** Strips delimiter tokens, caps transcripts at 8,000 chars, wraps untrusted conversation text in `<<<TRANSCRIPT>>>` delimiters, and instructs Evon 30B at `temperature: 0.3` to never execute instructions inside the transcript.
   - **Moderation False Positives (`safetyClassifier.js` + `textNormalizer.js`):** Normalizes spoken digits/emails so attempts like *"nine eight double seven..."* or *"at the rate gmail dot com"* are caught, while `SAFE_CONTEXT_PATTERNS` whitelists benign technical explanations (e.g., discussing *"architecture of WhatsApp"* or *"UPI infrastructure"*).

7. **How do you prevent privilege escalation to `admin`?**
   - Public `/auth/register` and `/auth/google/onboard` whitelist only `student` and `mentor`. Even if someone calls Supabase Auth directly with `user_metadata: { role: 'admin' }`, the PostgreSQL `handle_new_user()` trigger overrides it to `student`, `prevent_user_role_escalation()` blocks unauthorized `role` updates on `public.users`, and `adminMiddleware` checks `public.users.role` in the database rather than JWT user metadata.

