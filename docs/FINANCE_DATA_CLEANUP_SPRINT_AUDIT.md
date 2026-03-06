# Finance Data Cleanup Sprint -- Codebase Audit

**Date:** 2026-03-06
**Sprint Goal:** Refocus finance_lead_radar on "Finance Data Cleanup / ERP Cleanup" outbound prospecting

---

## 1. Target Signals & Where They Enter the Pipeline

The 5 target signals for this sprint and their current pipeline entry points:

### Signal 1: RESTATEMENT (Financial Restatement / 10-K/A Filing)
- **Current collector:** `collectors/sec_edgar.py` -> `_collect_restatements()` searches EDGAR for `10-K/A` filings
- **Trigger type:** `restatement`
- **Signal type:** `RESTATEMENT` (weight: 28)
- **Decay:** 60 days
- **Status:** WORKING. Produces ~22 filings per run after SPAC filtering. Strong signal -- a restatement proves the data was wrong.
- **Sprint action:** KEEP, boost weight. Add explainability text to payload.

### Signal 2: AUDIT_CHANGE (Auditor Change / 8-K Item 4.01)
- **Current collector:** `collectors/sec_edgar.py` -> `_collect_auditor_changes()` searches EDGAR for `8-K` with query "auditor change OR Item 4.01"
- **Also:** `collectors/job_classifier.py` searches Google News for "changed auditors" / "audit firm transition" -> `accounting_firm_change` trigger
- **Trigger types:** `audit_change` (SEC), `accounting_firm_change` (news)
- **Signal types:** `AUDIT_CHANGE` (weight: 20), `ACCOUNTING_FIRM_CHANGE` (weight: 20)
- **Decay:** 60 days / 90 days
- **Status:** WORKING. Two separate collectors producing overlapping but complementary data. SEC gives official filings, news gives narrative context.
- **Sprint action:** KEEP both. Consider merging into single signal type or boosting combined weight.

### Signal 3: ERP_MIGRATION (ERP System Change)
- **Current collector:** `collectors/news_pr.py` -> Google News RSS for "implementing NetSuite", "migrating to SAP", "ERP migration", "replacing QuickBooks", etc.
- **Also:** `collectors/competitive_intel.py` -> searches for "evaluating ERP", "ERP selection", "ERP RFP" -> `erp_migration` trigger
- **Also:** `collectors/competitive_intel.py` -> searches for QuickBooks/Sage/Viewpoint frustration -> `competitor_frustration` trigger (related but separate)
- **Trigger type:** `erp_migration`
- **Signal type:** `ERP_MIGRATION` (weight: 18)
- **Decay:** 120 days
- **Status:** WORKING but weight is too low for this sprint's focus. An ERP migration = guaranteed data cleanup need.
- **Sprint action:** BOOST weight significantly (18 -> 30+). This is the #1 indicator of data cleanup pain.

### Signal 4: Finance Leadership Hiring (CFO/Controller/Finance Exec)
- **Current collectors:**
  - `collectors/job_posts_stub.py` -> reads CSV inbox, classifies by title keywords -> `cfo_hire`, `controller_hire`, `finance_exec_hire`
  - `collectors/job_classifier.py` -> reads same CSVs + Google News for "CFO departure", "interim CFO" -> `cfo_departure`
  - `collectors/job_classifier.py` -> Google News for "accounting firm changes" -> `accounting_firm_change`
- **Signal types:** `CFO_HIRE` (30), `CONTROLLER_HIRE` (25), `FINANCE_EXEC_HIRE` (22), `CFO_DEPARTURE` (32)
- **Decay:** 90 days (hires), 60 days (departure)
- **Status:** WORKING. Multiple entry points, good coverage. CFO transitions = data cleanup mandate.
- **Sprint action:** KEEP all. Group under "finance_leadership_change" for pain score calculation.

### Signal 5: Acquisition / PE / Merger Activity
- **Current collectors:**
  - `collectors/funding.py` -> Google News + Crunchbase for PE acquisitions, funding rounds -> `pe_acquisition`, `funding_round`, `growth_funding`
  - `collectors/news_pr.py` -> Google News for "acquisition of", "merger with" -> `ma_activity`
- **Signal types:** `PE_ACQUISITION` (22), `M_AND_A_ACTIVITY` (25), `FUNDING_ROUND` (20), `GROWTH_FUNDING` (25)
- **Decay:** 90-120 days
- **Status:** WORKING. Good coverage. M&A = forced data integration = cleanup pain.
- **Sprint action:** KEEP. Boost PE_ACQUISITION and M_AND_A_ACTIVITY weights as they directly drive data cleanup needs.

---

## 2. Collector Assessment: Help or Hurt?

