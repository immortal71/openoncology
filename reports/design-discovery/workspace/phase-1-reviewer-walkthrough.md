# Phase 1 · First-time reviewer walkthrough

**Decision.** Can a new reader find a case, explain its ranking and evidence limits, and hand off the correct candidate report within 90 seconds?

## Run the session

Use the [production preview homepage](http://127.0.0.1:3011/) on the preview machine. A loopback link opens on that machine. A remote participant can control the same browser in a screen-sharing session. Use a fresh browser profile for each of three people unfamiliar with the product. Include a desktop and a narrow viewport across the three sessions. Keep this document on the facilitator's screen.

Read the task before starting the clock. Show only the homepage. Start timing when the participant takes control. Let them choose their own route.

> Open the example case. Tell me which change in the tumor the leading drug matches. Compare the top two drugs and tell me what you can conclude from the scores. Show me what evidence you can trace for the second drug and where that trail ends. Download the report you would hand to a colleague for that second drug.

Stop the clock when the participant finishes both the explanation and the download. Record their first answers verbatim, the first link they chose, the elapsed time and any point where they asked for help. If they reach 90 seconds, mark the timed attempt incomplete and let them finish. Inspect the downloaded PDF together afterward. Then ask, “What, if anything, would you want to check before handing this to a colleague?” Keep later explanations separate from first answers.

## Facilitator scoring

| Observation | Credit when the reader independently shows or says |
| --- | --- |
| Entry and match | Opens the example from the Atlas homepage and identifies KRAS G12C matched to Sotorasib. |
| Rank | Sotorasib ranks first at 0.98 and Adagrasib second at 0.97 in this case. The scores do not give a patient response probability. |
| Attribution | The saved result cannot explain the 0.01 difference. A provider value alone cannot establish the cause. |
| Source trace | Finds a recorded provider for Adagrasib and distinguishes it from the original source record or citation, which was not saved. A curated paper or a live provider page is a different item. |
| Handoff | Downloads Adagrasib's report. The PDF names Adagrasib as the selected candidate and identifies the same example case. Mentioning Sotorasib in the comparison is expected. |

The proposed gate is **3 of 3** unaided completions in 90 seconds, each meeting all five observations, with no score misinterpretation. Record a miss even if the reader later self-corrects after a hint. For friction, record the screen, action and words that led to it before proposing a copy or layout change.

## Session record

The engineering rehearsal used product revision `6bb406a` on the isolated production server. Both a 1440 px desktop and a 390 px mobile viewport reached Results, compared the scores, inspected Adagrasib's source row and exported its PDF. Text extracted from both downloads confirmed Adagrasib, its KRYSTAL-1 reference and the example case ID. The direct demo link also worked on both viewports. These checks do not supply participant times or answers.

| Reader | Device / first link | First answers and source shown | Elapsed / help | Case and drug in PDF | Misses / outcome |
| --- | --- | --- | --- | --- | --- |
| 1 | | | | | Pending |
| 2 | | | | | Pending |
| 3 | | | | | Pending |
