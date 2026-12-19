# MarketPilot — Build Log

**How I built a voice-powered business assistant for market traders by directing an AI agent — including every test, mistake, and fix.**

- **Project:** MarketPilot — voice-first bookkeeping for Nigerian market traders
- **Event:** Kwara AI Summit 2.0 AI Hackathon (Build track), 18–19 December 2026, Ilorin Innovation Hub
- **Builder:** solo participant (individual entry)
- **AI agent:** Arena.ai Agent Mode (agentic coding assistant with workspace, test and deploy tooling)
- **Stack:** Python · Streamlit · SQLite · pandas · AssemblyAI (speech-to-text) · python-dotenv · VS Code · Cloudflare Tunnel (phone testing)

> Disclosure: this log was itself drafted with the agent and reviewed by me. The collaboration is the method.

---

## 0. At a glance

| Phase | What happened | Verification |
|---|---|---|
| 1. Direction | Wrote requirements + hard constraints for the agent | Requirements checklist |
| 2. First build | Assistant addon: voice → intent → draft → record | 40 → 55 automated tests |
| 3. Phone testing | Real phone use via tunnel; 7 screenshots of ASR failures | New robustness layer; 72 tests |
| 4. P1 engine | Cost tracking, profit, expenses, product creation, damage — built as ONE package | 125 tests (2 failed first — fixed) |
| 5. Live acceptance | I tested on my own real database | **Found a bug 125 tests missed** |
| 6. Diagnosis & fix | Schema-tolerant product creation + visible errors + damage report | 135 tests, all green |
| 7. Second review | Safety patcher failed on my app's architecture — caught, diagnosed, rebuilt native | 11 executable smoke tests |
| 8. Status | Features live on my machine with real transactions | 135 + 11 checks green |

---

## 1. The problem

Small market traders in Ilorin (Baboko, Mandate, Oja-Oba markets) sell daily but cannot answer basic questions about their own businesses: *Did I actually make a profit? Who is owing me? What did I spend? What spoiled?* Existing tools assume typing, English, and accounting literacy. My goal: **a business assistant you talk to in market language — it records the transaction, updates stock and debts, and tells you your real profit.**

I already had a working prototype (Streamlit + SQLite + AssemblyAI voice) from earlier work. The hackathon job was to make it genuinely intelligent and trustworthy.

---

## 2. How I directed the agent (my working rules)

From day one I set explicit operating rules, and corrected the agent whenever it drifted:

1. **"The AI agent should be the brainbox, not merely a transcription layer."** — the agent must understand intent, products, quantities, prices, customers, payment status; not just convert speech to text.
2. **Keep what works.** The existing dashboard, sales, inventory, low-stock and debtors pages must survive. *"User already has the existing app, database and voice code in place; do not rebuild."*
3. **Local-first, no paid LLM in the transaction path.** After trying a Gemini toggle I told it plainly: *"remove the gemini toggle it is not needed."* Interpretation must work without an LLM call so each transaction costs ₦0 — tool fees must not eat the trader's margin.
4. **API keys out of the UI, into `.env`.**
5. **Dates on everything** — *"the dates is important"* — every sale, purchase, expense, repayment and adjustment is timestamped.
6. **Voice must respond immediately** when recording stops. **Typed text must send with Enter.**
7. **Verify everything before delivering** — *"instead of doing it one after the other lets make sure our agent checks everything in this P1 too."* No feature ships until the agent has tested it.
8. **Records must be visible, not just applied** — when I couldn't find where expenses went: *"i dont see where expenses are saved to"* and *"the eggs that got damaged, where is it recorded?? it only reflect in the inventory."* Every action must be retrievable in reports/history/pages.
9. **Commands must be copy-paste safe** for my terminal (plain filenames — markdown link markup broke my installs).

---

## 3. Phase-by-phase log

### Phase 2 — First working assistant (earlier sessions, before the summit)

**I asked:** build a central assistant module that takes a voice message, interprets it, shows me a review draft, and only saves when I confirm.

**The agent built** `pilot.py` + a one-time installer that patched my existing app (backing up `app.py` first), moved API keys to `.env`, added a proper greeting, and wired voice → AssemblyAI → interpretation → **editable draft → confirm → save**.

