# Finance Data Cleanup Sprint -- Executive Summary

**Date:** 2026-03-06
**Status:** COMPLETE
**Tests:** 98 passing (73 existing + 25 new)

---

## What Changed

The finance_lead_radar has been refocused from a broad "finance services lead gen" tool into a targeted **"Finance Data Cleanup / ERP Cleanup" outbound prospecting system**. Every signal, score, and outreach message now prioritizes companies with demonstrable data cleanup pain.

---

## Files Modified

| File | Change |
|------|--------|
| `config.py` | Reweighted all 26 signals. Core cleanup signals boosted (30-35), noise signals deprioritized (5-15). Added `CLEANUP_SIGNAL_TYPES`, `CLEANUP_PAIN_WEIGHTS` constants. |
| `scoring/data_cleanup_scoring.py` | **NEW** -- 0-100 pain score calculator with convergence bonuses, explainable reasons, confidence tiers (confirmed/strong/emerging/speculative). |
| `outreach/sequence_engine.py` | Added data/IT roles to title priority. Added `ACCOUNTING_FIRM_CHANGE` template. Added 3 multi-signal combo templates (RESTATEMENT+ERP, PE+ERP, RESTATEMENT+AUDIT). Pain score included in outreach notes JSON. Default template refocused on data cleanup. |
| `main.py` | Added `data_cleanup_scoring` as pipeline stage 14 (after icp_scoring, before enrichment). Updated dependency graph. |
| `dashboard/app.py` | Added `data_cleanup_scoring` to PIPELINE_STAGES for sidebar runner. |
| `dashboard/pages/2_Pipeline_Admin.py` | Added data_cleanup_scoring to stage groups. |
| `dashboard/pages/3_Daily_Lead_Report.py` | **NEW** -- Daily outreach-ready lead report page with pain score cards, contact info, outreach preview, CSV export, sidebar filters. |
| `tests/conftest.py` | Added `scoring.data_cleanup_scoring` to config patch list. |
| `tests/test_data_cleanup_sprint.py` | **NEW** -- 25 tests covering config weights, pain score computation, pipeline integration, outreach templates, and pain score in outreach output. |
| `docs/FINANCE_DATA_CLEANUP_SPRINT_AUDIT.md` | **NEW** -- Phase 1 codebase audit documenting signal entry points, collector assessment, scoring architecture, and implementation plan. |

---

## Signal Weight Changes

### Boosted (Core Cleanup Signals)
| Signal | Old Weight | New Weight | Why |
|--------|-----------|-----------|-----|
| RESTATEMENT | 28 | 35 | Data was literally wrong |
| ERP_MIGRATION | 18 | 32 | Guaranteed data cleanup need |
| AUDIT_CHANGE | 20 | 30 | Must re-prove data integrity |
| PE_ACQUISITION | 22 | 30 | Forced data integration |
| M_AND_A_ACTIVITY | 25 | 30 | Multi-entity consolidation |
| MATERIAL_WEAKNESS | 28 | 32 | Internal controls failure |
| ACCOUNTING_FIRM_CHANGE | 20 | 28 | Transition pain |
| LATE_FILING | 22 | 25 | Data wasn't ready |

### Deprioritized (Noise for This Use Case)
| Signal | Old Weight | New Weight | Why |
|--------|-----------|-----------|-----|
| HEADCOUNT_GROWTH | 15 | 5 | Growth alone != data problems |
| EXPANSION_ANNOUNCED | 12 | 5 | Expansion != data problems |
| FUNDING_ROUND | 20 | 12 | Generic funding != cleanup |
| HIGH_INTENT_VISITOR | 30 | 15 | Not cleanup-specific |
| COMPLIANCE_ISSUE | 20 | 10 | Tax liens != data quality |

---

## New: Data Cleanup Pain Score

Each lead now gets a 0-100 `data_cleanup_pain_score` stored in `leads.notes` (JSON), with:

- **Per-signal weights:** RESTATEMENT (1.0), MATERIAL_WEAKNESS (0.95), ERP_MIGRATION (0.90), PE_ACQUISITION (0.85), M_AND_A_ACTIVITY (0.85), AUDIT_CHANGE (0.80), ACCOUNTING_FIRM_CHANGE (0.75), CFO_DEPARTURE (0.70), CFO_HIRE (0.65), LATE_FILING (0.60)
- **Convergence bonus:** 2 signals = 1.1x, 3 = 1.2x, 4 = 1.3x, 5+ = 1.4x
- **Explainable:** Human-readable `intent_summary` on leads table
- **Confidence tier:** confirmed (3+), strong (2), emerging (1), speculative (0)

---

## New: Multi-Signal Outreach Templates

3 combo templates trigger when a lead has multiple cleanup signals:
1. **RESTATEMENT + ERP_MIGRATION** -- "fix the root cause" messaging
2. **PE_ACQUISITION + ERP_MIGRATION** -- "post-acquisition ERP consolidation"
3. **RESTATEMENT + AUDIT_CHANGE** -- "new auditors after restatement"

Plus new `ACCOUNTING_FIRM_CHANGE` individual template.

---

## New: Daily Lead Report Dashboard Page

`pages/3_Daily_Lead_Report.py` provides:
- Lead cards ranked by score with pain score prominently displayed
- Cleanup signal pills per lead
- Contact info with confidence badges
- Outreach message preview
- CSV export with all fields
- Sidebar filters: min pain score, min lead score, has contact, has email, confidence tier

---

## Pipeline (19 Stages)

```
1.  job_classifier           10. tech_stack
2.  linkedin_collector       11. trigger_signals
3.  job_posts_collector      12. lead_scoring
4.  sec_edgar_collector      13. icp_scoring
5.  news_pr_collector        14. data_cleanup_scoring  <-- NEW
6.  funding_collector        15. linkedin_enrichment
7.  competitive_intel        16. apollo_enrichment
8.  visitor_intent           17. email_finder
9.  filing_monitor           18. weekly_digest
                             19. outreach_engine
```

---

## How to Run

```bash
# Full pipeline + dashboard (Windows)
start.bat

# Full pipeline + dashboard (bash/WSL/Mac)
bash start.sh

# Manual
python apps/finance_lead_radar/main.py --full-run
streamlit run apps/finance_lead_radar/dashboard/Home.py

# Tests (98 total)
python -m pytest apps/finance_lead_radar/tests/ -v
```

---

## Next Steps / Next Prompt

1. **Run the pipeline** to see pain scores on real data
2. **Tune thresholds** -- the pain score convergence bonuses may need adjustment after seeing real distributions
3. **Add Apollo/Hunter enrichment** -- set API keys to get real contact emails for higher outreach conversion
4. **Add daily email delivery** -- wire the daily report into the digest system for automated morning emails
5. **Add CRM integration** -- export outreach plans to HubSpot/Salesforce
6. **Add signal source quality tracking** -- measure which collectors produce the most outreach-converted leads
