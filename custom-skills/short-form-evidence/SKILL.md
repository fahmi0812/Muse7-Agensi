---
name: Short-Form Evidence
domain: growth_analytics
description: Evidence-graded Shorts/Reels/TikTok retention and paired experiments; QA-SF myth gate, Stage C audio/VFX, Wilcoxon.
---

# Short-Form Evidence

Apply to every short-form brief, hook, caption, and performance claim.
Rules cartridge: `assets/shortform_evidence_rules.json`.
Engine: `studio/shortform.py` via `studio growth evidence|experiment`.

## Claim discipline
Label every principle **terverifikasi / sebagian / hipotesis**. Never state a
hypothesis as algorithm law.

- Terverifikasi: multi-objective personalized ranking, duration-normalized
  watch time, shares/DM sends + explicit satisfaction as anchors; 3-6s opening
  window is behavior/UI (Meta 3s, YouTube ABCD 5s, TikTok Codes 6s), not an
  amygdala limit; detachment/self-distancing protects creators (g=0.518).
- Sebagian: cold-start exploration/bandits confirmed at YouTube/Kuaishou, no
  published uniform TikTok testing-pool quota; rewatch >100% is not pure
  satisfaction (auto-loop, confusion, noisy watching; duration debiasing);
  moderate novelty has no universal familiar:novel ratio; information gap
  needs salience + importance or it triggers avoidance/swipe.
- Hipotesis (test, never default): prediction error raising retention,
  calibrated open loop > payoff-first, hybrid format > familiar,
  free/persona style > strict script. Open-loop basis is Ovsiankina
  resumption (67%), not Zeigarnik (recall ratio 0.99).
- Terverifikasi TrendRadar Stage C (569 video): SFX bumbu bukan mesin
  (37% punya >=1 SFX, median SFX/s=0); JP Top SFX = bell_chime/ding;
  cut-on-beat bukan pembeda (32.3% vs ~30.4% acak, lift 1.06x);
  classy JP/KR = zoom/push-in <3s; lomba AI = shake + gerak visual padat.

## TrendRadar Stage C (K01-K05)
Keep SFX sparse and clean (`bell_chime`), never spam whoosh/glitch/bass
drop. Do not force cut-on-beat. Open 0-3s with zoom/push-in (JP/KR) or
handheld shake (AI contest). Zero-motion is an Under pattern. Formula
fields `sfx_per_sec`, `beat_sync_pct`, `vfx_patterns`, `sound_design`
are optional (older files still validate). VFX counts are relative
group metrics, not manual-edit counts. AudD song IDs are noisy.

## Brief schema
Add to the studio brief: `evidence_status`, `platform_surface`,
`duration_bucket` (15-25|30-45|50-70), `premise_0_3s`, `salience`,
`importance`, `opening_mode` (payoff_first|open_loop_calibrated),
`payoff_at_sec`, `share_reason`, `save_reason`, `familiar_anchor`,
`novel_element` (max 1 for hybrid tests), `avoidance_risk`,
`experiment` {id A|B|C, pair_id, arm A|B}.

## QA-SF01..11
Premise readable <=3s; open loop only with salience+importance and payoff
completed in the second half; zero myth claims; concrete share/save reason;
on-screen text never forces rewatch; bucket-consistent duration, no padding
or artificial loop; one experiment variable per pair; persona tests record
creator load 1-10 after shooting; 0-3s zoom/push-in (JP/KR) or shake
(AI contest), never static; SFX sparse (`bell_chime`); never force
cut-on-beat.

Check: `muse7agency studio growth evidence --text "<copy>" --json`
and/or `--spec-file brief.json`.

## Experiments (randomized paired blocks)
A familiar vs hybrid; B payoff-first vs calibrated open loop;
C strict script vs free/persona (+ creator-load outcome).
15 pairs minimum, 20-25 standard (4-6 videos/week, 5-8 weeks).
Lock duration bucket (pair diff <=3s), day type, upload hour (<=1h),
24-48h pair gap, randomized A/B order, matched subtopic, one platform only.
Read T+24h (note) and T+7d/168h (decision).

Metrics: median views + log-lift (never mean views), CR/APV per bucket,
R3s/R25%/R50%/Rpayoff, SSR1000=(shares+saves)/qualified x1000,
Discovery Share, FCR1000. Denominators per platform (Shorts Engaged views;
TikTok Views vs Unique Viewers; Reels Reach/Viewers vs Views).

Decide: `muse7agency studio growth experiment --spec-file pairs.json --experiment B --json`
Wilcoxon signed-rank alpha=0.05. LOLOS needs a significant primary metric
(CR or SSR1000) with median dCR >= +5pp or SSR1000 >= +30% relative and
guardrails intact (R3s drop <=5pp, FCR1000 drop <=20%). Otherwise GAGAL or
INKONKLUSIF; never adopt on views alone.

## Creator hygiene
Limit analytics checks; decide at T+7d. Separate self-worth from heavy-tailed
view volatility. Review as paired experiments, not verdicts. Persona is a
detachment tool; its retention effect stays under test (Experiment C).
