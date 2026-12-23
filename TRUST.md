# Trust scores in MAFRS

## What changes on upgrade

Start the core service before reopening the portals. Schema upgrade 4 runs under the existing migration lock. It calculates the old Beta score for each restaurant and NGO and saves it as the opening balance. It leaves old food records in place. Streaks start at zero because earlier records did not identify verified faults. A delivery from stock already credited before the upgrade does not earn another reward.

The old estimate was 100 times (successes + 1) divided by (successes + failures + 2). The host still sees this historical indicator and the confidence level. It does not add points or deductions to the operational score.

## Earning trust

New accounts start at 50. A restaurant earns a reward after a full, acceptable pickup inspection without a dispute. A partial quantity requires review because the existing application has no configured tolerance. A host may verify a justified difference. An NGO earns one reward on recorded delivery or the final distribution of stored food. This includes backup collections. Storing food or distributing only part of it does not complete an assignment.

| Score before success | Level | Base points |
|---|---|---|
| Below 20 | Critical | 5 |
| 20 to below 40 | Low | 4 |
| 40 to below 60 | Moderate | 3 |
| 60 to below 75 | Reliable | 2 |
| 75 to below 90 | Good | 1 |
| 90 to below 100 | Excellent | 0.5 |
| 100 | Excellent | 0 |

Successes 5, 10 and 20 in a streak receive an extra 2, 3 and 5 points respectively. Scores stay between 0 and 100. Only confirmed faults reset the responsible account's streak. The next reward shown in the account menu includes a milestone if one is due and respects the cap.

For example, an account starting at 25 with no streak reaches 29, 33, 37, 41 and 46. The fifth base reward is 3 and the milestone adds 2.

## How to review an incident

In the host portal, open Trust and expand Review transactions for the relevant account. Pending cases appear first. Compare the listing and assignment IDs, inspection, recorded times, disposal reason, Help requests and any independent evidence. Select the verified outcome, explain the evidence and confirm. The server determines the points. The notes field by itself never changes a score.

- Use Pending review for uncertain responsibility. Use No fault / reverse for emergencies, unavoidable delays or errors. Use Verified success when an otherwise valid completed transaction is cleared.
- A rejected pickup, partial quantity or disposal is evidence for a review. A spoilage report alone does not deduct points. The host can correct a previously rewarded collection when a restaurant fault is established.
- An accepted pickup that expires without collection, a relevant Help request or recorded arrival counts as a no-show. A release without a reason, Help request or arrival counts as an unjustified cancellation. A listing that expires without an assignment has no penalty.
- The existing product has a best-before time but no separately agreed pickup appointment. The review estimate uses acceptance time plus the routing travel estimate and handover allowance, capped at expiry. The first on-duty location record within 100 metres can establish arrival. Otherwise the server inspection time is a proxy. The host must verify that a delay was unjustified before applying its single eligible band. A no-show cannot also incur a delay charge.
- Review each participant separately when needed. Confirming a closed restaurant, unavailable food, preparation delay or restaurant cancellation excuses a linked automatic missed pickup or cancellation. A separate explicit host decision is preserved.
- Change an earlier decision from the same transaction panel. The system replays decisions in order and records the net difference. A correction may change subsequent rewards and streak bonuses.
- Repeated confirmations are blocked. Another collection with the same donor, food name, quantity and unit prepared within one minute of a previously collected batch goes to review. This detects likely duplicates. Independent evidence is still necessary for suspected collusion or fake handovers.

## Penalties

| Restaurant finding | Points lost |
|---|---|
| Spoiled or expired food | 15 |
| Contaminated food | 20 |
| Unjustified shortage or cancellation after acceptance | 5 |
| Misleading description or photo, food unavailable, or restaurant closed | 8 |
| Incorrect dietary classification | 10 |
| Unjustified preparation delay | 3 |
| Fraudulent listing | 25 |

| NGO finding | Points lost |
|---|---|
| Unjustified delay from 5 to below 10 minutes | 2 |
| Unjustified delay from 10 through 20 minutes | 5 |
| Unjustified delay over 20 minutes | 8 |
| No-show | 10 |
| Unjustified cancellation | 5 |
| Negligent expiry | 12 |
| Mishandling or deliberate false complaint | 15 |
| False delivery | 20 |

The existing logistics bid adds up to 10 minutes for lower trust. Learned dispatch uses the same score through its existing features. The two ranking paths remain alternatives. Low scores do not remove verified candidates.

## Manual check in a test environment

1. Sign into a fresh verified restaurant and NGO. Open each profile menu and check that the score is 50, the streak is zero and the next reward is 3.
2. Post a donation, accept it and collect the full quantity with an acceptable condition and no dispute. Reopen the restaurant menu to see 53. Deliver to a registered recipient. Reopen the NGO menu to see 53.
3. Post a different donation and reject it as spoiled. Both scores should remain at 53. In Host > Trust, confirm the restaurant finding with test evidence. The restaurant should show 38 and a zero streak. The NGO should still show 53.
4. Reverse the decision with No fault / reverse. Check the restaurant returns to 53 and a streak of one. Reopen Trust history and verify both entries remain visible.
5. Repeat with a different donation and use storage. Distribute a portion, then distribute the rest. Check that only the final handover increases the NGO score.
6. Restart the core service and check the balances and histories again.

To run the focused automated tests from PowerShell use `venv/Scripts/python.exe -m pytest tests/test_trust.py tests/test_trust_adjustments.py tests/test_persistence.py -q`.

## Implementation map

- `core_service/trust.py` provides score reads, historical reliability, host review and profile routes. `core_service/trust_rules.py` holds the point values. `core_service/trust_ledger.py` links evidence, decisions, balances and adjustment history.
- `core_service/models.py` and `core_service/migrations.py` define the database upgrade. `core_service/accounts.py`, `fulfilment.py` and `help.py` connect lifecycle events. `app.py`, `privacy.py` and `assistant.py` connect the API, export and rule explanations.
- `shared/core_client.py`, `portals/common.py` and `portals/admin/app.py` carry authenticated requests. The shared profile uses `portals/common_static/portal.js`, `shell.js` and `portal.css`. The host uses `portals/admin/static/index.html` and `trust.js`.
- Tests are in `tests/test_trust.py`, `tests/test_trust_adjustments.py` and `tests/test_persistence.py`.