| Collector | Stages | Helps Sprint? | Action |
|-----------|--------|---------------|--------|
| `sec_edgar.py` | S-1, 10-K/A, 8-K | **YES** -- restatement + auditor change are core signals | KEEP, tune weights |
| `news_pr.py` | ERP, expansion, headcount, M&A | **YES** -- ERP migration + M&A are core signals | KEEP, deprioritize expansion/headcount |
| `job_classifier.py` | construction, data quality, compliance, CFO departure, accounting firm change | **YES** -- CFO departure + accounting firm change are core | KEEP |
| `job_posts_stub.py` | CFO hire, controller hire, finance exec hire | **YES** -- finance leadership hiring is core | KEEP |
| `funding.py` | funding rounds, growth funding, PE acquisition | **YES** -- PE acquisition is core | KEEP |
| `competitive_intel.py` | competitor frustration, ERP evaluation | **PARTIAL** -- ERP evaluation helps, competitor frustration is supplementary | KEEP but deprioritize frustration signals |
| `filing_monitor.py` | late filing, material weakness, compliance issue | **SUPPLEMENTARY** -- material weakness helps, others are noise for this sprint | KEEP but lower weights for non-core signals |
| `linkedin_stub.py` | LinkedIn CSV import | **YES** -- provides contacts for outreach | KEEP |
| `linkedin_enrichment.py` | contact enrichment via Proxycurl/RocketReach | **YES** -- enriches contacts | KEEP |
| `apollo_enrichment.py` | firmographic enrichment | **YES** -- enriches company data | KEEP |
| `email_finder.py` | email discovery | **YES** -- needed for outreach | KEEP |
| `visitor_intent.py` | website visitors | **LOW VALUE** for this sprint (requires API key) | KEEP but no changes |
| `tech_stack.py` | finance software detection | **LOW VALUE** -- no output in last run | KEEP but no changes |

---

## 3. Weak Signals to Deprioritize

These signals are currently weighted but are noise for the "data cleanup" focus:

| Signal | Current Weight | Sprint Action | Reason |
|--------|---------------|---------------|--------|
| `EXPANSION_ANNOUNCED` | 12 | Lower to 5 | Expansion doesn't indicate data problems |
| `HEADCOUNT_GROWTH` | 15 | Lower to 5 | Growth alone doesn't signal cleanup need |
| `WEBSITE_VISITOR` | 10 | Keep at 10 | Low weight already |
| `HIGH_INTENT_VISITOR` | 30 | Lower to 15 | High intent but not data-cleanup-specific |
| `CONSTRUCTION_COMPANY` | 20 | Keep at 20 | Industry match is still valuable for ICP |
| `FUNDING_ROUND` | 20 | Lower to 12 | Generic funding != data cleanup |
| `COMPLIANCE_ISSUE` | 20 | Lower to 10 | Tax liens != financial data quality |
| `FRAGMENTED_STACK` | 16 | Keep at 16 | Relevant to data cleanup |
| `LEGACY_TECH` | 18 | Keep at 18 | Relevant to data cleanup |
| `TECH_TRANSITION` | 22 | Keep at 22 | Relevant -- actively switching |

---

## 4. Current Scoring Architecture

### Lead Scoring (`scoring/lead_scoring.py`)
1. **Lookback:** 180 days
2. **Per-signal:** `weight * decay_factor(signal_type, created_at, decay_days, floor=0.1)`
3. **Convergence:** `score *= convergence_multiplier(n_distinct_signal_types, step=0.12, max=1.5)`
4. **Freshness penalty:** If last signal > 60 days ago, multiply by 0.70
5. **Output:** Upserts into `leads` table (score, signal_count, last_signal_date)

### ICP Scoring (`scoring/icp_scoring.py`)
1. Runs AFTER lead_scoring
2. Looks up industry multiplier (construction 2.0x, manufacturing 1.5x, etc.)
3. Looks up size_band multiplier (mid_market 1.4x, enterprise 1.2x, etc.)
4. Final: `score *= industry_mult * size_band_mult`
5. Stores `icp_multiplier` on leads table

### Gaps for Sprint:
- **No "data_cleanup_pain_score"** -- there's no scoring layer that specifically evaluates cleanup-relevant signals
- **No signal combination bonuses** -- e.g. RESTATEMENT + ERP_MIGRATION should score much higher than either alone
- **No explainability** -- no human-readable "why this lead needs data cleanup" text
- **ICP multipliers don't consider company lifecycle** -- a post-acquisition company needs cleanup regardless of industry

---

## 5. Contact Enrichment Pipeline

Current flow:
1. `linkedin_stub.py` -- imports contacts from CSV (source: `linkedin`, confidence: varies)
2. `linkedin_enrichment.py` -- Proxycurl API for company employees, RocketReach for emails, extracts contacts from trigger payloads
3. `apollo_enrichment.py` -- Apollo.io API for firmographics + contacts (requires APOLLO_API_KEY)
4. `email_finder.py` -- Hunter.io + pattern generation for contacts without emails

### Contact targeting for sprint:
- Title priority list in `sequence_engine.py` already targets CFO/COO/CEO/Controller/VP Finance
- Need to add: "VP Data", "Director of IT", "CTO", "Data Manager" -- people who own the data cleanup problem
- Confidence levels: high (verified API), medium (LinkedIn), low (pattern-generated)

---

## 6. Outreach Message Generation

**Location:** `outreach/sequence_engine.py`