**Design decision (agent, accepted after I rejected the alternative):** an earlier attempt at a follow-up question conversation ("How many?", "At what price?") was abandoned as fragile. The draft-with-editable-numbers form is more reliable and gives me control — *"Your draft is ready below. Please check the details — nothing has been saved yet."* Nothing saves without my confirmation, and double-submission is blocked.

**Tests:** automated suite grew 40 → 55 checks (parser, sales/credit/repayments, reports, error paths).

### Phase 3 — Real phone testing → speech robustness (earlier sessions, before the summit)

**I tested like a real user:** exposed the app to my phone through a Cloudflare tunnel and spoke transactions naturally. I sent the agent **7 screenshots** of what actually happened.

**What broke:** phone ASR mangles market speech — fragments like *"And I sold 3 bags of rice at 25,000 each"* (continuation of a previous message), amounts with commas, doubled words, and pure gibberish (*"Who is Oimi?", "Winds, Owyhee!"*).

**The agent fixed** a robustness layer: number normalisation, Levenshtein-based fuzzy product matching ("eggs"/"egg", "indomie"/"indomi"), unit handling (crate/carton/bag/piece), continuation fragments, and money parsing with commas. Honest boundary set: unfixable gibberish gets a friendly "say that again?" instead of a wrong transaction.

**Tests:** 72 checks green, including a voice-robustness section driven by my real screenshots.

### Phase 4 — The P1 business engine, as one package (delivered 18 Dec, day 1)

**I asked for six features as ONE package** (not one by one): cost tracking on purchases, profit calculation, expense management, net-profit report, new-product creation, and damaged/lost stock handling.

**The agent built** a rewritten engine + a 125-check test suite covering every feature and every routing rule (what text means "sale" vs "restock" vs "expense" vs "damage report").

**Test run #1 — 2 FAILURES + 1 CRASH (this is the process working):**

| Failure | Root cause | Fix |
|---|---|---|
| Moving average cost came out ₦4,476.19, expected ₦5,000 | Agent used a stock-weighted formula that counted unknown-cost opening stock at the first known price | Recomputed average **from recorded purchases only**: `SUM(qty×unit_cost)/SUM(qty)` — "average of what you paid". 5@₦4,000 + 5@₦6,000 = ₦5,000 ✅ |
| Cost snapshot attached to wrong sale | Test data ordering vs. commit order | Fixed snapshot timing at commit |
| Crash formatting money from the database (`4476.190476…`) | Amount formatter rejected real stored floats | Separate formatter for stored values vs. user input |

Also caught honestly: **one "failure" was my test being wrong, not the engine** — the damage report said "Total 10 item(s) lost" and my test expected 7 because it forgot a third recorded loss. The engine was right; I fixed the test.

**Test run #2: ALL 125 TESTS PASSED.** Delivered with an install script and a 10-minute acceptance checklist for me to run on live data.

### Phase 5 — My live acceptance test (18 Dec, 21:00–22:03) — the bug that mattered

I ran the checklist against **my real database** with real market items:

| # | Test | Result |
|---|---|---|
| 1 | Restock with cost: "bought 7 crates of eggs at 4000 each" | ✅ `PURCHASE · Eggs +7 · cost ₦4,000.00 each` (21:57) |
| 2 | Profit report | ✅ Revenue ₦23,000 · Gross ₦23,000 + honest note *"3 sale(s) have no recorded cost"* (older sales predate cost tracking) |
| 3 | Expense: "I spent 3000 on transport" | ✅ `EXPENSE · transport · ₦3,000.00` (22:02) |
| 4 | Damage: "5 crates of eggs got damaged" | ✅ `ADJUST · Eggs −5 · damaged`, stock 28 → 23 (22:03) |
| 5 | Transaction history | ✅ newest-first with SALE / PURCHASE / REPAYMENT / EXPENSE / ADJUST |
| 6 | **Create product: "I bought 20 cartons of Indomie at 8000 each and sell at 9500"** | ❌ **Draft previewed perfectly… then "Check your records before retrying."** |

