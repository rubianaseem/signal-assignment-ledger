# Sources and inspiration

Read on 17 Dec 2026 (Europe/London). Quotes are exact; nothing below was copied into code.

## Primary docs
- HubSpot Knowledge Base, "Assign and rotate record owners using workflows" (page says last updated 15 Dec 2026),
  https://knowledge.hubspot.com/workflows/assign-and-rotate-record-owners-using-workflows. Quotes: "If all users in the
  assignment pool are away, the [object] Owner or Custom user property will be set to unassigned or (No owner)." and
  "If you add or remove owners from the action after your workflow has been turned on: The assignment counts for that
  action will reset". Shaped: review instead of silent no-owner; round-robin position kept in my own state.
- Salesforce Trailhead, "Optimize Workflows with Enhanced Omni-Channel Routing",
  https://trailhead.salesforce.com/content/learn/modules/enhanced-omni-channel/improve-work-distribution-with-enhanced-omni-channel.
  Quote: "Most available: Routes the next work item to the rep with the most spare capacity". Shaped: territory picks
  by most spare daily budget. The tie rule (rep assigned longest ago) follows Salesforce Help's Omni-Channel routing
  page, read through a search summary only.
- Slice 1 already cites Salesforce assignment rules (first match wins) and HubSpot's note that deactivated users are not
  included in assignments.

## Public X posts (read through the X API)
- @stack_rev, 25 Nov 2026, https://x.com/stack_rev/status/2125558375001780359: "1. no owner when a lead matches no rule
  2. territories in a sheet nobody updates 3. reassigning by hand when a rep is out"
- @maguro_tanaka, 11 Nov 2026, https://x.com/maguro_tanaka/status/2120636868685603003: "How do you keep several signals
  from the same account from producing too many alerts?"
- @Keithbuildsonx, 28 Nov 2026, https://x.com/Keithbuildsonx/status/2126528479139123599: "Before adding an AI agent,
  check where a lead goes when its owner is on vacation."
- @ArtemisGTM, 17 Dec 2026, https://x.com/ArtemisGTM/status/2133562120143040628: on owner-first routing, "The other
  stops two reps emailing the same VP."

## GitHub projects seen (README or description only; no code used)
- dhrobinsystems/n8n-hubspot-round-robin-pto-holiday-aware-balancer (MIT): OOO- and workload-aware weighted round
  robin in n8n. Mine differs: account-level signals, open-task merge, named accounts, hierarchy, replayable decisions,
  measured against a baseline.
- shravankumaar31/inbound-lead-router (MIT, description only): Claude qualifies inbound leads, YAML rules route.

## Gaps
- LinkedIn not searched (no sanctioned access path). Original inspiration: https://lnkd.in/p/eJhCh6P5, reference only;
  I did not inspect the repo linked in its comments.
- Salesforce Help pages render with JavaScript and the Omni-Channel PDF fetch failed, so only Trailhead is quoted.