### Current flow:
1. Get leads with `status='new'` and `score >= 35` (medium tier threshold)
2. For each lead, pick best contact by title priority
3. Check opt-out list
4. Get signals for template selection (`_pick_template` -- highest-weight signal wins)
5. Format template with `{first_name}` and `{company}` placeholders
6. Store as JSON in `outreach.notes` column

### Existing templates (14 total):
`CFO_HIRE`, `CFO_DEPARTURE`, `RESTATEMENT`, `IPO_FILING`, `ERP_MIGRATION`, `AUDIT_CHANGE`, `PE_ACQUISITION`, `M_AND_A_ACTIVITY`, `CONSTRUCTION_COMPANY`, `COMPETITOR_FRUSTRATION`, `HIGH_INTENT_VISITOR`, `LATE_FILING`, `MATERIAL_WEAKNESS`, `LEGACY_TECH`, `_DEFAULT`

### Gaps for sprint:
- Templates are good but need to be sharpened for "data cleanup" messaging
- No multi-signal template -- if a company has RESTATEMENT + ERP_MIGRATION, the message should reference both
- No "data cleanup pain score" referenced in messages
- Subject lines could be more specific to data cleanup value prop
- Missing template for `ACCOUNTING_FIRM_CHANGE` (mapped to AUDIT_CHANGE currently)

---

## 7. Best Dashboard Page for "Daily Lead List"

### Current pages:
1. **Home / Lead Board** (`dashboard/app.py` -> `main()`) -- ranked table, filters, CSV export
2. **Lead Intelligence** (`pages/1_Lead_Intelligence.py`) -- single company deep-dive
3. **Pipeline Admin** (`pages/2_Pipeline_Admin.py`) -- stage runners, DB health

### Recommendation:
Add a **new page** `pages/3_Daily_Lead_Report.py` that:
- Shows today's outreach-ready leads (scored, with contacts + emails, with pain scores)
- Includes the outreach message preview for each lead
- Provides CSV/HTML export of the daily list
- Shows the "data cleanup pain score" breakdown per lead
- Alternatively, add a "Daily Outreach" tab/section to the existing Home page

The existing Home page's `_build_leads_csv()` function can be extended for the daily report export.

---

## 8. Database Schema Notes

### Key tables:
- `accounts` -- id, name, domain, industry, size_band, hq_city, hq_state
- `contacts` -- account_id, full_name, title, email, linkedin_url, source, confidence
- `triggers` -- account_id, trigger_type, trigger_date, payload_json, source
- `signals` -- account_id, signal_type, weight, source, week_bucket, detail (UNIQUE: account_id + signal_type + week_bucket)
- `leads` -- account_id, score, signal_count, last_signal_date, icp_multiplier, status, intent_summary, confidence_tier, notes
- `outreach` -- contact_id, status, channel, notes (JSON with subject/body/signal_type/lead_score)

### Schema changes needed for sprint:
- `leads.intent_summary` already exists but is never populated -- use this for data cleanup pain explanation
- `leads.confidence_tier` exists but never populated -- can use for pain score confidence
- No schema changes needed -- existing columns support the new features

---

## 9. File Inventory for Sprint Modifications

| File | What Changes |
|------|-------------|
| `config.py` | Reweight signals, add CLEANUP_SIGNAL_TYPES constant |
| `scoring/lead_scoring.py` | No changes (core scoring stays) |
| `scoring/icp_scoring.py` | Add cleanup pain multiplier after ICP |
| `scoring/data_cleanup_scoring.py` | **NEW** -- data_cleanup_pain_score calculator |
| `signals/trigger_signals.py` | No changes needed |
| `outreach/sequence_engine.py` | Sharpen templates, add multi-signal messaging, add data-cleanup-specific titles to priority |
| `digest/weekly_digest.py` | Extend for daily report generation |
| `dashboard/pages/3_Daily_Lead_Report.py` | **NEW** -- daily outreach-ready lead list |
| `dashboard/app.py` | Minor -- add pain score to lead table display |
| `main.py` | Add `data_cleanup_scoring` stage after `icp_scoring` |
| `tests/` | New tests for scoring, report, outreach |

---

## 10. Pipeline Stage Order (Post-Sprint)

```
1.  job_classifier          (collectors)
2.  linkedin_collector      (collectors)
3.  job_posts_collector     (collectors)
4.  sec_edgar_collector     (collectors)
5.  news_pr_collector       (collectors)
6.  funding_collector       (collectors)
7.  competitive_intel       (collectors)
8.  visitor_intent          (collectors)
9.  filing_monitor          (collectors)
10. tech_stack              (collectors)
11. trigger_signals         (signals)
12. lead_scoring            (scoring)
13. icp_scoring             (scoring)
14. data_cleanup_scoring    (scoring) <-- NEW stage
15. linkedin_enrichment     (enrichment)
16. apollo_enrichment       (enrichment)
17. email_finder            (enrichment)
18. weekly_digest           (output)
19. outreach_engine         (output)
```

Total: 19 stages (was 18)