**This is the receipt that proves the process:** 125 automated tests passed in the agent's sandbox, and the feature still failed on my machine. **My testing caught what the tests could not.**

### Phase 6 — Diagnosis, fix, and new visibility (18 Dec, 22:03 →)

**I reported** the failure with screenshots and exact times. What I fixed/decided myself here: reproduced it twice (₦3,500 and ₦8,100 drafts) to prove it was systematic, not my typing.

**The agent debugged:** the generic error message was hiding the real exception. Root cause: the `INSERT INTO products` assumed my fixed sandbox schema — my real database has extra required columns. Both the code and the error handling were wrong: silent failure.

**Fixes:**
1. **Schema-tolerant inserts** — the code now reads the live table structure (`PRAGMA table_info`) and adapts, filling unknown required columns sensibly. Tested against a deliberately awkward second schema.
2. **Visible errors** — failures now show a `Detail:` line with the real reason. Rule learned: if a record must be visible, so must an error.
3. **Damage query** — *"what got damaged today?"* now returns a loss report (items, reasons, total, estimated ₦ value at average cost), while "5 crates of eggs got damaged" still records a transaction (regression-guarded).

**Test suite: 135/135 green.** I retested live: **"it now works"** — Indomie saved with cost ₦8,000, selling ₦9,500, profit ₦1,500 per carton, visible in stock and profit reports.

### Phase 7 — "What did we get wrong?" (18 Dec, 22:14 →)

**I pushed again on visibility:** *"the expenses table is nowhere to be found in our app, and the damaged stock are nowhere to be found."* The records existed in the database and reports — but there were no dedicated **pages**. My decision: the app itself must show them.

**The agent built** a safety patcher (backup → patch → syntax check → auto-restore on failure), validated it against three mock app styles (25 checks — it caught and fixed its own bug during testing and restored the backup automatically).

**Then the patcher failed on my real app — and its safety net worked:** my `app.py` selects pages through a Python dictionary (`{...}[page]()`), but the patcher had guessed `if/elif` page-switching, couldn't detect my menu variable, and **aborted leaving my file untouched.**

**What I fixed myself:** I recognised the mismatch, pasted my exact `app.py` to the agent and asked *"what did we get wrong."* The agent diagnosed its own wrong assumption and rebuilt the addition **natively in my code style** (dictionary dispatch, `money()` helper) — verified with 11 executable smoke tests (expense saved → visible in table + total; damage recorded → stock 10 → 7; my Dashboard and Debtors pages untouched and running).

---

## 4. The mistakes — full list, no hiding

| # | Mistake | Who caught it | Fix |
|---|---|---|---|
| 1 | Moving-average formula counted unknown-cost stock → wrong profit | Agent's test suite (run #1) | Recompute from costed purchases |
| 2 | Money formatter crashed on real DB floats | Agent's test suite | Split input vs. stored-value formatting |
| 3 | One test expectation was itself wrong (10 losses, not 7) | Agent, on review of output | Fixed the test, not the engine |
| 4 | **Product creation failed on the real database (125 tests passed anyway)** | **Me — live acceptance test** | Schema-tolerant inserts |
| 5 | Generic error message hid root cause | Me (unusable error) | `Detail:` line on every failure |
| 6 | Records "disappeared" into the database with no page | Me ("nowhere to be found") | Expenses + Damages pages |
| 7 | Patcher assumed `if/elif` architecture; my app uses dict dispatch | **Me — "what did we get wrong"** | Patcher aborted safely; native rebuild in my architecture |
| 8 | Patcher's own bracket bug during development | Agent's mock-app tests + auto-restore | Off-by-one fixed before delivery |

Every mistake was caught by *someone* — and the two that mattered most (4 and 7) were caught by **human testing of the agent's work**. That is the collaboration.

## 5. Verification culture

- **Automated regression suite** — `python test_pilot.py` → 135 checks (parsing, routing, reports, schema tolerance, regressions). Any fix must keep it green.
- **Executable smoke tests for UI changes** — `python test_app.py` → 11 checks that run the real app code against a live database.
- **Acceptance checklists** — short scripts of real market sentences for me to run on my own data after every delivery.
- **Safety by default** — installers back up files first and auto-restore if validation fails.

## 6. What I decided and fixed myself

- Product scope and priority (business engine first, then visibility, then polish)
- "No Gemini / local-first" — cost design for real traders
- Draft-before-save trust flow (rejected the agent's first conversational alternative)
- "Records must be visible" principle — pushed twice (reports, then pages)
- Phone-tunnel testing plan and the 7-screenshot evidence round
- Live acceptance testing that found the schema bug
- Diagnosing the patcher mismatch and demanding a native rebuild

## 7. Tools used (as required by the rules)

Arena.ai Agent Mode (AI coding agent) · Python · Streamlit · SQLite · pandas · AssemblyAI public API (speech-to-text) · python-dotenv · Cloudflare Tunnel · VS Code · Windows. All code original or open-source libraries; nothing copied from other projects.

**Timeline disclosure (honesty first):** MarketPilot's base app was my own earlier personal project. The agent collaboration in Phases 2–3 took place in the sessions before the summit as planning and groundwork. The business engine, live-acceptance fixes, dedicated pages and the submission package (Phases 4–8) were built during the hackathon. I will confirm this framing with the mentors at the briefing.

## 8. Where it stands at submission

Working prototype on my machine, verified with real transactions: voice/typed sales with cost snapshots, purchase cost tracking, moving-average profit reports, expenses, damaged/lost stock with valuation, debtors + repayments, transaction history, dedicated Expenses and Damages pages, and a schema-adaptive engine. Next scope (during the hackathon window): demo dataset (`seed.py`), 2-minute demo video, slides, Pidgin phrases, demo script for the Main Hall.

---

## Addendum — rounds after the first submission draft (18–19 Dec 2026)

### Round 5 — P2: the assistant that asks (items 10–14)
Multi-item messages, follow-up questions (cost / price / pack), unit conversion (selling pieces
from a crate), debt due dates and reminders, friendlier replies. Design decisions: `_asked`
markers so a skipped question is never re-asked; pending drafts carry an exact timestamp so
preview and commit can never disagree; asking is non-destructive — a bad answer keeps the
question alive. Tests grew to 197. I delivered green.

### Round 6 — my live acceptance testing broke it (the point of testing)
I drove the real app on my own database with real market speech. Four failures the tests missed:
1. `No item with that key` crash — my real `products` table has no `unit` column; every test
   schema had one. Lesson burned in: always test against the user's actual schema shape.
2. Natural cost answers ("each crate cost #4000", "#4000 each") were rejected — the answer
   parser only accepted bare digits.
3. A stray trailing quote in a multi-item sale killed the whole message — normalisation now
   strips quotes and stray marks.
4. A failed answer cancelled the pending question — the engine now keeps the question alive.
Fixed, plus 8 regression tests (205 total). My own sandbox schema had fooled my own tests.

### Round 7 — midnight, Windows, and phones
- The test suite hard-coded 18 Dec and read the real clock — it broke at 00:00 on submission
  day. The engine now has a single time source and the tests freeze the clock: date-proof forever.
- Windows reads text as cp1252 by default: the test runner crashed reading `pilot.py` (₦, ⚠).
  Fixed with explicit UTF-8 and verified under a hostile locale.
- My test files hard-coded my sandbox path (`/home/user/app.py`) — they crashed on my laptop.
  All paths now resolve relative to the test file itself.
- Phone testing found three more: word-numbers ("four thousand") unparseable; "I bought X for A
  and I will sell for B" swallowed the sell-clause into the product name; the banner scrolled
  under Streamlit's translucent top bar on phones. All fixed, 16 new regression tests (222 total).
- One CSS edit reported success but did not stick — caught later by my own grep. Rule added:
  verify every edit by re-reading the file; never trust a success message alone.

### Round 8 — deployment prep
Daily auto-backup (keeps 7), Business Dashboard with charts, mobile-friendly UI, one-click
launcher, cloud tunnel for phones, and a demo seeder (`seed.py`, plus auto-seed when the
database is empty) so the free host can never show an empty app. Privacy sweep: this
repository contains sample data only — no `.env`, no real database.

Tests at submission time: 222 engine checks + 14 app checks — all green in the sandbox and
on my laptop.
